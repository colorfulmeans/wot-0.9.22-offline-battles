"""A pinned hull backs out along its own recorded track.

The 2026-12-12 Korea report pinned an FV4005 at the mouth of a narrow village
lane: a wreck ahead, a sloped face at its rear-right corner, the full backing
sweep refused and neither in-place pivot fitting. Fixed one-metre shuffles
kept it there until the battle ended. The callbacks below answer like the
planner's checks for one hull pose; they do not reconstruct the native scene.
"""
import math
import unittest
from unittest import mock

import bot_descriptor_resolvers
import native_host
from gui.mods.offline_lan_0922.ai.adapter import BotAdapter
from gui.mods.offline_lan_0922.ai.driver import (
    LocalDriver, recovery_probe_distance, short_escape_remaining)


def setUpModule():
    native_host.install_module()


ENTRY_YAW = 0.62
ENTRY = (-299.68, 1.1, 253.37)
# The spent wreck push left the hull 0.7 m east of its entry line and turned
# ten degrees to the left.
POCKET = (-298.98, 1.1, 253.25)
POCKET_YAW = 0.446
GOAL = (-293.5, 0.0, 269.4)
HALF_LENGTH = 3.72
HALF_WIDTH = 1.61


def _angle(value):
    return (value + math.pi) % (2.0 * math.pi) - math.pi


def _behind(distance, origin=ENTRY, yaw=ENTRY_YAW):
    return (origin[0] - math.sin(yaw) * distance, origin[1],
            origin[2] - math.cos(yaw) * distance)


def _backed(distance, origin=POCKET, yaw=POCKET_YAW):
    return _behind(distance, origin, yaw)


class Pocket(object):
    """Planner callbacks for the current hull pose."""

    def __init__(self, yaw):
        self.yaw = yaw
        self.reverse_reach = 1.0
        self.rotation_reach = 0.0
        self.rotation_sides = (1.0,)
        self.forward_clear = False

    def direction(self, yaw, distance=None, drive_direction=1.0):
        if abs(_angle(yaw - self.yaw - math.pi)) < 1e-6:
            return distance is not None and distance <= self.reverse_reach + 1e-9
        return self.forward_clear

    def pose(self, yaw):
        delta = _angle(yaw - self.yaw)
        return (abs(delta) <= self.rotation_reach + 1e-9 and
                any(delta * side >= 0.0 for side in self.rotation_sides))


class PocketDriving(object):
    """Drive ``self.driver`` through the pocket's planner callbacks."""

    def record_entry(self):
        for metres in range(20, -1, -1):
            self.driver.record_track(24, _behind(metres))

    def decide(self, position, yaw, record=True, **options):
        # The adapter records every decision before the driver runs.
        self.scene.yaw = yaw
        if record:
            self.driver.record_track(24, position)
        arguments = dict(half_length=HALF_LENGTH, half_width=HALF_WIDTH,
                         pose_clear=self.scene.pose, turn_speed_limit=0.5,
                         decision_horizon=0.15)
        arguments.update(options)
        return self.driver.drive(24, 0, position, yaw, 0.0, 0.25, GOAL, (),
                                 self.scene.direction, **arguments)

    def pin(self, record=True):
        """Decide in the pocket until recovery selects an action."""
        for unused in range(8):
            command = self.decide(POCKET, POCKET_YAW, record)
            if command['recovery_mode'] != 'blocked':
                return command
        self.fail('recovery never selected an action')


