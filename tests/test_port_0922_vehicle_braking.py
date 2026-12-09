"""Bots request brakes without weakening the physical push solver.

The braking-guard scenarios with real native answers run in
tools/native_traffic_scenarios.py.
"""
import unittest

from test_port_0922_traffic import body
import bot_descriptor_resolvers
import native_host


def setUpModule():
    native_host.install_module()


class VehicleBrakingTests(unittest.TestCase):
    def test_braking_distance_keeps_reverse_slope_direction(self):
        from gui.mods.offline_lan_0922.bot_runtime import BotRuntime
        params = bot_descriptor_resolvers.drive_params()
        # Isolate grade direction; both runs start inside their own speed cap.
        params['speedBwd'] = params['speedFwd']
        distance = BotRuntime._traffic_stopping_distance
        forward_downhill = distance(8., params, .15)
        reverse_uphill = distance(-8., params, .15)
        self.assertGreater(forward_downhill, reverse_uphill)
        self.assertAlmostEqual(forward_downhill, distance(-8., params, -.15))
        self.assertAlmostEqual(reverse_uphill, distance(8., params, -.15))


class RuntimeVehicleBrakingTests(unittest.TestCase):
    from test_port_0922_separation_progress import SeparationProgressTests as _fixture
    setUp = _fixture.setUp
    tearDown = _fixture.tearDown

    def _route_runtime(self):
        from test_port_0922_separation_progress import _flat_graph, runtime_fixtures
        runtime = native_host.bot_runtime(self, self.module.BotRuntime,
            self.module.lan_client.WORKER_AUTHORITY_ID, **bot_descriptor_resolvers.resolvers(lambda unused: runtime_fixtures._combat_descriptor()),
            direction_probe=lambda *unused: dict(clear=True, collision=False, slope=0.),
            ground_probe=lambda *unused: 0., physics_ground_probe=lambda *unused: 0.,
            spawn_resolver=lambda team, slot: ((0., 0., 0.), 0.),
            baked_graph=_flat_graph(), control_seconds=.1,
            sees=lambda *unused: False, firing_lane_probe=lambda *unused: False)
        runtime.battle_start(dict(
            round_id=1, map='01_karelia', bot_authority_id=self.module.lan_client.WORKER_AUTHORITY_ID,
            bots=[dict(id=25, team=1, slot=0, name='Fixture',
                       vehicle=bot_descriptor_resolvers.CLASS_VEHICLES['heavyTank'],
                       profile=dict(class_tag='heavyTank', dominant_role='brawler',
                                    roles=dict(brawler=1.), shells=[],
                                    desired_range=200, fire_range=500))]))
        runtime.adapter.navigation_target = lambda bot_id, position, target, strategic, state: target
        runtime._apply_orders(dict(bot_order_revision=1, bot_orders=[
            dict(id=25, move_position=(0., 0., 30.), face_position=(0., 0., 30.),
                 combat_mode='route', fire_allowed=False)]))
        return runtime

    def test_new_player_blocker_is_checked_before_cached_decision_expires(self):
        runtime = self._route_runtime()
        runtime.update(.1, .1)
        count = runtime._decision_counts[25]
        own = runtime.states[25]
        peer = body(100001, own['x'], own['z'] + own['half_length'] + 3.5, speed=0.)
        runtime.update(.1, .2, neighbours=[peer])
        self.assertEqual(count, runtime._decision_counts[25])
        self.assertTrue(own['traffic_braking'])
        self.assertEqual(0, own['movement_dir'])

    def test_route_steers_around_a_stationary_player_without_pushing(self):
        from gui.mods.offline_lan_0922 import tank_collision
        for fps in (15, 24):
            runtime = self._route_runtime()
            own = runtime.states[25]
            peer = body(100001, 0., 12., speed=0.)
            braking, maximum_side = 0, 0.
            for frame in range(1, fps * 30 + 1):
                runtime.update(1. / fps, frame / float(fps), neighbours=[peer])
                braking += own.get('traffic_braking', False)
                maximum_side = max(maximum_side, abs(own['x']))
                overlap = tank_collision._obb_overlap(
                    own['x'], own['z'], own['yaw'], own['collision_shape'],
                    0., 12., 0., (1.5, 3.5))
                self.assertLessEqual(overlap[2], .011)
            # A proved detour may avoid the brake entirely. Geometry and
            # arrival below verify safe passage rather than a control stage.
            self.assertGreater(maximum_side, 3.)
            self.assertGreater(own['z'], 20.)

    def test_two_adjacent_parked_vehicles_do_not_create_an_alternating_blockage(self):
        from gui.mods.offline_lan_0922 import tank_collision
        runtime = self._route_runtime()
        own = runtime.states[25]
        peers = [body(100001, -2., 12., speed=0.),
                 body(100002, 2., 12., speed=0.)]
        for frame in range(1, 721):
            runtime.update(1. / 24., frame / 24., neighbours=peers)
            for peer in peers:
                overlap = tank_collision._obb_overlap(
                    own['x'], own['z'], own['yaw'], own['collision_shape'],
                    peer['position'][0], 12., 0., (1.5, 3.5))
                self.assertLessEqual(overlap[2], .011)
        self.assertGreater(own['z'], 20.)



if __name__ == '__main__':
    unittest.main()
