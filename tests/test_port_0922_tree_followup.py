"""Railside C6 Poplar evidence from the user's Prokhorovka screenshots."""
import copy
import json
import math
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

import test_port_0922_destructibles as fixture
import test_port_0922_battle_runtime as runtime_fixture
from gui.mods.offline_lan_0922 import destructibles_sensor as sensor
from gui.mods.offline_lan_0922.tree_diagnostics import TreeContactDiagnostics
from runtime_bundle_fixture import with_runtime

ROOT = Path(__file__).resolve().parents[1]
Vector = fixture._Vector


class IndexedVector(object):
    """Vector boundary exposing three coordinates, without list slicing."""

    def __init__(self, x, y, z):
        self.values = (x, y, z)

    def __getitem__(self, index):
        if not isinstance(index, int):
            raise TypeError('vector indices must be integers')
        return self.values[index]


class RailSideTreeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.xrange_patch = mock.patch.object(sensor, 'xrange', range, create=True)
        self.xrange_patch.start()
        self.addCleanup(self.xrange_patch.stop)
        sensor.set_catalog(json.loads(
            (ROOT / 'destructibles/05_prohorovka.json').read_text()))
        self.observer = TreeContactDiagnostics()
        self.authority = types.SimpleNamespace(_state={})
        self.point = (94.984, 6.043, 274.026)
        self.wire = (32641, 64)
        self.detail = {'status': 'clear', 'token': None,
                       'requires_commit': False}

    def tearDown(self):
        sensor.set_catalog(None)

    def sample(self, now=1.0, stage='proposal', space=1):
        return self.observer.sample(sensor, self.authority, space,
            self.point, self.point, math.pi, 5.0, 0.04, now,
            self.detail, stage)

    def target(self, payload):
        return next(row for row in payload['trees']
                    if tuple(row['wire']) == self.wire)

    def test_missing_registry_is_visible_even_when_motion_says_clear(self):
        sensor.g_offh_tree_state = {'spaceID': 1, 'chunks': {}}
        before = copy.deepcopy(sensor.g_offh_tree_state)
        with mock.patch.object(sensor, '_get_destr_authority',
                side_effect=AssertionError('diagnostics initialized authority')):
            payload = self.sample()
        row = self.target(payload)
        self.assertFalse(row['chunk_registered'])
        self.assertIsNone(row['registry_position'])
        self.assertEqual('speedtree/05_Prohorovka/Poplar.spt', row['resource'])
        self.assertEqual(self.point, row['authored_position'])
        self.assertEqual(before, sensor.g_offh_tree_state)
        self.assertEqual({}, self.authority._state)
        json.dumps(payload)

    def test_health_rejection_is_separate_from_missing_chunk(self):
        sensor.g_offh_tree_state = {'spaceID': 1, 'chunks': {
            self.wire[0]: {'bins': {}, 'tree_health': {64: 5}}}}
        row = self.target(self.sample())
        self.assertTrue(row['chunk_registered'])
        self.assertEqual(5, row['health'])
        self.assertIsNone(row['registry_position'])
        self.assertFalse(row['authority_destroyed'])

    def test_native_no_body_receipt_is_distinct_from_no_contact(self):
        sensor.g_offh_tree_state = {'spaceID': 1, 'chunks': {},
            'native_committed': {self.wire}, 'canonical_published': set()}
        self.authority._state = {'spaceID': 1, 'chunks': {32641: {
            'keys': {(64, None)}, 'treePresentations': {
                64: {'status': 'pending', 'fallPitch': 0.12}}}}}
        self.detail.update(status='crushed', token=((32641, 64, None),))
        before = copy.deepcopy(self.authority._state)
        row = self.target(self.sample(stage='commit'))
        self.assertTrue(row['authority_destroyed'])
        self.assertTrue(row['native_committed'])
        self.assertFalse(row['canonical_published'])
        self.assertEqual('pending', row['presentation_at_accept'])
        self.assertEqual(0.12, row['fall_pitch'])
        self.assertEqual(before, self.authority._state)
        self.assertIsNone(self.sample(now=2.0, stage='commit'))

    def test_sampling_dedup_does_not_hide_fresh_commit_or_new_space(self):
        self.assertIsNotNone(self.sample())
        self.assertIsNone(self.sample(now=1.1))
        self.assertIsNone(self.sample(now=2.0))
        self.detail.update(status='crushed', token=((32641, 64, None),))
        self.assertIsNotNone(self.sample(now=2.01, stage='commit'))
        self.assertIsNotNone(self.sample(now=0.0, space=2))


