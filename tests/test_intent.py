import unittest

from intent import local_intent, resolve
from motion import Basis, MotionError
from simulator import SIM_LIMITS, SIM_POSES, SIM_REST


class IntentTests(unittest.TestCase):
    def test_partial_and_compound_command(self):
        basis = Basis(0, SIM_REST, SIM_LIMITS)
        parsed = local_intent("让夹爪张开一点，腕旋转编码器减少 3 度", SIM_POSES)
        target, _, automatic = resolve(parsed, basis, SIM_POSES)
        self.assertEqual(target[:4], list(SIM_REST[:4]))
        self.assertEqual(target[4:], [SIM_REST[4] - 34, SIM_REST[5] + 23])
        self.assertEqual(automatic, [5])

    def test_fixed_presets_and_bounds_on_estimate(self):
        basis = Basis(0, (*SIM_REST[:-1], SIM_LIMITS[-1][1] - 3), SIM_LIMITS)
        self.assertEqual(resolve(local_intent("回到待机", SIM_POSES), basis, SIM_POSES)[0], SIM_REST)
        self.assertEqual(resolve(local_intent("夹爪多张开一点", SIM_POSES), basis, SIM_POSES)[0][-1], SIM_LIMITS[-1][1])
        with self.assertRaises(MotionError):
            resolve(local_intent("底座向前绕过去", SIM_POSES), basis, SIM_POSES)
        with self.assertRaises(MotionError):
            resolve({"moves": [{"axis": [], "op": "open"}]}, basis, SIM_POSES)
