"""Aim scenarios through the actual native aiming frontier.

Named contract cases of the limited-traverse hull-laying policy, the rear
side retention and the traverse clamp, with their original expected values,
run on CPython 2.7 with the reviewed extension (run(backend)).
"""
from __future__ import print_function

import math

from native_scenarios import Scenarios, run_scenarios
from gui.mods.offline_lan_0922 import native_math
from gui.mods.offline_lan_0922.ai import driver


class RearAimScenarios(Scenarios):
    """Rear threats and limited turrets (test_port_0922_rear_limited_aim)."""
    backend = None

    def aim(self, bearing, mode='withdraw', recovery='reverse_withdraw',
            limits=(-math.pi / 2, math.pi / 2), rear_turn=0, has_target=True):
        return driver.combat_hull_aim(
            0, bearing, limits[0], limits[1], -.2, -1, recovery,
            has_target, combat_mode=mode, movement_intent=True,
            rear_turn=rear_turn)

    def test_t110e4_rear_threat_brakes_withdrawal_and_lays_hull(self):
        for mode in ('withdraw', 'magazine_reload_retreat', 'advance', 'flank', 'route'):
            with self.subTest(mode=mode):
                self.assertEqual((1., 0., True), self.aim(2.9, mode))
                self.assertEqual((-1., 0., True), self.aim(-2.9, mode))

    def test_same_rear_target_keeps_side_across_pi_seam(self):
        turn, throttle, active = self.aim(math.pi - .001)
        self.assertEqual((1., 0., True), (turn, throttle, active))
        for bearing in (-math.pi + .001, math.pi - .002, -math.pi + .003):
            turn, throttle, active = self.aim(bearing, rear_turn=turn)
            self.assertEqual((1., 0., True), (turn, throttle, active))
            self.assertEqual(math.pi / 2, driver.limited_traverse_target(
                bearing, -math.pi / 2, math.pi / 2, turn))

    def test_rear_target_converges(self):
        yaw, prior = 0., 0.
        for frame in range(100):
            target = math.pi + (.001 if frame % 2 else -.001)
            turn, throttle, active = driver.combat_hull_aim(
                yaw, target, -math.pi / 2, math.pi / 2, 0, -1,
                'reverse_withdraw', True, combat_mode='withdraw',
                movement_intent=True, rear_turn=prior)
            if not active:
                self.assertLessEqual(abs(driver._angle_delta(target, yaw)), math.pi / 2)
                break
            self.assertEqual(0., throttle)
            self.assertGreater(turn, 0)
            prior = turn
            yaw += turn * .04
        else:
            self.fail('rear hull laying did not converge')

    def test_reachable_rear_target_with_wide_turret_keeps_withdrawal(self):
        self.assertEqual((-.2, -1., False), self.aim(
            2.9, limits=(-3., 3.)))

    def test_full_turret_keeps_reverse_and_normal_wrap(self):
        self.assertEqual((-.2, -1., False), self.aim(
            3.1, limits=(-math.pi, math.pi)))

    def test_forward_fixed_gun_retreat_retains_existing_route_owner(self):
        self.assertEqual((-.2, -1., False), self.aim(
            1., limits=(-.1, .1)))

    def test_fixed_and_asymmetric_rear_arcs_use_shared_rule(self):
        for limits in ((0., 0.), (-.1, .1), (.2, .8)):
            self.assertEqual((1., 0., True), self.aim(2.9, limits=limits))

    def test_new_target_chooses_its_own_shortest_side(self):
        self.assertEqual((-1., 0., True), self.aim(-2.9, rear_turn=0))

    def test_reachable_target_uses_its_exact_bearing(self):
        self.assertEqual(-.5, driver.limited_traverse_target(
            -.5, -math.pi / 2, math.pi / 2, 1))

    def test_reported_183_finishes_laying_after_crossing_front_hemisphere(self):
        yaw, target, route, prior = map(math.radians, (84.9, 176.3, 68.4, 0.))
        for frame in range(100):
            planner = max(-1., min(1., (route-yaw)/.58))
            turn, throttle, active = driver.combat_hull_aim(
                yaw, target, -math.pi/4, math.pi/4, planner, 0., 'drive',
                True, combat_mode='advance', movement_intent=True, rear_turn=prior)
            if not active:
                self.assertLessEqual(abs(driver._angle_delta(target, yaw)), math.pi/4)
                break
            self.assertGreater(turn, 0.)
            prior = turn
            yaw += turn*.025
        else:
            self.fail('reported 183 controller remained at the 90-degree seam')

    def test_artillery_hold_lays_the_hull_toward_a_rear_threat(self):
        turn, throttle, active = driver.combat_hull_aim(0., 2.9, -.1, .1,
            0., 0., 'arrived', True, combat_mode='artillery_hold', movement_intent=False)
        self.assertTrue(active)
        self.assertEqual((1., 0.), (turn, throttle))


