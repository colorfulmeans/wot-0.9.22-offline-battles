# -*- coding: utf-8 -*-
"""Friendly crossing coordination and a per-slice vehicle braking guard."""

import math
from gui.mods.offline_lan_0922.ai.driver import LocalDriver
from gui.mods.offline_lan_0922 import tank_collision, native_math
from gui.mods.offline_lan_0922.worker_diagnostics import count as _count


PREDICTION_SECONDS = 1.0
YIELD_SECONDS = 1.5
HEAD_ON_OFFSET = 0.42
# A single bounded backing manoeuvre after both lateral exits are denied.
HEAD_ON_RETREAT_SECONDS = 6.0
# A firing hold may make room for a stalled friendly hull, but only for one
# short, checked manoeuvre per physical blockage. It is not a new route.
PARKED_JAM_SECONDS = 1.5
PARKED_YIELD_SECONDS = 4.0
PARKED_CONTACT_MARGIN = 0.15
ORDER_FRESH_SECONDS = 1.5
_EPSILON = 1.0e-9


def _dot(first, second):
    return first[0] * second[0] + first[1] * second[1]


def _position(body):
    point = body['position']
    return point[0], point[2]


def _velocity(body):
    value = body.get('velocity', (0.0, 0.0, 0.0))
    return value[0], value[2]


def _axes(body):
    sine, cosine = math.sin(body['yaw']), math.cos(body['yaw'])
    return (cosine, -sine), (sine, cosine)


def _radius(body, axis):
    side, forward = _axes(body)
    shape = body.get('shape')
    width, length = (shape[:2] if shape is not None else
                     (body['half_width'], body['half_length']))
    return abs(_dot(side, axis)) * width + abs(_dot(forward, axis)) * length


def _separation(first, second):
    """Signed SAT gap between the actual hulls, or None when rejected."""
    result = native_math.call('driver_geometry', 7, (first, second), (), ())
    if result is not None:
        _count('traffic_separation_native')
    return result


def _dimensions(body):
    shape = body['shape']
    return shape[1], shape[0]


def _braking_roster(body, neighbours, throttle):
    """Speed, gear sign, position, travel axis, friendly peers and braking
    candidates of one hull, or None when the native roster rejected it."""
    result = native_math.call('driver_geometry', 3, body, neighbours,
                              (throttle,))
    if result is None:
        return None
    _count('traffic_roster_native')
    values, peers, candidates = result
    return (values[0], values[1], tuple(values[2:4]), tuple(values[4:6]),
            [neighbours[index] for index in peers],
            [neighbours[index] for index in candidates])


# Only the two pure calculation phases cross into C++; the stopping-distance
# callback remains between them, and the second phase rereads the current
# borrowed body rows.
def _braking_blocker(body, candidates, position, axis, speed, step,
                     brake_distance):
    """Index of the first candidate blocking this braking slice, -1 when the
    slice is clear, or None when the native sweep rejected its input."""
    result = native_math.call('driver_geometry', 4, body, candidates,
        (position[0], position[1], axis[0], axis[1], speed, step,
         brake_distance, PREDICTION_SECONDS, _EPSILON))
    if result is not None:
        _count('traffic_blocker_native')
    return result


def _adjust_roster(body, neighbours):
    """Filtered live allies by id (the last duplicate id wins), or None when
    the native roster rejected its input."""
    result = native_math.call('driver_geometry', 8, body, neighbours, ())
    if result is None:
        return None
    _count('traffic_adjust_roster_native')
    return dict((neighbours[i]['id'], neighbours[i]) for i in result)


