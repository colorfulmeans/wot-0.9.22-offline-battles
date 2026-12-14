"""Local-driver scenarios through the actual native geometry frontier.

The local driver owns recovery leases, failure memory and command selection
in Python; every hull sweep, occupancy pair and steering-fan ranking comes
from the native operations. These named scenarios keep their original
expected commands and run on CPython 2.7 with the reviewed extension.
"""
from __future__ import print_function

import json
import math
import os

from native_scenarios import Scenarios, run_scenarios
from gui.mods.offline_lan_0922 import native_math, tank_collision
from gui.mods.offline_lan_0922.ai.driver import LocalDriver, RECOVERY_YAW_OFFSET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _t95():
    with open(os.path.join(ROOT, 'tests', 'fixtures',
                           'caucasus_043353_contact_exits.json')) as stream:
        # Runtime rosters have byte-string keys on CPython 2.7.
        return json.load(stream, object_hook=lambda row: dict(
            (str(key), value) for key, value in row.items()))['t95']


def hulls_overlap(first, first_yaw, first_length, first_width,
                  second, second_yaw, second_length, second_width):
    """Scene geometry: whether two ground rectangles touch or overlap."""
    return tank_collision._obb_overlap(
        first[0], first[2], first_yaw, (first_width, first_length),
        second[0], second[2], second_yaw, (second_width, second_length))[2] >= 0.0