class LocalTreeDiagnosticBoundaryTests(unittest.TestCase):
    def test_report_serializes_vector_corners_and_reads_existing_authority(self):
        runtime = runtime_fixture._runtime()
        battle = with_runtime(runtime_fixture.BattleRuntime(), runtime)
        battle._avatar = runtime.bigworld.avatar
        battle._destructibles = types.SimpleNamespace(
            _vehicle_hull_bbox=lambda unused: (
                IndexedVector(-1, 0, -3), IndexedVector(1, 2, 3), object()))
        observer = mock.Mock(return_value={'status': 'pending'})
        battle._local_tree_diagnostics = types.SimpleNamespace(sample=observer)
        with mock.patch.dict(sys.modules, {
                'gui.mods.offline_lan_0922.destructibles_authority':
                fixture.destructibles_authority}), \
                mock.patch.object(sys.stdout, 'write') as write:
            battle._report_local_tree_motion((95, 6, 275), (95, 6, 274),
                math.pi, 5, .1, 1, {'status': 'pending'}, descriptor=object(),
                start_yaw=math.pi)
        line = write.call_args[0][0]
        payload = json.loads(line.split('LOCAL TREE ', 1)[1])
        self.assertEqual([[-1., 0., -3.], [1., 2., 3.]], payload['hull_bbox'])
        self.assertEqual(['IndexedVector', 'IndexedVector'], payload['hull_corner_types'])
        self.assertEqual(math.pi, payload['start_yaw'])
        self.assertIs(fixture.destructibles_authority, observer.call_args[0][1])

    def test_raw_pending_verdict_is_logged_without_blocking_visible_motion(self):
        runtime = runtime_fixture._runtime()
        battle = with_runtime(runtime_fixture.BattleRuntime(), runtime)
        battle._avatar = runtime.bigworld.avatar
        battle._destructibles = types.SimpleNamespace(
            _tree_motion_proposal=lambda *args, **kwargs: {
                'status': 'pending', 'token': None, 'requires_commit': False})
        capture = mock.Mock()
        battle._report_local_tree_motion = capture
        result = battle._tree_motion_proposal(
            (95, 6, 275), 0, (95, 6, 274), 0, 5,
            runtime_fixture._Descriptor(), 1, .1)
        self.assertEqual('clear', result['status'])
        self.assertEqual('pending', capture.call_args[0][-1]['status'])

    def test_observer_failure_does_not_change_a_tree_contact(self):
        runtime = runtime_fixture._runtime()
        battle = with_runtime(runtime_fixture.BattleRuntime(), runtime)
        battle._avatar = runtime.bigworld.avatar
        token = ((32641, 64, None),)
        battle._destructibles = types.SimpleNamespace(
            _tree_motion_proposal=lambda *args, **kwargs: {
                'status': 'crushed', 'token': token, 'requires_commit': True})
        battle._local_tree_diagnostics = types.SimpleNamespace(
            sample=mock.Mock(side_effect=OSError('closed output')))
        result = battle._tree_motion_proposal(
            (95, 6, 275), 0, (95, 6, 274), 0, 5,
            runtime_fixture._Descriptor(), 1, .1)
        self.assertEqual('crushed', result['status'])
        self.assertEqual(token, result['token'])


if __name__ == '__main__':
    unittest.main()
