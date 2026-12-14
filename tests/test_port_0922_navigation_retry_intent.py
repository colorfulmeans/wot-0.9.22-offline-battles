"""Keep one route intent across real native search retries.

These engine-free scenes use real native searches. A test holds their results
to keep a search pending, or settles them at fixed frames. Their walls and
frames are controlled fixtures, not Windows collision or frame-timing
acceptance.
"""
import math
import types
import unittest
from unittest import mock

import native_fake
import native_host
from test_port_0922_navigation import (
    TerrainNavigator, baked_flat_graph, review_all_cells)
from test_port_0922_bot_runtime import _flat_open_graph
from gui.mods.offline_lan_0922 import native_math, native_navigation
from gui.mods.offline_lan_0922.ai.navigation import TerrainGrid


def setUpModule():
    native_host.install_module()


def corridor_oracle(obstacle):
    """The worker's native corridor oracle, seeing the scene's ``obstacle``:
    a deferred refusal is an unknown receipt."""
    def answer(start, end, unused_slope):
        blocked = obstacle(start, end, 2.15)
        if blocked == 'deferred':
            return (-1, 0, 0)
        return (0, 0, 0) if blocked else (1, 0, 0)
    return native_fake.FakeNavigationOracle(answer)


def reviewed_navigator(obstacle, points=((0.0, 0.0, 0.0), (0.0, 0.0, 100.0))):
    """A flat 4 m graph whose every corridor takes the native corridor proof."""
    nav = TerrainNavigator(lambda *unused: 0.0, obstacle,
                           baked_graph=baked_flat_graph(points, cell_size=4.0))
    nav.grid.native_query_oracle = corridor_oracle(obstacle)
    review_all_cells(nav.grid)
    return nav


def far_wall(start, end, unused_width):
    return (start[2] - 50.0) * (end[2] - 50.0) <= 0.0


class RetryOriginTests(unittest.TestCase):
    def retry_target(self, request):
        # The distant wall prevents a direct shortcut; the retried search
        # stays pending while the vehicle's next target is chosen.
        nav = reviewed_navigator(far_wall)
        native_host.hold_navigation(self, nav)
        anchor = (0.0, 0.0, 0.0)
        current = (0.0, 0.0, 20.0)
        goal = (0.0, 0.0, 100.0)
        key = nav._cache_key(request, goal)
        # The vehicle advanced during the previous unsuccessful search.
        # Its same-request failed cache is now old enough for a real retry.
        nav.paths[key] = ()
        nav.path_times[key] = 0.0

        def target(now):
            nav.begin_frame(0.0)
            try:
                return nav.next_target(
                    22, current, goal, request, now, anchor=anchor)
            finally:
                nav.end_frame()

        target(9.0)
        search = nav.searches[key]
        assert not search.done
        return current, anchor, search.progress['start'], target(9.1)

    def test_private_join_retry_does_not_send_vehicle_back_to_spawn(self):
        for kind in ('local', 'route_join', 'join', 'recovery', 'continue'):
            with self.subTest(kind=kind):
                current, unused_anchor, search_start, target = self.retry_target(
                    (kind, 22, 2, 'spawn_join', 1, 0, 0))

                # The retry starts at the hull's real pose, not at the
                # spawn anchor, and the hull keeps advancing meanwhile.
                self.assertGreater(target[2], current[2])
                self.assertEqual(current, search_start)

    def test_shared_route_keeps_its_authored_anchor(self):
        current, anchor, search_start, target = self.retry_target(
            ('route', 2, 'shared_leg', 1))

        # Shared route geometry must not acquire one consuming vehicle's
        # current position when fixing a private spawn-join retry.
        self.assertEqual(anchor, search_start)
        self.assertEqual(current, target)

    def test_pending_private_search_behind_the_hull_is_not_a_return_order(self):
        nav = reviewed_navigator(far_wall)
        native_host.hold_navigation(self, nav)
        goal = (0.0, 0.0, 100.0)
        request = ('route_join', 22, 'moving_hull')
        nav.begin_frame(0.0)
        nav.next_target(22, (0.0, 0.0, 0.0), goal, request, 0.0)
        nav.end_frame()
        search = nav.searches[nav._cache_key(request, goal)]
        current = (0.0, 0.0, 20.0)
        nav.begin_frame(0.0)
        target = nav.next_target(22, current, goal, request, 0.1)
        nav.end_frame()
        self.assertEqual(current, target)
        self.assertIs(search, nav.searches[nav._cache_key(request, goal)])