class DriverScenarios(Scenarios):
    """Static hulls, recovery sides and failure widening (test_port_0922_ai)."""

    def test_a_wreck_ahead_withdraws_that_heading_but_a_live_hull_does_not(
            self):
        wreck = {
            'position': (0.0, 0.0, 8.0), 'yaw': 0.0,
            'alive': False, 'half_length': 3.5, 'half_width': 1.7,
        }
        live = dict(wreck, alive=True)

        against_live = LocalDriver().drive(
            141, 0, (0.0, 0.0, 0.0), 0.0, 0.0, 0.1, (0.0, 0.0, 50.0),
            (live,), lambda unused_yaw, *unused: True)
        against_wreck = LocalDriver().drive(
            142, 0, (0.0, 0.0, 0.0), 0.0, 0.0, 0.1, (0.0, 0.0, 50.0),
            (wreck,), lambda unused_yaw, *unused: True)

        # Living traffic clears by itself and the contact solver owns it.
        self.assertAlmostEqual(0.0, against_live['target_yaw'])
        self.assertEqual(1.0, against_live['throttle'])
        # A corpse never clears, so the straight heading is not a direction the
        # hull can drive and the fan must pick a real way around it.
        self.assertGreater(abs(against_wreck['target_yaw']), 0.4)
    def test_a_wreck_the_hull_is_wedged_against_stops_the_drive(self):
        wreck = {
            'position': (0.0, 0.0, 6.6), 'yaw': 0.0,
            'alive': False, 'half_length': 3.5, 'half_width': 1.7,
        }
        # A lane too narrow to steer out of: every terrain-clear heading ends
        # inside the wreck, so the only honest answer is to stop driving.
        narrow_lane = lambda yaw, *unused: math.cos(yaw) > 0.88

        order = LocalDriver().drive(
            143, 0, (0.0, 0.0, 0.0), 0.0, 0.0, 0.1, (0.0, 0.0, 50.0),
            (wreck,), narrow_lane)

        self.assertEqual('blocked', order['recovery_mode'])
        self.assertEqual(0.0, order['throttle'])
        # The same lane without the corpse is still driven.
        self.assertEqual('drive', LocalDriver().drive(
            144, 0, (0.0, 0.0, 0.0), 0.0, 0.0, 0.1, (0.0, 0.0, 50.0),
            (dict(wreck, alive=True),), narrow_lane)['recovery_mode'])
    def test_front_contact_does_not_divert_a_route_turn(self):
        driver = LocalDriver()
        position = (0.0, 0.0, 0.0)
        desired_yaw = math.pi * 0.5
        neighbour = {
            'position': (0.0, 0.0, 6.0),
            'yaw': 0.0,
            'half_length': 3.5,
            'half_width': 1.7,
        }
        self.assertTrue(hulls_overlap(
            position, 0.0, 3.7, 1.9,
            neighbour['position'], 0.0, 3.7, 1.9))
        self.assertFalse(hulls_overlap(
            position, desired_yaw, 3.7, 1.9,
            neighbour['position'], 0.0, 3.7, 1.9))

        order = driver.drive(
            134, 0, position, 0.0, 0.0, 0.1,
            (50.0, 0.0, 0.0), (neighbour,),
            lambda unused_yaw, *unused: True,
            half_length=3.5, half_width=1.7)

        self.assertEqual('drive', order['recovery_mode'])
        self.assertAlmostEqual(desired_yaw, order['target_yaw'])
    def test_current_hull_yaw_ignores_side_gap_during_route_turn(self):
        driver = LocalDriver()
        position = (0.0, 0.0, 0.0)
        desired_yaw = math.pi * 0.5
        neighbour = {
            'position': (5.0, 0.0, 0.0),
            'yaw': 0.0,
            'half_length': 3.5,
            'half_width': 1.7,
        }
        self.assertFalse(hulls_overlap(
            position, 0.0, 3.7, 1.9,
            neighbour['position'], 0.0, 3.7, 1.9))
        self.assertTrue(hulls_overlap(
            position, desired_yaw, 3.7, 1.9,
            neighbour['position'], 0.0, 3.7, 1.9))

        order = driver.drive(
            135, 0, position, 0.0, 0.0, 0.1,
            (50.0, 0.0, 0.0), (neighbour,),
            lambda unused_yaw, *unused: True,
            half_length=3.5, half_width=1.7)

        self.assertEqual('drive', order['recovery_mode'])
        self.assertAlmostEqual(desired_yaw, order['target_yaw'])
    def test_recovery_prefers_clear_pivot_arc_and_latches_the_episode(self):
        right_front = {
            'position': (4.0, 0.0, 4.0), 'yaw': 0.0,
            'half_length': 3.5, 'half_width': 1.7,
        }
        left_front = dict(right_front, position=(-4.0, 0.0, 4.0))

        def force(bot_id, team_slot, neighbour):
            driver = LocalDriver()
            driver.drive(
                bot_id, team_slot, (0.0, 0.0, 0.0),
                0.0, 0.0, 0.0, (0.0, 0.0, 50.0), (),
                lambda unused_yaw, *unused: True)
            driver.states[bot_id]['stuck_time'] = 10.0
            order = driver.drive(
                bot_id, team_slot, (0.0, 0.0, 0.0),
                0.0, 0.0, 0.0, (0.0, 0.0, 50.0), (neighbour,),
                lambda unused_yaw, *unused: True)
            return driver, order

        # Slot one would choose positive on a tie, so a negative result proves
        # that the occupied right arc loses to geometry rather than identity.
        driver, first = force(201, 1, right_front)
        self.assertLess(first['target_yaw'], 0.0)
        self.assertEqual('reverse_turn', first['recovery_mode'])

        # Changing the snapshot to the opposite obstruction cannot make an
        # active recovery wag left/right. The chosen side belongs to the edge.
        latched = driver.drive(
            201, 1, (0.0, 0.0, 0.0),
            0.0, 0.0, 0.05, (0.0, 0.0, 50.0), (left_front,),
            lambda unused_yaw, *unused: True)
        self.assertLess(latched['target_yaw'], 0.0)
        self.assertEqual(first['target_yaw'], latched['target_yaw'])

        # Mirroring the physical obstruction mirrors the selected escape even
        # when slot zero's parity fallback points the other way.
        unused_driver, mirrored = force(202, 0, left_front)
        self.assertGreater(mirrored['target_yaw'], 0.0)
    def test_recovery_geometry_is_independent_of_neighbour_order(self):
        driver = LocalDriver()
        state = driver._state(205, 1, (0.0, 0.0, 0.0))
        right_front = {
            'position': (4.0, 0.0, 4.0), 'yaw': 0.0,
            'half_length': 3.5, 'half_width': 1.7,
        }
        far_left = {
            'position': (-20.0, 0.0, 15.0), 'yaw': 0.0,
            'half_length': 3.5, 'half_width': 1.7,
        }

        first = driver._select_recovery_side(
            state, (0.0, 0.0, 0.0), 0.0,
            (right_front, far_left), 3.5, 1.7)
        reordered = driver._select_recovery_side(
            state, (0.0, 0.0, 0.0), 0.0,
            (far_left, right_front), 3.5, 1.7)

        self.assertEqual(-1.0, first)
        self.assertEqual(first, reordered)
    def test_wedged_hull_never_reverses_into_the_tank_behind_it(self):
        """direction_clear answers for terrain, not for the queue behind.

        In a spawn line-up every tank reaches the stuck threshold at about the
        same time, so an unchecked reverse recovery drives each hull into the
        one behind it.
        """
        driver = LocalDriver()
        behind = ({'position': (0.0, 0.0, -7.0), 'yaw': 0.0,
                   'half_length': 3.5, 'half_width': 1.7},)
        modes = set()
        for unused in range(150):
            order = driver.drive(
                9, 0, (0.0, 0.0, 0.0), 0.0, 0.0, 1.0 / 30.0,
                (0.0, 0.0, 50.0), behind, lambda unused_yaw, *unused: True)
            modes.add(order['recovery_mode'])
            self.assertGreaterEqual(order['throttle'], 0.0)

        # A proved forward escape also respects the vehicle behind. Both the
        # first 0.10.1 driver and the current driver choose it in this scene.
        self.assertTrue(modes.intersection(('pivot_recovery', 'partial_pivot_recovery',
                                           'forward_escape', 'short_forward_escape')))
        self.assertNotIn('reverse_turn', modes)
    def test_wedged_hull_holds_when_neither_pivot_fits(self):
        driver = LocalDriver()
        # Both translations must be occupied: a rear contact by itself still
        # permits driving straight forward when an in-place pivot cannot fit.
        behind = ({'id': 12, 'position': (0.0, 0.0, -7.0), 'yaw': 0.0,
                   'half_length': 3.5, 'half_width': 1.7},
                  {'id': 13, 'position': (0.0, 0.0, 7.0), 'yaw': 0.0,
                   'half_length': 3.5, 'half_width': 1.7})
        blocked = []
        for unused in range(150):
            order = driver.drive(
                9, 0, (0.0, 0.0, 0.0), 0.0, 0.0, 1.0 / 30.0,
                (0.0, 0.0, 50.0), behind, lambda *unused: True,
                pose_clear=lambda unused: False)
            self.assertNotIn(order['recovery_mode'],
                             ('pivot_recovery', 'reverse_turn'))
            if 'reverse_blocked_by' in order:
                blocked.append(order)
        self.assertTrue(blocked)
        self.assertTrue(all(order['reverse_blocked_by'] == 12 and
                            order['throttle'] == 0.0 and order['turn'] == 0.0
                            for order in blocked))
    def test_reverse_guard_checks_the_complete_reachable_hull_sweep(self):
        """A blocker before the sampled endpoint is still in the sweep."""
        driver = LocalDriver()
        position = (0.0, 0.0, 0.0)
        half_length = 2.0
        half_width = 1.0
        transverse = ({
            'position': (0.0, 0.0, -0.5),
            'yaw': math.pi / 2.0,
            'half_length': 2.0,
            'half_width': 0.5,
        },)
        endpoint = (0.0, 0.0, -half_length * 1.6)

        self.assertFalse(hulls_overlap(
            endpoint, 0.0, half_length, half_width,
            transverse[0]['position'], transverse[0]['yaw'],
            transverse[0]['half_length'], transverse[0]['half_width']))
        self.assertTrue(driver._reverse_blocked_by_vehicle(
            position, 0.0, transverse, half_length, half_width))
    def test_repeated_obstacle_failures_widen_on_one_side(self):
        driver = LocalDriver(failure_ttl=5.0)
        first = driver.drive(
            17, 0, (0.0, 0.0, 0.0), 0.0, 2.0, 0.1,
            (0.0, 0.0, 50.0), (), lambda unused_yaw, *unused: True)
        driver.remember_failure(17, first['target_yaw'], ttl=5.0)
        second = driver.drive(
            17, 0, (0.0, 0.0, 0.0), 0.0, 2.0, 0.1,
            (0.0, 0.0, 50.0), (), lambda unused_yaw, *unused: True)
        driver.remember_failure(17, second['target_yaw'], ttl=5.0)
        third = driver.drive(
            17, 0, (0.0, 0.0, 0.0), 0.0, 2.0, 0.1,
            (0.0, 0.0, 50.0), (), lambda unused_yaw, *unused: True)

        self.assertEqual('avoid', second['recovery_mode'])
        self.assertEqual('avoid', third['recovery_mode'])
        self.assertGreater(second['target_yaw'] * third['target_yaw'], 0.0)
        self.assertGreater(abs(third['target_yaw']),
                           abs(second['target_yaw']))
    def test_adjacent_bots_choose_opposite_initial_escape_sides(self):
        driver = LocalDriver(failure_ttl=5.0)
        escaped = []
        for team_slot, bot_id in enumerate((20, 21)):
            straight = driver.drive(
                bot_id, team_slot, (0.0, 0.0, 0.0), 0.0, 2.0, 0.1,
                (0.0, 0.0, 50.0), (), lambda unused_yaw, *unused: True)
            driver.remember_failure(
                bot_id, straight['target_yaw'], ttl=5.0)
            escaped.append(driver.drive(
                bot_id, team_slot, (0.0, 0.0, 0.0), 0.0, 2.0, 0.1,
                (0.0, 0.0, 50.0), (),
                lambda unused_yaw, *unused: True)['target_yaw'])

        self.assertLess(escaped[0] * escaped[1], 0.0)


