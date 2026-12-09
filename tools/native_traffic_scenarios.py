"""Coordinator scenarios through the actual native traffic and driver frontier.

The friendly-traffic and braking coordinator owns leases, holds and clearance
requests in Python; every pair, roster and sweep answer comes from the native
operations. These named scenarios keep their original expected commands and
run on CPython 2.7 with the reviewed extension (run(backend)).
"""
from __future__ import print_function

import copy
import imp
import json
import math
import os

from native_scenarios import Scenarios, run_scenarios
from gui.mods.offline_lan_0922 import native_math, tank_collision, vehicle_physics
RESOLVERS = imp.load_source('bot_descriptor_resolvers', os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tests',
    'bot_descriptor_resolvers.py'))
from gui.mods.offline_lan_0922.ai.driver import LocalDriver, combat_hull_aim
from gui.mods.offline_lan_0922.ai.traffic import (
    HEAD_ON_OFFSET, HEAD_ON_RETREAT_SECONDS, PARKED_JAM_SECONDS,
    PARKED_YIELD_SECONDS, TrafficCoordinator, YIELD_SECONDS,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _plain_keys(value):
    # Runtime rosters have byte-string keys on CPython 2.7; JSON would make
    # unicode keys, outside the native plain-dict contract.
    if isinstance(value, dict):
        return dict((str(key), _plain_keys(item)) for key, item in value.items())
    if isinstance(value, list):
        return [_plain_keys(item) for item in value]
    return value


def body(actor, x, z, yaw=0.0, speed=4.0, team=1):
    return {'id': actor, 'team': team, 'alive': True,
            'position': (x, 0.0, z), 'yaw': yaw,
            'velocity': (math.sin(yaw) * speed, 0.0, math.cos(yaw) * speed),
            'half_width': 1.5, 'half_length': 3.5,
            'shape': RESOLVERS.SHAPE}


def command(yaw=0.0):
    return {'throttle': 1.0, 'turn': 0.0, 'target_yaw': yaw,
            'recovery_mode': 'drive', 'combat_mode': 'route'}


def hold(own):
    return dict(command(own['yaw']), throttle=0., recovery_mode='arrived',
                movement_intent=False, combat_mode='artillery_hold',
                fire_allowed=True, target_id=99)


class TrafficScenarios(Scenarios):
    """Crossing leases, head-on offsets and predictive braking (test_port_0922_traffic)."""

    def test_only_allied_bot_and_player_receive_predictive_braking(self):
        for actor in (2, 1000002):
            own = body(1, 0., 0., speed=12., team=1)
            peer = body(actor, 0., 12., speed=0., team=2)
            driving = dict(command(), turn=.5, movement_intent=True)
            original = copy.deepcopy((own, peer))
            hostile = self.traffic.safe_controls(own,driving,[peer],0.,lambda: 20.)
            self.assertEqual(driving,hostile)
            self.assertEqual(original,(own,peer))
            peer['team']=1
            allied = self.traffic.safe_controls(own,driving,[peer],0.,lambda: 20.)
            self.assertEqual(0.,allied['throttle'])
            self.assertTrue(allied['brake'])
            self.assertEqual(actor,allied['forward_blocked_by'])

    def setUp(self):
        self.traffic = TrafficCoordinator()

    def adjust(self, own, other, now=0.0, order=None, clear=True):
        return self.traffic.adjust(
            own['id'], own, order or command(own['yaw']), [other], now,
            lambda unused_yaw, *unused: clear)

    def test_parallel_twenty_centimetre_gap_never_changes_either_command(self):
        first, second = body(1, 0.0, 0.0), body(2, 3.2, 0.0)
        for own, other in ((first, second), (second, first)):
            self.assertEqual(command(), self.adjust(own, other))
        self.assertIsNone(tank_collision.obb_contact(
            0.0, 0.0, 0.0, (1.5, 3.5), 3.2, 0.0, 0.0, (1.5, 3.5)))

    def test_same_direction_rear_contact_does_not_brake_or_divert_leader(self):
        leader, follower = body(9, 0.0, 6.9, speed=4.0), body(1, 0.0, 0.0, speed=8.0)
        self.assertEqual(command(), self.adjust(leader, follower))
        self.assertEqual(command(), self.adjust(follower, leader))

    def test_crossing_first_front_in_junction_keeps_priority_in_both_call_orders(self):
        first, second = body(9, 0.0, -2.0), body(1, -6.0, 0.0, math.pi / 2.0)
        for ordered in ((first, second), (second, first)):
            self.traffic = TrafficCoordinator()
            results = {}
            results[ordered[0]['id']] = self.adjust(*ordered)
            results[ordered[1]['id']] = self.adjust(ordered[1], ordered[0])
            self.assertEqual(command(first['yaw']), results[first['id']])
            self.assertEqual(0.0, results[second['id']]['throttle'])
            self.assertEqual('yield', results[second['id']]['traffic_mode'])

    def test_future_crossing_uses_actual_arrival_not_lowest_id(self):
        first, second = body(9, 0.0, -5.0, speed=10.0), body(1, -10.0, 0.0, math.pi / 2.0, 10.0)
        self.assertEqual(1.0, self.adjust(first, second)['throttle'])
        self.assertEqual(0.0, self.adjust(second, first)['throttle'])

    def test_lease_survives_yielding_velocity_change_without_extending_deadline(self):
        first, second = body(9, 0.0, -2.0), body(1, -6.0, 0.0, math.pi / 2.0)
        self.adjust(second, first)
        second['velocity'] = (0.0, 0.0, 0.0)
        for now in (0.2, 0.5, 1.0):
            self.assertEqual(0.0, self.adjust(second, first, now)['throttle'])
        for now in (YIELD_SECONDS, YIELD_SECONDS + 0.1, 10.0):
            self.assertEqual(1.0, self.adjust(second, first, now)['throttle'])

    def test_winner_rear_passing_crossing_releases_wait_immediately(self):
        first, second = body(9, 0.0, -2.0), body(1, -6.0, 0.0, math.pi / 2.0)
        self.adjust(second, first)
        first['position'] = (0.0, 0.0, 6.0)
        self.assertEqual(command(second['yaw']), self.adjust(second, first, 0.5))

    def test_crossing_away_from_each_other_never_yields(self):
        first, second = body(1, 0.0, 10.0), body(2, 10.0, 0.0, math.pi / 2.0)
        self.assertEqual(command(), self.adjust(first, second))

    def test_crossing_with_disjoint_arrival_times_never_yields(self):
        first = body(1, 0.0, -15.0, speed=20.0)
        second = body(2, -5.0, 0.0, math.pi / 2.0, 20.0)
        self.assertEqual(command(), self.adjust(first, second))
        self.assertEqual(command(second['yaw']), self.adjust(second, first))

    def test_reversing_same_heading_neighbour_is_not_a_head_on_order(self):
        first, second = body(1, 0.0, 0.0), body(2, 0.0, 7.5, speed=-2.0)
        self.assertEqual(command(), self.adjust(first, second))

    def test_head_on_right_side_is_latched_in_world_space(self):
        first, second = body(1, 0.0, 0.0, speed=0.0), body(2, 0.0, 7.5, math.pi, 0.0)
        first_result = self.adjust(first, second)
        second_result = self.adjust(second, first)
        self.assertEqual(HEAD_ON_OFFSET, first_result['target_yaw'])
        self.assertEqual(math.pi + HEAD_ON_OFFSET, second_result['target_yaw'])
        self.assertGreater(first_result['turn'], 0.0)
        self.assertGreater(second_result['turn'], 0.0)
        first['yaw'] = 0.2
        for now in (0.1, 0.2, 0.3):
            self.assertEqual(HEAD_ON_OFFSET, self.adjust(first, second, now)['target_yaw'])

    def test_head_on_safe_lateral_clearance_releases_offset(self):
        first, second = body(1, 0.0, 0.0, speed=0.0), body(2, 0.0, 7.5, math.pi, 0.0)
        self.adjust(first, second)
        first['position'] = (3.2, 0.0, 0.0)
        self.assertEqual(command(), self.adjust(first, second, 0.2))

    def test_narrow_head_on_does_not_turn_into_static_obstacle_or_move_body(self):
        first, second = body(1, 0.0, 0.0, speed=0.0), body(2, 0.0, 7.5, math.pi, 0.0)
        before = copy.deepcopy((first, second))
        for own, other in ((first, second), (second, first)):
            result = self.adjust(own, other, clear=False)
            self.assertEqual((0.0, 0.0), (result['throttle'], result['turn']))
            self.assertEqual(own['yaw'], result['target_yaw'])
        self.assertEqual(before, (first, second))

    def test_head_on_lease_cannot_mask_route_recovery_forever(self):
        first = body(1, 0., 0., speed=0.)
        second = body(2, 0., 7.5, math.pi, 0.)
        for own, other in ((first, second), (second, first)):
            held = self.adjust(own, other, clear=False)
            self.assertEqual(0., held['throttle'])
        for now in (YIELD_SECONDS+.1, YIELD_SECONDS+4.):
            for own, other in ((first, second), (second, first)):
                self.assertEqual(command(own['yaw']), self.adjust(own, other, now, clear=False))
                retreat = self.adjust(own, other, now, clear=True)
                self.assertEqual(-.70 if own is second else .70, retreat['throttle'])
                self.assertEqual(0., retreat['turn'])
        # Even a completely stationary pair cannot renew the backing attempt.
        for now in (YIELD_SECONDS+HEAD_ON_RETREAT_SECONDS, 20.):
            for own, other in ((first, second), (second, first)):
                self.assertEqual(command(own['yaw']), self.adjust(own, other, now, clear=True))
        # Physical separation is required before another avoidance episode.
        first['position'] = (20., 0., 0.)
        self.adjust(first, second, 10.)
        first['position'] = (0., 0., 0.)
        self.assertEqual('head_on', self.adjust(first, second, 10.1)['traffic_mode'])

    def test_head_on_retreat_checks_rear_hulls_and_keeps_reverse_control(self):
        first = body(1, 0., 0., speed=0.)
        second = body(2, 0., 7.5, math.pi, 0.)
        for own, other in ((first, second), (second, first)):
            self.adjust(own, other, clear=False)
        # A reversing tank must keep the chosen retreat instead of alternating
        # with a forward driver order every time velocity changes sign.
        second['velocity'] = (0., 0., 1.)
        self.assertEqual(-.70, self.adjust(second, first, YIELD_SECONDS+.1)['throttle'])
        rear = body(3, 0., 15., math.pi, 0.)
        order = self.traffic.adjust(2, second, command(math.pi), [first, rear],
                                    YIELD_SECONDS+.2, lambda *a: True)
        self.assertGreaterEqual(order['throttle'], 0.)
        # Explicit hold orders and physically separated pairs release control.
        held = dict(command(math.pi), movement_intent=False, throttle=0.)
        self.assertEqual(held, self.adjust(second, first, YIELD_SECONDS+.3, order=held))
        second['position'] = (10., 0., 7.5)
        self.assertEqual(command(math.pi), self.adjust(second, first, YIELD_SECONDS+.4))

    def test_head_on_offset_checks_swept_pose_as_well_as_direction_ray(self):
        first, second = body(1, 0., 0.), body(2, 0., 7.5, math.pi)
        first['pose_clear'] = lambda yaw: False
        result = self.adjust(first, second, clear=True)
        self.assertEqual('head_on_blocked', result['traffic_mode'])
        self.assertEqual((0., 0.), (result['throttle'], result['turn']))

    def _hold_then_meet(self, hold_first):
        waiting = body(9, 0.0, -4.0)
        if hold_first:
            holder = body(1, -5.0, 0.0, math.pi / 2.0, speed=12.0)
            self.assertEqual('yield',
                             self.adjust(waiting, holder)['traffic_mode'])
        waiting['velocity'] = (0.0, 0.0, 0.0)
        later = body(2, -6.0, 0.0, math.pi / 2.0)
        return (self.adjust(waiting, later, 0.2),
                self.adjust(later, waiting, 0.2))

    def test_hull_this_coordinator_holds_can_win_its_next_lease(self):
        """The hull that already waited must not keep losing on zero speed.

        Its measured speed is this coordinator's own doing, not a change of
        route intent, so ranking it as never arriving made every following
        lease it entered pick the other hull again.
        """
        waited, later = self._hold_then_meet(True)
        self.assertEqual(command(), waited)
        self.assertEqual(0.0, later['throttle'])
        self.assertEqual('yield', later['traffic_mode'])

    def test_a_hull_stopped_by_something_else_still_gives_way(self):
        """Parked, in cover or deployed is not a claim on the junction."""
        stationary, crossing = self._hold_then_meet(False)
        self.assertEqual(0.0, stationary['throttle'])
        self.assertEqual('yield', stationary['traffic_mode'])
        self.assertEqual(command(math.pi / 2.0), crossing)

    def test_two_moving_hulls_still_rank_on_their_own_speeds(self):
        """The stopped-hull rule must not re-rank an ordinary crossing."""
        near_slow = body(9, 0.0, -5.0, speed=2.0)
        far_fast = body(1, -10.0, 0.0, math.pi / 2.0, 10.0)
        self.assertEqual(command(far_fast['yaw']),
                         self.adjust(far_fast, near_slow))
        self.assertEqual(0.0, self.adjust(near_slow, far_fast)['throttle'])

    def test_real_shape_width_wins_over_generic_half_width(self):
        first, second = body(1, 0.0, 0.0, speed=0.0), body(2, 2.2, 7.5, math.pi, 0.0)
        first['shape'] = second['shape'] = (1.0, 3.5, -0.8, 2.0)
        self.assertEqual(command(), self.adjust(first, second))

    def test_unequal_vehicle_widths_keep_a_real_twenty_centimetre_gap(self):
        first, second = body(1, 0.0, 0.0), body(2, 2.9, 0.0)
        first['shape'] = (0.8, 2.5, -0.5, 1.8)
        second['shape'] = (1.9, 4.2, -0.9, 2.4)
        self.assertEqual(command(), self.adjust(first, second))
        self.assertEqual(command(), self.adjust(second, first))

    def test_vertical_levels_do_not_receive_crossing_or_head_on_orders(self):
        first, second = body(1, 0.0, 0.0), body(2, 0.0, 7.5, math.pi)
        first['shape'] = second['shape'] = (1.5, 3.5, -0.8, 2.0)
        second['position'] = (0.0, 5.0, 7.5)
        self.assertEqual(command(), self.adjust(first, second))

    def test_does_not_override_static_avoidance_recovery_stops_or_reverse(self):
        first, second = body(1, 0.0, 0.0), body(2, 0.0, 7.5, math.pi)
        for mode in ('avoid', 'blocked', 'nav_wait', 'arrived', 'reverse_turn', 'pivot_recovery'):
            order = command()
            order['recovery_mode'] = mode
            self.assertEqual(order, self.adjust(first, second, order=order))
        for throttle in (0.0, -1.0):
            order = command()
            order['throttle'] = throttle
            self.assertEqual(order, self.adjust(first, second, order=order))
        first['velocity'] = (0.0, 0.0, -1.0)
        self.assertEqual(command(), self.adjust(first, second))

    def test_dead_enemy_and_absent_peers_do_not_keep_a_lease(self):
        first, second = body(1, 0.0, 0.0), body(2, 0.0, 7.5, math.pi)
        self.adjust(first, second)
        second['alive'] = False
        self.assertEqual(command(), self.adjust(first, second))
        second['alive'], second['team'] = True, 2
        self.assertEqual(command(), self.adjust(first, second))
        second['team'] = 1
        self.adjust(first, second)
        self.traffic.forget(first['id'])
        self.assertEqual({}, self.traffic._pairs)


class BrakingScenarios(Scenarios):
    """Allied braking guard (test_port_0922_vehicle_braking)."""

    def test_sloped_wz_bodies_brake_with_posed_height_but_keep_bridge_separation(self):
        shape = (1.6741, 3.63869, .002, 2.63102)
        own = dict(body(9, 0., 0., speed=5.), shape=shape, pitch=.2464, roll=.0491)
        peer = dict(body(10, 0., 7.5, speed=0.), shape=shape, pitch=.2464,
                    roll=.0491, position=(0., 3., 7.5))
        self.assertEqual(0., self.safe(own, [peer], coast=2.)['throttle'])
        peer['position'] = (0., 8., 7.5)
        self.assertEqual(1., self.safe(own, [peer], coast=2.)['throttle'])
        peer.update(position=(0., 3., 7.5), team=2)
        self.assertEqual(1., self.safe(own, [peer], coast=2.)['throttle'])

    def setUp(self):
        self.traffic = TrafficCoordinator()

    def safe(self, own, peers, order=None, coast=0., now=0.):
        return self.traffic.safe_controls(
            own, order or command(), peers, now, lambda: coast)

    def test_same_heading_allies_brake_and_opponents_keep_drive(self):
        for peer_id, team in ((29, 1), (100001, 1), (100002, 2)):
            for mode in ('route', 'advance', 'advance_contact', 'brawl'):
                own = body(25, 0., 0., speed=0.)
                peer = body(peer_id, 0., 7., speed=0., team=team)
                for now in (0., 1.5, 2., 10., 30.):
                    stopped = self.safe(
                        own, [peer], dict(command(), combat_mode=mode), now=now)
                    self.assertEqual(0. if team == 1 else 1., stopped['throttle'])
                    self.assertEqual(team == 1, bool(stopped.get('brake', False)))
                self.assertEqual(1., self.safe(own, [])['throttle'])

    def test_leader_parallel_side_contact_and_reverse_escape_keep_progress(self):
        own = body(25, 0., 0., speed=0.)
        for peer in (body(29, 0., -7.), body(29, 3., 0.), body(29, 3.2, 0.)):
            self.assertEqual(1., self.safe(own, [peer])['throttle'])
        reverse = dict(command(), throttle=-.72)
        self.assertEqual(-.72, self.safe(own, [body(29, 0., 7.)], reverse)['throttle'])
        self.assertEqual(0., self.safe(own, [body(29, 0., -7.)], reverse)['throttle'])

    def test_geometry_and_relative_velocity_allow_a_clearing_vehicle(self):
        own = body(25, 0., 0., speed=5.)
        self.assertEqual(1., self.safe(own, [body(29, 0., 8., speed=8.)], coast=2.)['throttle'])
        self.assertEqual(0., self.safe(own, [body(29, 0., 8., speed=0.)], coast=2.)['throttle'])
        own['shape'] = (1.5, 3.5, -.8, 2.)
        upper = dict(body(29, 0., 8., speed=0.), position=(0., 6., 8.),
                     shape=(1.5, 3.5, -.8, 2.))
        self.assertEqual(1., self.safe(own, [upper], coast=2.)['throttle'])

    def test_turning_into_a_side_hull_is_not_a_second_source_of_push(self):
        own = body(25, 0., 0., speed=0.)
        order = dict(command(), throttle=0., turn=1.)
        self.assertEqual(0., self.safe(own, [body(29, 3., 0., speed=0.)], order)['turn'])
        self.assertEqual(1., self.safe(own, [], order)['turn'])

    def test_reverse_steering_checks_the_actual_opposite_yaw(self):
        own = body(25, 0., 0., speed=0.)
        peer = body(29, 3.1, 5., speed=0.)
        forward = dict(command(), throttle=.7, turn=1.)
        reverse = dict(command(), throttle=-.7, turn=1.)
        self.assertEqual(0., self.safe(own, [peer], forward)['turn'])
        self.assertEqual(1., self.safe(own, [peer], reverse)['turn'])

    def test_crossing_player_brakes_even_without_a_cooperative_order(self):
        own = body(25, 0., 0., speed=8.)
        peer = body(100001, -5., 6., yaw=math.pi / 2., speed=6.)
        self.assertEqual(0., self.safe(own, [peer], coast=5.)['throttle'])
        self.assertEqual({}, self.traffic._orders)

    def test_copied_braking_law_stops_before_a_stationary_player(self):
        from gui.mods.offline_lan_0922.bot_runtime import BotRuntime
        params = RESOLVERS.drive_params()
        own, peer = body(25, 0., 0., speed=8.), body(100001, 0., 25., speed=0.)
        speed, z = 8., 0.
        brakes = 0
        for frame in range(1, 451):
            coast = BotRuntime._traffic_stopping_distance(speed, params)
            order = self.safe(own, [peer], coast=coast, now=frame / 30.)
            brakes += order['throttle'] == 0.
            speed = vehicle_physics.longitudinal_step(
                params, speed, order['throttle'], False, 0., 1. / 30.,
                handbrake=order.get('brake', False))
            z += speed / 30.
            own.update(position=(0., 0., z), velocity=(0., 0., speed))
            self.assertLess(z, 18.)
        self.assertGreater(z, 15.)
        self.assertGreater(brakes, 200)
        self.assertLess(speed, .05)

    def test_stopped_follower_can_request_parked_clearance_before_contact(self):
        own, peer = body(25, 0., 0., speed=0.), body(29, 0., 7.1, speed=0.)
        clear = lambda *args: True
        for now in (0., 1., 2.):
            raw = self.traffic.adjust(25, own, command(), [peer], now, clear)
            self.safe(own, [peer], raw, now=now)
            result = self.traffic.adjust(
                29, peer, dict(hold(peer), brake=True), [own], now, clear)
        self.assertEqual('friendly_yield', result['traffic_mode'])
        self.assertGreater(result['throttle'], 0.)
        self.assertFalse(result['brake'])


class ParkedScenarios(Scenarios):
    """Parked friendly yield and clearance requests (test_port_0922_traffic_jam)."""

    def test_authored_wait_never_yields_position_but_keeps_aim_and_fire(self):
        order=dict(hold(self.parked),parking_phase='waiting',turn=.5)
        for now in (0.,PARKED_JAM_SECONDS,20.):
            result=self.tick(now,order=order)
            self.assertEqual(0.,result['throttle'])
            self.assertEqual(.5,result['turn'])
            self.assertFalse(result['movement_intent'])
            self.assertTrue(result['fire_allowed'])
            self.assertEqual(99,result['target_id'])

    def setUp(self):
        self.traffic = TrafficCoordinator()
        self.mover = body(25, 0., 0., speed=0.)
        self.parked = body(29, 0., 7., speed=0.)
        self.move = dict(command(), movement_intent=True)

    def tick(self, now, clear=lambda *args: True, extras=(), order=None):
        self.traffic.adjust(25, self.mover, self.move, [self.parked], now, clear)
        return self.traffic.adjust(
            29, self.parked, order or hold(self.parked),
            [self.mover] + list(extras), now, clear)

    def prime(self, clear=lambda *args: True, extras=()):
        self.assertEqual(hold(self.parked), self.tick(0., clear, extras))
        return self.tick(PARKED_JAM_SECONDS, clear, extras)

    def test_parked_artillery_makes_actual_forward_progress_then_resumes_aiming(self):
        first = self.prime()
        self.assertGreater(first['throttle'], 0.)
        self.assertEqual('friendly_yield', first['recovery_mode'])
        self.assertEqual(.70,abs(first['throttle']))
        self.assertFalse(first['fire_allowed'])
        self.assertEqual(99, first['target_id'])
        position = self.parked['position'][2]
        speed = 0.
        modes = []
        for step in range(1, 91):
            order = self.tick(PARKED_JAM_SECONDS + step / 30.)
            modes.append(order.get('traffic_mode'))
            speed = vehicle_physics.longitudinal_step(
                RESOLVERS.drive_params(), speed, order['throttle'],
                order['turn'], 0., 1. / 30.)
            position += speed / 30.
            self.parked.update(position=(0., 0., position), velocity=(0., 0., speed))
        self.assertGreater(position, 7.45)
        self.assertIn('friendly_yield', modes)
        self.assertIsNone(modes[-1])
        self.assertEqual(hold(self.parked), self.tick(5.))

    def test_stationary_episode_has_one_fixed_deadline(self):
        self.prime()
        for now in (2., 3., 4., 5.):
            self.assertEqual('friendly_yield', self.tick(now)['traffic_mode'])
        for now in (PARKED_JAM_SECONDS + PARKED_YIELD_SECONDS, 10., 30.):
            self.assertEqual(hold(self.parked), self.tick(now))
        # Only physical separation, not another decision refresh, rearms it.
        self.mover['position'] = (0., 0., -20.)
        self.tick(31.)
        self.mover['position'] = (0., 0., 0.)
        self.assertEqual(hold(self.parked), self.tick(32.))
        self.assertEqual('friendly_yield', self.tick(34.)['traffic_mode'])

    def test_checked_reverse_clears_a_parked_hull_behind_requester(self):
        self.parked['position'] = (0., 0., -7.)
        self.move.update(throttle=0., recovery_mode='blocked', reverse_blocked_by=29)
        order = self.prime()
        self.assertLess(order['throttle'], 0.)
        self.assertEqual(0., order['turn'])

    def test_explicit_rear_sweep_request_can_clear_a_hull_before_contact(self):
        self.parked['position'] = (0., 0., -10.)
        self.move.update(throttle=0., recovery_mode='blocked', reverse_blocked_by=29)
        self.assertLess(self.prime()['throttle'], 0.)

    def test_explicit_driver_blocker_request_also_clears_a_stalled_route_tank(self):
        self.parked['position'] = (0., 0., -7.)
        route = dict(command(), movement_intent=True)
        self.move.update(throttle=0., recovery_mode='blocked', reverse_blocked_by=29)
        order = self.tick(0., order=route)
        self.assertEqual('friendly_yield', order['traffic_mode'])
        self.assertLess(order['throttle'], 0.)
        # Ordinary route/recovery changes cannot reset the finite manoeuvre.
        for now in (1., 2., 3.):
            route['recovery_mode'] = 'reverse_turn' if now == 2. else 'drive'
            self.assertEqual('friendly_yield', self.tick(now, order=route)['traffic_mode'])
        for now in (PARKED_YIELD_SECONDS, 8., 12.):
            self.assertEqual(route, self.tick(now, order=route))

    def test_short_recovery_modes_can_clear_an_explicit_blockage(self):
        for mode in ('short_forward_escape', 'short_reverse_escape',
                     'contact_escape'):
            with self.subTest(mode=mode):
                self.setUp()
                self.parked['position'] = (0., 0., -7.)
                self.move.update(throttle=0., recovery_mode='blocked',
                                 reverse_blocked_by=29)
                route = dict(command(), recovery_mode=mode,
                             movement_intent=True)
                yielding = self.tick(0., order=route)
                self.assertEqual('friendly_yield', yielding.get('traffic_mode'))
                self.assertLess(yielding['throttle'], 0.)

    def test_short_recovery_refresh_does_not_cancel_or_renew_clearance(self):
        self.parked['position'] = (0., 0., -7.)
        self.move.update(throttle=0., recovery_mode='blocked', reverse_blocked_by=29)
        route = dict(command(), movement_intent=True)
        self.assertEqual('friendly_yield', self.tick(0., order=route)['traffic_mode'])
        for now, mode in ((1., 'short_forward_escape'),
                          (2., 'short_reverse_escape'), (3., 'contact_escape')):
            route['recovery_mode'] = mode
            self.assertEqual('friendly_yield', self.tick(now, order=route).get('traffic_mode'))
            self.assertEqual(PARKED_YIELD_SECONDS, self.traffic._parked[29]['until'])
        for now in (PARKED_YIELD_SECONDS, 8., 20.):
            self.assertEqual(route, self.tick(now, order=route))

    def test_final_reverse_brake_publishes_and_revalidates_clearance_request(self):
        self.parked['position'] = (0., 0., -7.05)
        reverse = dict(command(), throttle=-1., recovery_mode='reverse_turn',
                       movement_intent=True)
        peers = [self.parked]
        self.traffic.adjust(25, self.mover, reverse, peers, 0., lambda *args: True)
        safe = self.traffic.safe_controls(self.mover, reverse, peers, 0., lambda: 0.)
        self.assertEqual(0., safe['throttle'])
        self.assertEqual(29, safe['reverse_blocked_by'])
        self.assertEqual(29, self.traffic._orders[25][1].get('reverse_blocked_by'))
        route = dict(command(), movement_intent=True)
        yielding = self.traffic.adjust(29, self.parked, route, [self.mover],
                                      .1, lambda *args: True)
        self.assertEqual('friendly_yield', yielding.get('traffic_mode'))
        self.assertLess(yielding['throttle'], 0.)
        # A cached reverse order cannot retain an obsolete blocker.
        self.parked['position'] = (0., 0., -30.)
        self.traffic.safe_controls(self.mover, reverse, peers, .2, lambda: 0.)
        self.assertNotIn('reverse_blocked_by', self.traffic._orders[25][1])
        self.assertEqual(route, self.traffic.adjust(
            29, self.parked, route, [self.mover], .2, lambda *args: True))

    def test_reverse_braking_against_forward_momentum_is_not_a_yield_request(self):
        self.parked['position'] = (0., 0., -7.05)
        self.mover['velocity'] = (0., 0., 2.)
        reverse = dict(command(), throttle=-1., recovery_mode='reverse_turn',
                       movement_intent=True)
        peers = [self.parked]
        self.traffic.adjust(25, self.mover, reverse, peers, 0., lambda *args: True)
        safe = self.traffic.safe_controls(self.mover, reverse, peers, 0., lambda: 0.)
        self.assertEqual(-1., safe['throttle'])
        self.assertNotIn('reverse_blocked_by', self.traffic._orders[25][1])

    def test_short_recovery_without_a_request_or_with_blocked_sweeps_keeps_control(self):
        for mode in ('short_forward_escape', 'short_reverse_escape', 'contact_escape'):
            with self.subTest(mode=mode):
                self.setUp()
                self.parked['position'] = (0., 0., -7.)
                route = dict(command(), recovery_mode=mode, movement_intent=True)
                self.assertEqual(route, self.tick(0., order=route))
                self.move.update(throttle=0., recovery_mode='blocked', reverse_blocked_by=29)
                rear = body(30, 0., -15., speed=0.)
                self.assertEqual(route, self.tick(.1, order=route, extras=[rear]))
                self.assertEqual(route, self.tick(.2, order=route, clear=lambda *args: False))

    def test_checked_reverse_request_survives_zero_throttle_but_not_separation(self):
        self.parked['position'] = (0., 0., -8.)
        self.move.update(throttle=0., brake=True, recovery_mode='blocked',
                         reverse_blocked_by=29)
        peers = [self.parked]
        self.traffic.adjust(25, self.mover, self.move, peers, 0., lambda *args: True)
        self.traffic.safe_controls(self.mover, self.move, peers, 0., lambda: 0.)
        self.assertEqual(29, self.traffic._orders[25][1].get('reverse_blocked_by'))
        self.parked['position'] = (0., 0., -30.)
        self.traffic.safe_controls(self.mover, self.move, peers, .1, lambda: 0.)
        self.assertNotIn('reverse_blocked_by', self.traffic._orders[25][1])

    def test_reported_emil_requests_are_rechecked_against_latest_hulls(self):
        with open(os.path.join(ROOT, 'tests', 'fixtures',
                               'emil_163705_boxed_traffic.json')) as stream:
            fixture = _plain_keys(json.load(stream))
        own, order = fixture['body'], fixture['order']
        neighbours = fixture['neighbours']
        traffic = TrafficCoordinator()
        traffic.adjust(own['id'], own, order, neighbours, 0., lambda *args: True)
        traffic.safe_controls(own, order, neighbours, 0., lambda: 0.)
        shared = traffic._orders[own['id']][1]
        # The sampled forward hull has moved outside the straight sweep;
        # the rear T-44 is still inside it. Raw planner IDs are not geometry.
        self.assertNotIn('forward_blocked_by', shared)
        self.assertEqual(22, shared.get('reverse_blocked_by'))
        rear = next(peer for peer in neighbours if peer['id'] == 22)
        self.assertTrue(traffic._blocks_requester(rear, own, order, .15))

    def test_boxed_driver_requests_both_proved_vehicle_exits(self):
        driver = LocalDriver(stuck_seconds=0.4)
        # Block even the minimum .5 m straight escape, not just the full
        # recovery sweep: the driver can now use a smaller free hull gap.
        neighbours = (body(29, 0., 7.25, speed=0.),
                      body(19, 0., -7.25, speed=0.))
        for frame in range(20):
            order = driver.drive(
                25, 9, (0., 0., 0.), 0., 0., .1, (40., 0., 0.),
                neighbours, lambda *args: True,
                pose_clear=lambda yaw: False)
            if order.get('reverse_blocked_by') is not None:
                break
        self.assertEqual('blocked', order['recovery_mode'])
        self.assertEqual((29, 19), (order.get('forward_blocked_by'),
                                   order.get('reverse_blocked_by')))
        self.assertEqual((0., 0.), (order['throttle'], order['turn']))

    def test_forward_request_survives_safe_hold_and_expires_after_separation(self):
        self.parked['position'] = (0., 0., 8.)
        rear = body(19, 0., -8., speed=0.)
        self.move.update(throttle=0., brake=True, recovery_mode='blocked',
                         forward_blocked_by=29, reverse_blocked_by=19)
        peers = [self.parked, rear]
        self.traffic.adjust(25, self.mover, self.move, peers, 0., lambda *args: True)
        safe = self.traffic.safe_controls(self.mover, self.move, peers, 0., lambda: 0.)
        self.assertEqual((0., 0.), (safe['throttle'], safe['turn']))
        self.assertEqual(29, self.traffic._orders[25][1]['forward_blocked_by'])
        route = dict(command(), movement_intent=True)
        yielding = self.traffic.adjust(29, self.parked, route, [self.mover, rear],
                                       .1, lambda *args: True)
        self.assertEqual('friendly_yield', yielding['recovery_mode'])
        self.assertGreater(yielding['throttle'], 0.)
        self.parked['position'] = (0., 0., 30.)
        self.traffic.safe_controls(self.mover, self.move, peers, .2, lambda: 0.)
        self.assertNotIn('forward_blocked_by', self.traffic._orders[25][1])
        self.assertEqual(route, self.traffic.adjust(
            29, self.parked, route, [self.mover, rear], .2, lambda *args: True))

    def test_route_pair_without_proved_reverse_request_keeps_its_own_controls(self):
        route = dict(command(), movement_intent=True)
        for now in (0., 2., 5.):
            self.assertEqual(route, self.tick(now, order=route))

    def test_two_blocked_route_tanks_cannot_yield_to_each_other_simultaneously(self):
        self.parked['position'] = (0., 0., -7.)
        self.move.update(throttle=0., recovery_mode='blocked', reverse_blocked_by=29)
        route = dict(command(), throttle=0., movement_intent=True,
                     recovery_mode='blocked', reverse_blocked_by=25)
        first = self.tick(0., order=route)
        self.assertEqual('friendly_yield', first['traffic_mode'])
        second = self.traffic.adjust(
            25, self.mover, self.move, [self.parked], .1, lambda *args: True)
        self.assertNotEqual('friendly_yield', second.get('traffic_mode'))

    def test_route_clearance_request_keeps_full_front_and_rear_hull_veto(self):
        self.parked['position'] = (0., 0., -7.)
        self.move.update(throttle=0., recovery_mode='blocked', reverse_blocked_by=29)
        route = dict(command(), movement_intent=True)
        rear = body(30, 0., -15., speed=0.)
        self.assertEqual(route, self.tick(0., extras=[rear], order=route))

    def test_front_and_rear_hulls_or_static_terrain_veto_the_entire_escape(self):
        forward = body(31, 0., 15., speed=0.)
        self.assertEqual(hold(self.parked), self.prime(extras=[forward]))
        self.traffic = TrafficCoordinator()
        self.assertEqual(hold(self.parked), self.prime(clear=lambda *args: False))
        # A new obstruction entering an active corridor stops the manoeuvre.
        self.traffic = TrafficCoordinator()
        self.prime()
        stopped = self.tick(2., extras=[forward])
        self.assertEqual((0., 0.), (stopped['throttle'], stopped['turn']))

    def test_two_holds_a_moving_neighbour_and_twenty_cm_gap_do_not_start_yield(self):
        self.move = hold(self.mover)
        self.assertEqual(hold(self.parked), self.prime())
        self.move = dict(command(), movement_intent=True)
        self.traffic = TrafficCoordinator()
        self.mover['velocity'] = (0., 0., 2.)
        self.assertEqual(hold(self.parked), self.prime())
        self.traffic = TrafficCoordinator()
        self.mover.update(velocity=(0., 0., 0.), position=(0., 0., -.2))
        self.assertEqual(hold(self.parked), self.prime())

    def test_dead_enemy_separate_level_and_stale_orders_cannot_request_clearance(self):
        for changes in ({'alive': False}, {'team': 2}, {'position': (0., 6., 0.)}):
            with self.subTest(changes=changes):
                self.traffic = TrafficCoordinator()
                self.mover = body(25, 0., 0., speed=0.)
                self.mover.update(changes)
                self.mover['shape'] = self.parked['shape'] = (1.5, 3.5, -.8, 2.)
                self.assertEqual(hold(self.parked), self.prime())
        self.mover = body(25, 0., 0., speed=0.)
        self.traffic = TrafficCoordinator()
        self.tick(0.)
        self.assertEqual(hold(self.parked), self.traffic.adjust(
            29, self.parked, hold(self.parked), [self.mover], 3., lambda *args: True))

    def test_side_contact_uses_safe_translation_without_rotating_or_reaiming(self):
        self.parked['position'] = (3., 0., 0.)
        order = self.prime()
        self.assertGreater(order['throttle'], 0.)
        turn, throttle, aiming = combat_hull_aim(
            0., math.pi / 2., -.1, .1, order['turn'], order['throttle'],
            order['recovery_mode'], True)
        self.assertEqual((0., order['throttle'], False), (turn, throttle, aiming))
        self.assertEqual((3., 0., 0.), self.parked['position'])

    def test_finite_yield_checks_remaining_centre_path_not_a_new_full_escape(self):
        self.parked['position'] = (3., 0., 0.)
        self.prime()
        deadline = self.traffic._parked[29]['until']
        self.parked['position'] = (3., 0., 4.)
        samples = []

        def clear_to_endpoint(unused_yaw, maximum_distance, *unused):
            samples.append(maximum_distance)
            return maximum_distance <= 3.5

        # This is advisory centre-path geometry; the runtime below separately
        # proves the full leading hull. A wall after this finite endpoint must
        # not turn a previously admitted yield into a permanent stop.
        order = self.tick(2., clear=clear_to_endpoint)
        self.assertGreater(order['throttle'], 0.)
        self.assertFalse(order['brake'])
        self.assertAlmostEqual(3.45, samples[-1])
        self.assertEqual(deadline, self.traffic._parked[29]['until'])
        blocked = self.tick(2.1, clear=lambda yaw, distance, *unused: distance < 3.)
        self.assertEqual(0., blocked['throttle'])
        self.assertTrue(blocked['brake'])

    def test_finite_yield_shortens_translation_but_preserves_full_vehicle_sweep(self):
        self.parked['position'] = (3., 0., 0.)
        self.prime()
        self.parked['position'] = (3., 0., 4.)
        # At the endpoint the yielding hull's front is at z=10.95. Both
        # blockers have centres beyond it; only the second hull intrudes.
        outside = body(31, 3., 14.5, speed=0.)
        self.assertGreater(self.tick(2., extras=[outside])['throttle'], 0.)
        inside = body(31, 3., 14., speed=0.)
        order = self.tick(2.1, extras=[inside])
        self.assertEqual(0., order['throttle'])
        self.assertTrue(order['brake'])

    def test_physical_hold_and_removed_requester_release_the_override(self):
        self.prime()
        physical = dict(hold(self.parked), recovery_mode='physical_hold')
        self.assertEqual(physical, self.tick(2., order=physical))
        self.traffic = TrafficCoordinator()
        self.prime()
        self.traffic.forget(25)
        self.assertEqual({}, self.traffic._parked)

    def test_departed_or_arrived_requester_cannot_leave_a_latched_jam(self):
        self.tick(0.)
        self.traffic.adjust(29, self.parked, hold(self.parked), [], 1., lambda *args: True)
        self.assertEqual({}, self.traffic._jams)
        self.assertEqual(hold(self.parked), self.tick(2.))
        self.assertEqual('friendly_yield', self.tick(4.)['traffic_mode'])
        self.move.update(recovery_mode='arrived', throttle=0.)
        self.assertEqual(hold(self.parked), self.tick(4.1))


def run(backend):
    saved = native_math._backend, native_math._attempted
    native_math._backend, native_math._attempted = backend, True
    try:
        counts = run_scenarios(TrafficScenarios, BrakingScenarios, ParkedScenarios)
    finally:
        native_math._backend, native_math._attempted = saved
    print('Traffic coordinator native scenarios:', counts)
    return counts