class RetryProgressTests(unittest.TestCase):
    def test_failed_searches_do_not_renew_a_stationary_route_intent(self):
        def closed_room(start, end, unused_width):
            # A connected interior with no exit: every attempt completes
            # with a genuine failed result after exploring several nodes.
            return any(abs(point[axis]) > 6.0
                       for point in (start, end) for axis in (0, 2))

        nav = reviewed_navigator(closed_room)
        native_host.hold_navigation(self, nav)
        current = (0.0, 0.0, 0.0)
        goal = (0.0, 0.0, 100.0)
        request = ('route_join', 27, 'closed_room')
        issued = set()
        for tick in range(300):
            now = tick * 0.1
            nav.begin_frame(0.0)
            try:
                issued.add(nav.next_target(27, current, goal, request, now))
            finally:
                nav.end_frame()
            # Each search ends one controlled frame after it was requested,
            # between the ordinary eight-second failure cooldowns.
            native_host.settle_navigation(nav, now)

        self.assertGreaterEqual(nav.search_failed, 2)
        self.assertGreater(len(issued), 1)
        self.assertGreaterEqual(nav.bot_states[27]['macro_progress_replans'], 1)

    def test_temporary_history_counts_actual_new_cells_and_allows_retreat(self):
        nav = TerrainNavigator(lambda *unused: 0.0, baked_graph=baked_flat_graph(
            ((0.0, 0.0, -8.0), (4.0, 0.0, 100.0)), cell_size=4.0))
        goal = (0.0, 0.0, 100.0)
        state = {'request_key': ('route_join', 27), 'last_target': goal}
        nav._remember_local_fallback(goal, goal, state)
        for now, z in ((0.0, 0.0), (11.0, -4.0), (22.0, -8.0)):
            nav._observe_macro_progress(27, state, (0.0, 0.0, z), goal, now)
        self.assertFalse(state['temporary_stalled'])
        self.assertEqual(22.0, state['macro_progress_at'])
        nav._observe_macro_progress(27, state, (0.0, 0.0, -4.0), goal, 34.1)
        self.assertTrue(state['temporary_stalled'])
        self.assertTrue(nav._temporary_path_repeats(state,
            ((0.0, 0.0, 0.0), (0.0, 0.0, -8.0))))
        # A real exit may require retracing the visited leg before its new
        # final leg. The temporary suppression is not a forbidden-cell map.
        self.assertFalse(nav._temporary_path_repeats(state,
            ((0.0, 0.0, 0.0), (0.0, 0.0, -8.0), (4.0, 0.0, -8.0))))
        self.assertNotIn(nav.grid.cell_for((4.0, 0.0, -8.0)),
                         state['temporary_visited_cells'])
        nav._observe_macro_progress(27, state, (4.0, 0.0, -8.0), goal, 34.2)
        self.assertFalse(state['temporary_stalled'])

    def test_temporary_history_is_bounded_and_retired_by_complete_path(self):
        nav = TerrainNavigator(lambda *unused: 0.0, baked_graph=baked_flat_graph(
            ((0.0, 0.0, 0.0), (8400.0, 0.0, 0.0)), cell_size=4.0))
        goal = (0.0, 0.0, 10000.0)
        state = {'request_key': ('route_join', 27), 'last_target': goal}
        nav.bot_states[27] = state
        nav._remember_local_fallback(goal, goal, state)
        for step in range(2100):
            nav._observe_macro_progress(
                27, state, (step * 4.0, 0.0, 0.0), goal, step * 0.1)
        self.assertEqual(2048, len(state['temporary_visited_cells']))
        self.assertEqual(2048, len(state['temporary_visited_order']))
        nav._end_pending_episode(27)
        self.assertNotIn('temporary_visited_cells', state)
        self.assertNotIn('local_fallback_episode', state)


