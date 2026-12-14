"""Friendly-traffic coordinator rules around the native pair geometry.

The native operations answer from the extension (tests/native_host.py); a
test scripts only the operation whose rejection it covers. More crossing,
braking and clearance scenarios run in tools/native_traffic_scenarios.py.
"""
import math
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src' / 'res' / 'scripts' / 'client'))
from gui.mods.offline_lan_0922.ai.traffic import TrafficCoordinator
import bot_descriptor_resolvers
import native_host


def setUpModule():
    native_host.install_module()


def body(actor, x, z, yaw=0.0, speed=4.0, team=1):
    return {'id': actor, 'team': team, 'alive': True,
            'position': (x, 0.0, z), 'yaw': yaw,
            'velocity': (math.sin(yaw) * speed, 0.0, math.cos(yaw) * speed),
            'half_width': 1.5, 'half_length': 3.5,
            'shape': bot_descriptor_resolvers.SHAPE}


def command(yaw=0.0):
    return {'throttle': 1.0, 'turn': 0.0, 'target_yaw': yaw,
            'recovery_mode': 'drive', 'combat_mode': 'route'}


class TrafficTests(unittest.TestCase):
    def setUp(self):
        self.traffic = TrafficCoordinator()

    def adjust(self, own, other, now=0.0, order=None, clear=True):
        return self.traffic.adjust(
            own['id'], own, order or command(own['yaw']), [other], now,
            lambda unused_yaw: clear)

    def held(self, result):
        return (result['throttle'], result['turn'], result['brake'],
                result['traffic_mode'])

    def test_rejected_roster_holds_the_actor_without_a_lease(self):
        backend = native_host.install(self)
        backend.script_op('driver_geometry', 8, lambda *unused: None)
        first, second = body(1, 0.0, 0.0), body(2, 0.0, 7.5, math.pi)
        self.assertEqual((0.0, 0.0, True, 'native_rejected'),
                         self.held(self.adjust(first, second)))
        self.assertEqual({}, self.traffic._pairs)

    def test_rejected_crossing_geometry_creates_no_lease_and_holds(self):
        backend = native_host.install(self)
        backend.script_op('driver_geometry', 5, lambda *unused: None)
        first, second = body(1, 0.0, 0.0), body(2, 0.0, 7.5, math.pi)
        self.assertEqual((0.0, 0.0, True, 'native_rejected'),
                         self.held(self.adjust(first, second)))
        self.assertEqual({}, self.traffic._pairs)

    def test_rejected_clearance_retires_the_lease_and_holds(self):
        backend = native_host.install(self)
        # Peer 2 crosses ahead from the left: the crossing leases a yield.
        first, second = body(1, 0.0, 0.0), body(2, -6.0, 8.0, math.pi / 2.0)
        self.assertEqual('yield', self.adjust(first, second)['traffic_mode'])
        self.assertEqual([(1, 2)], list(self.traffic._pairs))
        backend.script_op('driver_geometry', 6, lambda *unused: None)
        self.assertEqual((0.0, 0.0, True, 'native_rejected'),
                         self.held(self.adjust(first, second, 0.2)))
        self.assertEqual({}, self.traffic._pairs)

    def test_only_a_moving_route_drive_takes_a_crossing_lease(self):
        backend = native_host.install(self)
        first, second = body(1, 0.0, 0.0), body(2, 0.0, 7.5, math.pi)
        for mode in ('avoid', 'blocked', 'nav_wait', 'arrived', 'reverse_turn',
                     'pivot_recovery'):
            order = dict(command(), recovery_mode=mode)
            self.assertEqual(order, self.adjust(first, second, order=order))
        for throttle in (0.0, -1.0):
            order = dict(command(), throttle=throttle)
            self.assertEqual(order, self.adjust(first, second, order=order))
        reversing = dict(first, velocity=(0.0, 0.0, -1.0))
        self.assertEqual(command(), self.adjust(reversing, second))
        self.assertEqual({}, self.traffic._pairs)
        driving = self.adjust(first, second)
        self.assertEqual('head_on', driving['traffic_mode'])
        self.assertEqual(0.42, driving['target_yaw'])

    def test_rejected_braking_roster_holds_drive_and_turn(self):
        backend = native_host.install(self)
        backend.script_op('driver_geometry', 3, lambda *unused: None)
        own, peer = body(1, 0.0, 0.0, speed=4.0), body(2, 0.0, 12.0, speed=0.0)
        driving = dict(command(), turn=0.5, movement_intent=True)
        result = self.traffic.safe_controls(own, driving, [peer], 0.0, lambda: 20.0)
        self.assertEqual((0.0, 0.0, True, 'native_rejected'), self.held(result))
        self.assertNotIn('forward_blocked_by', result)

    def test_rejected_turn_sweep_stops_the_turn_without_naming_a_hull(self):
        backend = native_host.install(self)
        backend.script('rotation_fraction', lambda *unused: None)
        own, peer = body(1, 0.0, 0.0, speed=0.0), body(2, 4.0, 4.0, speed=0.0)
        turning = dict(command(), throttle=0.0, turn=0.5, movement_intent=True)
        result = self.traffic.safe_controls(own, turning, [peer], 0.0, lambda: 0.0)
        receipt = result['rotation_safety']
        self.assertEqual(0.0, result['turn'])
        self.assertEqual('native_rejected', result['traffic_mode'])
        self.assertEqual(('native_rejected', True, None, []), (
            receipt['reason'], receipt['blocked'], receipt['fraction'],
            receipt['peers']))

    def test_rejected_braking_sweep_holds_without_naming_a_blocker(self):
        backend = native_host.install(self)
        backend.script_op('driver_geometry', 4, lambda *unused: None)
        own, peer = body(1, 0.0, 0.0, speed=4.0), body(2, 0.0, 12.0, speed=0.0)
        self.traffic._orders[1] = (0.0, dict(command()))
        result = self.traffic.safe_controls(
            own, dict(command(), movement_intent=True), [peer], 0.0, lambda: 20.0)
        self.assertEqual((0.0, True, 'native_rejected'),
                         (result['throttle'], result['brake'], result['traffic_mode']))
        self.assertNotIn('forward_blocked_by', result)
        self.assertNotIn('forward_blocked_by', self.traffic._orders[1][1])

    def test_unmeasured_gap_starts_no_clearance_lease(self):
        backend = native_host.install(self)
        mover, parked = body(25, 0.0, 0.0, speed=0.0), body(29, 0.0, -7.0, speed=0.0)
        request = dict(command(), throttle=0.0, movement_intent=True,
                       recovery_mode='blocked', reverse_blocked_by=29)
        hold = dict(command(), throttle=0.0, recovery_mode='arrived',
                    movement_intent=False, combat_mode='artillery_hold')

        def episode(traffic):
            results = []
            for now in (0.0, 1.5, 3.0):
                traffic.adjust(25, mover, request, [parked], now, lambda *unused: True)
                results.append(traffic.adjust(
                    29, parked, hold, [mover], now, lambda *unused: True))
            return results

        backend.script_op('driver_geometry', 7, lambda *unused: None)
        self.assertEqual([hold] * 3, episode(self.traffic))
        self.assertEqual({}, self.traffic._parked)
        # The same scene with a measured gap starts the finite yield.
        native_host.install(self)
        traffic = TrafficCoordinator()
        self.assertEqual('friendly_yield', episode(traffic)[1]['traffic_mode'])
        self.assertIn(29, traffic._parked)


if __name__ == '__main__':
    unittest.main()
