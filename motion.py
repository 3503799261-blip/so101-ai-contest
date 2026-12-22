"""Joint-space planning and the operator-controlled motion state machine."""

from collections import deque
from dataclasses import dataclass
import math
import secrets
from threading import Event, RLock
from time import monotonic
from typing import Protocol


JOINTS = ("base", "shoulder", "elbow", "pitch", "roll", "gripper")
JOINT_LABELS = ("底座", "肩部", "肘部", "腕俯仰", "腕旋转", "夹爪")
TICKS_PER_DEGREE = 4096 / 360
POSITION_TOLERANCE = 12
HEARTBEAT_SECONDS = 1.0
UPDATE_SECONDS = 0.05


class MotionError(ValueError):
    """The requested operation is invalid in the current control state."""


@dataclass(frozen=True)
class Reading:
    position: tuple[int, ...]
    torque: tuple[bool, ...]


class Device(Protocol):
    def read(self) -> Reading: ...
    def verify_limits(self, limits: tuple) -> None: ...
    def goal(self, position: tuple[int, ...]) -> None: ...
    def verify_goal(self, position: tuple[int, ...]) -> None: ...
    def torque(self, enabled: bool) -> None: ...
    def close(self) -> None: ...


def bounds(values):
    if not isinstance(values, (list, tuple)) or len(values) != len(JOINTS):
        raise MotionError("需要为六个关节提供软件限位。")
    result = []
    for pair in values:
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or any(type(value) is not int for value in pair)
                or not 0 <= pair[0] < pair[1] <= 4095 or tuple(pair) == (0, 4095)):
            raise MotionError("每轴需要一对已确认且有边界的编码器限位。")
        result.append(tuple(pair))
    return tuple(result)


def checked_position(values, limits, name):
    if not isinstance(values, (tuple, list)) or len(values) != len(JOINTS):
        raise MotionError(f"{name}缺少六轴读数。")
    for label, value, (low, high) in zip(JOINT_LABELS, values, limits, strict=True):
        if type(value) is not int or not low <= value <= high:
            raise MotionError(f"{label}{name} {value} 超出软件限位 {low}–{high}。")
    return tuple(values)


@dataclass(frozen=True)
class Basis:
    epoch: int
    position: tuple[int, ...]
    limits: tuple[tuple[int, int], ...]


@dataclass
class Plan:
    id: str
    operator: str
    basis: Basis
    target: tuple[int, ...]
    label: str
    automatic: tuple[int, ...]
    waypoints: tuple[tuple[int, ...], ...]

    def public(self):
        return {"id": self.id, "label": self.label, "start": self.basis.position,
                "target": self.target, "automatic": self.automatic, "segments": len(self.waypoints)}


@dataclass
class Segment:
    start: tuple[int, ...]
    target: tuple[int, ...]
    time: float
    duration: float

    @classmethod
    def build(cls, start, target, now, minimum=3.0):
        distance = max(abs(a - b) for a, b in zip(start, target, strict=True)) / TICKS_PER_DEGREE
        # Peak speed and acceleration of the fifth-degree blend are bounded.
        duration = max(minimum, 1.875 * distance / 12, math.sqrt(5.774 * distance / 24))
        return cls(start, target, now, duration)

    def at(self, now):
        phase = max(0.0, min(1.0, (now - self.time) / self.duration))
        blend = phase ** 3 * (10 - 15 * phase + 6 * phase ** 2)
        return tuple(round(a + (b - a) * blend) for a, b in zip(self.start, self.target, strict=True))


