import copy
import json
import math
from pathlib import Path
import sys
import unittest
from unittest import mock

import test_port_0922_bot_runtime as runtime_fixtures
from effective_params_fixture import bot_default_crew_factors
from server_bot_ai import BotPlanner
import bot_descriptor_resolvers
import test_port_0922_spg_initial_positions as spgs
import native_host


ROOT = Path(__file__).resolve().parents[1]
PORT_ROOT = ROOT


def setUpModule():
    native_host.install_module()
    native_host.install_module(module=spgs.positions.native_math)


ROLES = {
    'heavyTank': ('brawler', {
        'brawler': .95, 'support': .45, 'flanker': .1,
        'sniper': .1, 'scout': 0.0, 'artillery': 0.0,
    }),
    'mediumTank': ('support', {
        'brawler': .4, 'support': .8, 'flanker': .7,
        'sniper': .45, 'scout': .35, 'artillery': 0.0,
    }),
    'AT-SPG': ('sniper', {
        'brawler': .2, 'support': .7, 'flanker': .1,
        'sniper': .95, 'scout': 0.0, 'artillery': 0.0,
    }),
    'lightTank': ('scout', {
        'brawler': .1, 'support': .4, 'flanker': .85,
        'sniper': .3, 'scout': 1.0, 'artillery': 0.0,
    }),
    'SPG': ('artillery', {
        'brawler': 0.0, 'support': .2, 'flanker': 0.0,
        'sniper': .2, 'scout': 0.0, 'artillery': 1.0,
    }),
}
LINEUP = (
    ('heavyTank',) * 6 + ('mediumTank',) * 4 +
    ('AT-SPG',) * 2 + ('lightTank',) + ('SPG',) * 2)


def _flat_graph(map_name):
    path = PORT_ROOT / 'navgraphs' / ('%s.json' % map_name)
    graph = copy.deepcopy(json.loads(path.read_text()))
    # Keep the production x/z topology, hazards, routes and formations. The
    # baked graph samples terrain on a four-metre grid, so feeding its nearest
    # height directly to copied per-frame physics creates false 0.6m ledges.
    # Flatten only height for this traffic/navigation isolation fixture.
    graph['heights_mm'] = [
        0 if value is not None else None
        for value in graph['heights_mm']
    ]
    return graph


def _bots():
    result = []
    for team in (1, 2):
        for slot, class_tag in enumerate(LINEUP):
            if team == 1 and slot == 0:
                continue
            dominant_role, roles = ROLES[class_tag]
            bot_id = slot + 1 if team == 1 else slot + 16
            result.append({
                'id': bot_id,
                'team': team,
                'slot': slot,
                'name': '%s%d' % (class_tag, bot_id),
                'vehicle': bot_descriptor_resolvers.CLASS_VEHICLES[class_tag],
                'profile': {
                    'class_tag': class_tag,
                    'dominant_role': dominant_role,
                    'roles': dict(roles),
                    'shells': [],
                    'vehicle_name': 'fake',
                    'desired_range': 200,
                    'fire_range': 500,
                },
            })
    return result


class _EpisodeMonitor(object):
    def __init__(self):
        self.started = {'traffic': {}, 'parked': {}}
        self.maximum = {'traffic': {}, 'parked': {}}

    def record(self, kind, bot_id, active, now):
        started = self.started[kind]
        maximum = self.maximum[kind]
        if active:
            started.setdefault(bot_id, float(now))
            return
        since = started.pop(bot_id, None)
        if since is not None:
            maximum[bot_id] = max(
                maximum.get(bot_id, 0.0), float(now) - since)

    def finish(self, bot_ids, now):
        for kind in self.started:
            for bot_id in bot_ids:
                self.record(kind, bot_id, False, now)


