import unittest

from motion import Controller, MotionError
from simulator import SIM_LIMITS, Simulator


class MotionTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.arm = Controller(clock=lambda: self.now)
        self.device = Simulator()
        self.arm.attach(self.device, "仿真", SIM_LIMITS)

    def plan(self):
        current = self.arm.basis("operator")
        goal = (*current.position[:-1], current.position[-1] + 60)
        return self.arm.preview("operator", current, goal, "张开一些")

    def test_preview_execution_and_reuse(self):
        plan = self.plan()
        self.assertEqual(self.device.position, plan["start"])
        with self.assertRaises(MotionError):
            self.arm.execute("operator", plan["id"])
        self.arm.arm("operator")
        with self.assertRaises(MotionError):
            self.arm.execute("foreign", plan["id"])
        self.arm.execute("operator", plan["id"])
        for cycle in range(1, 66):
            self.now = cycle * 0.05
            self.arm.heartbeat("operator")
            self.arm.tick()
        self.assertEqual(self.device.position, plan["target"])
        self.assertFalse(self.arm.status()["moving"])
        with self.assertRaises(MotionError):
            self.arm.execute("operator", plan["id"])

    def test_limit_and_heartbeat(self):
        current = self.arm.basis("operator")
        with self.assertRaises(MotionError):
            self.arm.preview("operator", current, (*current.position[:-1], 4095), "超限")
        self.arm.arm("operator")
        self.now = 1.1
        self.arm.tick()
        self.assertFalse(self.device.powered)
        self.assertTrue(self.arm.status()["stopped"])
        with self.assertRaises(MotionError):
            self.arm.arm("operator")
        self.arm.reset()
        self.assertFalse(self.arm.status()["stopped"])

    def test_target_becomes_stale(self):
        plan = self.plan()
        self.device.position = (*self.device.position[:-1], self.device.position[-1] + 20)
        self.arm.arm("operator")
        with self.assertRaisesRegex(MotionError, "起始姿态"):
            self.arm.execute("operator", plan["id"])
        self.assertFalse(self.arm.status()["moving"])