class HoldAimScenarios(Scenarios):
    """Hull holds, waits and recovery ownership (test_port_0922_gameplay_followup)."""

    def test_limited_hull_hold_converges_without_alternating_with_driver(self):
        for minimum, maximum in ((-0.1, 0.1), (0.0, 0.0), (0.2, 0.8)):
            yaw, directions = 0.0, []
            for unused in range(500):
                turn, throttle, active = driver.combat_hull_aim(
                    yaw, 1.0, minimum, maximum,
                    -1.0, 0.0, 'arrived', True)
                directions.append(turn)
                yaw += turn * 0.04
            self.assertTrue(all(value >= 0 for value in directions))
            self.assertAlmostEqual(0.0, directions[-1], places=8)
            relative = driver._angle_delta(1.0, yaw)
            self.assertGreaterEqual(relative + 1e-8, minimum)
            self.assertLessEqual(relative - 1e-8, maximum)
        self.assertEqual((-1.0, -1.0, False), driver.combat_hull_aim(
            0.0, 1.0, -.1, .1, -1.0, -1.0, 'reverse_turn', True))
    def test_navigation_wait_and_backout_keep_control_with_visible_target(self):
        for recovery, turn, throttle in (
                ('nav_wait', 0., 0.), ('physical_hold', 0., 0.),
                ('reverse_turn', -1., -.72)):
            self.assertEqual((turn, throttle, False), driver.combat_hull_aim(
                0., 1., -.1, .1, turn, throttle, recovery, True,
                combat_mode='engage', movement_intent=True))
        self.assertEqual((0., 0., False), driver.combat_hull_aim(
            0., 1., -.1, .1, 0., 0., 'arrived', True,
            combat_mode='route', movement_intent=True))
        self.assertEqual((1., 0., True), driver.combat_hull_aim(
            0., 1., -.1, .1, 0., 0., 'arrived', True,
            combat_mode='cover_hold', movement_intent=False))


class RecordedAimScenarios(Scenarios):
    """Aim inputs recorded from the runtime and adapter tests that consume
    them (bot_runtime, wreck_contact_recovery, authored_route_waits,
    capture_contact_launch)."""

    def test_limited_traverse_tank_turns_hull_before_advancing(self):
        self.assertEqual((1., 0., True), driver.combat_hull_aim(
            0., 2.356194490192345, -.1, .1, 0., 1., 'drive', True,
            combat_mode='engage', movement_intent=True))

    def test_limited_gun_retreat_keeps_front_threat_but_faces_unreachable_rear(self):
        for yaw, mode, rear in ((-.7429965, 'withdraw', True),
                                (-1.1123639, 'magazine_reload_retreat', False),
                                (-.3324339, 'magazine_reload_retreat', True)):
            turn, throttle, active = driver.combat_hull_aim(
                yaw, -2.356194490192345, -.1, .1, 1., 0., 'drive', True,
                combat_mode=mode, movement_intent=True)
            self.assertEqual(rear, active)
            self.assertEqual(0., throttle)
            if rear:
                self.assertLess(turn, 0.)
            else:
                self.assertEqual(1., turn)

    def test_parked_holds_lay_the_hull_without_translation(self):
        for hull, target, limit in ((0., math.pi / 2, .1), (1.17, -2.105485230770936, .1),
                                    (0., math.pi / 2, .3491)):
            turn, throttle, active = driver.combat_hull_aim(
                hull, target, -limit, limit, 1., 0., 'arrived', True,
                combat_mode='hold', movement_intent=False)
            self.assertTrue(active)
            self.assertNotEqual(0., turn)
            self.assertEqual(0., throttle)

    def test_contact_receipt_does_not_suppress_forward_aim(self):
        self.assertTrue(driver.combat_hull_aim(0., .5, -.349, .349, 0., 0., 'arrived', True,
            combat_mode='cover_hold', movement_intent=False, allow_rear_start=False)[2])
        self.assertTrue(driver.combat_hull_aim(0., 2., -.349, .349, 0., 0., 'arrived', True,
            combat_mode='cover_hold', movement_intent=False, allow_rear_start=True)[2])


def run(backend):
    saved = native_math._backend, native_math._attempted
    native_math._backend, native_math._attempted = backend, True
    RearAimScenarios.backend = backend
    try:
        counts = run_scenarios(RearAimScenarios, HoldAimScenarios, RecordedAimScenarios)
    finally:
        native_math._backend, native_math._attempted = saved
    print('Aim native scenarios:', counts)
    return counts
