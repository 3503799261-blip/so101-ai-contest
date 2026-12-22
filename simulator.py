"""A deterministic device implementing the same six-axis contract as the serial arm."""

from motion import JOINTS, MotionError, Reading, checked_position


SIM_LIMITS = ((1050, 3040), (1100, 3100), (1000, 3080),
              (1250, 3000), (750, 3360), (1550, 2850))
SIM_REST = (2048, 1750, 2590, 2180, 2048, 1830)
SIM_POSES = {"待机": SIM_REST, "前探": (2048, 2310, 1770, 1960, 2048, 2240),
             "标准中位": (2048, 2048, 2048, 2048, 2048, 2048)}


class Simulator:
    def __init__(self):
        self.position = self.target = SIM_REST
        self.powered = False

    def verify_limits(self, limits):
        for (low, high), (allowed_low, allowed_high) in zip(limits, SIM_LIMITS, strict=True):
            if not allowed_low <= low < high <= allowed_high:
                raise MotionError("模拟设备限位配置不正确。")

    def read(self):
        return Reading(self.position, (self.powered,) * len(JOINTS))

    def goal(self, position):
        self.target = checked_position(position, SIM_LIMITS, "目标")
        if self.powered:
            self.position = self.target

    def verify_goal(self, position):
        if self.target != position:
            raise MotionError("模拟设备保持位置读回不符。")

    def torque(self, enabled):
        self.powered = enabled
        if self.powered:
            self.position = self.target

    def close(self):
        self.powered = False