class DeferredCachedPathTests(unittest.TestCase):
    def test_active_join_and_actual_connector_unknown_keep_existing_route(self):
        for source in ('active_join', 'actual_connector'):
            with self.subTest(source=source):
                deferred = [False]

                def obstacle(start, end, unused_width, *unused):
                    if deferred[0] and max(start[0], end[0]) >= 8.0:
                        return 'deferred'
                    return False

                nav = TerrainNavigator(lambda *unused: 0.0, obstacle,
                                       baked_graph=_flat_open_graph())
                nav.grid.native_query_oracle = corridor_oracle(obstacle)
                start, goal = (0.0, 0.0, 0.0), (0.0, 0.0, 20.0)
                request = ('route', 2, 'shared_leg')
                nav.grid.review_native_corridor(start, goal)
                nav.begin_frame(0.0)
                self.assertEqual(goal, nav.next_target(27, start, goal, request, 0.0))
                nav.end_frame()
                key = nav._cache_key(request, goal)
                path = nav.paths[key]
                state = nav.bot_states[27]
                current = (8.0, 0.0, 0.0)
                if source == 'active_join':
                    current = start
                    key = nav._cache_key(('join', 27, 'detour'), goal)
                    path = (start, (8.0, 0.0, 8.0), goal)
                    nav.paths[key] = path
                    nav.path_times[key] = 0.0
                    nav.path_hull_revisions[key] = nav.grid.static_hull_revision
                    state.update(path_key=key, index=1, last_target=path[1])
                old_index, old_target = state['index'], state['last_target']
                deferred[0] = True
                nav.grid._native_review_cache.clear()
                nav.begin_frame(0.0)
                self.assertEqual(current, nav.next_target(
                    27, current, goal, request, 0.1))
                nav.end_frame()
                self.assertIs(path, nav.paths[key])
                self.assertEqual(old_index, state['index'])
                self.assertEqual(old_target, state['last_target'])
                self.assertFalse(nav.searches)
                self.assertEqual('pending', state['navigation_status'])
                deferred[0] = False
                nav.begin_frame(0.0)
                self.assertNotEqual(current, nav.next_target(
                    27, current, goal, request, 0.2))
                nav.end_frame()
                self.assertIs(path, nav.paths[key])
                self.assertFalse(nav.searches)


class PlanningInterfaceTests(unittest.TestCase):
    def test_body_type_error_does_not_retry_native_callback(self):
        calls = []
        def broken(a, b, width, policy, evidence):
            calls.append(a)
            raise TypeError('callback body failed')
        nav = TerrainNavigator(lambda *unused: 0.0, broken,
                               baked_graph=baked_flat_graph(
                                   ((0.0, 0.0, 0.0), (0.0, 0.0, 4.0)), cell_size=4.0))
        with self.assertRaisesRegex(TypeError, 'callback body failed'):
            nav.grid._probe_obstacle((0, 0, 0), (0, 0, 4), 2.15)
        self.assertEqual(1, len(calls))

    def test_unsupported_kinetic_policy_is_explicitly_rejected(self):
        nav = TerrainNavigator(lambda *args: 0.0, baked_graph=baked_flat_graph(
            ((0.0, 0.0, 0.0), (0.0, 0.0, 4.0)), cell_size=4.0))
        kinetic = (('stock1513', 10000, 20), 10000, 20)
        for operation in (
                lambda: nav.grid.segment_clear((0, 0, 0), (0, 0, 4), kinetic),
                lambda: nav.next_target(1, (0, 0, 0), (0, 0, 4), ('local', 1), 0, native_capability=kinetic)):
            with self.assertRaisesRegex(ValueError, 'unsupported navigation collision policy'):
                operation()