class SpawnDepartureTests(unittest.TestCase):
    def setUp(self):
        self._gui_modules = dict(
            (key, value) for key, value in sys.modules.items()
            if key == 'gui' or key.startswith('gui.'))

    def tearDown(self):
        for key in list(sys.modules):
            if key == 'gui' or key.startswith('gui.'):
                sys.modules.pop(key, None)
        sys.modules.update(self._gui_modules)

    def test_flat_spawn_traffic_departs_at_15_and_24_fps(self):
        module = runtime_fixtures._load()
        original_factors = module.loadout.attribute_factors
        module.loadout.attribute_factors = bot_default_crew_factors
        self.addCleanup(
            setattr, module.loadout, 'attribute_factors', original_factors)
        bots = _bots()

        def spawn(team, slot):
            point = graph['spawn_formations'][str(team)][slot]
            return ((point[0], 0.0, point[2]), point[3])

        def flat_ground(unused_x, unused_z, unused_hint=0.0):
            return 0.0

        for map_name, fps in (
                ('33_fjord', 15), ('33_fjord', 24),
                ('31_airfield', 15), ('31_airfield', 24)):
            graph = _flat_graph(map_name)
            with self.subTest(map_name=map_name, fps=fps):
                runtime_box = {}

                def baked_direction(
                        position, yaw, speed, unused_descriptor,
                        maximum_distance, *unused_args):
                    distance = 20.0 if abs(float(speed)) > 5.0 else 15.0
                    if maximum_distance is not None:
                        distance = min(distance, float(maximum_distance))
                    end = (
                        float(position[0]) + math.sin(float(yaw)) * distance,
                        float(position[1]),
                        float(position[2]) + math.cos(float(yaw)) * distance,
                    )
                    grid = runtime_box['runtime'].navigator.grid
                    # This fixture has a flat native world, not a collision mesh.
                    # Missing/coarse navigation cells are not physical walls.
                    clear = True
                    return {
                        'clear': clear, 'collision': not clear, 'slope': 0.0,
                    }

                def baked_receipt(
                        position, yaw, speed, descriptor, maximum_distance):
                    result = baked_direction(
                        position, yaw, speed, descriptor, maximum_distance)
                    if not result['clear']:
                        return False
                    distance = 15.0
                    if maximum_distance is not None:
                        distance = min(distance, float(maximum_distance))
                    return {
                        'distance': distance, 'half_width': 1.6,
                        'leading': 3.5, 'origin': tuple(position),
                        'yaw': float(yaw),
                        'direction': -1 if float(speed) < 0.0 else 1,
                    }

                runtime = native_host.bot_runtime(self, module.BotRuntime,
                    1,
                    **bot_descriptor_resolvers.resolvers(runtime_fixtures._class_descriptor),
                    direction_probe=baked_direction,
                    world_receipt_probe=baked_receipt,
                    # Native world is flat and empty in this isolation scene.
                    # Supply the current commit/rotation interfaces as well
                    # as planner ranking; the bake is not a native receipt.
                    motion_resolver=lambda *a, **k: 'clear',
                    rotation_resolver=lambda *a, **k: True,
                    # The navigator's native obstacle probe sees the same
                    # empty world. Without one, a hull that has entered an
                    # eroded no-height cell can never prove its way out.
                    obstacle_probe=lambda *unused: False,
                    spawn_resolver=spawn,
                    ground_probe=flat_ground,
                    physics_ground_probe=flat_ground,
                    baked_graph=graph,
                    sees=lambda *unused: False,
                    firing_lane_probe=lambda *unused: False)
                runtime_box['runtime'] = runtime
                # Production chooses fresh entropy; keep the CI traffic scene
                # replayable and use the same lane draw at both frame rates.
                with mock.patch.object(module.random.SystemRandom, 'getrandbits',
                                       return_value=0x0922):
                    runtime.battle_start({
                        'map': map_name,
                        'bot_tactics': module.bot_tactics.default_profile(),
                        'round_id': fps,
                        'bot_authority_id': 1,
                        'bots': bots,
                    })
                # Each search's result arrives one frame after it was
                # requested, independently of worker-thread speed.
                native_host.hold_navigation(self, runtime.navigator)
                starts = dict(
                    (bot_id, (state['x'], state['z']))
                    for bot_id, state in runtime.states.items())
                # The server owns route expiry/skip/switch. A client-only
                # loop cannot exercise the current complete departure law.
                planner = BotPlanner()
                planner.tactics = runtime._bot_tactics
                planner.tactics_map = map_name
                manifest = [runtime._manifest_entry(s) for s in runtime.states.values()]
                monitor = _EpisodeMonitor()
                now = [0.0]
                macro_goals = {}
                parked_diagnostics = {}

                original_navigation = runtime.adapter.navigation_target

                def navigation_target(
                        bot_id, position, goal, strategic, state):
                    macro_goals[int(bot_id)] = tuple(goal)
                    return original_navigation(
                        bot_id, position, goal, strategic, state)

                runtime.adapter.navigation_target = navigation_target
                original_drive = runtime.adapter.driver.drive

                def drive(*args, **kwargs):
                    order = original_drive(*args, **kwargs)
                    bot_id = int(args[0])
                    position = args[2]
                    goal = macro_goals.get(bot_id, position)
                    far_macro_goal = math.hypot(
                        float(goal[0]) - float(position[0]),
                        float(goal[2]) - float(position[2])) > 15.0
                    if far_macro_goal and order.get('recovery_mode') == 'arrived':
                        parked_diagnostics[bot_id] = dict(
                            at=now[0], team=runtime.states[bot_id]['team'],
                            class_tag=runtime.states[bot_id]['profile']['class_tag'],
                            position=position, local_target=args[6], macro_goal=goal,
                            movement_intent=kwargs.get('movement_intent', True),
                            arrival=dict(runtime.adapter.driver.states[bot_id].get('arrival_trace') or {}),
                            alignment=dict(runtime.adapter.driver.states[bot_id].get('alignment_observation') or {}))
                    monitor.record(
                        'parked', bot_id,
                        far_macro_goal and
                        order.get('recovery_mode') == 'arrived',
                        now[0])
                    return order

                runtime.adapter.driver.drive = drive
                original_traffic = runtime._traffic_coordinator.adjust

                def traffic_adjust(bot_id, source, command, neighbours,
                                   clock, direction_clear):
                    adjusted = original_traffic(
                        bot_id, source, command, neighbours, clock,
                        direction_clear)
                    monitor.record(
                        'traffic', bot_id,
                        adjusted.get('traffic_mode') in (
                            'yield', 'head_on_blocked'), now[0])
                    return adjusted

                runtime._traffic_coordinator.adjust = traffic_adjust

                # Keep the one-minute bound for unobstructed departures. A
                # witnessed physical neighbour veto may use existing retries;
                # it still must leave within this finite three-minute scene.
                physically_blocked = set()
                delayed_departures = {}
                non_spg_ids = [bid for bid,st in runtime.states.items()
                    if st['profile']['class_tag'] != 'SPG']
                for frame in range(1, fps * 180 + 1):
                    now[0] = frame / float(fps)
                    if (frame-1) % fps == 0:
                        states = [dict(s,world_pose=True) for s in runtime.states.values()]
                        orders = planner.build_orders(manifest,states,[],now[0])
                        runtime._apply_orders(dict(bot_order_revision=orders['revision'],
                                                   bot_orders=orders['orders']))
                    runtime.update(1.0 / float(fps), now[0])
                    native_host.settle_navigation(runtime.navigator, now[0])
                    for bid in non_spg_ids:
                        st = runtime.states[bid]
                        if any(row.get('reason') == 'friendly_or_wreck_rotation'
                               for row in st.get('_planning_verdicts', ())):
                            physically_blocked.add(bid)
                    if frame >= fps * 60:
                        remaining = [bid for bid in non_spg_ids if math.hypot(
                            runtime.states[bid]['x']-starts[bid][0],
                            runtime.states[bid]['z']-starts[bid][1]) <= 20.0]
                        if frame == fps * 60:
                            self.assertTrue(set(remaining) <= physically_blocked,
                                ('unexplained one-minute stall', remaining,
                                 sorted(physically_blocked)))
                        for bid in list(delayed_departures):
                            if delayed_departures[bid] is None and bid not in remaining:
                                delayed_departures[bid] = now[0]
                        if frame == fps * 60:
                            delayed_departures = dict((bid, None) for bid in remaining)
                        if not remaining:
                            break
                if delayed_departures:
                    print('DEPARTURE PHYSICAL RETRY', map_name, fps,
                          sorted(delayed_departures.items()))

                non_spg_ids = [
                    bot_id for bot_id, state in runtime.states.items()
                    if state['profile']['class_tag'] != 'SPG'
                ]
                monitor.finish(non_spg_ids, now[0])
                distances = dict(
                    (bot_id, math.hypot(
                        state['x'] - starts[bot_id][0],
                        state['z'] - starts[bot_id][1]))
                    for bot_id, state in runtime.states.items()
                    if bot_id in non_spg_ids)

                self.assertEqual(29, len(runtime.states))
                self.assertEqual(25, len(non_spg_ids))
                self.assertEqual([], sorted(
                    (bot_id, round(distance, 3))
                    for bot_id, distance in distances.items()
                    if distance <= 20.0))
                self.assertLessEqual(
                    max(monitor.maximum['traffic'].values() or [0.0]),
                    5.0)
                self.assertLessEqual(
                    max(monitor.maximum['parked'].values() or [0.0]),
                    0.5, dict(episodes=monitor.maximum['parked'], observations=parked_diagnostics))


if __name__ == '__main__':
    unittest.main()