class ContactScenarios(Scenarios):
    """Contact exits and short escapes (test_port_0922_contact_dynamics,
    test_port_0922_driver_recovery_feedback)."""

    def test_reverse_can_leave_front_contact_but_cannot_enter_rear_hull(self):
        driver = LocalDriver()
        front = dict(id=2, position=(0.,0.,6.99), yaw=0., half_length=3.5, half_width=1.5)
        rear = dict(front, id=3, position=(0.,0.,-8.))
        self.assertIsNone(driver._reverse_blocked_by_vehicle((0.,0.,0.),0.,[front],3.5,1.5))
        self.assertEqual(3, driver._reverse_blocked_by_vehicle((0.,0.,0.),0.,[front,rear],3.5,1.5))
        side = dict(front, position=(2.99,0.,1.))
        self.assertIsNone(driver._reverse_blocked_by_vehicle((0.,0.,0.),0.,[side],3.5,1.5))
    def test_forward_escape_checks_the_complete_hull_path(self):
        side = dict(id=2, position=(2.99, 0., -1.), yaw=0., half_length=3.5, half_width=1.5)
        rear = dict(side, id=3, position=(0., 0., -8.))
        front = dict(side, id=4, position=(0., 0., 8.))
        # With both ends occupied, the side hug is tangent in either direction.
        # The first 0.5 m reverse is clear; the rear hull starts 1 m away.
        for peers, mode in (([side, rear], 'forward_escape'), ([side, rear, front], 'short_reverse_escape')):
            driver = LocalDriver()
            driver._state(1, 0, (0., 0., 0.)).update(recovery_time=.5, recovery_side=1.)
            order = driver.drive(1, 0, (0., 0., 0.), 0., 0., .04,
                                 (0., 0., 100.), peers, lambda *a: True,
                                 half_width=1.5, pose_clear=lambda yaw: False)
            self.assertEqual(mode, order['recovery_mode'])
            self.assertEqual(0., order['turn'])
            self.assertEqual(-1.0 if mode=='short_reverse_escape' else 1.0, order['throttle'])
            if mode=='short_reverse_escape':
                self.assertLess(order['recovery_probe_distance'],1.0)
                self.assertEqual(3,driver._reverse_blocked_by_vehicle(
                    (0.,0.,0.),0.,peers,3.5,1.5,1.1))

    def test_short_escape_still_checks_the_complete_neighbour_sweep(self):
        driver = LocalDriver()
        driver._state(30, 0, (0., 0., 0.)).update(recovery_time=.85, recovery_side=1.)
        # Less than the shortest .5 m escape remains beyond either hull end.
        peers = [dict(id=10 + side, position=(0., 0., side * 10.4),
                      half_length=5., half_width=1.6, yaw=0.) for side in (-1, 1)]
        command = driver.drive(30, 0, (0., 0., 0.), 0., 0., .1,
            (20., 0., 20.), peers, lambda yaw, maximum_distance=None, *unused: True,
            half_length=5.11772, half_width=1.61594, pose_clear=lambda yaw: False)
        self.assertEqual('blocked', command['recovery_mode'])
        self.assertEqual(0., command['throttle'])
    def test_short_escape_uses_only_the_free_gap_before_a_neighbour(self):
        driver = LocalDriver()
        driver._state(30, 0, (0., 0., 0.)).update(recovery_time=.85, recovery_side=1.)
        peers = [dict(id=10 + side, position=(0., 0., side * 11.),
                      half_length=5., half_width=1.6, yaw=0.) for side in (-1, 1)]
        command = driver.drive(30, 0, (0., 0., 0.), 0., 0., .1,
            (20., 0., 20.), peers, lambda yaw, maximum_distance=None, *unused: True,
            half_length=5.11772, half_width=1.61594, pose_clear=lambda yaw: False)
        self.assertEqual('short_reverse_escape', command['recovery_mode'])
        self.assertEqual(.5, command['recovery_probe_distance'])
        self.assertLess(command['recovery_probe_distance'], 11. - 5. - 5.11772)