class UnavailableNavigationTests(unittest.TestCase):
    """A map whose native search context cannot open has no Bot routes."""

    def unavailable_navigator(self, failure):
        reported = []
        with mock.patch.object(native_math, '_report_failure', reported.append):
            if failure == 'context_not_opened':
                native_host.install(self).script('nav_open', lambda *unused: None)
                nav = reviewed_navigator(far_wall)
            elif failure == 'operation_missing':
                with mock.patch.object(native_math, '_backend', types.SimpleNamespace()):
                    nav = reviewed_navigator(far_wall)
            else:
                with mock.patch.object(native_math, '_backend', None):
                    with mock.patch.object(native_math, '_attempted', True):
                        nav = reviewed_navigator(far_wall)
        self.assertEqual(1, len(reported))
        self.assertIsInstance(nav._native_navigation,
                              native_navigation.UnavailableNavigation)
        return nav

    def test_every_search_ends_at_submission_without_a_path(self):
        start, goal = (0.0, 0.0, 0.0), (0.0, 0.0, 100.0)
        request = ('route_join', 22, 'no_routes')
        for failure in ('context_not_opened', 'operation_missing', 'module_missing'):
            with self.subTest(failure=failure):
                nav = self.unavailable_navigator(failure)
                with mock.patch.object(TerrainGrid, 'begin_plan',
                                       side_effect=AssertionError('Python A*')):
                    # The wall at z=50 refuses the direct segment, so this
                    # request needs a search.
                    key, path = nav._path(request, start, goal, 1.0)
                    self.assertEqual((), path)
                    self.assertEqual((), nav.paths[key])
                    self.assertFalse(nav.searches)
                    self.assertEqual((1, 0), (nav.search_failed, nav.search_completed))
                    # The failed result keeps its ordinary eight-second
                    # cooldown; the retry after it ends at once as well.
                    self.assertEqual((), nav._path(request, start, goal, 5.0)[1])
                    self.assertEqual(1, nav.search_failed)
                    self.assertEqual((), nav._path(request, start, goal, 9.1)[1])
                    self.assertEqual((2, 0), (nav.search_failed, nav.search_completed))

    def test_bot_without_routes_drives_direct_segments_and_checked_local_legs(self):
        nav = self.unavailable_navigator('context_not_opened')
        start = (0.0, 0.0, 0.0)
        with mock.patch.object(TerrainGrid, 'begin_plan',
                               side_effect=AssertionError('Python A*')):
            # A clear straight segment needs no search.
            self.assertEqual((0.0, 0.0, 40.0), nav.next_target(
                22, start, (0.0, 0.0, 40.0), ('route', 2, 'near'), 1.0))
            self.assertEqual('safe', nav.bot_states[22]['navigation_status'])
            # Beyond the wall the search fails at once and the Bot gets the
            # checked short leg toward its goal, never a route.
            goal = (0.0, 0.0, 100.0)
            target = nav.next_target(22, start, goal, ('route', 2, 'far'), 2.0)
        state = nav.bot_states[22]
        self.assertEqual('safe', state['navigation_status'])
        self.assertEqual(target, state['local_fallback_target'])
        self.assertLess(math.hypot(goal[0] - target[0], goal[2] - target[2]),
                        math.hypot(goal[0] - start[0], goal[2] - start[2]))
        self.assertTrue(nav.grid.dry_segment_clear(start, target, 2.0))
        self.assertEqual((1, 0), (nav.search_failed, nav.search_completed))
        self.assertFalse(nav.searches)


if __name__ == '__main__':
    unittest.main()