class TrackRetraceTests(PocketDriving, unittest.TestCase):
    def setUp(self):
        self.driver = LocalDriver(stuck_seconds=0.4)
        self.scene = Pocket(POCKET_YAW)

    def test_pinned_hull_backs_out_along_its_entry_track(self):
        self.record_entry()
        command = self.pin()
        self.assertEqual('track_retrace', command['recovery_mode'])
        checks = command['track_retrace']['last_checks']
        # The arc toward the track is refused, so the first proved step is
        # the one-metre straight reverse; the longer sweeps were refused.
        self.assertEqual('reverse', checks['action'])
        self.assertEqual([recovery_probe_distance(HALF_LENGTH), 2.0, 1.0],
                         [row['distance'] for row in checks['reverse']])
        self.assertEqual((-1.0, 0.0), (command['throttle'], command['turn']))
        self.assertAlmostEqual(1.0, command['recovery_probe_length'])
        self.assertGreater(checks['error'], 0.0)
        self.assertTrue(self.driver.retracing(24))

        # One metre back the reverse is refused but the clockwise arc toward
        # the entry track fits: turn in place before backing again.
        backed = _backed(1.0)
        self.scene.reverse_reach = 0.0
        self.scene.rotation_reach = 0.25
        command = self.decide(backed, POCKET_YAW)
        self.assertEqual('track_retrace', command['recovery_mode'])
        self.assertEqual('pivot', command['track_retrace']['last_checks']['action'])
        self.assertEqual(0.0, command['throttle'])
        self.assertGreater(command['turn'], 0.0)
        turned = command['target_yaw']
        self.assertAlmostEqual(POCKET_YAW + 0.25, turned)

        # Turned toward the track, the full bounded reverse fits again.
        self.scene.reverse_reach = 10.0
        command = self.decide(backed, turned)
        self.assertEqual('track_retrace', command['recovery_mode'])
        self.assertIn(command['track_retrace']['last_checks']['action'],
                      ('reverse', 'reverse_turn'))
        self.assertEqual(-1.0, command['throttle'])
        self.assertAlmostEqual(recovery_probe_distance(HALF_LENGTH),
                               command['recovery_probe_length'])

        # Leaving the pocket radius completes the exit. Ordinary driving
        # resumes and the completed exit counts as one recovery.
        self.scene.forward_clear = True
        self.scene.rotation_reach = math.pi
        self.scene.rotation_sides = (-1.0, 1.0)
        out = _behind(9.0)
        command = self.decide(out, ENTRY_YAW)
        self.assertNotEqual('track_retrace', command['recovery_mode'])
        self.assertFalse(self.driver.retracing(24))
        state = self.driver.states[24]
        self.assertEqual('completed', state['track_retrace_terminal']['reason'])
        self.assertEqual(1, state['recovery_count'])
        self.assertEqual(0.0, state['recovery_time'])
        # Only the consumed part of the track is gone.
        track = self.driver.tracks[24]
        self.assertEqual(_behind(9.0), track[-1])
        self.assertEqual(_behind(20.0), track[0])

    def test_a_fitting_pivot_keeps_the_existing_recovery(self):
        self.record_entry()
        self.scene.rotation_reach = math.pi
        self.scene.rotation_sides = (-1.0, 1.0)
        command = self.pin()
        self.assertEqual('pivot_recovery', command['recovery_mode'])
        self.assertFalse(self.driver.retracing(24))

    def test_without_a_recorded_track_recovery_is_unchanged(self):
        command = self.pin(record=False)
        self.assertEqual('short_reverse_escape', command['recovery_mode'])
        self.assertAlmostEqual(1.0, command['recovery_probe_length'])
        self.assertFalse(self.driver.retracing(24))

    def test_a_track_ahead_of_the_hull_is_not_backed_along(self):
        # The hull reversed into this place, so its own track lies ahead.
        for metres in range(20, -1, -1):
            self.driver.record_track(24, _backed(-float(metres)))
        # A small arc fits on either side, but neither full pivot does.
        # Backing along this track would need a half turn first.
        self.scene.rotation_reach = 0.25
        self.scene.rotation_sides = (-1.0, 1.0)
        command = self.pin()
        self.assertNotEqual('track_retrace', command['recovery_mode'])
        self.assertNotIn('track_retrace_terminal', self.driver.states[24])

    def test_shuffling_in_the_pocket_keeps_the_entry_track(self):
        self.record_entry()
        backed = _backed(1.0)
        for unused in range(50):
            self.driver.record_track(24, POCKET)
            self.driver.record_track(24, backed)
        track = self.driver.tracks[24]
        self.assertEqual(_behind(20.0), track[0])
        self.assertEqual([_behind(float(metres)) for metres in range(20, -1, -1)],
                         track[:21])
        self.assertLessEqual(len(track), 23)

    def test_refused_retrace_publishes_its_terminal_and_waits_for_a_new_pose(self):
        self.record_entry()
        self.scene.reverse_reach = 0.0
        # Recovery returns 'blocked' here, so decide a fixed number of times.
        for unused in range(3):
            command = self.decide(POCKET, POCKET_YAW)
        state = self.driver.states[24]
        terminal = state['track_retrace_terminal']
        self.assertEqual('blocked', terminal['reason'])
        self.assertIsNone(terminal['last_checks']['action'])
        self.assertFalse(self.driver.retracing(24))
        self.assertEqual('blocked', command['recovery_mode'])
        # The same pose does not repeat the refused checks.
        self.decide(POCKET, POCKET_YAW)
        self.assertIs(terminal, state['track_retrace_terminal'])
        # A new pose may try again.
        moved = (POCKET[0] - 0.3, POCKET[1], POCKET[2])
        for unused in range(6):
            self.decide(moved, POCKET_YAW)
            if state['track_retrace_terminal'] is not terminal:
                break
        self.assertGreater(state['track_retrace_terminal']['at'], terminal['at'])

    def test_unrealised_steps_end_the_retrace_without_progress(self):
        self.record_entry()
        self.pin()
        for unused in range(8):
            command = self.decide(POCKET, POCKET_YAW)
            if not self.driver.retracing(24):
                break
        terminal = self.driver.states[24]['track_retrace_terminal']
        self.assertEqual('no_progress', terminal['reason'])
        self.assertNotEqual('track_retrace', command['recovery_mode'])

    def test_a_movement_hold_ends_the_retrace(self):
        self.record_entry()
        self.pin()
        self.assertTrue(self.driver.retracing(24))
        command = self.decide(POCKET, POCKET_YAW, movement_intent=False)
        self.assertEqual('arrived', command['recovery_mode'])
        self.assertFalse(self.driver.retracing(24))
        self.assertEqual('movement_hold',
                         self.driver.states[24]['track_retrace_terminal']['reason'])

    def test_the_runtime_endpoint_bounds_a_retrace_reverse(self):
        command = dict(recovery_mode='track_retrace', recovery_probe_origin=(0.0, 0.0, 0.0),
                       recovery_probe_yaw=math.pi, recovery_probe_length=1.0)
        self.assertAlmostEqual(0.6, short_escape_remaining(command, (0.0, 0.0, -0.4)))
        self.assertIsNone(short_escape_remaining(dict(recovery_mode='track_retrace'),
                                                 (0.0, 0.0, 0.0)))

    def test_hull_aim_does_not_take_the_retrace_steering(self):
        arguments = (0.4, 2.0, -0.5, 0.5, -1.0, -1.0)
        self.assertEqual(LocalDriver.combat_hull_aim(*arguments, recovery_mode='short_reverse_escape'),
                         LocalDriver.combat_hull_aim(*arguments, recovery_mode='track_retrace'))


