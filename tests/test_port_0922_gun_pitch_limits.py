"""#1513 gun pitch curves: the client's own envelope rules.

The curve interpolation is native; its named vehicle cases with exact
float32 envelopes are fixed vectors of tools/check_native_gun_pitch_limits.py.
"""
import math
import os
import struct
import sys
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLIENT_SCRIPTS = os.path.join(ROOT, 'src', 'res', 'scripts', 'client')
sys.path.insert(0, os.path.join(
    CLIENT_SCRIPTS, 'gui', 'mods', 'offline_lan_0922'))

import gun_pitch_limits  # noqa: E402
import native_fake
import native_host


def setUpModule():
    native_host.install_module()


class GunPitchLimits1513OracleTests(unittest.TestCase):
    def test_absolute_envelope_cannot_replace_the_two_curves(self):
        with self.assertRaises(ValueError) as caught:
            gun_pitch_limits.calc_pitch_limits(
                0.0, {'absolute': (-0.35, 0.15)})
        self.assertIn('no yaw curves', str(caught.exception))

    def test_rejected_curves_are_an_unusable_envelope(self):
        native_fake.install(self).script_op('driver_aim', 4, lambda *unused: None)
        curves = ((0.0, -0.3), (2.0 * math.pi, -0.3))
        with self.assertRaisesRegex(ValueError, 'curves were rejected'):
            gun_pitch_limits.calc_pitch_limits(0.5, {'minPitch': curves,
                                                     'maxPitch': curves})

    def test_negative_yaw_is_wrapped_in_float32_before_the_native_curves(self):
        backend = native_host.install(self)
        real = native_host.load().driver_aim
        received = []

        def curves(values, flags):
            received.append((values, flags))
            return real(4, values, flags)

        backend.script_op('driver_aim', 4, curves)
        minimum = ((0.0, -0.3), (2.0 * math.pi, -0.3))
        maximum = [[0.0, 0.1], [2.0 * math.pi, 0.1]]
        low, high = gun_pitch_limits.calc_pitch_limits(
            -math.pi, {'minPitch': minimum, 'maxPitch': maximum})
        self.assertAlmostEqual(-0.3, low, places=6)
        self.assertAlmostEqual(0.1, high, places=6)

        def single(value):
            return struct.unpack('<f', struct.pack('<f', value))[0]

        (yaw, sent_minimum, sent_maximum), flags = received[0]
        self.assertEqual(single(single(-math.pi) + single(2.0 * math.pi)), yaw)
        self.assertIs(minimum, sent_minimum)
        self.assertIs(maximum, sent_maximum)
        self.assertEqual((), flags)


if __name__ == '__main__':
    unittest.main()
