"""Report 202714 BOT9: pitched rotation must query the occupied 3-D body.

Analytic geometry reproduces the adapter defect, not the complete native map.
"""
import types
import unittest
from unittest import mock
import test_port_0922_battle_runtime as fixtures
from test_port_0922_world_collision import _Vector, _Strict1513Component
from gui.mods.offline_lan_0922 import native_world, tank_collision, world_collision
from runtime_bundle_fixture import with_runtime
import native_host


def setUpModule():
    native_host.install_module()


class SlopeRotationCompatibilityTests(unittest.TestCase):
    def scene(self):
        runtime = fixtures._runtime()
        runtime.math = types.SimpleNamespace(Vector3=_Vector)
        battle = with_runtime(fixtures.BattleRuntime(), runtime)
        battle._avatar = runtime.bigworld.avatar
        bbox = ((-1.7, -.4, -3.5), (1.7, 1.8, 3.2), None)
        descriptor = _Strict1513Component(hull=_Strict1513Component(
            hitTester=types.SimpleNamespace(bbox=bbox)))
        battle._destructibles = types.SimpleNamespace(_vehicle_body_bbox=lambda unused: bbox)
        return runtime, battle, descriptor

    def test_stationary_rotation_keeps_native_solid_wall_veto_and_receipt(self):
        runtime, battle, descriptor = self.scene()
        trace = {}
        def blocked(*args, **kwargs):
            kwargs['trace'].update(reason='upper_lane', hit=(1., 2., 3.))
            return 'hard'
        with mock.patch.object(world_collision, 'check_horizontal_collision', side_effect=blocked):
            self.assertFalse(battle._native_world_rotation_is_clear(
                (0., 0., 0.), -.2, -.3, descriptor, pitch=.5, roll=.05,
                include_static=True, follow_ground=True, contact_trace=trace))
        self.assertEqual('upper_lane', trace['reason'])
        self.assertTrue(trace['posed_body'])
        self.assertTrue(trace['follow_ground'])
        self.assertIn('sweep_pitch', trace)
        self.assertIn('sweep_roll', trace)


if __name__ == '__main__':
    unittest.main()
