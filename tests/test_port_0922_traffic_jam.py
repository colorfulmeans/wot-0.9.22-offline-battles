"""A stationary firing hold must not permanently plug friendly traffic.

The parked-yield scenarios with real native answers run in
tools/native_traffic_scenarios.py.
"""
import collections
import math
import unittest
from unittest import mock

from gui.mods.offline_lan_0922.ai.adapter import BotAdapter
import bot_descriptor_resolvers
import native_host


def setUpModule():
    native_host.install_module()


class ParkedTrafficTests(unittest.TestCase):
    def test_adapter_keeps_both_blocked_corridor_identities(self):
        adapter = BotAdapter('test', 1)
        state = dict(id=25, team=1, slot=0, position=(0., 0., 0.),
                     yaw=0., speed=0., dt=.1, neighbours=[],
                     half_length=3.5, half_width=1.7,
                     collision_shape=bot_descriptor_resolvers.SHAPE)
        strategic = dict(move_position=(0., 0., 40.), combat_mode='route')
        with mock.patch.object(adapter.driver, 'drive', return_value=dict(
                throttle=0., turn=0., target_yaw=0., recovery_mode='blocked',
                reverse_blocked_by=29, forward_blocked_by=19)):
            result = adapter.decide_with_order(state, strategic, lambda *args: True)
        self.assertEqual(29, result['reverse_blocked_by'])
        self.assertEqual(19, result['forward_blocked_by'])


