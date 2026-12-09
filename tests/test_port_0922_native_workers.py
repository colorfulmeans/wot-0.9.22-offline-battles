"""Main-thread ownership and lifecycle of background navigation and spotting."""
from pathlib import Path
import sys
import threading
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src' / 'res' / 'scripts' / 'client'))
from gui.mods.offline_lan_0922 import native_math, native_navigation, native_visibility
from gui.mods.offline_lan_0922.ai.navigation import TerrainGrid, TerrainNavigator
from gui.mods.offline_lan_0922.foliage import FoliageMap


def graph():
    directions = ((-1, -1), (0, -1), (1, -1), (-1, 0),
                  (1, 0), (-1, 1), (0, 1), (1, 1))
    return dict(format='offline-lan-0922-navgraph', version=2,
                origin=(0., 0.), cell_size=4., width=5, height=3,
                heights_mm=(0,) * 15, hazards=(0,) * 15,
                links=tuple(sum(1 << index for index, (dx, dz) in enumerate(directions)
                                if 0 <= x + dx < 5 and 0 <= z + dz < 3)
                            for z in range(3) for x in range(5)),
                bounds=(0., 0., 16., 8.))


class Backend:
    def __init__(self):
        self.completed = []
        self.queries = []
        self.answers = []
        self.cancelled = []
        self.closed = []
        self.maps = []

    def nav_open(self, value):
        self.maps.append(value)
        return len(self.maps)

    def nav_submit(self, *args):
        return True

    def nav_poll(self, context):
        completed, self.completed = self.completed, []
        queries, self.queries = self.queries, []
        return completed, queries, (0, 0, 0, 0, 0, 2)

    def nav_answer(self, context, values):
        self.answers.extend(values)

    def nav_cancel(self, context, values):
        self.cancelled.extend(values)

    def nav_close(self, context):
        self.closed.append(context)

    def vis_open(self, value):
        self.maps.append(value)
        return len(self.maps)

    def vis_update(self, *args):
        return True

    def vis_close(self, context):
        self.closed.append(context)


class NavigationOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.backend = Backend()
        self.grid = TerrainGrid(lambda x, z, y: 0., baked_graph=graph())
        self.owner = native_navigation.NativeNavigation(self.grid, self.backend)
        self.addCleanup(self.owner.close)

    def submit(self):
        return self.owner.submit((0., 0., 0.), (16., 0., 8.), 1., 128, False)

    def test_job_events_cover_submission_query_service_completion_and_cancel(self):
        with mock.patch.object(native_navigation, 'write_json_record') as write:
            job = self.submit()
            self.backend.queries = [(1,job.job_id,(0.,0.,0.),(4.,0.,0.))]
            self.owner.advance(1.2,384)
            self.assertEqual(1,job.progress['query_received'])
            self.assertEqual(1,job.progress['query_answered'])
            self.backend.completed = [(job.job_id,'done',((0.,0.,0.),),0,23,.01)]
            self.owner.advance(1.4,384)
            event = write.call_args.args[1]
            self.assertEqual('completed',event['phase'])
            self.assertEqual(23,event['expanded'])
            self.assertEqual(1,event['query_answered'])
            cancelled = self.submit()
            self.owner.cancel([cancelled])
            event = write.call_args.args[1]
            self.assertEqual('cancelled',event['phase'])
            self.assertIsNone(event['expanded'])
            last = self.submit()
            self.owner.close()
            self.assertEqual('closed',write.call_args.args[1]['phase'])
            self.assertEqual(last.job_id,write.call_args.args[1]['job_id'])

    def test_corridor_oracle_known_results_share_cache_and_preserve_guards(self):
        start, end = (0., 0., 0.), (4., 0., 0.)
        for status in (0, 1):
            with self.subTest(status=status):
                self.grid._native_review_cache.clear()
                oracle = mock.Mock(last_receipt={})
                oracle.run.return_value = (status, 10, 4)
                self.grid.native_query_oracle = oracle
                with mock.patch.object(self.grid, 'ground_probe',
                                       side_effect=AssertionError('Python replay')):
                    self.assertEqual(self.grid._native_segment_clear(start, end), bool(status))
                    self.assertEqual(self.grid._native_segment_clear(start, end), bool(status))
                    self.assertFalse(self.grid._native_segment_clear(start, (49., 0., 0.)))
                oracle.run.assert_called_once_with(start, end, 4.,
                    self.grid.max_grade_up, self.grid.max_grade_down)

    def test_corridor_unknown_retries_next_frame_without_caching_blocker(self):
        start, end = (0., 0., 0.), (4., 0., 0.)
        oracle = mock.Mock(last_receipt={})
        oracle.run.side_effect = [(-1, 2, 0), (1, 10, 4)]
        self.grid.native_query_oracle = oracle
        self.grid._native_review_pending = set()
        self.assertFalse(self.grid._native_segment_clear(start, end))
        self.assertFalse(self.grid._native_segment_clear(start, end))
        self.assertEqual(oracle.run.call_count, 1)
        self.assertEqual(self.grid._native_review_cache, {})
        self.grid._native_review_pending = set()
        self.assertTrue(self.grid._native_segment_clear(start, end))
        self.assertEqual(oracle.run.call_count, 2)

    def test_corridor_unsupported_before_dispatch_defers_without_replay(self):
        start, end = (0., 0., 0.), (4., 0., 0.)
        oracle = mock.Mock(last_receipt={})
        oracle.run.return_value = None
        self.grid.native_query_oracle = oracle
        self.grid._native_review_pending = set()
        self.grid.ground_probe = mock.Mock(side_effect=AssertionError('Python replay'))
        self.grid.obstacle_probe = mock.Mock(side_effect=AssertionError('Python replay'))
        self.assertFalse(self.grid._native_segment_clear(start, end))
        self.assertTrue(self.grid._proof_deferred)
        self.assertEqual(self.grid._native_review_pending, {(start, end)})
        self.assertEqual(self.grid._native_review_cache, {})
        self.assertEqual('oracle_unknown', self.grid._native_review_receipt['reason'])

    def test_corridor_dispatch_exception_never_replays_committed_queries(self):
        effects = []
        def dispatch(*unused):
            effects.append('engine query')
            raise RuntimeError('failure after dispatch')
        oracle = mock.Mock(last_receipt={})
        oracle.run.side_effect = dispatch
        self.grid.native_query_oracle = oracle
        self.grid._native_review_pending = set()
        with mock.patch.object(self.grid, 'ground_probe',
                               side_effect=AssertionError('Python replay')):
            self.assertFalse(self.grid._native_segment_clear((0., 0., 0.), (4., 0., 0.)))
            self.assertFalse(self.grid._native_segment_clear((0., 0., 0.), (4., 0., 0.)))
        self.assertEqual(effects, ['engine query'])
        self.assertEqual(self.grid._native_review_cache, {})

    def test_queries_are_fair_bounded_and_engine_failure_is_answered(self):
        first, second = self.submit(), self.submit()
        self.backend.queries = [
            (1, first.job_id, (0., 0., 0.), (4., 0., 0.)),
            (2, first.job_id, (4., 0., 0.), (8., 0., 0.)),
            (3, second.job_id, (0., 0., 4.), (4., 0., 4.))]
        threads = []
        def probe(start, end):
            threads.append(threading.get_ident())
            if start[2] == 4.:
                raise RuntimeError('unavailable engine column')
            return True
        self.grid._native_segment_clear = probe
        self.owner.advance(1.2, 2)
        self.assertEqual(self.backend.answers, [(1, True), (3, False)])
        self.assertEqual(threads, [threading.get_ident()] * 2)
        self.owner.advance(1.4, 2)
        self.assertEqual(self.backend.answers[-1], (2, True))

    def test_proved_blocker_answers_false_instead_of_waiting_for_streaming(self):
        job = self.submit()
        start, end = (0., 0., 0.), (4., 0., 0.)
        oracle = mock.Mock(last_receipt={})
        oracle.run.return_value = (0, 1, 1)
        self.grid.native_query_oracle = oracle
        self.grid._native_review_pending = set()
        self.backend.queries = [(1, job.job_id, start, end)]
        self.owner.advance(1.2, 384)
        self.assertEqual(self.backend.answers, [(1, False)])
        self.assertEqual(self.owner.queries, {})
        self.assertEqual(self.grid._native_review_pending, set())
        self.assertEqual(list(self.grid._native_review_cache.values()), [False])

    def test_unknown_receipt_waits_for_ready_without_answering_false(self):
        job = self.submit()
        start, end = (0., 0., 0.), (4., 0., 0.)
        oracle = mock.Mock(last_receipt={})
        oracle.run.side_effect = [(-1, 1, 0), (1, 10, 4)]
        self.grid.native_query_oracle = oracle
        self.backend.queries = [(1, job.job_id, start, end)]
        self.grid._native_review_pending = set()
        self.owner.advance(1.2, 384)
        self.assertEqual(oracle.run.call_count, 1)
        self.assertEqual(self.backend.answers, [])
        self.assertEqual(self.grid._native_review_cache, {})
        self.assertFalse(job.done)
        self.grid._native_review_pending = set()
        self.owner.advance(1.4, 384)
        self.assertEqual(oracle.run.call_count, 2)
        self.assertEqual(self.backend.answers, [(1, True)])
        self.assertEqual(self.owner.total_queries, 1)
        self.assertEqual(self.owner.query_order, native_navigation.deque())

    def test_unknown_jobs_do_not_starve_ready_jobs_or_spin_same_callback(self):
        first, second = self.submit(), self.submit()
        unknown = ((0., 0., 0.), (4., 0., 0.))
        clear = ((0., 0., 4.), (4., 0., 4.))
        oracle = mock.Mock(last_receipt={})
        oracle.run.side_effect = [(-1, 1, 0), (1, 10, 4)]
        self.grid.native_query_oracle = oracle
        self.grid._native_review_pending = set()
        self.backend.queries = [(1, first.job_id) + unknown,
                                (2, first.job_id) + unknown,
                                (3, second.job_id) + clear]
        self.owner.advance(1.2, 384)
        self.assertEqual(oracle.run.call_count, 2)
        self.assertEqual(self.backend.answers, [(3, True)])
        self.assertEqual(len(self.owner.queries[first.job_id]), 2)
        self.assertNotIn(second.job_id, self.owner.queries)
        self.owner.cancel((first,))
        self.grid._native_review_pending = set()
        self.owner.advance(1.4, 384)
        self.assertEqual(oracle.run.call_count, 2)
        self.assertEqual(self.backend.answers, [(3, True)])
        self.assertEqual(first.status, 'cancelled')

    def test_cancel_discards_pending_query_and_late_result(self):
        job = self.submit()
        self.owner.cancel((job,))
        self.backend.queries = [(1, job.job_id, (0., 0., 0.), (4., 0., 0.))]
        self.backend.completed = [(job.job_id, 'done', ((0., 0., 0.),), 0, 1, .001)]
        self.owner.advance(2., 10)
        self.assertEqual(job.status, 'cancelled')
        self.assertEqual(job.result, ())
        self.assertEqual(self.backend.answers, [])

    def test_close_is_idempotent_and_does_not_step_python_search(self):
        job = self.submit()
        self.assertFalse(job.step(10000))
        self.owner.close()
        self.owner.close()
        self.assertTrue(job.done)
        self.assertEqual(job.status, 'cancelled')
        self.assertEqual(self.backend.closed, [1])

    def test_pending_native_receipt_is_tracked_then_completes(self):
        with mock.patch.object(native_math, '_backend', self.backend):
            navigator = TerrainNavigator(lambda *unused: 0., baked_graph=graph())
        self.addCleanup(navigator.close)
        start, goal = (0., 0., 0.), (16., 0., 8.)
        job = navigator._native_navigation.submit(start, goal, 1., 128, False)
        key = navigator._cache_key(('route_join', 11, 'report-172113'), goal)
        navigator.searches[key] = job
        navigator.search_times[key] = 1.
        state = navigator.bot_states[11] = {}
        self.assertIsNone(navigator._pending_search_target(
            11, start, goal, state, key))
        self.assertIs(job, state['pending_search'])
        self.assertFalse(job.done)
        self.assertEqual((), job.proved_prefix(navigator.grid))
        self.assertEqual(start, job.progress['start'])
        self.assertEqual(goal, job.progress['goal'])
        self.assertEqual(0, job.steps)
        self.assertFalse(job.step(1000))
        self.backend.completed = [(job.job_id, 'done', (start, goal), 0, 9, .001)]
        navigator._native_navigation.advance(1.1, 0)
        self.assertTrue(job.done)
        self.assertEqual(9, job.steps)
        navigator._finish_search(key, job, 1.1)
        self.assertEqual((start, goal), navigator.paths[key])
        self.assertNotIn(key, navigator.searches)
        self.assertNotIn('pending_search', state)

    def test_public_next_target_keeps_pending_native_job_then_uses_completion(self):
        with mock.patch.object(native_math, '_backend', self.backend):
            navigator = TerrainNavigator(lambda *unused: 0., baked_graph=graph())
        self.addCleanup(navigator.close)
        start, goal = (0., 0., 0.), (16., 0., 8.)
        request = ('route_join', 11, 'report-172113')
        with mock.patch.object(navigator.grid, 'dry_segment_clear', return_value=False), \
                mock.patch.object(navigator.grid, 'safe_local_target', return_value=None):
            navigator.begin_frame(0.)
            try:
                self.assertEqual(start, navigator.next_target(11, start, goal, request, 1.))
            finally:
                navigator.end_frame()
        key = navigator._cache_key(request, goal)
        job = navigator.searches[key]
        self.assertIsInstance(job, native_navigation.NativeSearch)
        self.assertEqual('pending', navigator.bot_states[11]['navigation_status'])
        self.backend.completed = [(job.job_id, 'done', (start, goal), 0, 9, .001)]
        navigator.begin_frame(.1)
        try:
            self.assertEqual(goal, navigator.next_target(11, start, goal, request, 1.1))
        finally:
            navigator.end_frame()
        self.assertNotIn(key, navigator.searches)
        self.assertTrue(job.done)

    def test_wreck_invalidates_completion_before_driver_can_receive_it(self):
        with mock.patch.object(native_math, '_backend', self.backend):
            navigator = TerrainNavigator(lambda x, z, y: 0., baked_graph=graph())
        self.addCleanup(navigator.close)
        path = ((0., 0., 0.), (16., 0., 0.))
        job = native_navigation.NativeSearch(1, 0, 1.)
        job.done, job.result = True, path
        key = (('route', 'test'), (4, 0))
        navigator.searches[key] = job
        navigator.search_times[key] = 1.
        # Publish the real planning footprint as well as its graph costs.
        navigator.grid.set_static_hulls(((99, 8., 0., 0., 2., 2.),))
        self.assertFalse(navigator._finish_search(key, job, 1.2))
        self.assertNotIn(key, navigator.paths)
        self.assertNotIn(key, navigator.searches)


class VisibilityOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.backend = Backend()
        self.foliage = FoliageMap(dict(instances=(), cells={}))
        self.owner = native_visibility.NativeVisibility(self.backend, self.foliage, True)
        self.addCleanup(self.owner.close)

    def test_close_releases_context_once(self):
        self.owner.close()
        self.owner.close()
        self.assertEqual(self.backend.closed, [1])

    def test_rejected_foliage_update_preserves_changes_for_retry(self):
        self.foliage.native_revision += 1
        self.foliage.native_dirty_cells.add((1, 2))
        self.backend.vis_update = mock.Mock(return_value=False)
        with self.assertRaisesRegex(RuntimeError, 'not accepted'):
            self.owner._sync_foliage()
        self.assertEqual(self.owner.revision, 0)
        self.assertEqual(self.foliage.native_dirty_cells, {(1, 2)})
        self.backend.vis_update.return_value = True
        self.owner._sync_foliage()
        self.assertEqual(self.owner.revision, 1)
        self.assertEqual(self.foliage.native_dirty_cells, set())

    def test_new_foliage_volumes_are_appended_in_index_order(self):
        # A set's iteration order cannot define append order in the native map.
        self.foliage.instances = [(0., 0., 0., 1., 1., 1., .2)] * 3
        self.foliage.native_dirty_instances = [2, 0, 1]
        self.foliage.native_revision += 1
        self.backend.vis_update = mock.Mock(return_value=True)
        self.owner._sync_foliage()
        rows = self.backend.vis_update.call_args.args[1]
        self.assertEqual([row[0] for row in rows], [0, 1, 2])



if __name__ == '__main__':
    unittest.main()
