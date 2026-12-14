"""The projectile frontier's own Python work around the native answers.

Every numeric rule runs in the native extension (tests/native_host.py); its
fixed vectors live in the CI host-extension checks. These tests cover what
the Python adapter does around the answers: the range origin it passes, the
substep batches it walks, and how it maps a degenerate reflection or a
rejected input.
"""
import importlib.util
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src' / 'res' / 'scripts' / 'client'))
MODULE_PATH = (
    ROOT / 'src' / 'res' / 'scripts' / 'client' /
    'gui' / 'mods' / 'offline_lan_0922' / 'projectile_runtime.py')

import native_fake
import native_host
from gui.mods.offline_lan_0922 import native_math


def setUpModule():
    native_host.install_module()


def _load_module():
    spec = importlib.util.spec_from_file_location(
        'port_0922_projectile_runtime_test', MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ProjectileRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = _load_module()

    def _observe(self, method, opcode):
        """Record each call of one opcode; the extension still answers it."""
        calls = []
        real = getattr(native_host.load(), method)

        def observed(*rest):
            calls.append(rest)
            return real(opcode, *rest)
        native_host.install(self).script_op(method, opcode, observed)
        return calls

    def test_range_uses_the_frozen_range_origin_before_the_muzzle(self):
        calls = self._observe('projectile_math', 32)

        self.assertEqual(13.0, self.runtime.projectile_range_distance(
            {'start': (100.0, 100.0, 100.0),
             'payload': {'range_origin': (1.0, 2.0, 3.0)}}, (4.0, 6.0, 15.0)))
        self.assertEqual(10.0, self.runtime.projectile_range_distance(
            {'start': (0.0, 0.0, 0.0), 'distance': 13.0}, (6.0, 8.0, 0.0)))
        self.assertEqual([(1.0, 2.0, 3.0), (0.0, 0.0, 0.0)],
                         [vectors[0] for vectors, unused in calls])

    def test_substeps_walk_native_batches_until_the_end_time(self):
        calls = self._observe('projectile_math', 35)

        chords = list(self.runtime.substep_boundaries(0.0, 10.0, 0.025))

        self.assertEqual(400, len(chords))
        self.assertEqual((0.0, 0.025), chords[0])
        self.assertAlmostEqual(10.0, chords[-1][1])
        for first, second in zip(chords, chords[1:]):
            self.assertEqual(first[1], second[0])
        # Each native batch resumes at the last boundary of the one before.
        self.assertGreater(len(calls), 1)
        starts = set(chord[0] for chord in chords)
        self.assertEqual((0.0, 10.0, 0.025), calls[0][1])
        for unused, scalars in calls:
            self.assertIn(scalars[0], starts)
            self.assertEqual((10.0, 0.025), tuple(scalars[1:]))

    def test_substep_inputs_are_clamped_before_the_native_call(self):
        calls = self._observe('projectile_math', 35)

        chords = list(self.runtime.substep_boundaries(-1.0, 0.5, 0.0))
        self.assertEqual(
            [((), (0.0, 0.5, self.runtime.PROJECTILE_MAX_SUBSTEP_SECONDS))],
            calls)
        self.assertEqual(10, len(chords))
        self.assertEqual((0.0, 0.05), chords[0])
        self.assertAlmostEqual(0.5, chords[-1][1])
        self.assertEqual([], list(self.runtime.substep_boundaries(0.5, 0.2)))
        self.assertEqual(1, len(calls))

    def test_degenerate_reflection_is_none(self):
        self.assertIsNone(self.runtime.ideal_reflection_velocity(
            (1.0, 2.0, 3.0), (0.0, 0.0, 0.0)))
        self.assertEqual((3.0, 4.0, 12.0), self.runtime.ideal_reflection_velocity(
            (3.0, -4.0, 12.0), (0.0, 7.0, 0.0)))

    def test_bounds_answer_is_a_bool(self):
        self.assertIs(True, self.runtime.point_in_expanded_segment_bounds(
            (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0), 1.0))

    def test_rejected_input_raises_for_the_projectile_owner(self):
        native_fake.install(self)
        with self.assertRaises(native_math.NativeOperationError):
            self.runtime.prepare_chord(
                (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, -9.81, 0.0),
                0.0, 0.0, 0.05, 100.0, 0.0)
        with self.assertRaises(native_math.NativeOperationError):
            self.runtime.lerp3((0.0, 0.0, 0.0), (1.0, 1.0, 1.0), 0.5)


if __name__ == '__main__':
    unittest.main()
