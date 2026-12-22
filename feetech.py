"""Limited STS3215 position-mode adapter for a dedicated USB bus."""

from dataclasses import dataclass
import json
from pathlib import Path
import re

from motion import JOINTS, MotionError, Reading, bounds


HEADER = b"\xff\xff"
READ = 2
SYNC_WRITE = 0x83
MODEL_NUMBER = 777
MODEL_ADDRESS = 3
LIMIT_ADDRESS = 9
MODE_ADDRESS = 33
TORQUE_ADDRESS = 40
GOAL_ADDRESS = 42
POSITION_ADDRESS = 56


@dataclass(frozen=True)
class HardwareProfile:
    port: str
    usb_serial: str
    ids: tuple[int, ...]
    limits: tuple[tuple[int, int], ...]

    @classmethod
    def read(cls, path):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            port, serial, ids = data["port"], data["usb_serial"], data["ids"]
            limits = bounds(data["limits"])
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise MotionError("硬件配置缺失或不完整。请核对 COM、USB 序列号和六轴限位。") from exc
        if not isinstance(port, str) or not re.fullmatch(r"auto|COM[1-9]\d*", port, re.I):
            raise MotionError("请填写从臂 COM 口，或用 auto 按序列号匹配。")
        if not isinstance(serial, str) or not serial.strip():
            raise MotionError("请填写已确认属于 12V 从臂的 USB 序列号。")
        if (not isinstance(ids, list) or len(ids) != len(JOINTS)
                or any(type(motor) is not int or not 1 <= motor <= 253 for motor in ids)
                or len(set(ids)) != len(ids)):
            raise MotionError("请按六轴顺序提供互不相同的从臂电机 ID。")
        return cls("auto" if port.lower() == "auto" else port.upper(), serial.strip(), tuple(ids), limits)

    def resolve_port(self, candidates):
        ports = [port.device for port in candidates if port.serial_number == self.usb_serial
                 and (self.port == "auto" or port.device.upper() == self.port)]
        if len(ports) != 1:
            raise MotionError("无法唯一匹配从臂 COM 和 USB 序列号。")
        return ports[0]


def packet(motor, operation, data):
    body = bytes((motor, len(data) + 2, operation)) + data
    return HEADER + body + bytes((~sum(body) & 255,))


class FeetechArm:
    def __init__(self, transport, ids):
        self.serial = transport
        self.ids = ids

    @classmethod
    def open(cls, profile):
        try:
            import serial
            from serial.tools.list_ports import comports
        except ImportError as exc:
            raise MotionError("实机模式需要安装 requirements.txt 中的 pyserial。") from exc
        connected_port = profile.resolve_port(comports())
        transport = serial.Serial(port=None, baudrate=1_000_000, timeout=0.06, write_timeout=0.06)
        transport.dtr = transport.rts = False
        transport.port = connected_port
        transport.open()
        return cls(transport, profile.ids)

    @property
    def port(self):
        return self.serial.port

    def _send(self, command):
        if self.serial.write(command) != len(command):
            raise MotionError("串口写入不完整。")

    def _read(self, motor, address, size):
        self.serial.reset_input_buffer()
        self._send(packet(motor, READ, bytes((address, size))))
        head = self.serial.read(4)
        if len(head) != 4 or head[:2] != HEADER or head[2] != motor or head[3] != size + 2:
            raise MotionError(f"电机 {motor} 数据包头异常或串口超时。")
        tail = self.serial.read(size + 2)
        if len(tail) != size + 2 or (sum(head[2:]) + sum(tail)) & 255 != 255:
            raise MotionError(f"电机 {motor} 数据包长度或校验有误。")
        if tail[0]:
            raise MotionError(f"电机 {motor} 报告状态异常（0x{tail[0]:02x}）。")
        return tail[1:-1]

    def verify_limits(self, limits):
        for motor, (low, high) in zip(self.ids, limits, strict=True):
            model = int.from_bytes(self._read(motor, MODEL_ADDRESS, 2), "little")
            memory = self._read(motor, LIMIT_ADDRESS, 4)
            minimum, maximum = int.from_bytes(memory[:2], "little"), int.from_bytes(memory[2:], "little")
            if model != MODEL_NUMBER or self._read(motor, MODE_ADDRESS, 1) != b"\0":
                raise MotionError(f"电机 {motor} 的型号或位置模式不匹配。")
            if not 0 <= minimum <= low < high <= maximum <= 4095:
                raise MotionError(f"电机 {motor} 的软件限位必须落在读回范围 {minimum}–{maximum} 内。")

    def read(self):
        positions, torque = [], []
        offset = POSITION_ADDRESS - TORQUE_ADDRESS
        for motor in self.ids:
            snapshot = self._read(motor, TORQUE_ADDRESS, offset + 2)
            position = int.from_bytes(snapshot[offset:], "little")
            if snapshot[0] not in (0, 1) or not 0 <= position <= 4095:
                raise MotionError(f"电机 {motor} 的力矩或位置读回无效。")
            positions.append(position)
            torque.append(bool(snapshot[0]))
        return Reading(tuple(positions), tuple(torque))

    def _write_group(self, address, values):
        size = len(values[0])
        entries = b"".join(bytes((motor,)) + value for motor, value in zip(self.ids, values, strict=True))
        self._send(packet(254, SYNC_WRITE, bytes((address, size)) + entries))

    def goal(self, position):
        if len(position) != len(self.ids) or any(type(value) is not int or not 0 <= value <= 4095 for value in position):
            raise MotionError("目标位置不是有效的六轴编码器值。")
        self._write_group(GOAL_ADDRESS, tuple(value.to_bytes(2, "little") for value in position))

    def verify_goal(self, position):
        for motor, expected in zip(self.ids, position, strict=True):
            if int.from_bytes(self._read(motor, GOAL_ADDRESS, 2), "little") != expected:
                raise MotionError(f"电机 {motor} 保持位置未确认。")

    def torque(self, enabled):
        self._write_group(TORQUE_ADDRESS, (bytes((int(enabled),)),) * len(self.ids))

    def close(self):
        self.serial.close()