class AdapterTrackTests(PocketDriving, unittest.TestCase):
    def setUp(self):
        self.adapter = BotAdapter('73_asia_korea', 1,
            navigation_target=lambda bot_id, where, target, order, state: where)
        self.driver = self.adapter.driver
        self.driver.stuck_seconds = 0.4
        self.scene = Pocket(POCKET_YAW)
        # The order is far away and its path search is still pending.
        self.state = dict(id=24, yaw=POCKET_YAW, slot=0, team=2, speed=0.0, dt=0.15,
                          half_length=HALF_LENGTH, half_width=HALF_WIDTH,
                          collision_shape=bot_descriptor_resolvers.SHAPE,
                          navigation_status='pending')
        self.order = dict(combat_mode='route', move_position=GOAL)

    def controls(self, position=POCKET):
        return self.adapter._drive_order_controls(
            24, dict(self.state), position, self.order, lambda *unused: True)

    def test_another_owner_ends_an_active_retrace(self):
        self.record_entry()
        self.pin()
        self.assertTrue(self.driver.retracing(24))
        withdraw = dict(throttle=-1.0, turn=0.0, target_yaw=POCKET_YAW,
                        recovery_mode='reverse_withdraw')
        with mock.patch.object(self.adapter, '_reverse_withdrawal', return_value=withdraw):
            command = self.controls()
        self.assertEqual('reverse_withdraw', command['recovery_mode'])
        self.assertFalse(self.driver.retracing(24))
        self.assertEqual('owner_changed',
                         self.driver.states[24]['track_retrace_terminal']['reason'])
        # Recording resumes from the pose the other owner leaves.
        left = _backed(2.0)
        with mock.patch.object(self.adapter, '_reverse_withdrawal', return_value=withdraw):
            self.controls(left)
        self.assertEqual(left, self.driver.tracks[24][-1])

    def test_decisions_extend_the_track_and_a_retrace_outranks_a_path_wait(self):
        adapter, state, order = self.adapter, self.state, self.order
        local = dict(throttle=-1.0, turn=0.0, target_yaw=POCKET_YAW,
                     recovery_mode='track_retrace', track_retrace=dict(steps=1))
        wait = dict(throttle=0.0, turn=0.0, target_yaw=POCKET_YAW,
                    recovery_mode='nav_wait', brake=True)
        with mock.patch.object(adapter.driver, 'wait_for_navigation', return_value=wait) as waited, \
                mock.patch.object(adapter.driver, 'drive', return_value=local) as driven:
            command = adapter._drive_order_controls(
                24, dict(state), POCKET, order, lambda *unused: True)
            self.assertEqual('nav_wait', command['recovery_mode'])
            self.assertEqual([POCKET], adapter.driver.tracks[24])
            with mock.patch.object(adapter.driver, 'retracing', return_value=True):
                command = adapter._drive_order_controls(
                    24, dict(state), POCKET, order, lambda *unused: True)
        self.assertEqual('track_retrace', command['recovery_mode'])
        self.assertEqual(dict(steps=1), command['track_retrace'])
        self.assertEqual(1, waited.call_count)
        self.assertEqual(1, driven.call_count)


if __name__ == '__main__':
    unittest.main()