class RuntimeTrafficJamTests(unittest.TestCase):
    # Reuse only the engine stubs / flat ground, retaining the production
    # adapter, neighbour snapshots, traffic coordinator and copied physics.
    from test_port_0922_separation_progress import SeparationProgressTests as _fixture
    setUp = _fixture.setUp
    tearDown = _fixture.tearDown

    def test_finite_yield_motion_keeps_leading_hull_and_receipt_containment(self):
        from test_port_0922_separation_progress import _flat_graph, runtime_fixtures
        for sign in (-1., 1.):
            for wall in (3.7, 4.5):
                with self.subTest(sign=sign, wall=wall):
                    receipts = []
                    probes = []

                    def direction(position, yaw, speed, descriptor, maximum_distance, *unused_args):
                        maximum_distance = (15. if maximum_distance is None
                                            else maximum_distance)
                        probes.append(maximum_distance)
                        clear = sign * position[2] + maximum_distance < wall
                        return dict(clear=clear, collision=not clear, slope=0.)

                    def receipt(position, yaw, speed, descriptor, maximum_distance):
                        maximum_distance = (15. if maximum_distance is None
                                            else maximum_distance)
                        if sign * position[2] + maximum_distance >= wall:
                            return False
                        value = dict(origin=position, yaw=yaw, direction=int(sign),
                                     distance=maximum_distance, leading=3.5,
                                     half_width=1.5)
                        receipts.append(value)
                        return value

                    def motion(unused_bot_id, position, yaw, speed,
                               unused_descriptor, dt, unused_now,
                               commit_enabled=True, motion_yaw=None):
                        # The exact hull sweep meets the same wall with the
                        # 3.5 m leading hull.
                        travel = (motion_yaw if motion_yaw is not None else
                                  yaw if speed >= 0. else yaw + math.pi)
                        end = position[2] + math.cos(travel) * abs(speed) * dt
                        return 'hard' if sign * end + 3.5 >= wall else 'clear'

                    command = dict(throttle=.65*sign, brake=False, turn=0.,
                        target_yaw=0., movement_intent=True, fire_allowed=False,
                        recovery_mode='friendly_yield', combat_mode='route',
                        move_position=(0., 0., 30.))
                    adapter = runtime_fixtures._FixedAdapter(command)
                    runtime = native_host.bot_runtime(self, self.module.BotRuntime, self.module.lan_client.WORKER_AUTHORITY_ID,
                        **bot_descriptor_resolvers.resolvers(lambda unused: runtime_fixtures._combat_descriptor()),
                        adapter_factory=lambda *args, **kwargs: adapter,
                        direction_probe=direction, world_receipt_probe=receipt,
                        motion_resolver=motion,
                        ground_probe=lambda *unused: 0., physics_ground_probe=lambda *unused: 0.,
                        spawn_resolver=lambda *unused: ((0., 0., 0.), 0.),
                        baked_graph=_flat_graph())
                    runtime.battle_start(dict(round_id=1, map='01_karelia',
                        bot_authority_id=self.module.lan_client.WORKER_AUTHORITY_ID, bots=[dict(id=25, team=1, slot=0,
                            name='Fixture', vehicle=bot_descriptor_resolvers.CLASS_VEHICLES['heavyTank'])]))
                    # Isolate an already admitted finite manoeuvre from its
                    # requester; retain the actual motion/proof integration.
                    runtime._traffic_coordinator._parked[25] = dict(
                        origin=(0., -5.*sign), distance=5.8, sign=sign,
                        requester=17, until=4.)
                    runtime._traffic_coordinator.adjust = (
                        lambda bot_id, body, order, *unused: order)
                    previous = 0.
                    for frame in range(1, 31):
                        runtime.update(1./30., frame/30.)
                        state = runtime.states[25]
                        travelled = sign*state['z']
                        if travelled > previous + 1.e-8:
                            self.assertLess(travelled + 3.5, wall)
                            if wall == 4.5:
                                # A receipt corridor ends before the wall and
                                # is a forecast: only the exact hull sweep
                                # stops the hull, at the wall.
                                self.assertTrue(receipts)
                        previous = travelled
                    self.assertTrue(probes)
                    self.assertGreaterEqual(min(probes), 3.9)
                    if wall == 3.7:
                        # Every receipt corridor reaching past the leading
                        # hull crosses the wall 0.2 m ahead, so none is
                        # granted. Such a corridor is a forecast: the exact
                        # hull sweep lets the yield close the gap and stops
                        # its leading hull at the wall.
                        self.assertEqual([], receipts)
                        self.assertGreater(sign*runtime.states[25]['z'], 0.)
                    else:
                        self.assertGreater(sign*runtime.states[25]['z'], .4)
                        self.assertLess(sign*runtime.states[25]['z'] + 3.5, wall)


    def test_route_tank_and_parked_artillery_leave_the_spawn_queue(self):
        from test_port_0922_separation_progress import _flat_graph, runtime_fixtures
        runtime = native_host.bot_runtime(self, self.module.BotRuntime,
            self.module.lan_client.WORKER_AUTHORITY_ID, **bot_descriptor_resolvers.resolvers(lambda unused: runtime_fixtures._combat_descriptor()),
            direction_probe=lambda *unused: dict(clear=True, collision=False, slope=0.),
            ground_probe=lambda *unused: 0., physics_ground_probe=lambda *unused: 0.,
            spawn_resolver=lambda team, slot: ((0., 0., 7. * slot), 0.),
            baked_graph=_flat_graph(), control_seconds=.1,
            sees=lambda *unused: False, firing_lane_probe=lambda *unused: False)
        runtime.battle_start(dict(
            round_id=1, map='01_karelia', bot_authority_id=self.module.lan_client.WORKER_AUTHORITY_ID,
            bots=[dict(id=slot + 25, team=1, slot=slot, name='Fixture',
                       vehicle=bot_descriptor_resolvers.CLASS_VEHICLES['heavyTank'],
                       profile=dict(class_tag='heavyTank', dominant_role='brawler',
                                    roles=dict(brawler=1.), shells=[],
                                    desired_range=200, fire_range=500)) for slot in range(2)]))
        runtime.adapter.navigation_target = (
            lambda bot_id, position, target, strategic, state: target)
        runtime._apply_orders(dict(bot_order_revision=1, bot_orders=[
            dict(id=25, move_position=(0., 0., 30.), face_position=(0., 0., 30.),
                 combat_mode='route', fire_allowed=False),
            dict(id=26, move_position=(0., 0., 7.), face_position=(0., 0., 100.),
                 combat_mode='artillery_hold', throttle_override=0., fire_allowed=False),
        ]))
        modes = collections.Counter()
        for frame in range(1, 451):
            runtime.update(1. / 30., frame / 30.)
            modes[runtime._decision_cache.get(26, (0, 0, 0, {}))[3].get('traffic_mode')] += 1
        self.assertGreater(runtime.states[25]['z'], 10.)
        # A checked bypass may now clear the queue without moving the gun.
        # When traffic actually requests a yield, it must still open the gap.
        self.assertGreaterEqual(runtime.states[26]['z'], 7.)
        if modes['friendly_yield']:
            self.assertGreater(runtime.states[26]['z'], 7.45)
        from gui.mods.offline_lan_0922.ai.traffic import _separation
        bodies, unused_index = runtime._traffic_snapshot([])
        self.assertGreaterEqual(_separation(bodies[25], bodies[26]), -.011)
        self.assertGreater(modes[None], modes['friendly_yield'])



if __name__ == '__main__':
    unittest.main()