class SweepScenarios(Scenarios):
    """Named reverse-sweep contracts (test_port_0922_contact_native_exits,
    test_port_0922_bot_withdrawal, test_port_0922_bot_runtime)."""

    def test_other_rear_hull_still_blocks_full_sweep(self):
        c = _t95(); p = c['position']; y = c['yaw']
        rear = dict(id=99, position=(p[0]-math.sin(y)*8.,p[1],p[2]-math.cos(y)*8.),
                    yaw=y,half_length=3.,half_width=2.)
        driver = LocalDriver()
        self.assertEqual(99, driver._reverse_blocked_by_vehicle(
            p, y, c['peers']+[rear], c['half_length'], c['half_width'], 2.0))
        self.assertIsNone(driver._reverse_blocked_by_vehicle(
            p, y, c['peers']+[rear], c['half_length'], c['half_width'], .1))

    def test_initial_rear_contact_that_deepens_is_rejected(self):
        self.assertEqual(4, LocalDriver()._reverse_blocked_by_vehicle(
            (0.,0.,0.),0.,[dict(id=4,position=(0.,0.,-6.),yaw=0.,
            half_length=3.5,half_width=1.5)],3.5,1.5,1.))

    def test_intermediate_hull_cannot_be_skipped_by_endpoint(self):
        self.assertEqual(4, LocalDriver()._reverse_blocked_by_vehicle(
            (0.,0.,0.),0.,[dict(id=4,position=(0.,0.,-9.),yaw=0.,
            half_length=1.,half_width=1.)],3.5,1.5,20.))

    def test_rear_hulls_of_every_team_and_wrecks_block_the_reverse_sweep(self):
        for team, alive in ((1, True), (2, True), (2, False)):
            row = dict(id=22, team=team, alive=alive, position=(0., 0., -8.),
                       yaw=0., half_length=3.5, half_width=1.5)
            self.assertEqual(22, LocalDriver()._reverse_blocked_by_vehicle(
                (0., 0., 0.), 0., [row], 3.5, 1.5))

    def test_large_player_wreck_dimensions_block_the_reverse_sweep(self):
        # test_port_0922_bot_runtime: the published 6 x 2 m half extents.
        row = dict(id=1000002, team=1, alive=False, position=(0.0, 0.0, -8.5),
                   yaw=0.0, half_length=6.0, half_width=2.0, velocity=(0.0, 0.0, 0.0))
        self.assertIsNotNone(LocalDriver()._reverse_blocked_by_vehicle(
            (0.0, 0.0, 0.0), 0.0, [row], 2.0, 1.0))


def run(backend):
    saved = native_math._backend, native_math._attempted
    native_math._backend, native_math._attempted = backend, True
    try:
        counts = run_scenarios(DriverScenarios, ContactScenarios, SweepScenarios)
    finally:
        native_math._backend, native_math._attempted = saved
    print('Local driver native scenarios:', counts)
    return counts