class Controller:
    def __init__(self, clock=monotonic):
        self.lock = RLock()
        self.stop_requested = Event()
        self.clock = clock
        self.device = None
        self.device_name = ""
        self.limits = ()
        self.reading = None
        self.epoch = 0
        self.owner = ""
        self.heartbeat_at = 0.0
        self.read_at = 0.0
        self.tracked = None
        self.segment = None
        self.remaining = deque()
        self.plan = None
        self.recording = False
        self.stop_reason = ""
        self.feedback_error = ""

    def attach(self, device, name, device_limits):
        with self.lock:
            if self.device is not None:
                raise MotionError("请先断开现有从臂连接。")
            limits = bounds(device_limits)
            device.verify_limits(limits)
            reading = device.read()
            if len(reading.position) != len(JOINTS) or len(reading.torque) != len(JOINTS):
                raise MotionError("设备没有返回完整的六轴反馈。")
            self.device, self.device_name, self.limits = device, name, limits
            self.epoch += 1
            self._accept(reading)

    def _accept(self, reading):
        self.reading = reading
        self.read_at = self.clock()
        try:
            checked_position(reading.position, self.limits, "当前读数")
            self.feedback_error = ""
        except MotionError as exc:
            self.feedback_error = str(exc)

    def _read(self):
        if self.device is None:
            raise MotionError("请先连接从臂。")
        try:
            reading = self.device.read()
            if len(reading.position) != len(JOINTS) or len(reading.torque) != len(JOINTS):
                raise MotionError("设备反馈不完整。")
            self._accept(reading)
            return reading
        except (OSError, MotionError) as exc:
            reason = str(exc)
            self.feedback_error = reason
            if self.owner:
                self._release(reason)
            raise MotionError(reason) from exc

    def _available(self, operator):
        if self.stop_requested.is_set():
            raise MotionError("急停已锁存，请检查现场后复位。")
        if self.owner and self.owner != operator:
            raise MotionError("另一控制页已持有动作使能。")
        if self.segment:
            raise MotionError("请等待本次动作完成。")
        if self.recording:
            raise MotionError("请先完成手动录制。")

    def basis(self, operator):
        with self.lock:
            self._available(operator)
            reading = self._read()
            current = checked_position(reading.position, self.limits, "当前读数")
            return Basis(self.epoch, current, self.limits)

    def preview(self, operator, basis, target, label, automatic=(), waypoints=()):
        with self.lock:
            current = self.basis(operator)
            if current.epoch != basis.epoch or changed(current.position, basis.position):
                raise MotionError("从臂状态已变化，请重新生成动作。")
            target = checked_position(target, current.limits, "目标")
            path = tuple(checked_position(point, current.limits, "轨迹点") for point in waypoints)
            if path and (len(path) > 60 or path[-1] != target):
                raise MotionError("轨迹与目标不一致。")
            if target == current.position and all(point == current.position for point in path):
                raise MotionError("当前已到达目标，或该方向没有剩余行程。")
            self.plan = Plan(secrets.token_urlsafe(18), operator, current, target, label, tuple(automatic), path)
            return self.plan.public()

    def arm(self, operator):
        with self.lock:
            self._available(operator)
            if self.owner:
                return
            reading = self._read()
            if any(reading.torque):
                raise MotionError("检测到已有力矩，请先支撑机械臂并请求卸力。")
            current = checked_position(reading.position, self.limits, "当前读数")
            self.device.verify_limits(self.limits)
            try:
                self.device.goal(current)
                self.device.verify_goal(current)
                if self.stop_requested.is_set():
                    raise MotionError("急停已锁存。")
                self.device.torque(True)
                self._accept(self.device.read())
                if not all(self.reading.torque) or changed(self.reading.position, current):
                    raise MotionError("使能后的反馈异常。")
                checked_position(self.reading.position, self.limits, "当前读数")
            except (OSError, MotionError) as exc:
                self._release("使能失败：" + str(exc))
                raise MotionError(self.stop_reason) from exc
            self.owner, self.tracked = operator, current
            self.heartbeat_at = self.clock()

    def heartbeat(self, operator):
        with self.lock:
            self._require_owner(operator)
            self.heartbeat_at = self.clock()

    def _require_owner(self, operator):
        if not self.owner or self.owner != operator or self.stop_requested.is_set():
            raise MotionError("请在当前控制页明确启用动作。")
        if self.clock() - self.heartbeat_at > HEARTBEAT_SECONDS:
            self._release("控制页心跳超时。")
            raise MotionError(self.stop_reason)

    def execute(self, operator, plan_id):
        with self.lock:
            self._require_owner(operator)
            self._available(operator)
            plan = self.plan
            if not plan or plan.id != plan_id or plan.operator != operator or plan.basis.epoch != self.epoch:
                raise MotionError("动作按钮已失效，请重新生成。")
            current = self.basis(operator).position
            self.plan = None
            if changed(current, plan.basis.position):
                raise MotionError("起始姿态已改变，请重新生成。")
            if plan.waypoints:
                target, *future = plan.waypoints
                self.remaining.extend(future)
            else:
                target = tuple(after if before != after else live
                               for before, after, live in zip(plan.basis.position, plan.target, current, strict=True))
            self.segment = Segment.build(current, target, self.clock())

    def _release(self, reason):
        self.stop_requested.set()
        self.owner = ""
        self.segment = self.plan = self.tracked = None
        self.remaining.clear()
        self.epoch += 1
        self.stop_reason = reason
        if self.device is not None:
            try:
                self.device.torque(False)
                self._accept(self.device.read())
                if any(self.reading.torque):
                    raise MotionError("仍有舵机力矩开启。")
            except (OSError, MotionError) as exc:
                self.stop_reason += " 卸力未获确认：" + str(exc)

    def stop(self, reason="操作员请求紧急卸力。"):
        self.stop_requested.set()
        with self.lock:
            self._release(reason)

    def reset(self):
        with self.lock:
            if self.owner:
                raise MotionError("请先退出动作。")
            if any(self._read().torque):
                raise MotionError("还有舵机力矩开启，请确认卸力。")
            self.stop_reason = ""
            self.stop_requested.clear()

    def disconnect(self):
        with self.lock:
            if self.device is None:
                return
            if self.owner:
                self._release("控制连接已断开。")
            self.device.close()
            self.device, self.reading, self.device_name = None, None, ""
            self.plan = None
            self.epoch += 1

    def tick(self):
        with self.lock:
            if not self.device:
                return
            now = self.clock()
            if self.owner and (self.stop_requested.is_set() or now - self.heartbeat_at > HEARTBEAT_SECONDS
                               or now - self.read_at > 0.30):
                self._release("控制时间间隔超限，请检查后复位。")
                return
            if not self.owner and now - self.read_at < 0.25:
                return
            sample_started = now
            try:
                reading = self._read()
                if not self.owner:
                    return
                if (self.feedback_error or not all(reading.torque) or
                        changed(reading.position, self.tracked, tolerance=round(8 * TICKS_PER_DEGREE))):
                    raise MotionError(self.feedback_error or "力矩或位置跟踪异常。")
                now = self.clock()
                if (self.stop_requested.is_set() or now - self.heartbeat_at > HEARTBEAT_SECONDS
                        or now - sample_started > 0.25):
                    raise MotionError("急停被触发或控制时间间隔超限。")
                if self.segment is not None:
                    self.tracked = self.segment.at(now)
                    self.device.goal(self.tracked)
                    if now >= self.segment.time + self.segment.duration:
                        if not changed(self.segment.target, reading.position):
                            self.segment = (
                                Segment.build(reading.position, self.remaining.popleft(), now, minimum=.4)
                                if self.remaining else None
                            )
                        elif now >= self.segment.time + self.segment.duration + 1.0:
                            raise MotionError("动作到时后仍未到达目标。")
            except (OSError, MotionError) as exc:
                if self.owner:
                    self._release(str(exc))

    def status(self):
        with self.lock:
            return {"connected": self.device is not None, "device": self.device_name,
                    "position": self.reading.position if self.reading else None,
                    "torque": self.reading.torque if self.reading else None,
                    "limits": self.limits, "armed": bool(self.owner), "moving": self.segment is not None,
                    "stopped": self.stop_requested.is_set(), "message": self.stop_reason or self.feedback_error}


def changed(left, right, tolerance=POSITION_TOLERANCE):
    return any(abs(a - b) > tolerance for a, b in zip(left, right, strict=True))