class TrafficCoordinator(object):
    """Coordinate ordinary forward route commands from frozen body snapshots.

    Bodies carry id/team/alive, position, yaw, velocity and actual half_width /
    half_length or the production collision shape. No body is enlarged. The
    returned command never moves an entity or replaces physical collision.
    """

    def __init__(self):
        self._pairs = {}
        self._held = {}
        self._orders = {}
        self._jams = {}
        self._parked = {}
        self._escape_probe = LocalDriver()

    def forget(self, bot_id):
        self._held.pop(bot_id, None)
        self._orders.pop(bot_id, None)
        self._parked.pop(bot_id, None)
        for actor, lease in list(self._parked.items()):
            if lease['requester'] == bot_id:
                del self._parked[actor]
        for pair in list(self._jams):
            if bot_id in pair:
                del self._jams[pair]
        for pair in list(self._pairs):
            if bot_id in pair:
                del self._pairs[pair]

    def _blocks_requester(self, body, peer, order, margin):
        gap = _separation(body, peer)
        if gap is None:
            # An unmeasured gap starts or keeps no clearance lease.
            return False
        if gap <= margin:
            return True
        if order.get('forward_blocked_by') == body['id']:
            length, width = _dimensions(peer)
            return self._escape_probe._reverse_blocked_by_vehicle(
                peer['position'], peer['yaw'] + math.pi,
                [body], length, width) is not None
        if order.get('reverse_blocked_by') != body['id']:
            return False
        length, width = _dimensions(peer)
        return self._escape_probe._reverse_blocked_by_vehicle(
            peer['position'], peer['yaw'], [body], length, width) is not None

    def clearance_distance(self, bot_id, position):
        """Remaining translation in an already admitted finite yield."""
        lease = self._parked.get(bot_id)
        if lease is None:
            return None
        travelled = math.hypot(position[0] - lease['origin'][0],
                               position[2] - lease['origin'][1])
        return max(0.0, lease['distance'] - travelled)

    def _parked_yield(self, bot_id, body, command, peers, neighbours, now,
                      direction_clear):
        """Ask a parked ally to clear a persistent, observed traffic blockage.

        Only a fresh movement order from another bot can request clearance.
        Nearby parked tanks, players and ordinary passing traffic cannot start
        it. The original hold/target is restored after separation or a fixed
        deadline, which cannot be renewed while the same pair stays wedged.
        """
        if command.get('parking_phase') in ('waiting', 'queue'):
            self._parked.pop(bot_id, None)
            for pair in list(self._jams):
                if pair[0] == bot_id:self._jams.pop(pair, None)
            return None
        parked_hold = (command.get('recovery_mode') == 'arrived' and
                       command.get('combat_mode') not in
                       ('physical_hold', 'nav_wait'))
        route_order = (command.get('combat_mode') in ('route', 'advance') and
                       command.get('recovery_mode') in
                       ('drive', 'avoid', 'blocked', 'reverse_turn',
                        'pivot_recovery', 'forward_escape', 'short_forward_escape',
                        'short_reverse_escape', 'contact_escape', 'nav_wait',
                        'track_retrace'))
        # A route tank can itself be the neighbour occupying a proved reverse
        # escape. The driver already waited through its stuck threshold and
        # checked both pivots/forward travel before naming this blocker. Honour
        # that explicit request even when the blocker is also trying to drive.
        # Mere proximity between two route orders must not steal either route.
        # A tank waiting at a proved navigation prefix can occupy the same
        # corridor. Only the explicit request below admits its finite straight
        # clearance; pending navigation alone does not authorize movement.
        requests = set(peer_id for peer_id in peers
                       if peer_id in self._orders and
                       now - self._orders[peer_id][0] <= ORDER_FRESH_SECONDS and
                       (self._orders[peer_id][1].get('reverse_blocked_by') == bot_id or
                        self._orders[peer_id][1].get('forward_blocked_by') == bot_id) and
                       peer_id not in self._parked)
        eligible = (body.get('alive', True) and
                    (parked_hold or
                     (route_order and (requests or bot_id in self._parked))))
        for pair in list(self._jams):
            if pair[0] == bot_id and pair[1] not in peers:
                del self._jams[pair]
        if not eligible:
            self._parked.pop(bot_id, None)
            for pair in list(self._jams):
                if pair[0] == bot_id:
                    del self._jams[pair]
            return None
        lease = self._parked.get(bot_id)
        if lease is not None:
            peer = peers.get(lease['requester'])
            observation = self._orders.get(lease['requester'])
            if (peer is None or observation is None or
                    now - observation[0] > ORDER_FRESH_SECONDS or
                    not observation[1].get('movement_intent', True) or
                    observation[1].get('recovery_mode') in
                    ('arrived', 'nav_wait', 'physical_hold') or
                    not self._blocks_requester(
                        body, peer, observation[1], PARKED_CONTACT_MARGIN * 3.0)):
                self._parked.pop(bot_id, None)
                self._jams.pop((bot_id, lease['requester']), None)
                lease = None
            elif now >= lease['until']:
                # Keep the exhausted episode until the physical blockage ends.
                return None
        if lease is None:
            candidates = []
            for peer_id in sorted(peers):
                peer = peers[peer_id]
                observation = self._orders.get(peer_id)
                pair = (bot_id, peer_id)
                blocked = (observation is not None and
                           now - observation[0] <= ORDER_FRESH_SECONDS and
                           observation[1].get('movement_intent', True) and
                           (parked_hold or peer_id in requests) and
                           observation[1].get('recovery_mode') not in
                           ('arrived', 'nav_wait', 'physical_hold') and
                           math.hypot(*_velocity(body)) <= 0.65 and
                           math.hypot(*_velocity(peer)) <= 0.65 and
                           self._blocks_requester(
                               body, peer, observation[1], PARKED_CONTACT_MARGIN))
                if not blocked:
                    self._jams.pop(pair, None)
                    continue
                since = self._jams.setdefault(pair, now)
                if (not parked_hold and peer_id in requests or
                        now - since >= PARKED_JAM_SECONDS):
                    candidates.append(peer)
            if not candidates:
                return None
            peer = candidates[0]
            length, width = _dimensions(body)
            away = (_position(body)[0] - _position(peer)[0],
                    _position(body)[1] - _position(peer)[1])
            preferred = 1.0 if _dot(away, _axes(body)[1]) >= 0.0 else -1.0
            sign = None
            for candidate in (preferred, -preferred):
                heading = body['yaw'] + (math.pi if candidate < 0.0 else 0.0)
                # Reuse the exact longitudinal hull sweep in either direction;
                # every other tank, including wrecks/enemies, remains a veto.
                if (self._escape_probe._clear(direction_clear, heading, length * 1.6) and
                        self._escape_probe._reverse_blocked_by_vehicle(
                            body['position'], heading + math.pi,
                            neighbours, length, width) is None):
                    sign = candidate
                    break
            if sign is None:
                return None
            lease = {'requester': peer['id'], 'until': now + PARKED_YIELD_SECONDS,
                     'sign': sign, 'origin': _position(body),
                     'distance': length + _radius(peer, _axes(body)[1]) +
                                 PARKED_CONTACT_MARGIN * 3.0}
            self._parked[bot_id] = lease
        displacement = math.hypot(
            _position(body)[0] - lease['origin'][0],
            _position(body)[1] - lease['origin'][1])
        if displacement >= lease['distance']:
            lease['until'] = now
            return None
        length, width = _dimensions(body)
        heading = body['yaw'] + (math.pi if lease['sign'] < 0.0 else 0.0)
        # This manoeuvre has a fixed endpoint. Requiring a fresh full-length
        # corridor after every metre travelled asks for space beyond that
        # endpoint and can stop a valid escape against a distant wall.
        remaining = min(length * 1.6, self.clearance_distance(
            bot_id, body['position']))
        clear = (self._escape_probe._clear(direction_clear, heading, remaining) and
                 self._escape_probe._reverse_blocked_by_vehicle(
                     body['position'], heading + math.pi,
                     neighbours, length, width, remaining) is None)
        result = dict(command)
        result.update(throttle=0.70 * lease['sign'] if clear else 0.0,
                      brake=not clear,
                      turn=0.0, target_yaw=body['yaw'], movement_intent=True,
                      recovery_mode='friendly_yield', traffic_mode='friendly_yield',
                      fire_allowed=False)
        return result

    def safe_controls(self, body, command, neighbours, now, stopping_distance,
                      step=1.0 / 30.0):
        """Brake before allied hulls after planning and gun aiming.

        This guard is independent of friendly leases and tactical modes. In
        particular a player does not have to publish a cooperative Bot order.
        It changes controls only: momentum, contact mass and player pushing
        remain owned by physics. Re-evaluate even when a decision is cached.
        """
        result = dict(command)
        throttle, turn = result.get('throttle', 0.0), result.get('turn', 0.0)
        roster = _braking_roster(body, neighbours, throttle)
        if roster is None:
            # A rejected roster proves neither a corridor nor a turn: hold.
            result.update(throttle=0.0, turn=0.0, brake=True,
                          traffic_mode='native_rejected')
            roster = (0.0, 1.0, None, None, [], [])
        speed, sign, position, axis, peers, candidates = roster
        blocker = None
        if candidates and (abs(throttle) > 0.01 or abs(speed) > 0.01):
            brake_distance = max(0.0, stopping_distance())
            index = _braking_blocker(
                body, candidates, position, axis, speed, step, brake_distance)
            if index is None:
                # A rejected sweep names no blocker but still holds the drive.
                result.update(throttle=0.0, brake=True,
                              traffic_mode='native_rejected')
            elif index >= 0:
                blocker = candidates[index]['id']
        if blocker is not None and speed * throttle >= -0.01:
            result.update(throttle=0.0, brake=True, traffic_mode='vehicle_brake')
            result['forward_blocked_by' if sign > 0.0 else
                   'reverse_blocked_by'] = blocker
        if abs(turn) > 0.01 and peers:
            shape = body.get('shape') or (
                body['half_width'], body['half_length'], -0.8, 2.0)
            steer_sign = -1.0 if result['throttle'] < 0.0 else 1.0
            candidate_yaw = body['yaw'] + turn * steer_sign * max(step, 0.1)
            fraction = tank_collision.rotation_sweep(
                    body['position'], body['yaw'],
                    candidate_yaw, shape, peers)
            rejected = fraction is None
            blocked = rejected or fraction < 1.0
            # A rejected sweep proves no turn and names no hull.
            reason = ('native_rejected' if rejected else
                      'hull_sweep_blocked' if blocked else 'hull_sweep_clear')
            result['rotation_safety'] = dict(at=now, queried=True, blocked=blocked,
                reason=reason,
                origin=tuple(body['position']), yaw=body['yaw'],
                candidate_yaw=candidate_yaw, shape=tuple(shape), fraction=fraction,
                requested_turn=turn, step=step,
                peers=[dict(id=peer['id'], position=peer.get('position'),
                    yaw=peer.get('yaw', 0.0), shape=peer.get('shape'))
                    for peer in peers] if blocked and not rejected else [])
            if blocked:
                result.update(turn=0.0, traffic_mode=(
                    'native_rejected' if rejected else 'vehicle_brake'))
        # A stopped follower can request clearance before physical contact.
        # Preserve raw movement intent so the driver's stuck clock still runs.
        observation = self._orders.get(body['id'])
        if observation is not None:
            order = dict(observation[1])
            # A boxed-in driver's checked forward escape can be occupied even
            # while its safe command holds both tracks. Retain that request
            # while the named hull still blocks it; otherwise only the rear
            # member of a crowded queue is ever asked to make room.
            length, width = _dimensions(body)
            for field, heading in (
                    ('forward_blocked_by', body['yaw'] + math.pi),
                    ('reverse_blocked_by', body['yaw'])):
                requested = order.get(field)
                requested_peer = next((peer for peer in peers
                                       if peer['id'] == requested), None)
                if (command.get('recovery_mode') != 'blocked' or
                        requested_peer is None or
                        self._escape_probe._reverse_blocked_by_vehicle(
                            body['position'], heading,
                            [requested_peer], length, width) != requested):
                    order.pop(field, None)
            # Publish either gear's final braking veto to the same clearance
            # owner. Braking against existing momentum is not a blocked drive.
            if blocker is not None and speed * throttle >= -0.01:
                order['forward_blocked_by' if sign > 0.0 else
                      'reverse_blocked_by'] = blocker
            self._orders[body['id']] = (now, order)
        return result

    def _holding(self, body, now):
        """Report whether this coordinator is the reason a hull is stopped."""
        since = self._held.get(body['id'])
        return since is not None and now - since <= YIELD_SECONDS

    def _begin(self, first, second, now):
        """Native crossing lease for one pair.

        Returns the lease, an empty dict when the pair does not cross, or None
        when the native pair geometry rejected its input.
        """
        data = native_math.call('driver_geometry', 5, (first, second),
            (int(bool(self._holding(first, now))),
             int(bool(self._holding(second, now)))),
            (now, PREDICTION_SECONDS, YIELD_SECONDS, HEAD_ON_OFFSET, _EPSILON))
        if data is None:
            return None
        _count('traffic_crossing_native')
        if data == 0:
            return {}
        if data[0] == 1:
            return {'mode': 'head_on', 'axis': (data[1], data[2]),
                    'until': data[3],
                    'targets': {first['id']: data[4],
                                second['id']: data[5]}}
        return {'mode': 'yield', 'winner': data[6],
                'axis': (data[1], data[2]),
                'clear_after': data[7], 'until': data[3]}

    @staticmethod
    def _cleared(lease, first, second):
        """Whether the pair left its lease, or None when the native pair
        geometry rejected its input."""
        mode = int(lease['mode'] == 'yield')
        axis = lease['axis']
        data = native_math.call('driver_geometry', 6, (first, second),
            (mode, lease['winner'] if mode else 0,
             axis[0], axis[1], lease['clear_after'] if mode else 0.0), ())
        if data is None:
            return None
        _count('traffic_clearance_native')
        return bool(data)

    @staticmethod
    def _rejected_hold(result):
        """A rejected native traffic phase: no lease, hold this actor."""
        result.update(throttle=0.0, turn=0.0, brake=True,
                      traffic_mode='native_rejected')
        return result

    def adjust(self, bot_id, body, command, neighbours, now, direction_clear):
        result = dict(command)
        self._orders[bot_id] = (now, dict(command))
        peers = _adjust_roster(body, neighbours)
        if peers is None:
            return self._rejected_hold(result)
        parked = self._parked_yield(
            bot_id, body, command, peers, neighbours, now, direction_clear)
        if parked is not None:
            return parked
        retreat_active = any(bot_id in pair and lease['mode'] == 'head_on' and
                             len(lease.get('blocked', ())) == 2 and
                             lease['until'] <= now < lease['until'] + HEAD_ON_RETREAT_SECONDS
                             for pair, lease in self._pairs.items())
        if (not body.get('alive', True) or
                not command.get('movement_intent', True) or
                command.get('combat_mode', 'route') not in ('route', 'advance') or
                (not retreat_active and
                 (command.get('recovery_mode', 'drive') != 'drive' or
                  command.get('throttle', 0.0) <= 0.0 or
                  _dot(_velocity(body), _axes(body)[1]) < -_EPSILON))):
            return result
        for pair in list(self._pairs):
            if bot_id in pair and any(actor != bot_id and actor not in peers
                                     for actor in pair):
                del self._pairs[pair]
        for peer_id in sorted(peers):
            peer = peers[peer_id]
            first, second = (body, peer) if bot_id < peer_id else (peer, body)
            pair = (first['id'], second['id'])
            lease = self._pairs.get(pair)
            if lease is not None:
                cleared = self._cleared(lease, first, second)
                if cleared is None:
                    del self._pairs[pair]
                    return self._rejected_hold(result)
                if cleared:
                    del self._pairs[pair]
                    lease = None
            if lease is None:
                lease = self._begin(first, second, now)
                if lease is None:
                    return self._rejected_hold(result)
                if not lease:
                    continue
                self._pairs[pair] = lease
            if lease['mode'] == 'yield':
                if bot_id != lease['winner'] and now < lease['until']:
                    result.update(throttle=0.0, turn=0.0, brake=True,
                                  traffic_mode='yield')
                    self._held[bot_id] = now
                continue
            if result.get('traffic_mode') == 'yield':
                continue
            # A frozen avoidance heading cannot own a junction forever.
            # If both exits were denied, allow one bounded backing attempt.
            # Neither deadline renews until this pair physically separates.
            if now >= lease['until']:
                blocked = lease.get('blocked', set())
                if (len(blocked) == 2 and now < lease['until'] + HEAD_ON_RETREAT_SECONDS):
                    # Only one member backs out, so alternating short driver
                    # recoveries cannot make both hulls re-enter the same
                    # narrow passage. This chooses controls, never moves a body.
                    retreating = second['id']
                    target = body['yaw'] + (math.pi if bot_id == retreating else 0.0)
                    length = body['half_length']
                    width = body['half_width']
                    clear = self._escape_probe._clear(direction_clear, target, length*1.6)
                    if bot_id == retreating:
                        clear = clear and self._escape_probe._reverse_blocked_by_vehicle(
                            body['position'], body['yaw'], neighbours, length, width) is None
                    if clear:
                        result.update(throttle=-0.70 if bot_id == retreating else 0.70,
                                      brake=False,
                                      turn=0.0, target_yaw=body['yaw'], traffic_mode='head_on_retreat')
                continue
            target = lease['targets'][bot_id]
            try:
                pose_clear = body.get('pose_clear')
                clear = bool(direction_clear(target)) and (
                    pose_clear is None or bool(pose_clear(target)))
            except Exception:
                clear = False
            if not clear:
                lease.setdefault('blocked', set()).add(bot_id)
                # Do not swing into a blocked passage during the finite
                # yield lease. Its deadline above permits checked backing;
                # the second deadline returns ordinary route/recovery control.
                result.update(throttle=0.0, turn=0.0, target_yaw=body['yaw'],
                              brake=True,
                              traffic_mode='head_on_blocked')
                self._held[bot_id] = now
                continue
            # One peer's clear departure does not prove that the other hull's
            # swing is clear. Keep this pair's original deadline until its
            # footprints separate; either call order must permit recovery.
            delta = (target - body['yaw'] + math.pi) % (2.0 * math.pi) - math.pi
            result.update(turn=max(-1.0, min(1.0, delta / 0.58)),
                          target_yaw=target, traffic_mode='head_on')
        return result
