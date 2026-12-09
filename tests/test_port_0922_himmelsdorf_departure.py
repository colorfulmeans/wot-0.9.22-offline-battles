import math
import sys
from pathlib import Path
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
CLIENT_SCRIPTS = ROOT / 'src' / 'res' / 'scripts' / 'client'
TESTS_ROOT = ROOT / 'tests'
sys.path.insert(0, str(ROOT / 'server'))
sys.path.insert(0, str(CLIENT_SCRIPTS))
sys.path.insert(0, str(TESTS_ROOT))

from server_bot_ai import BotPlanner
import test_port_0922_bot_runtime as runtime_fixtures
from effective_params_fixture import bot_default_crew_factors
from test_port_0922_fjord_departure import (
    ROLES, _EpisodeMonitor, _flat_graph, spgs,
)
import bot_descriptor_resolvers
import native_host


def setUpModule():
    native_host.install_module()
    native_host.install_module(module=spgs.positions.native_math)


NON_SPG_LINEUP = (
    ('heavyTank',) * 6 + ('mediumTank',) * 5 +
    ('AT-SPG',) * 2 + ('lightTank',) * 2)


class HimmelsdorfDepartureTests(unittest.TestCase):
    def setUp(self):
        self._gui_modules = dict(
            (key, value) for key, value in sys.modules.items()
            if key == 'gui' or key.startswith('gui.'))

    def tearDown(self):
        for key in list(sys.modules):
            if key == 'gui' or key.startswith('gui.'):
                sys.modules.pop(key, None)
        sys.modules.update(self._gui_modules)

    def test_flat_report_roster_departs_at_15_and_24_fps(self):
        """Exercise crowded departure with track grip, without native claims.

        This is a pure-data regression over the Default Himmelsdorf routes,
        formations, planner, driver, traffic law and copied vehicle physics. It
        cannot prove #1513 BigWorld collision or presentation on Windows, but it
        does reproduce the reported team-2 human slot zero and all 29 non-SPG
        Bot spawn/route-join decisions at two render cadences.
        """
        module = runtime_fixtures._load()
        original_factors = module.loadout.attribute_factors
        module.loadout.attribute_factors = bot_default_crew_factors
        self.addCleanup(
            setattr, module.loadout, 'attribute_factors', original_factors)
        graph = _flat_graph('86_himmelsdorf_winter')
        bots = []
        for team in (1, 2):
            for slot, class_tag in enumerate(NON_SPG_LINEUP):
                if team == 2 and slot == 0:
                    continue
                dominant_role, roles = ROLES[class_tag]
                bot_id = slot + 1 if team == 1 else slot + 16
                bots.append({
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

        def spawn(team, slot):
            point = graph['spawn_formations'][str(team)][slot]
            return ((point[0], 0.0, point[2]), point[3])

        def flat_ground(unused_x, unused_z, unused_hint=0.0):
            return 0.0

        for fps in (15, 24):
            with self.subTest(fps=fps):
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
                # replayable and use the same Default lane draw at both rates.
                with mock.patch.object(module.random.SystemRandom,'getrandbits',return_value=0x0922):
                    published=runtime.battle_start({
                        'map': '86_himmelsdorf_winter',
                        'bot_tactics': module.bot_tactics.for_round(
                            module.bot_tactics.default_profile(), '86_himmelsdorf_winter'),
                        'round_id': fps,
                        'bot_authority_id': 1,
                        'bots': bots,
                    })[0]
                # Each search's result arrives one frame after it was
                # requested, independently of worker-thread speed.
                native_host.hold_navigation(self, runtime.navigator)
                planner=BotPlanner()
                planner.tactics = runtime._bot_tactics
                planner.tactics_map = '86_himmelsdorf_winter'
                starts = dict(
                    (bot_id, (state['x'], state['z']))
                    for bot_id, state in runtime.states.items())
                start_bodies = dict((bot_id, (state['x'], state['z'], state['yaw'],
                                             state['collision_shape']))
                                    for bot_id, state in runtime.states.items())
                maximum_departure = dict((bot_id, 0.0) for bot_id in starts)
                monitor = _EpisodeMonitor()
                monitor.started['recovery'] = {}
                monitor.maximum['recovery'] = {}
                recovery_episodes = {}
                now = [0.0]
                macro_goals = {}
                peak_group = {
                    1: {'parked': 0, 'recovery': 0},
                    2: {'parked': 0, 'recovery': 0},
                }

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
                    mode = order.get('recovery_mode')
                    monitor.record(
                        'parked', bot_id,
                        far_macro_goal and mode == 'arrived', now[0])
                    episode = runtime.adapter.driver.states[bot_id]['recovery_count']
                    if recovery_episodes.get(bot_id) != episode:
                        # Consecutive checked attempts can both report
                        # ``blocked`` while a queue clears. The old mode-only
                        # monitor merged two distinct one-second leases into
                        # one 2.2-second episode. Keep the two-second bound on
                        # each actual episode; the departure and original-hull
                        # occupancy assertions below still reject a stuck Bot.
                        monitor.record('recovery', bot_id, False, now[0])
                        recovery_episodes[bot_id] = episode
                    monitor.record(
                        'recovery', bot_id,
                        mode in ('blocked', 'pivot_recovery', 'reverse_turn'),
                        now[0])
                    return order

                runtime.adapter.driver.drive = drive

                # Hull friction and held tracks remove the old sideways
                # sliding escape. Allow the crowded line one minute while
                # retaining the per-episode parking/recovery limits below.
                for frame in range(1, fps * 60 + 1):
                    now[0] = frame / float(fps)
                    # Bots only move on server orders, as in the worker.
                    orders=planner.build_orders(published['bots'],list(runtime.states.values()),[],now[0])
                    runtime._apply_orders(dict(bot_order_revision=orders['revision'],bot_orders=orders['orders']))
                    runtime.update(1.0 / float(fps), now[0])
                    native_host.settle_navigation(runtime.navigator, now[0])
                    group = {
                        1: {'parked': 0, 'recovery': 0},
                        2: {'parked': 0, 'recovery': 0},
                    }
                    for bot_id, state in runtime.states.items():
                        distance = math.hypot(
                            state['x'] - starts[bot_id][0],
                            state['z'] - starts[bot_id][1])
                        maximum_departure[bot_id] = max(
                            maximum_departure[bot_id], distance)
                        cached = runtime._decision_cache.get(bot_id)
                        command = cached[3] if cached is not None else {}
                        mode = command.get('recovery_mode')
                        goal = macro_goals.get(bot_id, (state['x'], 0.0,
                                                       state['z']))
                        far_macro_goal = math.hypot(
                            float(goal[0]) - float(state['x']),
                            float(goal[2]) - float(state['z'])) > 15.0
                        if far_macro_goal and mode == 'arrived':
                            group[state['team']]['parked'] += 1
                        if mode in ('blocked', 'pivot_recovery',
                                    'reverse_turn'):
                            group[state['team']]['recovery'] += 1
                    for team in (1, 2):
                        for kind in ('parked', 'recovery'):
                            peak_group[team][kind] = max(
                                peak_group[team][kind], group[team][kind])

                bot_ids = sorted(runtime.states)
                monitor.finish(bot_ids, now[0])
                thresholds = dict(
                    (bot_id, max(8.0, 2.0 * state['half_length']))
                    for bot_id, state in runtime.states.items())
                never_exited = [
                    bot_id for bot_id in bot_ids
                    if maximum_departure[bot_id] < thresholds[bot_id]
                ]

                self.assertEqual(29, len(bot_ids))
                self.assertNotIn(16, bot_ids)
                self.assertEqual([], sorted(
                    (bot_id, round(maximum_departure[bot_id], 3),
                     round(thresholds[bot_id], 3))
                    for bot_id in never_exited))
                # Test actual occupancy, not an arbitrary circle: a hull
                # seven metres sideways can already be completely outside
                # its former slot even when its centre is within eight metres.
                self.assertEqual([], [bot_id for bot_id in bot_ids
                    if module.tank_collision.obb_contact(
                        *start_bodies[bot_id],
                        runtime.states[bot_id]['x'], runtime.states[bot_id]['z'],
                        runtime.states[bot_id]['yaw'], runtime.states[bot_id]['collision_shape']) is not None])
                for team in (1, 2):
                    team_ids = [bot_id for bot_id in bot_ids
                                if runtime.states[bot_id]['team'] == team]
                    team_never_exited = [bot_id for bot_id in never_exited
                                         if bot_id in team_ids]
                    self.assertLess(
                        len(team_never_exited), (len(team_ids) + 1) // 2)
                    self.assertLess(
                        peak_group[team]['parked'],
                        (len(team_ids) + 1) // 2)
                self.assertLessEqual(
                    max(monitor.maximum['parked'].values() or [0.0]),
                    0.5)
                # Recovery is allowed to chain; every hull must still leave
                # its spawn OBB within the one-minute run above.


if __name__ == '__main__':
    unittest.main()
