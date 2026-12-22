from io import BytesIO
from types import SimpleNamespace
import unittest

from feetech import FeetechArm, HardwareProfile, packet
from motion import MotionError


class SerialFixture:
    def __init__(self):
        self.writes = []
        self.input = BytesIO()
        self.bad_checksum = False

    def reset_input_buffer(self):
        self.input = BytesIO()

    def write(self, command):
        self.writes.append(command)
        if command[4] == 2:
            motor, start, size = command[2], command[5], command[6]
            register = bytearray(64)
            register[3:5] = (777).to_bytes(2, "little")
            register[9:11] = (800).to_bytes(2, "little")
            register[11:13] = (3200).to_bytes(2, "little")
            register[56:58] = (2048).to_bytes(2, "little")
            answer = packet(motor, 0, bytes(register[start:start + size]))
            self.input = BytesIO(answer if not self.bad_checksum else answer[:-1] + bytes((answer[-1] ^ 1,)))
        return len(command)

    def read(self, size):
        return self.input.read(size)


class SerialTests(unittest.TestCase):
    def test_automatic_com_selection_checks_serial(self):
        profile = HardwareProfile("auto", "follower-fixture", tuple(range(1, 7)), ((900, 3100),) * 6)
        arm = SimpleNamespace(device="COM4", serial_number="follower-fixture")
        leader = SimpleNamespace(device="COM3", serial_number="leader-fixture")
        self.assertEqual(profile.resolve_port([arm, leader]), "COM4")
        with self.assertRaises(MotionError):
            profile.resolve_port([leader])
        with self.assertRaises(MotionError):
            profile.resolve_port([arm, arm])

    def test_reads_then_restricts_writes(self):
        transport = SerialFixture()
        arm = FeetechArm(transport, tuple(range(1, 7)))
        self.assertEqual(packet(1, 2, bytes((56, 2))).hex(), "ffff0104023802be")
        arm.verify_limits(((900, 3100),) * 6)
        self.assertEqual(arm.read().position, (2048,) * 6)
        self.assertTrue(all(command[4] == 2 for command in transport.writes))
        arm.goal((2048,) * 6)
        arm.torque(False)
        self.assertEqual([item[5] for item in transport.writes if item[4] == 0x83], [42, 40])
        transport.bad_checksum = True
        with self.assertRaisesRegex(MotionError, "校验"):
            arm.read()
