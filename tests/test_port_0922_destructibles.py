from pathlib import Path
import io
import json
import math
import sys
import types
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
CLIENT_SCRIPTS = ROOT / 'src' / 'res' / 'scripts' / 'client'
sys.path.insert(0, str(CLIENT_SCRIPTS))


_bigworld_stub = types.ModuleType('BigWorld')
_math_stub = types.ModuleType('Math')
_math_stub.Vector3 = lambda value: value
with mock.patch.dict(
        sys.modules, {'BigWorld': _bigworld_stub, 'Math': _math_stub}):
    from gui.mods.offline_lan_0922 import destructibles_authority

from gui.mods.offline_lan_0922 import destructibles_compat
from gui.mods.offline_lan_0922 import destructibles_sensor
from gui.mods.offline_lan_0922 import native_destructibles
from runtime_bundle_fixture import with_runtime
import native_fake
import native_host


# Cases whose index or geometry answers came from the deleted Python scans
# now run against the extension in tools/native_destructible_contracts.py.
def setUpModule():
    native_host.install_module()


class _Vector(object):
    def __init__(self, x=0.0, y=0.0, z=0.0):
        if not isinstance(x, (int, float)):
            x, y, z = x
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, other):
        return _Vector(self.x + other.x, self.y + other.y,
                       self.z + other.z)

    def __sub__(self, other):
        return _Vector(self.x - other.x, self.y - other.y,
                       self.z - other.z)

    @property
    def length(self):
        return (self.x * self.x + self.y * self.y +
                self.z * self.z) ** 0.5

    def normalise(self):
        length = self.length
        if length:
            self.x /= length
            self.y /= length
            self.z /= length

    def scale(self, value):
        return _Vector(self.x * value, self.y * value, self.z * value)


def _mat_info_1513(collided=False, point=None, normal=None, mat_kind=0,
                   filename='', chunk_id=0, item_index=0):
    """Build the exact native #1513 seven-item material payload."""
    return (bool(collided), point or _Vector(), normal or _Vector(),
            int(mat_kind), filename, int(item_index), int(chunk_id))


def _catalog(resources, instances=None, ambiguous_instances=None):
    catalog = {
        'format': 'offline-lan-0922-destructible-catalog',
        'version': 1,
        'game_version': '0.9.22',
        'map': '06_ensk',
        'locator_quantization': 1000,
        'resources': resources,
    }
    if instances is not None:
        catalog['version'] = 4
        catalog['instances'] = instances
        catalog['ambiguous_instances'] = ambiguous_instances or []
    return catalog


class _ItemMatrix(object):
    def __init__(self, translation=None, yaw=0.0, scale=1.0):
        import math
        self.translation = translation or _Vector()
        self._cos = math.cos(yaw)
        self._sin = math.sin(yaw)
        self._scale = float(scale)

    def applyVector(self, point):
        return _Vector(
            (point.x * self._cos + point.z * self._sin) * self._scale,
            point.y * self._scale,
            (-point.x * self._sin + point.z * self._cos) * self._scale)

    def applyPoint(self, point):
        return self.translation + self.applyVector(point)


class _CatalogSignatureMatrix(object):
    """Reproduce one quantized catalog transform without approximating it."""

    def __init__(self, signature):
        self.signature = tuple(signature)
        self.translation = _Vector(*(
            value / 1000.0 for value in self.signature[:3]))

    def applyVector(self, point):
        values = (point.x, point.y, point.z)
        return _Vector(*[
            sum(self.signature[3 + axis * 3 + row] * value
                for axis, value in enumerate(values)) / 1000.0
            for row in range(3)])

    def applyPoint(self, point):
        return self.translation + self.applyVector(point)


class _Strict1513Component(object):
    """Attribute-only stand-in for #1513's ``NoLegacyStuff`` mixin."""

    def __init__(self, **values):
        self.__dict__.update(values)

    def _forbidden(self, *unused_args, **unused_kwargs):
        raise AssertionError('Operation is not allowed')

    get = _forbidden
    __contains__ = _forbidden
    __getitem__ = _forbidden
    __iter__ = _forbidden
    items = _forbidden
    keys = _forbidden
    values = _forbidden


class _Manager(object):
    def __init__(self):
        self.space_id = None
        self._DestructiblesManager__loadedChunkIDs = {}
        self._DestructiblesManager__destructiblesWaitDestroy = {}
        self.orders = []
        self.attempts = []
        self.fail = False
        self.controller = None

    def getSpaceID(self):
        return self.space_id

    def startSpace(self, space_id):
        self.space_id = space_id

    def set_chunk_count(self, chunk_id, count):
        self._DestructiblesManager__loadedChunkIDs[int(chunk_id)] = int(count)

    def isChunkLoaded(self, chunk_id):
        return chunk_id in self._DestructiblesManager__loadedChunkIDs

    def onChunkLoad(self, chunk_id, count):
        self._DestructiblesManager__loadedChunkIDs[chunk_id] = count

    def getController(self, unused_chunk_id):
        return self.controller

    def orderDestructibleDestroy(self, *args):
        self.attempts.append(args)
        if self.fail:
            raise RuntimeError('native destroy failed')
        self.orders.append(args)


def _authority_environment(manager):
    area = types.ModuleType('AreaDestructibles')
    area.g_destructiblesManager = manager
    area._DAMAGE_TYPE_TREE = 1
    area._DAMAGE_TYPE_COLUMN = 2
    area._DAMAGE_TYPE_FRAGILE = 3
    area._DAMAGE_TYPE_MODULE = 4
    area.DESTR_TYPE_TREE = 1
    area.g_destructiblesAnimator = types.SimpleNamespace(
        _DestructiblesAnimator__bodies=[],
        _DestructiblesAnimator__isUpdating=False,
        _DestructiblesAnimator__updateCallbackID=None,
        _DestructiblesAnimator__startUpdate=lambda: None)
    area.g_cache = types.SimpleNamespace(
        getDescByFilename=lambda filename: (
            {'type': 1, 'health': 10} if filename == 'tree' else None))
    area.encodeFragile = lambda item, shot: (int(item) << 8) | int(bool(shot))
    area.encodeFallenTree = lambda *args: ('tree',) + args
    area.encodeFallenColumn = lambda *args: ('column',) + args
    area.encodeDestructibleModule = lambda *args: ('module',) + args
    bigworld = types.SimpleNamespace(
        createEntity=lambda *unused: 900,
        wg_getChunkDestrFilenames=lambda unused_space, chunk: (
            ('tree',) * manager._DestructiblesManager__loadedChunkIDs.get(
                int(chunk), 0)),
        wg_getDestructibleEffectCategory=lambda *unused: 1,
        wg_getDestructibleMatrix=lambda *unused: _ItemMatrix(),
        wg_getDestructibleFallPitchConstr=lambda *unused: (None, 0))
    math_module = types.SimpleNamespace(Vector3=_Vector,
                                        Matrix=lambda value: value)
    destructibles_authority.BigWorld = bigworld
    destructibles_authority.Math = math_module
    destructibles_authority.reset()
    return area


class DestructiblesCompatibilityTests(unittest.TestCase):

    def setUp(self):
        destructibles_compat.reset_safe_descriptor_cache()
        # These owner fixtures inject a proved scene contact. Separate scene
        # contract tests exercise absent geometry, wrong wires and off-ray hits.
        def solid_box(space, identity, instance, box, start, end, evidence=None, scene_cache=None):
            interval = destructibles_sensor._segment_world_box_interval(start, end, box, 0.0)
            return None if interval is None else interval[0] * (end-start).length
        patcher = mock.patch.object(destructibles_sensor,
            '_catalog_precise_shot_distance_1513', side_effect=solid_box)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        destructibles_sensor.set_event_sink(None)
        destructibles_sensor.set_catalog(None)
        for name in ('g_offh_destr_seen', 'g_offh_destr_nodesc',
                     'g_offh_tree_state', 'g_offh_destr_ordered',
                     'g_offh_destr_chunks', 'g_offh_destr_instances',
                     'g_offh_destr_contact_bins',
                     'g_offh_destr_pending',
                     'g_offh_destr_speculative',
                     'g_offh_destr_native_replacement_bsp_active',
                     'g_offh_destr_catalog_published',
                     'g_offh_destr_catalog_publish_pending',
                     'g_offh_destr_falling_active',
                     'g_offh_destr_unresolved_obstacles',
                     'g_offh_destr_unresolved_logs',
                     'g_offh_destr_item_names',
                     'g_offh_destr_native_name_lists',
                     'g_offh_destr_item_name_budget',
                     'g_offh_destr_item_name_cache_serial',
                     'g_offh_destr_isolated_chunks',
                     'g_offh_destr_isolated_slots',
                     'g_offh_destr_name_unresolved_slots',
                     'g_offh_destr_isolation_logs',
                     'g_offh_destr_isolation_log_capped',
                     'g_offh_destr_spatial_revision',
                     'g_offh_destr_spatial_global_generation',
                     'g_offh_destr_spatial_cell_generations',
                     'g_offh_destr_spatial_chunk_generations',
                     'g_offh_destr_spatial_mutation_batch',
                     'g_offh_destr_empty_contact_receipts',
                     'g_offh_destr_empty_proximity_receipts',
                     'g_offh_destr_receipt_stats',
                     'g_offh_destr_runtime_space'):
            destructibles_sensor.__dict__.pop(name, None)
        destructibles_authority.reset()
        destructibles_compat.reset_safe_descriptor_cache()

    def test_native_replacement_gate_uses_exact_fragile_catalog_evidence(self):
        area = types.ModuleType('AreaDestructibles')
        area.DESTRUCTIBLE_HIDING_DELAY = 0.2
        destructibles_sensor._clear_runtime_registry()
        self._direction_catalog_fixture()
        self.assertFalse(
            destructibles_sensor.native_replacement_bsp_active())

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertTrue(destructibles_sensor.note_destroyed(
                'fragile', 22, 37, None, 1.0))
            self.assertFalse(
                destructibles_sensor.native_replacement_bsp_active())
            record = next(iter(
                destructibles_sensor._destructible_catalog[
                    'resources'].values()))
            record['retained_collision_boxes'] = frozenset((0,))
            self.assertTrue(destructibles_sensor.note_destroyed(
                'fragile', 22, 37, None, 1.1))

        self.assertTrue(
            destructibles_sensor.native_replacement_bsp_active())
        destructibles_sensor._clear_runtime_registry()
        self.assertFalse(
            destructibles_sensor.native_replacement_bsp_active())

    def test_native_replacement_gate_fails_safe_without_fragile_box(self):
        area = types.ModuleType('AreaDestructibles')
        area.DESTRUCTIBLE_HIDING_DELAY = 0.2
        destructibles_sensor._clear_runtime_registry()

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertTrue(destructibles_sensor.note_destroyed(
                'fragile', 22, 37, None, 1.0))
            self.assertTrue(
                destructibles_sensor.native_replacement_bsp_active())
            destructibles_sensor._clear_runtime_registry()
            self.assertFalse(
                destructibles_sensor.native_replacement_bsp_active())
            self.assertTrue(destructibles_sensor.note_destroyed(
                'module', 22, 38, 73, 1.0))

        self.assertTrue(
            destructibles_sensor.native_replacement_bsp_active())

    def test_native_replacement_gate_uses_exact_structure_module_evidence(self):
        area = types.ModuleType('AreaDestructibles')
        area.DESTRUCTIBLE_HIDING_DELAY = 0.2
        destructibles_sensor._clear_runtime_registry()
        self._direction_catalog_fixture(kind='structure')

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertTrue(destructibles_sensor.note_destroyed(
                'module', 22, 37, 73, 1.0))
            self.assertFalse(
                destructibles_sensor.native_replacement_bsp_active())
            record = next(iter(
                destructibles_sensor._destructible_catalog[
                    'resources'].values()))
            record['retained_collision_boxes'] = frozenset((0,))
            self.assertTrue(destructibles_sensor.note_destroyed(
                'module', 22, 37, 73, 1.1))

        self.assertTrue(
            destructibles_sensor.native_replacement_bsp_active())

    def test_restores_only_names_moved_by_1513(self):
        area = types.ModuleType('AreaDestructibles')
        cache = types.ModuleType('DestructiblesCache')
        cache.chunkIDFromPosition = object()
        cache.encodeFallenTree = object()
        cache.encodeFallenColumn = object()
        cache.encodeFragile = object()
        cache.encodeDestructibleModule = object()
        cache.DESTR_TYPE_TREE = 1
        cache.DESTR_TYPE_FALLING_ATOM = 2
        cache.DESTR_TYPE_FRAGILE = 3
        cache.DESTR_TYPE_STRUCTURE = 4

        destructibles_compat._INSTALLED = False
        with mock.patch.dict(
                sys.modules,
                {'AreaDestructibles': area, 'DestructiblesCache': cache}):
            self.assertTrue(destructibles_compat.install())

        self.assertIs(cache.encodeFallenTree, area.encodeFallenTree)
        self.assertIs(cache.chunkIDFromPosition, area.chunkIDFromPosition)
        self.assertIs(cache.encodeFallenColumn, area.encodeFallenColumn)
        self.assertIs(cache.encodeFragile, area.encodeFragile)
        self.assertIs(
            cache.encodeDestructibleModule,
            area.encodeDestructibleModule)
        self.assertEqual(1, area._DAMAGE_TYPE_TREE)
        self.assertEqual(2, area._DAMAGE_TYPE_COLUMN)
        self.assertEqual(3, area._DAMAGE_TYPE_FRAGILE)
        self.assertEqual(4, area._DAMAGE_TYPE_MODULE)
        self.assertEqual(1, area.DESTR_TYPE_TREE)
        self.assertEqual(2, area.DESTR_TYPE_FALLING_ATOM)
        self.assertEqual(3, area.DESTR_TYPE_FRAGILE)
        self.assertEqual(4, area.DESTR_TYPE_STRUCTURE)

    def test_does_not_replace_an_existing_client_name(self):
        original = object()
        area = types.ModuleType('AreaDestructibles')
        area.encodeFallenTree = original
        cache = types.ModuleType('DestructiblesCache')
        cache.chunkIDFromPosition = object()
        cache.encodeFallenTree = object()
        cache.encodeFallenColumn = object()
        cache.encodeFragile = object()
        cache.encodeDestructibleModule = object()
        cache.DESTR_TYPE_TREE = 1
        cache.DESTR_TYPE_FALLING_ATOM = 2
        cache.DESTR_TYPE_FRAGILE = 3
        cache.DESTR_TYPE_STRUCTURE = 4

        destructibles_compat._INSTALLED = False
        with mock.patch.dict(
                sys.modules,
                {'AreaDestructibles': area, 'DestructiblesCache': cache}):
            destructibles_compat.install()

        self.assertIs(original, area.encodeFallenTree)

    def test_tree_descriptor_uses_nullable_chunk_list_not_scalar_wrapper(self):
        direct = mock.Mock(
            side_effect=AssertionError('unsafe scalar wrapper was called'))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleFilename = direct
        bigworld.wg_getChunkDestrFilenames = mock.Mock(
            return_value=('tree-a',))
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 1
        logs = []

        class _Cache(object):
            def getDescByFilename(self, filename):
                if filename == 'tree-a':
                    return {'type': 1, 'health': 10}
                return None

        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = types.ModuleType('AreaDestructibles')
        area.ClientDestructiblesCache = _Cache
        area._printErrDescNotAvailable = lambda *unused: None
        area.LOG_ERROR = logs.append
        area.g_destructiblesManager = manager
        instance = _Cache()
        area.g_cache = instance
        cache = types.ModuleType('DestructiblesCache')
        cache.chunkIDFromPosition = object()
        cache.encodeFallenTree = object()
        cache.encodeFallenColumn = object()
        cache.encodeFragile = object()
        cache.encodeDestructibleModule = object()
        cache.DESTR_TYPE_TREE = 1
        cache.DESTR_TYPE_FALLING_ATOM = 2
        cache.DESTR_TYPE_FRAGILE = 3
        cache.DESTR_TYPE_STRUCTURE = 4

        destructibles_compat._INSTALLED = False
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'BigWorld': bigworld}):
            destructibles_compat.install()
            self.assertEqual(
                10, instance.getDestructibleDesc(1, 22, 0)['health'])
            # The descriptor survives a later chunk unload for the animator's
            # delayed touchdown callback.
            bigworld.wg_getChunkDestrFilenames.return_value = None
            self.assertEqual(
                10, instance.getDestructibleDesc(1, 22, 0)['health'])
            area._printErrDescNotAvailable(1, 22, 9)

        direct.assert_not_called()
        self.assertEqual(1, bigworld.wg_getChunkDestrFilenames.call_count)
        self.assertIn('chunk: 22, id: 9', logs[0])

    def test_late_descriptor_callback_does_not_query_an_old_space(self):
        manager = _Manager()
        manager.space_id = 2
        manager.set_chunk_count(22, 1)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = mock.Mock()
        bigworld.wg_getDestructibleEffectCategory = mock.Mock()
        cache = types.SimpleNamespace(getDescByFilename=mock.Mock())

        destructibles_sensor._clear_runtime_registry()
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld}):
            self.assertEqual(
                ('pending', None),
                destructibles_compat.inspect_destructible_desc(
                    cache, 1, 22, 0))

        bigworld.wg_getChunkDestrFilenames.assert_not_called()
        bigworld.wg_getDestructibleEffectCategory.assert_not_called()
        cache.getDescByFilename.assert_not_called()
        self.assertFalse(getattr(
            destructibles_sensor, 'g_offh_destr_isolated_chunks', ()))
        self.assertFalse(getattr(
            destructibles_sensor, 'g_offh_destr_isolated_slots', ()))

    def test_safe_descriptor_cache_cannot_bypass_later_isolation(self):
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        descriptor = {'type': 1, 'health': 10}
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: (
                descriptor if value == 'tree-a' else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ('tree-a',)
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 1

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            for scope in ('slot', 'chunk'):
                destructibles_sensor._clear_runtime_registry()
                destructibles_compat.reset_safe_descriptor_cache()
                self.assertEqual(
                    ('resolved', descriptor),
                    destructibles_compat.inspect_destructible_desc(
                        area.g_cache, 1, 22, 0))
                self.assertIn((22, 0), destructibles_compat._SAFE_DESC_BY_WIRE)
                destructibles_sensor._isolate_destructible_1513(
                    'test_isolation', 22,
                    0 if scope == 'slot' else None)
                self.assertEqual(
                    ('invalid', None),
                    destructibles_compat.inspect_destructible_desc(
                        area.g_cache, 1, 22, 0))
                self.assertNotIn(
                    (22, 0), destructibles_compat._SAFE_DESC_BY_WIRE)

    def test_safe_descriptor_cache_exception_isolates_exact_slot(self):
        filename = 'speedtree/test/oak.spt'
        descriptor = {'type': 1, 'health': 10}
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        lookup = mock.Mock(side_effect=(
            descriptor, RuntimeError('descriptor cache failed')))
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(getDescByFilename=lookup)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (filename,)
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 1

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertFalse(
                destructibles_sensor.validate_tree_identity_1513(
                    1, 22, 0))
            self.assertFalse(
                destructibles_sensor.validate_tree_identity_1513(
                    1, 22, 0))

        self.assertEqual(2, lookup.call_count)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'descriptor_cache'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertNotIn((22, 0), destructibles_compat._SAFE_DESC_BY_WIRE)

    def test_unprintable_cache_error_still_isolates_exact_slot(self):
        # The isolation reason took the error's text with str(); on Python 2
        # a non-ASCII message raised there before the slot was quarantined.
        non_ascii = 'missing ' + chr(0x6e38) + chr(0x620f) + ' file'

        class Python2Text(RuntimeError):
            def __str__(self):
                raise UnicodeEncodeError(
                    'ascii', non_ascii, 8, 9, 'ordinal not in range(128)')

        filename = 'speedtree/test/oak.spt'
        descriptor = {'type': 1, 'health': 10}
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        lookup = mock.Mock(side_effect=(descriptor, Python2Text()))
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(getDescByFilename=lookup)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (filename,)
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 1

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertFalse(
                destructibles_sensor.validate_tree_identity_1513(
                    1, 22, 0))
            self.assertFalse(
                destructibles_sensor.validate_tree_identity_1513(
                    1, 22, 0))

        self.assertEqual(2, lookup.call_count)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            'Python2Text',
            destructibles_sensor.g_offh_destr_isolation_reasons[
                (22, 0)]['detail'])

    def test_safe_descriptor_cache_rejects_malformed_truthy_payload(self):
        cache = types.SimpleNamespace(
            getDescByFilename=lambda unused: object())

        with mock.patch.object(
                destructibles_sensor, 'resolve_native_item_name_1513',
                return_value=('exact', 'speedtree/test/oak.spt')), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertEqual(
                ('invalid', None),
                destructibles_compat.inspect_destructible_desc(
                    cache, 1, 22, 0))

        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertNotIn((22, 0), destructibles_compat._SAFE_DESC_BY_WIRE)

    def test_missing_tree_descriptor_stays_solid_before_native_destroy(self):
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = _authority_environment(manager)
        destructibles_authority.BigWorld.wg_getChunkDestrFilenames = (
            lambda *unused: ())
        fall_pitch = mock.Mock(
            side_effect=AssertionError('native fall query was called'))
        destructibles_authority.BigWorld.wg_getDestructibleFallPitchConstr = (
            fall_pitch)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': destructibles_authority.BigWorld}):
            self.assertFalse(destructibles_authority.destroy_tree(
                1, 22, 0, 0.0, 6.0, (10.0, 2.0, 20.0)))

        fall_pitch.assert_not_called()
        self.assertEqual([], manager.attempts)

    def test_loaded_missing_tree_identity_is_isolated_nonfatally(self):
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = _authority_environment(manager)
        destructibles_authority.BigWorld.wg_getChunkDestrFilenames = (
            lambda *unused: ())

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': destructibles_authority.BigWorld}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertFalse(
                destructibles_sensor.validate_tree_identity_1513(1, 22, 0))
            self.assertFalse(
                destructibles_sensor.validate_tree_identity_1513(1, 22, 0))

        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'tree_descriptor'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_pending_tree_filename_list_retries_without_isolation(self):
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = _authority_environment(manager)
        destructibles_authority.BigWorld.wg_getChunkDestrFilenames = (
            mock.Mock(return_value=None))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': destructibles_authority.BigWorld}):
            self.assertFalse(
                destructibles_sensor.validate_tree_identity_1513(1, 22, 0))
            self.assertNotIn(
                'g_offh_destr_isolated_slots', destructibles_sensor.__dict__)
            destructibles_authority.BigWorld.wg_getChunkDestrFilenames.return_value = (
                'tree',)
            self.assertTrue(
                destructibles_sensor.validate_tree_identity_1513(1, 22, 0))

        self.assertNotIn(
            'g_offh_destr_isolation_logs', destructibles_sensor.__dict__)

    def _scanner_tree_fixture(self):
        tree = 'speedtree/test/scanner-oak.spt'
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 1, 'health': 10, 'mass': 20}
                if value == tree else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = mock.Mock(return_value=(tree,))
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=1)
        bigworld.wg_getChunkMatrix = mock.Mock(return_value=
            types.SimpleNamespace(translation=_Vector()))
        bigworld.wg_getDestructibleMatrix = mock.Mock(return_value=
            _ItemMatrix(_Vector(50.0, 0.0, 50.0)))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=types.SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range
        return area, bigworld, math_module, descriptor

    def _authored_tree_identity_fixture(self):
        area, bigworld, math_module, vehicle = self._scanner_tree_fixture()
        tree = 'speedtree/test/scanner-oak.spt'
        fence = 'content/test/fence.model'
        matrices = (_ItemMatrix(_Vector(50, 0, 50)),
                    _ItemMatrix(_Vector(55, 0, 50)),
                    _ItemMatrix(_Vector(60, 0, 50)))
        signatures = [list(destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)) for matrix in matrices]
        catalog = _catalog({fence: {
            'kind': 'fragile', 'boxes': [[-1, -1, -1, 1, 2, 1, None]],
        }}, [signatures[2] + [fence, 0, 22, 2, 1.0]])
        catalog['tree_instances'] = [
            signatures[index] + [tree, 22, index] for index in (0, 1)]
        destructibles_sensor.set_catalog(catalog)
        area.g_destructiblesManager.set_chunk_count(22, 3)
        descriptors = {tree: {'type': 1, 'health': 10, 'mass': 20},
                       fence: {'type': 3, 'health': 15}}
        area.g_cache.getDescByFilename = descriptors.get
        # One tree is omitted; the fence's independent identity stays usable.
        bigworld.wg_getChunkDestrFilenames.return_value = (tree,)
        bigworld.wg_getDestructibleEffectCategory.side_effect = (
            lambda space, chunk, item, module: 1 if item < 2 else 3)
        bigworld.wg_getDestructibleMatrix.side_effect = (
            lambda space, chunk, item: matrices[item])
        bigworld.wg_getDestructibleFilename = mock.Mock(
            side_effect=AssertionError('unsafe scalar filename query'))
        return area, bigworld, math_module, vehicle, tree, matrices

    def test_tree_callback_does_not_wait_for_whole_chunk_name_budget(self):
        area, bigworld, math_module, unused, tree, matrices = (
            self._authored_tree_identity_fixture())
        # Stock effect/animator calls are synchronous even when another chunk
        # owns the complete incremental name-query allowance.
        destructibles_sensor.g_offh_destr_item_name_budget = {
            'focus': (1, 99), 'remaining': 0, 'tick_serial': 1,
            'focus_last_seen': 1,
        }
        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area, 'BigWorld': bigworld,
                'Math': math_module}):
            first = destructibles_compat.inspect_destructible_desc(
                area.g_cache, 1, 22, 1)
            self.assertEqual('resolved', first[0])
            self.assertEqual(1, bigworld.wg_getDestructibleMatrix.call_count)
            matrices[1].translation = _Vector(57, -1, 50)
            self.assertEqual(first,
                             destructibles_compat.inspect_destructible_desc(
                                 area.g_cache, 1, 22, 1))
            self.assertEqual(1, bigworld.wg_getDestructibleMatrix.call_count)
            destructibles_sensor._invalidate_chunk_native_names_1513(22)
            with mock.patch.object(sys, 'stdout', mock.Mock()):
                self.assertEqual(
                    ('invalid', None),
                    destructibles_compat.inspect_destructible_desc(
                        area.g_cache, 1, 22, 1))
        self.assertEqual(2, bigworld.wg_getDestructibleMatrix.call_count)
        bigworld.wg_getDestructibleFilename.assert_not_called()

    def test_authored_tree_rejects_live_type_name_or_transform_conflict(self):
        for conflict in ('type', 'name', 'matrix'):
            with self.subTest(conflict=conflict):
                area, bigworld, math_module, unused, tree, matrices = (
                    self._authored_tree_identity_fixture())
                if conflict == 'type':
                    bigworld.wg_getDestructibleEffectCategory.side_effect = None
                    bigworld.wg_getDestructibleEffectCategory.return_value = 3
                elif conflict == 'name':
                    bigworld.wg_getChunkDestrFilenames.return_value = (
                        tree, 'speedtree/test/different.spt', '')
                else:
                    matrices[1].translation = _Vector(100, 0, 50)
                with mock.patch.dict(sys.modules, {
                        'AreaDestructibles': area, 'BigWorld': bigworld,
                        'Math': math_module}), mock.patch.object(
                            sys, 'stdout', mock.Mock()):
                    self.assertEqual(
                        ('invalid', None),
                        destructibles_sensor.resolve_native_item_name_1513(
                            1, 22, 1))
                self.assertEqual(
                    {(22, 1)}, destructibles_sensor.g_offh_destr_isolated_slots)
                self.assertFalse(getattr(
                    destructibles_sensor, 'g_offh_destr_isolated_chunks', ()))
                bigworld.wg_getDestructibleFilename.assert_not_called()

    def test_tree_callback_resolves_while_chunk_name_list_is_pending(self):
        area, bigworld, math_module, unused, tree, matrices = (
            self._authored_tree_identity_fixture())
        bigworld.wg_getChunkDestrFilenames.return_value = None
        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area, 'BigWorld': bigworld,
                'Math': math_module}):
            self.assertEqual(
                ('exact', tree),
                destructibles_sensor.resolve_native_item_name_1513(1, 22, 1))
        bigworld.wg_getDestructibleEffectCategory.assert_called_once_with(
            1, 22, 1, -1)

    def test_chunk_reload_invalidates_before_synchronous_stock_damage(self):
        area, bigworld, math_module, unused, tree, matrices = (
            self._authored_tree_identity_fixture())
        manager = area.g_destructiblesManager
        observed = []

        def stock_load(owner, chunk_id, count):
            observed.append((owner, chunk_id, count))
            self.assertNotIn((22, 1), destructibles_compat._SAFE_DESC_BY_WIRE)
            return destructibles_compat.inspect_destructible_desc(
                area.g_cache, 1, chunk_id, 1)

        callback = destructibles_compat._chunk_identity_boundary(area, stock_load)
        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area, 'BigWorld': bigworld,
                'Math': math_module}), mock.patch.object(
                    sys, 'stdout', mock.Mock()):
            self.assertEqual('resolved',
                             destructibles_compat.inspect_destructible_desc(
                                 area.g_cache, 1, 22, 1)[0])
            matrices[1].translation = _Vector(100, 0, 50)
            self.assertEqual(('invalid', None), callback(manager, 22, 3))
        self.assertEqual([(manager, 22, 3)], observed)

    def _tree_motion_fixture(self, positions, bbox=None, streamed=True):
        names = tuple(
            'speedtree/test/motion-%d.spt' % index
            for index in range(len(positions)))
        manager = _Manager()
        manager.space_id = 1
        if streamed:
            manager.set_chunk_count(22, len(positions))
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 1, 'health': 10, 'mass': 20}
                if value in names else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.time = lambda: 1.0
        bigworld.wg_getChunkDestrFilenames = mock.Mock(return_value=names)
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=1)
        bigworld.wg_getChunkMatrix = mock.Mock(return_value=
            types.SimpleNamespace(translation=_Vector()))
        matrices = tuple(_ItemMatrix(position) for position in positions)
        bigworld.wg_getDestructibleMatrix = mock.Mock(
            side_effect=lambda unused_space, unused_chunk, index:
            matrices[index])
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=types.SimpleNamespace(bbox=bbox or (
                    (-1.0, -1.0, -1.0),
                    (1.0, 1.0, 1.0), None))))
        destroyed = set()
        destroy_calls = []

        def destroy_tree(space_id, chunk_id, item_index, fall_yaw, speed,
                         position):
            destroy_calls.append((space_id, chunk_id, item_index, fall_yaw,
                                  speed, position))
            destroyed.add((int(chunk_id), int(item_index), None))
            return True

        authority = types.SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: (
                (int(chunk), int(item), mat) in destroyed),
            destroy_tree=destroy_tree,
            destroy_validated_tree=destroy_tree)
        destructibles_sensor.xrange = range
        return (manager, area, bigworld, math_module, descriptor,
                authority, destroyed, destroy_calls)

    def test_multi_tree_local_commit_preflights_every_registry_position(self):
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture((_Vector(0.0, 0.0, 4.0),)))
        token = ((22, 0, None), (23, 0, None))
        first_item = (0, 2.0, 0.0, 4.0, 1, 'tree-22')
        second_item = (0, 102.0, 0.0, 4.0, 1, 'tree-23')

        def registry(item):
            return {'bins': {(0, 0): [item]}, 'extended_bins': {}}

        state = {
            'chunks': {22: registry(first_item)},
            'felled': set(), 'spaceID': 1}
        destructibles_sensor.g_offh_tree_state = state
        trace = []
        registered_position = (
            destructibles_sensor._registered_tree_position_1513)
        native_destroy = authority.destroy_validated_tree

        def traced_position(space_id, identity):
            trace.append(('position', identity))
            return registered_position(space_id, identity)

        def traced_destroy(*args):
            trace.append(('destroy', (args[1], args[2], None)))
            return native_destroy(*args)

        authority.destroy_validated_tree = traced_destroy
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    destructibles_sensor, 'prewarm_tree_registry',
                    return_value={'status': 'pending'}), \
                mock.patch.object(
                    destructibles_sensor,
                    '_registered_tree_position_1513',
                    side_effect=traced_position):
            pending = destructibles_sensor.commit_local_tree_prediction(
                1, token, _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0,
                descriptor, 1.0, publish=False)

            self.assertEqual('pending', pending['status'])
            self.assertEqual([], destroy_calls)
            self.assertFalse(any(step[0] == 'destroy' for step in trace))

            state['chunks'][23] = registry(second_item)
            trace[:] = []
            committed = destructibles_sensor.commit_local_tree_prediction(
                1, token, _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0,
                descriptor, 2.0, publish=False)

        self.assertEqual('crushed', committed['status'])
        self.assertEqual(token, committed['token'])
        self.assertTrue(committed['accepted_now'])
        self.assertEqual([
            ('position', (22, 0, None)),
            ('position', (23, 0, None)),
            ('destroy', (22, 0, None)),
            ('destroy', (23, 0, None)),
        ], trace)
        self.assertEqual([(22, 0), (23, 0)],
            [(call[1], call[2]) for call in destroy_calls])
        self.assertEqual([(2.0, 0.0, 4.0), (102.0, 0.0, 4.0)], [
            (call[5].x, call[5].y, call[5].z) for call in destroy_calls])

    def test_trusted_tree_duplicate_preserves_first_fall_direction(self):
        (unused_manager, area, bigworld, math_module, unused_descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture((_Vector(0.0, 0.0, 5.0),)))
        token = ((22, 0, None),)
        attempts = []

        def event_sink(event):
            attempts.append(dict(event))
            return len(attempts) > 1

        destructibles_sensor.g_offh_tree_state = {
            'chunks': {}, 'felled': set(), 'spaceID': 1}
        destructibles_sensor.set_event_sink(event_sink)
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    destructibles_sensor,
                    'trusted_tree_identity_status_1513',
                    return_value='tree'):
            first = destructibles_sensor.commit_trusted_tree_contacts_1513(
                1, token, _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, 1.0,
                publish=True)
            duplicate = (
                destructibles_sensor.commit_trusted_tree_contacts_1513(
                    1, token, _Vector(), 0.0,
                    _Vector(10.0, 0.0, 0.0), math.pi / 2.0, 12.0, 2.0,
                    publish=True))
            settled = destructibles_sensor.commit_trusted_tree_contacts_1513(
                1, token, _Vector(), 0.0,
                _Vector(-10.0, 0.0, 0.0), -math.pi / 2.0, 3.0, 3.0,
                publish=True)

        self.assertEqual('pending', first['status'])
        self.assertEqual('crushed', duplicate['status'])
        self.assertEqual('crushed', settled['status'])
        # The worker freezes and publishes the visible client's result.  Its
        # own native presentation is driven once by the canonical echo.
        self.assertEqual([], destroy_calls)
        self.assertEqual(2, len(attempts))
        self.assertAlmostEqual(0.0, attempts[0]['fall_yaw'])
        self.assertAlmostEqual(0.0, attempts[1]['fall_yaw'])
        self.assertEqual(6.0, attempts[0]['speed'])
        self.assertEqual(6.0, attempts[1]['speed'])

    def test_sensor_publishes_normalized_client_report(self):
        events = []
        destructibles_sensor.set_event_sink(
            lambda event: events.append(event) or True)

        self.assertTrue(destructibles_sensor._publish_destroyed(
            'tree', 12, 3, (1, 2, 4), 0.75, 8.0,
            isShotDamage=True))

        self.assertEqual({
            'destructible_kind': 'tree', 'chunk_id': 12,
            'item_index': 3, 'x': 1.0, 'y': 2.0, 'z': 4.0,
            'fall_yaw': 0.75, 'speed': 8.0, 'is_shot': True,
        }, events[0])

    def test_sensor_does_not_silently_accept_failed_lan_report(self):
        destructibles_sensor.set_event_sink(lambda unused_event: False)

        with self.assertRaisesRegex(RuntimeError, 'not admitted'):
            destructibles_sensor._publish_destroyed(
                'fragile', 12, 3, (1, 2, 4))

    def test_contact_finishes_native_hide_after_effect_without_replaying_it(self):
        import functools
        for kind in ('fragile', 'module'):
            for shot in (False, True):
                with self.subTest(kind=kind, shot=shot):
                    manager = _Manager()
                    area = _authority_environment(manager)
                    manager.space_id = 1
                    area.DESTRUCTIBLE_MATKIND = types.SimpleNamespace(NORMAL_MIN=73)
                    callbacks = {}
                    events = []
                    manager._DestructiblesManager__destroyCallbacks = callbacks

                    def finish(*args, **kwargs):
                        events.append(('collision', args, kwargs))

                    name = ('_DestructiblesManager__setFragileDestroyed'
                            if kind == 'fragile' else
                            '_DestructiblesManager__setModuleDestroyed')
                    setattr(manager, name, finish)

                    def order(*args):
                        manager.orders.append(args)
                        events.append(('effect',))
                        native_args = ((1, 22, 37, True, shot, False, None)
                                       if kind == 'fragile' else
                                       (1, 22, 37, 1, True, shot, False))
                        callbacks[functools.partial(finish, *native_args)] = 71

                    manager.orderDestructibleDestroy = order
                    cancel = mock.Mock()
                    destructibles_authority.BigWorld.cancelCallback = cancel
                    with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
                        if kind == 'fragile':
                            call = lambda: destructibles_authority.destroy_fragile(
                                1, 22, 37, (0.0, 0.0, 0.0), shot)
                        else:
                            call = lambda: destructibles_authority.destroy_module(
                                1, 22, 37, 74, (0.0, 0.0, 0.0), shot)
                        self.assertTrue(call())
                        self.assertFalse(call())
                    self.assertEqual(('effect',), events[0])
                    if shot:
                        self.assertEqual(1, len(events))
                        self.assertEqual(1, len(callbacks))
                        cancel.assert_not_called()
                    else:
                        self.assertEqual(2, len(events))
                        self.assertEqual('collision', events[1][0])
                        self.assertEqual({'delCallback': False}, events[1][2])
                        self.assertEqual({}, callbacks)
                        cancel.assert_called_once_with(71)

    def test_contact_hide_completion_preserves_a_failed_or_foreign_callback(self):
        import functools
        manager = _Manager()
        area = _authority_environment(manager)
        manager.space_id = 1
        method = mock.Mock(side_effect=RuntimeError('native collision not ready'))
        manager._DestructiblesManager__setFragileDestroyed = method
        current = functools.partial(method, 1, 22, 37, True, False, False, None)
        foreign = functools.partial(method, 2, 22, 37, True, False, False, None)
        callbacks = {current: 71, foreign: 72}
        manager._DestructiblesManager__destroyCallbacks = callbacks
        cancel = mock.Mock()
        destructibles_authority.BigWorld.cancelCallback = cancel
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertFalse(destructibles_authority._finish_contact_collision(
                1, 22, 37, None, 'fragile'))
            self.assertFalse(destructibles_authority._finish_contact_collision(
                2, 22, 37, None, 'fragile'))
        self.assertEqual({current: 71, foreign: 72}, callbacks)
        method.assert_called_once()
        cancel.assert_not_called()

    def test_failed_contact_completion_is_logged_once_per_round(self):
        import functools
        manager = _Manager()
        area = _authority_environment(manager)
        manager.space_id = 1
        method = mock.Mock(side_effect=RuntimeError('native collision not ready'))
        manager._DestructiblesManager__setFragileDestroyed = method
        destructibles_authority.BigWorld.cancelCallback = mock.Mock()

        def fail(item):
            manager._DestructiblesManager__destroyCallbacks = {
                functools.partial(
                    method, 1, 22, item, True, False, False, None): 71}
            return destructibles_authority._finish_contact_collision(
                1, 22, item, None, 'fragile')

        output = io.StringIO()
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(sys, 'stdout', output):
            self.assertFalse(fail(37))
            self.assertFalse(fail(38))
            destructibles_authority.reset(1)
            self.assertFalse(fail(39))
        self.assertEqual([
            '[Offline LAN 0.9.22] DestrAuth: contact collision completion '
            'deferred chunk=22 item=%d kind=fragile: native collision not '
            'ready; repeats are not logged this round' % item
            for item in (37, 39)], output.getvalue().splitlines())

    def test_failed_controller_ledger_sync_is_logged_once_per_round(self):
        class Controller(object):
            @property
            def destroyedFragiles(self):
                raise RuntimeError('controller mirror unavailable')

        manager = _Manager()
        manager.controller = Controller()
        area = _authority_environment(manager)
        output = io.StringIO()
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(sys, 'stdout', output):
            for item in (37, 38):
                self.assertTrue(destructibles_authority.destroy_fragile(
                    1, 22, item, (10.0, 2.0, 20.0), True))
            destructibles_authority.reset()
            self.assertTrue(destructibles_authority.destroy_fragile(
                1, 22, 39, (10.0, 2.0, 20.0), True))
        # The native order and the authoritative ledger stay committed.
        self.assertEqual(3, len(manager.orders))
        self.assertTrue(destructibles_authority.is_destroyed(22, 39))
        self.assertEqual([
            '[Offline LAN 0.9.22] DestrAuth: controller ledger sync failed '
            'chunk=22 kind=fragile: controller mirror unavailable; repeats '
            'are not logged this round'] * 2, output.getvalue().splitlines())

    def test_failed_tree_observation_is_logged_once_per_round(self):
        class BrokenAnimator(object):
            @property
            def _DestructiblesAnimator__bodies(self):
                raise RuntimeError('animator body access failed')

        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 3)
        area = _authority_environment(manager)
        area.g_destructiblesAnimator = BrokenAnimator()
        destructibles_authority.BigWorld.wg_getDestructibleMatrix = (
            lambda *unused: _ItemMatrix(_Vector(2.0, 3.0, 4.0)))
        output = io.StringIO()
        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area,
                'BigWorld': destructibles_authority.BigWorld,
                'Math': destructibles_authority.Math}), \
                mock.patch.object(sys, 'stdout', output):
            for item in (0, 1):
                self.assertTrue(destructibles_authority.destroy_validated_tree(
                    1, 22, item, 0.25, 8.0, (10.0, 2.0, 20.0)))
            destructibles_authority.reset()
            self.assertTrue(destructibles_authority.destroy_validated_tree(
                1, 22, 2, 0.25, 8.0, (10.0, 2.0, 20.0)))
        self.assertEqual(3, len(manager.orders))
        self.assertEqual([
            '[Offline LAN 0.9.22] DestrAuth: tree presentation observation '
            'failed chunk=22 item=%d: animator body access failed; repeats '
            'are not logged this round' % item for item in (0, 2)],
            [line for line in output.getvalue().splitlines()
             if 'DestrAuth:' in line])

    def test_fragile_preserves_shot_encoding_without_unmatched_native_sync(self):
        manager = _Manager()
        area = _authority_environment(manager)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertTrue(destructibles_authority.destroy_fragile(
                1, 22, 37, (10.0, 2.0, 20.0), True))

        encoded = (37 << 8) | 1
        self.assertEqual([(22, 3, encoded, True, False)], manager.orders)
        chunk = destructibles_authority._state['chunks'][22]
        self.assertEqual([encoded], chunk['destroyedFragiles'])
        self.assertIn((37, None), chunk['keys'])

    def test_controller_shot_bypasses_unmatched_projectile_sync(self):
        class Controller(object):
            def __init__(self):
                self.destroyedModules = []
                self._AreaDestructibles__prevDestroyedModules = frozenset()
                self.setter_calls = 0

            def set_destroyedModules(self, unused_previous):
                self.setter_calls += 1
                raise AssertionError('shot must bypass the synced setter')

        manager = _Manager()
        manager.controller = Controller()
        area = _authority_environment(manager)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            manager.fail = True
            with self.assertRaisesRegex(RuntimeError, 'native destroy failed'):
                destructibles_authority.destroy_module(
                    1, 22, 37, 73, (10.0, 2.0, 20.0), True)
            self.assertEqual([], manager.controller.destroyedModules)
            self.assertEqual(
                frozenset(),
                manager.controller._AreaDestructibles__prevDestroyedModules)
            self.assertFalse(
                destructibles_authority.is_destroyed(22, 37, 73))
            manager.fail = False
            self.assertTrue(destructibles_authority.destroy_module(
                1, 22, 37, 73, (10.0, 2.0, 20.0), True))

        encoded = ('module', 37, 73, True)
        self.assertEqual([(22, 4, encoded, True, False)], manager.orders)
        self.assertEqual([encoded], manager.controller.destroyedModules)
        self.assertEqual(
            frozenset([encoded]),
            manager.controller._AreaDestructibles__prevDestroyedModules)
        self.assertEqual(0, manager.controller.setter_calls)
        self.assertTrue(destructibles_authority.is_destroyed(22, 37, 73))
        self.assertEqual(2, len(manager.attempts))

    def test_native_failure_does_not_commit_and_can_be_retried(self):
        manager = _Manager()
        manager.fail = True
        area = _authority_environment(manager)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            with self.assertRaisesRegex(RuntimeError, 'native destroy failed'):
                destructibles_authority.destroy_fragile(
                    1, 22, 37, (10.0, 2.0, 20.0), False)
            chunk = destructibles_authority._state['chunks'][22]
            self.assertEqual([], chunk['destroyedFragiles'])
            self.assertEqual(set(), chunk['keys'])

            manager.fail = False
            self.assertTrue(destructibles_authority.destroy_fragile(
                1, 22, 37, (10.0, 2.0, 20.0), False))

        self.assertEqual(2, len(manager.attempts))
        self.assertEqual(1, len(manager.orders))
        self.assertTrue(destructibles_authority.is_destroyed(22, 37))

    def test_tree_no_receipt_is_accepted_without_delayed_retry(self):
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = _authority_environment(manager)
        matrix = _ItemMatrix(_Vector(2.0, 3.0, 4.0))
        destructibles_authority.BigWorld.wg_getDestructibleMatrix = (
            lambda *unused: matrix)

        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area,
                'BigWorld': destructibles_authority.BigWorld,
                'Math': destructibles_authority.Math}):
            self.assertTrue(destructibles_authority.destroy_tree(
                1, 22, 0, 0.25, 8.0, (10.0, 2.0, 20.0)))
            chunk = destructibles_authority._state['chunks'][22]
            self.assertEqual([manager.orders[0][2]], chunk['fallenTrees'])
            self.assertEqual({(0, None)}, chunk['keys'])
            self.assertEqual('pending',
                chunk['treePresentations'][0]['status'])
            self.assertTrue(
                destructibles_authority.is_destroyed(22, 0, None))
            self.assertEqual(1, len(manager.orders))

            # A repeated contact is an idempotent duplicate.  It may not send a
            # delayed second native order.
            self.assertFalse(destructibles_authority.destroy_tree(
                1, 22, 0, -0.75, 4.0, (10.0, 2.0, 20.0)))

        self.assertEqual(1, len(manager.orders))
        chunk = destructibles_authority._state['chunks'][22]
        self.assertEqual(1, len(chunk['fallenTrees']))
        self.assertEqual({(0, None)}, chunk['keys'])
        entry = chunk['treePresentations'][0]
        self.assertEqual(manager.orders[0][2], entry['data'])
        self.assertEqual((10.0, 2.0, 20.0), entry['pos'])
        self.assertEqual('pending', entry['status'])

    def test_tree_observer_failure_after_native_acceptance_keeps_ledger(self):
        class BrokenAnimator(object):
            @property
            def _DestructiblesAnimator__bodies(self):
                raise RuntimeError('animator body access failed')

        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = _authority_environment(manager)
        area.g_destructiblesAnimator = BrokenAnimator()
        destructibles_authority.BigWorld.wg_getDestructibleMatrix = (
            lambda *unused: _ItemMatrix(_Vector(2.0, 3.0, 4.0)))

        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area,
                'BigWorld': destructibles_authority.BigWorld,
                'Math': destructibles_authority.Math}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertTrue(destructibles_authority.destroy_tree(
                1, 22, 0, 0.25, 8.0, (10.0, 2.0, 20.0)))
            chunk = destructibles_authority._state['chunks'][22]
            self.assertEqual([manager.orders[0][2]], chunk['fallenTrees'])
            self.assertEqual({(0, None)}, chunk['keys'])
            self.assertEqual('pending',
                chunk['treePresentations'][0]['status'])
            self.assertTrue(
                destructibles_authority.is_destroyed(22, 0, None))

            # A later contact sees the committed first writer and must not send
            # another native order merely because observation failed.
            self.assertFalse(destructibles_authority.destroy_tree(
                1, 22, 0, -1.0, 2.0, (10.0, 2.0, 20.0)))

        self.assertEqual(1, len(manager.orders))
        self.assertEqual(1, len(manager.attempts))

    def test_tree_contact_repairs_a_stalled_body(self):
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = _authority_environment(manager)
        animator = area.g_destructiblesAnimator
        start_states = []

        def start_update():
            start_states.append(
                animator._DestructiblesAnimator__isUpdating)
            animator._DestructiblesAnimator__isUpdating = True
            animator._DestructiblesAnimator__updateCallbackID = 71

        animator._DestructiblesAnimator__startUpdate = start_update
        destructibles_authority.BigWorld.wg_getDestructibleMatrix = (
            lambda *unused: _ItemMatrix(_Vector(2.0, 3.0, 4.0)))
        native_order = manager.orderDestructibleDestroy

        def present_during_native_order(*args):
            native_order(*args)
            animator._DestructiblesAnimator__bodies.append({
                'spaceID': 1, 'chunkID': 22, 'destrIndex': 0})
            animator._DestructiblesAnimator__isUpdating = True
            animator._DestructiblesAnimator__updateCallbackID = None

        manager.orderDestructibleDestroy = present_during_native_order

        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area,
                'BigWorld': destructibles_authority.BigWorld,
                'Math': destructibles_authority.Math}):
            self.assertTrue(destructibles_authority.destroy_tree(
                1, 22, 0, 0.25, 8.0, (10.0, 2.0, 20.0)))

        self.assertEqual([False], start_states)
        self.assertTrue(animator._DestructiblesAnimator__isUpdating)
        self.assertEqual(
            71, animator._DestructiblesAnimator__updateCallbackID)
        self.assertEqual('presented', destructibles_authority._state[
            'chunks'][22]['treePresentations'][0]['status'])
        self.assertEqual(1, len(manager.orders))

    def test_tree_presentation_matrix_change_is_synchronous_receipt(self):
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = _authority_environment(manager)
        current = [_ItemMatrix(_Vector(2.0, 3.0, 4.0))]
        destructibles_authority.BigWorld.wg_getDestructibleMatrix = (
            lambda *unused: current[0])
        native_order = manager.orderDestructibleDestroy

        def move_matrix_during_native_order(*args):
            native_order(*args)
            current[0] = _ItemMatrix(_Vector(2.0, 3.0, 4.5))

        manager.orderDestructibleDestroy = move_matrix_during_native_order

        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area,
                'BigWorld': destructibles_authority.BigWorld,
                'Math': destructibles_authority.Math}):
            self.assertTrue(destructibles_authority.destroy_tree(
                1, 22, 0, 0.25, 8.0, (10.0, 2.0, 20.0)))

        self.assertEqual('presented', destructibles_authority._state[
            'chunks'][22]['treePresentations'][0]['status'])
        self.assertEqual(1, len(manager.orders))

    def test_tree_presentation_exact_wait_order_is_not_duplicated(self):
        manager = _Manager()
        manager.space_id = 1
        area = _authority_environment(manager)
        native_order = manager.orderDestructibleDestroy

        def queue_during_native_order(*args):
            native_order(*args)
            manager._DestructiblesManager__destructiblesWaitDestroy.setdefault(
                args[0], []).append((args[1], args[2], args[3]))

        manager.orderDestructibleDestroy = queue_during_native_order

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertTrue(destructibles_authority.destroy_tree(
                1, 22, 37, 0.25, 8.0, (10.0, 2.0, 20.0)))

        self.assertEqual(1, len(manager.orders))
        self.assertEqual('queued',
            destructibles_authority._state['chunks'][22][
                'treePresentations'][37]['status'])

    def test_controller_contact_uses_one_native_order_without_setter(self):
        class Controller(object):
            def __init__(self):
                self.destroyedFragiles = []
                self._AreaDestructibles__prevDestroyedFragiles = frozenset()
                self.setter_calls = 0

            def set_destroyedFragiles(self, unused_previous):
                self.setter_calls += 1
                raise AssertionError('controller setter must not be called')

        manager = _Manager()
        manager.controller = Controller()
        area = _authority_environment(manager)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertTrue(destructibles_authority.destroy_fragile(
                1, 22, 37, (10.0, 2.0, 20.0), False))

        encoded = 37 << 8
        self.assertEqual([(22, 3, encoded, True, False)], manager.orders)
        self.assertEqual([(37 << 8)],
                         manager.controller.destroyedFragiles)
        self.assertEqual(
            frozenset([encoded]),
            manager.controller._AreaDestructibles__prevDestroyedFragiles)
        self.assertEqual(0, manager.controller.setter_calls)
        self.assertTrue(destructibles_authority.is_destroyed(22, 37))

    def test_failed_entity_creation_is_not_permanently_deduplicated(self):
        manager = _Manager()
        area = _authority_environment(manager)
        results = [None, 900]
        destructibles_authority.BigWorld.createEntity = (
            lambda *unused: results.pop(0))

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            with self.assertRaisesRegex(RuntimeError, 'was not created'):
                destructibles_authority.destroy_fragile(
                    1, 22, 37, (10.0, 2.0, 20.0), False)
            self.assertNotIn(22, destructibles_authority._state['entities'])
            self.assertTrue(destructibles_authority.destroy_fragile(
                1, 22, 37, (10.0, 2.0, 20.0), False))

        self.assertIn(22, destructibles_authority._state['entities'])
        self.assertEqual(
            {'entityID': 900, 'state': 'pending'},
            destructibles_authority._state['entities'][22])

    def test_pending_controller_request_is_not_committed_or_duplicated(self):
        manager = _Manager()
        area = _authority_environment(manager)
        creates = []
        visible = {}
        destroyed = []

        def create(*unused):
            entity_id = 900 + len(creates)
            creates.append(entity_id)
            return entity_id

        destructibles_authority.BigWorld.createEntity = create
        destructibles_authority.BigWorld.entity = visible.get
        destructibles_authority.BigWorld.destroyEntity = destroyed.append

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertIsNone(destructibles_authority._ensure_chunk(1, 22))
            self.assertIsNone(destructibles_authority._ensure_chunk(1, 22))

        self.assertEqual([900], creates)
        self.assertEqual([], destroyed)
        self.assertEqual('pending',
                         destructibles_authority._state['entities'][22]['state'])

    def test_cross_chunk_prop_creates_controller_in_its_owned_chunk_once(self):
        manager = _Manager()
        area = _authority_environment(manager)
        controllers = {}
        manager.getController = controllers.get
        chunk_id = (127 << 8) | 127
        created = []

        def create(unused_type, unused_space, unused_vehicle, position, *unused):
            derived = ((int(position.x // 100.0) + 127) << 8) | (
                int(position.z // 100.0) + 127)
            created.append((derived, position.x, position.z))
            controllers[derived] = object()
            return 900

        destructibles_authority.BigWorld.createEntity = create
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            first = destructibles_authority._ensure_chunk(1, chunk_id)
            self.assertIs(first, destructibles_authority._ensure_chunk(
                1, chunk_id))
        self.assertIsNotNone(first)
        self.assertEqual([(chunk_id, 50.0, 50.0)], created)

    def test_visible_entity_without_controller_is_replaced_and_then_committed(self):
        manager = _Manager()
        area = _authority_environment(manager)
        creates = []
        visible = {}
        destroyed = []

        def create(*unused):
            entity_id = 900 + len(creates)
            creates.append(entity_id)
            return entity_id

        destructibles_authority.BigWorld.createEntity = create
        destructibles_authority.BigWorld.entity = visible.get
        destructibles_authority.BigWorld.destroyEntity = destroyed.append

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertIsNone(destructibles_authority._ensure_chunk(1, 22))
            visible[900] = object()
            self.assertIsNone(destructibles_authority._ensure_chunk(1, 22))
            controller = object()
            manager.controller = controller
            self.assertIs(
                controller, destructibles_authority._ensure_chunk(1, 22))

        self.assertEqual([900, 901], creates)
        self.assertEqual([900], destroyed)
        self.assertEqual(
            {'entityID': 901, 'state': 'ready'},
            destructibles_authority._state['entities'][22])

    def test_authority_does_not_replace_native_count_with_name_prefix(self):
        manager = _Manager()
        manager._DestructiblesManager__loadedChunkIDs = {}
        manager.controller = None
        manager.onChunkLoad = mock.Mock(
            side_effect=AssertionError('authority fabricated native count'))
        area = _authority_environment(manager)
        destructibles_authority.BigWorld.wg_getChunkDestrFilenames = mock.Mock(
            return_value=('named-tree-only',))

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertTrue(destructibles_authority.destroy_fragile(
                1, 22, 37, (10.0, 2.0, 20.0), False))

        manager.onChunkLoad.assert_not_called()
        destructibles_authority.BigWorld.wg_getChunkDestrFilenames.assert_not_called()
        self.assertEqual(1, len(manager.orders))

    def test_identified_destructible_native_rejection_is_not_passable(self):
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda unused: {'type': 3, 'health': 1})
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *unused: False)
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            with self.assertRaisesRegex(
                RuntimeError, 'native destructible destroy'):
                destructibles_sensor._try_destroy_destructible(
                    1, _mat_info_1513(
                        True, _Vector(), _Vector(0, 1, 0), 75,
                        'fence', 22, 37),
                    0.0, 6.0)

    def test_exact_1513_hit_preserves_chunk_and_item_order(self):
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda filename: (
                {'type': 3, 'health': 1} if filename == 'fence' else None))
        calls = []
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *args: calls.append(args) or True)
        destructibles_sensor.set_event_sink(lambda unused: True)
        hit_point = _Vector(10, 2, 20)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertTrue(destructibles_sensor._try_destroy_destructible(
                1, _mat_info_1513(
                    True, hit_point, _Vector(0, 1, 0), 75,
                    'fence', 22, 37),
                0.25, 6.0, True))

        self.assertEqual(1, len(calls))
        self.assertEqual((1, 22, 37), calls[0][:3])
        self.assertIs(hit_point, calls[0][3])
        self.assertTrue(calls[0][4])

    def test_material_contact_retries_frozen_event_after_native_acceptance(self):
        for kind, method_name, event_kind, mat_kind in (
                (1, 'destroy_tree', 'tree', None),
                (2, 'destroy_column', 'column', None),
                (3, 'destroy_fragile', 'fragile', None),
                (4, 'destroy_module', 'module', 75)):
            with self.subTest(kind=kind):
                destructibles_sensor._clear_runtime_registry()
                area = types.ModuleType('AreaDestructibles')
                area.g_destructiblesManager = types.SimpleNamespace(
                    isChunkLoaded=lambda unused: False)
                area.DESTR_TYPE_TREE = 1
                area.DESTR_TYPE_FALLING_ATOM = 2
                area.DESTR_TYPE_FRAGILE = 3
                area.DESTR_TYPE_STRUCTURE = 4
                area.g_cache = types.SimpleNamespace(
                    getDescByFilename=lambda unused: {
                        'type': kind, 'health': 10,
                        'modules': {75: {'health': 1}}})
                destroyed = set()
                native = mock.Mock(side_effect=lambda *unused:
                                   destroyed.add((22, 37)) or True)
                authority = types.SimpleNamespace(
                    is_destroyed=lambda chunk, item, mat=None:
                    (chunk, item) in destroyed)
                setattr(authority, method_name, native)
                sink = mock.Mock(side_effect=(
                    False, RuntimeError('transport unavailable'), True))
                destructibles_sensor.set_event_sink(sink)
                hit = _mat_info_1513(
                    True, _Vector(10, 2, 20), _Vector(0, 1, 0),
                    75, 'fence', 22, 37)
                with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                        mock.patch.object(destructibles_sensor,
                                          '_get_destr_authority',
                                          return_value=authority), \
                        mock.patch.object(destructibles_sensor,
                                          'validate_tree_identity_1513',
                                          return_value=True):
                    self.assertTrue(destructibles_sensor._try_destroy_destructible(
                        1, hit, 0.25, 6.0, False))
                    self.assertFalse(destructibles_sensor._try_destroy_destructible(
                        1, hit, 0.75, 8.0, True))
                    destructibles_sensor._retry_catalog_publications_1513(1)
                    self.assertIn((22, 37, mat_kind),
                        destructibles_sensor.g_offh_destr_catalog_publish_pending)
                    destructibles_sensor._retry_catalog_publications_1513(1)
                native.assert_called_once()
                self.assertEqual(3, sink.call_count)
                events = [call.args[0] for call in sink.call_args_list]
                self.assertTrue(all(event == events[0] for event in events))
                self.assertEqual({
                    'destructible_kind': event_kind, 'chunk_id': 22,
                    'item_index': 37, 'x': 10.0, 'y': 2.0, 'z': 20.0,
                    'fall_yaw': 0.25, 'speed': 6.0, 'is_shot': False,
                    **({'mat_kind': mat_kind} if mat_kind is not None else {}),
                }, events[0])
                self.assertEqual({},
                    destructibles_sensor.g_offh_destr_catalog_publish_pending)

    def test_new_space_discards_pending_publication_before_scanner_retry(self):
        area, bigworld, math_module, descriptor = self._scanner_tree_fixture()
        destructibles_sensor.g_offh_destr_runtime_space = 2
        sink = mock.Mock(return_value=False)
        destructibles_sensor.set_event_sink(sink)
        self.assertFalse(destructibles_sensor._publish_catalog_once_1513(
            'fragile', 12, 3, _Vector(10, 2, 20), 0.25, 6.0))
        sink.reset_mock()
        sink.return_value = True
        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area, 'BigWorld': bigworld,
                'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
        sink.assert_not_called()
        self.assertEqual(1, destructibles_sensor.g_offh_destr_runtime_space)
        self.assertFalse(getattr(destructibles_sensor,
                                'g_offh_destr_catalog_publish_pending', {}))

    def test_foreign_space_motion_does_not_replay_contact_backlog(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture()
        destructibles_sensor.g_offh_destr_runtime_space = 2
        sink = mock.Mock(return_value=False)
        destructibles_sensor.set_event_sink(sink)
        self.assertFalse(destructibles_sensor._publish_catalog_once_1513(
            'fragile', 12, 3, _Vector(), 0.25, 6.0))
        sink.reset_mock()
        sink.return_value = True
        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache,
                }), mock.patch.object(destructibles_sensor,
                    '_get_destr_authority', return_value=authority):
            destructibles_sensor._catalog_motion_proposal(
                1, _Vector(100, 0, 100), 0.0, 20.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=20.0)
        sink.assert_not_called()
        self.assertIn((12, 3, None),
            destructibles_sensor.g_offh_destr_catalog_publish_pending)

    def test_named_material_without_descriptor_isolates_exact_wire(self):
        filename = 'content/test/missing-destructible.model'
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=mock.Mock(return_value=None))
        authority = types.SimpleNamespace(
            is_destroyed=mock.Mock(return_value=False),
            destroy_fragile=mock.Mock(return_value=True))
        event_sink = mock.Mock(return_value=True)
        destructibles_sensor.set_event_sink(event_sink)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            for unused in range(2):
                self.assertFalse(
                    destructibles_sensor._try_destroy_destructible(
                        1, _mat_info_1513(
                            True, _Vector(), _Vector(0, 1, 0), 75,
                            filename, 22, 37),
                        0.0, 6.0, True))

        area.g_cache.getDescByFilename.assert_called_once_with(filename)
        authority.is_destroyed.assert_not_called()
        authority.destroy_fragile.assert_not_called()
        event_sink.assert_not_called()
        self.assertEqual(
            {(22, 37)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'material_descriptor'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_named_material_descriptor_exception_is_slot_local(self):
        filename = 'content/test/broken-descriptor.model'
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=mock.Mock(
                side_effect=RuntimeError('descriptor cache failed')))
        authority = types.SimpleNamespace(
            destroy_fragile=mock.Mock(return_value=True))

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertFalse(
                destructibles_sensor._try_destroy_destructible(
                    1, _mat_info_1513(
                        True, _Vector(), _Vector(0, 1, 0), 75,
                        filename, 22, 37),
                    0.0, 6.0, True))

        authority.destroy_fragile.assert_not_called()
        self.assertEqual(
            {(22, 37)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'material_descriptor'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_named_material_malformed_descriptor_is_slot_local(self):
        filename = 'content/test/malformed-descriptor.model'
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        payloads = iter((object(), {'type': 4, 'modules': object()}))
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda unused: next(payloads))
        authority = types.SimpleNamespace(
            destroy_module=mock.Mock(return_value=True))

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            for item_index in (37, 38):
                self.assertFalse(
                    destructibles_sensor._try_destroy_destructible(
                        1, _mat_info_1513(
                            True, _Vector(), _Vector(0, 1, 0), 73,
                            filename, 22, item_index),
                        0.0, 6.0, True))

        authority.destroy_module.assert_not_called()
        self.assertEqual(
            {(22, 37), (22, 38)},
            destructibles_sensor.g_offh_destr_isolated_slots)

    def test_anonymous_material_descriptor_exception_stays_retryable(self):
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=mock.Mock(
                side_effect=RuntimeError('anonymous descriptor unavailable')))

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertFalse(
                destructibles_sensor._try_destroy_destructible(
                    1, _mat_info_1513(
                        True, _Vector(), _Vector(0, 1, 0), 75,
                        '', 22, 37),
                    0.0, 6.0, True))

        self.assertNotIn(
            'g_offh_destr_isolated_slots', destructibles_sensor.__dict__)

    def test_v4_direct_hit_rejects_same_kind_different_resource(self):
        expected = 'content/test/expected-fence.model'
        alternate = 'content/test/alternate-fence.model'
        matrix = _ItemMatrix(_Vector(0.0, 0.0, 5.0))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)
        resources = {
            expected: {
                'kind': 'fragile',
                'boxes': [[-1, -1, -1, 1, 2, 1, None]],
            },
            alternate: {
                'kind': 'fragile',
                'boxes': [[-1, -1, -1, 1, 2, 1, None]],
            },
        }
        destructibles_sensor.set_catalog(_catalog(
            resources,
            [list(signature) + [expected, 0, 22, 0, 1.0]]))
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        descriptors = {
            expected: {'type': 3, 'health': 15},
            alternate: {'type': 3, 'health': 15},
        }
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=descriptors.get)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (expected,)
        bigworld.wg_getChunkMatrix = lambda *unused: types.SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: matrix
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 3
        bigworld.time = lambda: 10.0
        authority = types.SimpleNamespace(
            is_destroyed=mock.Mock(return_value=False),
            destroy_fragile=mock.Mock(return_value=True))
        event_sink = mock.Mock(return_value=True)
        destructibles_sensor.xrange = range
        destructibles_sensor.set_event_sink(event_sink)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            accepted = destructibles_sensor._try_destroy_destructible(
                1, _mat_info_1513(
                    True, _Vector(0.0, 0.0, 5.0), _Vector(0, 1, 0),
                    75, alternate, 22, 0),
                0.0, 12.0, True)

        self.assertFalse(accepted)
        authority.is_destroyed.assert_not_called()
        authority.destroy_fragile.assert_not_called()
        event_sink.assert_not_called()
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'filename_identity_conflict'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_v4_direct_structure_hit_requires_exact_catalog_module(self):
        filename = 'content/test/structure-wall.model'
        matrix = _ItemMatrix(_Vector(0.0, 0.0, 5.0))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'structure',
                'boxes': [[-1, -1, -1, 1, 2, 1, 73]],
            },
        }, [list(signature) + [filename, None, 22, 0, 1.0]]))
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        descriptor = {
            'type': 4,
            'modules': {73: {'health': 15}, 74: {'health': 15}},
        }
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.DESTRUCTIBLE_MATKIND = types.SimpleNamespace(
            NORMAL_MIN=73, NORMAL_MAX=86)
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: (
                descriptor if value == filename else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (filename,)
        bigworld.wg_getChunkMatrix = lambda *unused: types.SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: matrix
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 4
        bigworld.time = lambda: 10.0
        authority = types.SimpleNamespace(
            is_destroyed=mock.Mock(return_value=False),
            destroy_module=mock.Mock(return_value=True))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            accepted = destructibles_sensor._try_destroy_destructible(
                1, _mat_info_1513(
                    True, _Vector(0.0, 0.0, 5.0), _Vector(0, 1, 0),
                    74, filename, 22, 0),
                0.0, 12.0, True)

        self.assertFalse(accepted)
        authority.is_destroyed.assert_not_called()
        authority.destroy_module.assert_not_called()
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'catalog_module_identity'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_health_one_falling_atom_is_not_rejected_as_soft_tree(self):
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda filename: (
                {'type': 2, 'health': 1, 'mass': 10}
                if filename == 'streetlamp' else None))
        calls = []
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_column=lambda *args: calls.append(args) or True)
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            for is_shot in (False, True):
                self.assertTrue(
                    destructibles_sensor._try_destroy_destructible(
                        1, _mat_info_1513(
                            True, _Vector(), _Vector(0, 1, 0), 75,
                            'streetlamp', 22, 37),
                        0.25, 6.0, is_shot))

        self.assertEqual(2, len(calls))
        self.assertEqual([(1, 22, 37), (1, 22, 37)],
                         [call[:3] for call in calls])

    def test_exact_1513_structure_hit_preserves_chunk_and_item_order(self):
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda filename: (
                {'type': 4, 'modules': {73: {'health': 19}}}
                if filename == 'structure-wall' else None))
        calls = []
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_module=lambda *args: calls.append(args) or True)
        destructibles_sensor.set_event_sink(lambda unused: True)
        hit_point = _Vector(10, 2, 20)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertTrue(destructibles_sensor._try_destroy_destructible(
                1, _mat_info_1513(
                    True, hit_point, _Vector(0, 1, 0), 73,
                    'structure-wall', 22, 37),
                0.25, 6.0, False))

        self.assertEqual(1, len(calls))
        self.assertEqual((1, 22, 37, 73), calls[0][:4])
        self.assertIs(hit_point, calls[0][4])
        self.assertFalse(calls[0][5])

    def test_structure_hit_accepts_only_live_normal_descriptor_modules(self):
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 0
        area.DESTR_TYPE_FALLING_ATOM = 1
        area.DESTR_TYPE_FRAGILE = 2
        area.DESTR_TYPE_STRUCTURE = 3
        descriptors = {
            'structure-wall': {
                'type': 3, 'modules': {73: {'health': 19}}},
            'unknown-type': {
                'type': 99, 'modules': {73: {'health': 19}}},
        }
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=descriptors.get)
        authority = types.SimpleNamespace(
            is_destroyed=mock.Mock(return_value=False),
            destroy_module=mock.Mock(return_value=True))

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            for material in (71, 72, 74, 86, 87, 100, 128):
                self.assertFalse(
                    destructibles_sensor._try_destroy_destructible(
                        1, _mat_info_1513(
                            True, _Vector(), _Vector(0, 1, 0), material,
                            'structure-wall', 22, 37),
                        0.0, 6.0), material)
            self.assertFalse(destructibles_sensor._try_destroy_destructible(
                1, _mat_info_1513(
                    True, _Vector(), _Vector(0, 1, 0), 73,
                    'unknown-type', 22, 37),
                0.0, 6.0))

        authority.is_destroyed.assert_not_called()
        authority.destroy_module.assert_not_called()

    def test_catalog_rejects_non_normal_structure_material_namespaces(self):
        filename = 'content/Environment/structure/normal/lod0/wall.model'
        for material in (71, 72, 86, 87, 100, 128):
            catalog = _catalog({
                filename: {
                    'kind': 'structure',
                    'boxes': [[-1, 0, -1, 1, 2, 1, material]],
                },
            })
            with self.assertRaisesRegex(
                    ValueError, 'structure catalog material is invalid'):
                destructibles_sensor.set_catalog(catalog)

    def test_destroy_ledger_does_not_claim_native_collision_is_clear(self):
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda unused: {'type': 3, 'health': 1})
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: True)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertFalse(destructibles_sensor._try_destroy_destructible(
                1, _mat_info_1513(
                    True, _Vector(), _Vector(0, 1, 0), 75,
                    'fence', 22, 37), 0.0, 6.0))

    def test_exact_1513_miss_does_not_touch_destructibles_runtime(self):
        with mock.patch.dict(sys.modules, {'AreaDestructibles': None}):
            self.assertFalse(destructibles_sensor._try_destroy_destructible(
                1, _mat_info_1513(False), 0.0, 6.0))

    def test_material_hit_payload_rejects_legacy_or_unknown_width(self):
        for payload in (
                (_Vector(), _Vector(), 22, 37, 75, 'fence'),
                (True, _Vector(), _Vector(), 75, 'fence', 22, 37,
                 'extra')):
            with self.assertRaisesRegex(
                    RuntimeError, 'must contain 7 items'):
                destructibles_sensor._try_destroy_destructible(
                    1, payload, 0.0, 6.0)

        with self.assertRaisesRegex(RuntimeError, 'must be a tuple'):
            destructibles_sensor._try_destroy_destructible(
                1, list(_mat_info_1513(False)), 0.0, 6.0)

        payload = list(_mat_info_1513(False))
        payload[0] = 0
        with self.assertRaisesRegex(RuntimeError, 'collided flag must be bool'):
            destructibles_sensor._try_destroy_destructible(
                1, tuple(payload), 0.0, 6.0)

    def test_solid_probe_uses_1513_miss_sentinel(self):
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getMatInfoNearPoint = (
            lambda *unused: _mat_info_1513(False))

        with mock.patch.dict(sys.modules, {'BigWorld': bigworld}):
            self.assertFalse(destructibles_sensor._try_destroy_solid_hit(
                1, _Vector(), _Vector(0, 0, 2),
                _Vector(0, 0, -1), 0.0, 6.0))

    def test_solid_probe_uses_native_1513_surface_normal(self):
        bigworld = types.ModuleType('BigWorld')
        calls = []

        def material_probe(unused_space, start, stop, point, unused_cb):
            calls.append((start, stop, point))
            return _mat_info_1513(False)

        bigworld.wg_getMatInfoNearPoint = material_probe
        hit_point = _Vector(10, 2, 20)
        segment_start = _Vector(10, 2, 15)

        with mock.patch.dict(sys.modules, {'BigWorld': bigworld}):
            self.assertFalse(destructibles_sensor._try_destroy_solid_hit(
                1, segment_start, hit_point,
                _Vector(1, 0, 0), 0.0, 6.0))

        self.assertEqual(2, len(calls))
        start, stop, point = calls[0]
        self.assertEqual((7.0, 2.0, 20.0), (start.x, start.y, start.z))
        self.assertEqual((12.0, 2.0, 20.0), (stop.x, stop.y, stop.z))
        self.assertIs(hit_point, point)
        start, stop, point = calls[1]
        self.assertEqual((10.0, 2.0, 23.0), (start.x, start.y, start.z))
        self.assertEqual((10.0, 2.0, 18.0), (stop.x, stop.y, stop.z))
        self.assertIs(hit_point, point)

    def test_solid_probe_rejects_missing_surface_normal(self):
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getMatInfoNearPoint = (
            lambda *unused: _mat_info_1513(False))

        with mock.patch.dict(sys.modules, {'BigWorld': bigworld}):
            with self.assertRaisesRegex(
                    RuntimeError, 'surface normal is invalid'):
                destructibles_sensor._try_destroy_solid_hit(
                    1, _Vector(0, 0, -1), _Vector(), _Vector(),
                    0.0, 6.0)

    def test_redshire_field_fence_incoming_fallback_destroys_exact_fragile(self):
        # 34_redshire BSMO model 31, BSMI instance 1229 at the north base.
        filename = (
            'content/GatesAndFences/gafBR_002_FieldFence/normal/lod0/'
            'gafBR_002_FieldFence2.model')
        contact = _Vector(-10.171768, 2.622312, 399.907318)
        candidate_hit = _Vector(-9.921768, 2.622312, 399.907318)
        contact_normal = _Vector(1.0, 0.0, 0.0)
        calls = []

        def material_probe(unused_space, start, stop, point, unused_cb):
            calls.append((start, stop, point, unused_cb))
            if abs(start.z - point.z - 3.0) < 0.001:
                return _mat_info_1513(
                    True, candidate_hit, _Vector(-1.0, 0.0, 0.0), 73,
                    filename, 22, 37)
            return _mat_info_1513(False)

        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getMatInfoNearPoint = material_probe
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda value: (
                {'type': area.DESTR_TYPE_FRAGILE, 'health': 5,
                 'kineticDamageCorrection': 1.0}
                if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = (
            lambda scale, health: scale * health)
        destructibles_sensor.g_offh_destr_instances = {
            (22, 37): {'filename': filename.lower(), 'kind': 'fragile',
                       'boxes': (), 'item_scale': 1.0},
        }
        descriptor = _Strict1513Component(physics={'weight': 25000.0})
        authority_calls = []
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *args: authority_calls.append(args) or True)
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertTrue(destructibles_sensor._try_destroy_solid_hit(
                1, _Vector(-10.171768, 2.622312, 393.907318), contact,
                contact_normal, 0.0, 6.0, descriptor))

        self.assertEqual(2, len(calls))
        self.assertEqual((-13.171768, 2.622312, 399.907318),
                         (calls[0][0].x, calls[0][0].y, calls[0][0].z))
        self.assertEqual((-10.171768, 2.622312, 402.907318),
                         (calls[1][0].x, calls[1][0].y, calls[1][0].z))
        self.assertEqual(1, len(authority_calls))
        self.assertEqual((1, 22, 37), authority_calls[0][:3])
        self.assertIs(candidate_hit, authority_calls[0][3])

    def test_redshire_base_normal_probe_destroys_only_exact_module(self):
        # 34_redshire BSMO child model 259, BSMI instance 1245 at north base.
        filename = (
            'content/Buildings/bld000_base/normal/lod0/'
            'bld000_base.model')
        contact = _Vector(-6.952255, 2.676222, 404.814606)
        candidate_hit = _Vector(-6.952255, 2.676222, 405.214606)
        contact_normal = _Vector(0.0, 0.0, -1.0)
        calls = []

        def material_probe(unused_space, start, stop, point, unused_cb):
            calls.append((start, stop, point, unused_cb))
            return _mat_info_1513(
                True, candidate_hit, _Vector(0.0, 0.0, 1.0), 74,
                filename, 22, 37)

        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getMatInfoNearPoint = material_probe
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda value: (
                {'type': area.DESTR_TYPE_STRUCTURE,
                 'modules': {73: {'health': 15}, 74: {'health': 15},
                             75: {'health': 15}}}
                if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = (
            lambda scale, health: scale * health)
        destructibles_sensor.g_offh_destr_instances = {
            (22, 37): {'filename': filename.lower(), 'kind': 'structure',
                       'boxes': (), 'item_scale': 1.0},
        }
        descriptor = _Strict1513Component(physics={'weight': 25000.0})
        authority_calls = []
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_module=lambda *args: authority_calls.append(args) or True)
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertTrue(destructibles_sensor._try_destroy_solid_hit(
                1, _Vector(-6.952255, 2.676222, 398.814606), contact,
                contact_normal, 0.0, 6.0, descriptor))

        self.assertEqual(1, len(calls))
        self.assertEqual(1, len(authority_calls))
        self.assertEqual((1, 22, 37, 74), authority_calls[0][:4])
        self.assertIs(candidate_hit, authority_calls[0][4])

    def test_solid_candidate_gate_rejects_neighbour_and_illegal_module(self):
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        descriptors = {
            'nearby-fence': {'type': area.DESTR_TYPE_FRAGILE, 'health': 13},
            'base': {'type': area.DESTR_TYPE_STRUCTURE,
                     'modules': {73: {'health': 15}}},
        }
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: descriptors.get(value))
        contact = _Vector()
        normal = _Vector(0.0, 0.0, 1.0)
        tree = {'type': area.DESTR_TYPE_TREE, 'health': 20}
        descriptors['tree'] = tree

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertFalse(
                destructibles_sensor._solid_destructible_candidate_1513(
                    _mat_info_1513(
                        True, _Vector(0.0, 0.0, 0.5001), normal, 73,
                        'nearby-fence', 22, 1),
                    contact, normal))
            self.assertFalse(
                destructibles_sensor._solid_destructible_candidate_1513(
                    _mat_info_1513(
                        True, _Vector(0.0, 0.0, 0.2), normal, 74,
                        'base', 22, 2),
                    contact, normal))
            self.assertFalse(
                destructibles_sensor._solid_destructible_candidate_1513(
                    _mat_info_1513(
                        True, _Vector(0.0, 0.0, 0.2),
                        _Vector(1.0, 0.0, 0.0), 73,
                        'nearby-fence', 22, 3),
                    contact, normal))
            self.assertFalse(
                destructibles_sensor._solid_destructible_candidate_1513(
                    _mat_info_1513(
                        True, _Vector(0.0, 0.0, 0.2), normal, 70,
                        'nearby-fence', 22, 4),
                    contact, normal))
            self.assertFalse(
                destructibles_sensor._solid_destructible_candidate_1513(
                    _mat_info_1513(
                        True, _Vector(0.0, 0.0, 0.2), normal, 73,
                        'tree', 22, 5),
                    contact, normal))

    def test_solid_contact_descriptor_exception_is_slot_local(self):
        filename = 'content/Environment/broken_fragile.model'
        point = _Vector(0.0, 0.0, 0.2)
        normal = _Vector(0.0, 0.0, 1.0)
        raw = _mat_info_1513(
            True, point, normal, 73, filename, 22, 37)
        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4

        def fail_lookup(unused):
            raise RuntimeError('descriptor cache unavailable')

        area.g_cache = types.SimpleNamespace(
            getDescByFilename=fail_lookup)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getMatInfoNearPoint = lambda *unused: raw

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertFalse(destructibles_sensor._try_destroy_solid_hit(
                1, _Vector(0.0, 0.0, -2.0), point, normal,
                0.0, 6.0))

        self.assertIn(
            (22, 37), destructibles_sensor.g_offh_destr_isolated_slots)

    def test_stock_crushable_second_descriptor_exception_is_slot_local(self):
        filename = 'content/Environment/broken_fragile.model'
        point = _Vector(0.0, 0.0, 0.2)
        normal = _Vector(0.0, 0.0, 1.0)
        raw = _mat_info_1513(
            True, point, normal, 73, filename, 22, 37)
        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        lookups = []

        def lookup(unused):
            lookups.append(True)
            if len(lookups) == 1:
                return {'type': 3, 'health': 5,
                        'kineticDamageCorrection': 0.0}
            raise RuntimeError('descriptor cache became unavailable')

        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lookup, unitVehicleMass=1000.0)
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: health
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getMatInfoNearPoint = lambda *unused: raw
        type_descriptor = _Strict1513Component(
            physics=_Strict1513Component(weight=25000.0))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'BigWorld': bigworld}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertFalse(destructibles_sensor._try_destroy_solid_hit(
                1, _Vector(0.0, 0.0, -2.0), point, normal,
                0.0, 6.0, type_descriptor))

        self.assertEqual(2, len(lookups))
        self.assertIn(
            (22, 37), destructibles_sensor.g_offh_destr_isolated_slots)

    def test_anonymous_solid_descriptor_exception_remains_retryable(self):
        state = {'fail': True}
        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4

        def lookup(unused):
            if state['fail']:
                raise RuntimeError('anonymous descriptor is pending')
            return {'type': 3, 'health': 5}

        area.g_cache = types.SimpleNamespace(getDescByFilename=lookup)
        raw = _mat_info_1513(
            True, _Vector(0.0, 0.0, 0.2), _Vector(0.0, 0.0, 1.0),
            73, '', 22, 37)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertFalse(
                destructibles_sensor._solid_destructible_candidate_1513(
                    raw, _Vector(), _Vector(0.0, 0.0, 1.0)))
            self.assertFalse(destructibles_sensor.is_isolated_1513(22, 37))
            state['fail'] = False
            self.assertTrue(
                destructibles_sensor._solid_destructible_candidate_1513(
                    raw, _Vector(), _Vector(0.0, 0.0, 1.0)))

    def test_tree_shot_descriptor_exception_stops_without_callback_escape(self):
        filename = 'speedtree/test/oak.spt'
        impact = _Vector(0.0, 0.0, 5.0)
        raw = _mat_info_1513(
            True, impact, _Vector(0.0, 1.0, 0.0), 73,
            filename, 22, 37)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = lambda *unused: (impact,)
        bigworld.wg_getMatInfoNearPoint = lambda *unused: raw
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4

        def fail_lookup(unused):
            raise RuntimeError('tree descriptor cache unavailable')

        area.g_cache = types.SimpleNamespace(
            getDescByFilename=fail_lookup)
        events = []
        destructibles_sensor.set_event_sink(
            lambda event: events.append(event) or True)
        shot = types.SimpleNamespace(shell=types.SimpleNamespace(
            kind='ARMOR_PIERCING'))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            result = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0.0, 0.0, 20.0),
                _Vector(0.0, 0.0, 1.0), shot)

        self.assertEqual(5.0, result['world_distance'])
        self.assertEqual(5.0, result['stop_distance'])
        self.assertEqual([], events)
        self.assertIn(
            (22, 37), destructibles_sensor.g_offh_destr_isolated_slots)

    def test_accepted_native_shot_second_descriptor_failure_is_terminal(self):
        filename = 'content/Environment/fragile.model'
        impact = _Vector(0.0, 0.0, 5.0)
        raw = _mat_info_1513(
            True, impact, _Vector(0.0, 1.0, 0.0), 73,
            filename, 22, 37)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = lambda *unused: (impact,)
        bigworld.wg_getMatInfoNearPoint = lambda *unused: raw
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        descriptor = {'type': 3, 'health': 5}
        lookups = []

        def lookup(unused):
            lookups.append(True)
            if len(lookups) <= 2:
                return descriptor
            raise RuntimeError('post-accept descriptor cache unavailable')

        area.g_cache = types.SimpleNamespace(getDescByFilename=lookup)
        destroyed = []
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *args: destroyed.append(args) or True)
        events = []
        destructibles_sensor.set_event_sink(
            lambda event: events.append(event) or True)
        shot = types.SimpleNamespace(shell=types.SimpleNamespace(
            kind='ARMOR_PIERCING'))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            result = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0.0, 0.0, 20.0),
                _Vector(0.0, 0.0, 1.0), shot)

        self.assertEqual(3, len(lookups))
        self.assertEqual(1, len(destroyed))
        self.assertEqual(1, len(events))
        self.assertEqual(result['world_distance'], result['stop_distance'])
        self.assertTrue(result['stopped_by_destructible'])
        self.assertIn(
            (22, 37), destructibles_sensor.g_offh_destr_isolated_slots)

    def test_malformed_shot_through_descriptor_is_conservative(self):
        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_STRUCTURE = 4

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertIsNone(
                destructibles_sensor._scaled_shot_through_health_1513(
                    {'type': 4, 'modules': {73: object()}}, 73, 1.0))
            self.assertIsNone(
                destructibles_sensor._scaled_shot_through_health_1513(
                    {'type': 3, 'health': object()}, 73, 1.0))

    def test_vehicle_cap_does_not_expose_catalog_prop_one_cm_behind(self):
        destructibles_sensor.xrange = range
        filename = 'content/Environment/behind_vehicle.model'
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                # The exact unpadded entrance is z=5.01, just behind the
                # vehicle-capped endpoint at z=5.0.
                'boxes': [[-1.0, -1.0, 5.01, 1.0, 2.0, 6.0, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        instance = {
            'filename': filename.lower(),
            'descriptor_filename': filename,
            'kind': 'fragile',
            'boxes': destructibles_sensor._world_catalog_boxes(
                record, _ItemMatrix(), _Vector(), math_module),
            'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 1): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 1), instance)
        bigworld = types.SimpleNamespace(
            wg_collideSegment=lambda *unused: None,
            time=lambda: 10.0)
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *unused: self.fail(
                'vehicle cap exposed a prop behind it'))
        shot = types.SimpleNamespace(shell=types.SimpleNamespace(
            kind='ARMOR_PIERCING'))

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            result = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0, 0, 5),
                _Vector(0, 0, 1), shot)

        self.assertIsNone(result['stop_distance'])
        self.assertEqual(99999.0, result['world_distance'])

    def test_typed_native_shot_requires_registered_scale_and_exact_case(self):
        filename = 'content/Environment/MixedCaseFragile.model'
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        point = _Vector(0.0, 0.5, 5.0)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = lambda *unused: (
            point, _Vector(0.0, 0.0, -1.0))
        bigworld.wg_getMatInfoNearPoint = lambda *unused: _mat_info_1513(
            True, point, _Vector(0, 1, 0), 73, filename, 22, 1)
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        lookups = []
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: (
                lookups.append(value) or
                ({'type': 3, 'health': 5} if value == filename else None)))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))
        shot = types.SimpleNamespace(shell=types.SimpleNamespace(
            kind='ARMOR_PIERCING'))

        for descriptor_filename, should_continue in (
                (None, False), (filename.lower(), False), (filename, True)):
            destructibles_sensor.g_offh_destr_instances = ({
                (22, 1): {'filename': filename.lower(),
                          'descriptor_filename': descriptor_filename,
                          'kind': 'fragile', 'boxes': (),
                          'item_scale': 1.0}}
                if descriptor_filename is not None else {})
            destroyed = set()
            authority = types.SimpleNamespace(
                is_destroyed=lambda chunk, item, mat=None: (
                    (chunk, item, mat) in destroyed),
                destroy_fragile=lambda space, chunk, item, hit, is_shot: (
                    destroyed.add((chunk, item, None)) or True))
            with mock.patch.dict(
                    sys.modules, {'BigWorld': bigworld,
                                  'AreaDestructibles': area,
                                  'DestructiblesCache': cache,
                                  'Math': math_module}), \
                    mock.patch.object(
                        destructibles_sensor, '_get_destr_authority',
                        return_value=authority):
                result = destructibles_sensor.shot_world_distance(
                    bigworld, 1, _Vector(), _Vector(0, 0, 20),
                    _Vector(0, 0, 1), shot)
            self.assertEqual(should_continue,
                             result['continue_from'] is not None)

        self.assertTrue(lookups)
        self.assertEqual({filename}, set(lookups))

    def test_typed_native_felled_trees_are_transparent_without_wall(self):
        filenames = (
            'speedtree/45_North_America/Maple.spt',
            'speedtree/45_North_America/Oak.spt')
        tree_hits = (
            (_Vector(0.0, 0.0, 5.0), 1, filenames[0]),
            (_Vector(0.0, 0.0, 5.05), 2, filenames[1]))
        wall = _Vector(0.0, 0.0, 5.1)
        bigworld = types.ModuleType('BigWorld')

        def collide(unused_space, unused_start, unused_end, unused_mask,
                    collision_filter=None):
            for point, item_index, unused_filename in tree_hits:
                if (collision_filter is None or
                        collision_filter(71, 0, item_index, 22)):
                    return point, _Vector(0.0, 0.0, -1.0)
            if (collision_filter is None or
                    collision_filter(1, 0, -1, -1)):
                return wall, _Vector(0.0, 0.0, -1.0)
            return None

        def material_probe(unused_space, unused_start, unused_stop, point,
                           unused_callback):
            for tree_point, item_index, filename in tree_hits:
                if point is tree_point:
                    return _mat_info_1513(
                        True, point, _Vector(0, 1, 0), 71,
                        filename, 22, item_index)
            return _mat_info_1513(False)

        bigworld.wg_collideSegment = collide
        bigworld.wg_getMatInfoNearPoint = material_probe
        manager = _Manager()
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 1, 'health': 20} if value in filenames else None))
        destructibles_sensor.set_event_sink(lambda unused: True)

        for shell_kind in (
                'ARMOR_PIERCING', 'ARMOR_PIERCING_CR',
                'ARMOR_PIERCING_HE', 'HOLLOW_CHARGE', 'HIGH_EXPLOSIVE'):
            calls = []
            authority = types.SimpleNamespace(
                is_destroyed=lambda unused_chunk, unused_item,
                unused_mat=None: True,
                destroy_tree=lambda *args: calls.append(args) or True)
            shot = types.SimpleNamespace(shell=types.SimpleNamespace(
                kind=shell_kind))
            with mock.patch.dict(
                    sys.modules, {'BigWorld': bigworld,
                                  'AreaDestructibles': area}), \
                    mock.patch.object(
                        destructibles_sensor, '_get_destr_authority',
                        return_value=authority):
                first = destructibles_sensor.shot_world_distance(
                    bigworld, 1, _Vector(), _Vector(0, 0, 20),
                    _Vector(0, 0, 1), shot)
                repeated = destructibles_sensor.shot_world_distance(
                    bigworld, 1, _Vector(), _Vector(0, 0, 20),
                    _Vector(0, 0, 1), shot)

            # Both trees were already felled this round, so no shell family
            # pays for their residual skin and the wall behind them still
            # owns the stop.
            for result in (first, repeated):
                self.assertAlmostEqual(5.1, result['stop_distance'])
                self.assertIsNone(result['continue_from'])
                self.assertEqual(0.0, result['piercing_loss'])
                self.assertFalse(result['stopped_by_destructible'])
            self.assertEqual([], calls, shell_kind)

    def test_anonymous_he_surface_recovery_requires_exact_native_hit(self):
        original = _mat_info_1513(False, _Vector(), _Vector(), 0, '', 0, 0)
        point = _Vector(0, 0, 5)
        key = (73, 0, 1, 22)
        def collide(space, start, end, mask, keep):
            return (point, _Vector(0, 1, 0)) if keep(*key) else None
        bw = types.SimpleNamespace(wg_collideSegment=collide)
        measured = lambda stage, function, *args: function(*args)
        with mock.patch.object(destructibles_sensor, 'resolve_native_item_name_1513',
                return_value=('exact', 'content/Environment/fence.model')):
            hit = destructibles_sensor._recover_shot_material_1513(measured,
                bw, 1, _Vector(), _Vector(0,0,10), (point, _Vector()),
                original, lambda *surface: True)
            self.assertEqual((73, 'content/Environment/fence.model', 1, 22), hit[3:])
            # A nearby prop behind the authoritative wall cannot inherit its hit.
            hit = destructibles_sensor._recover_shot_material_1513(measured,
                bw, 1, _Vector(), _Vector(0,0,10), (_Vector(0,0,4), _Vector()),
                original, lambda *surface: True)
            self.assertIs(original, hit)

    def test_coincident_native_identities_do_not_guess_a_destroy_target(self):
        original = _mat_info_1513(False, _Vector(), _Vector(), 0, '', 0, 0)
        point = _Vector(0,0,5)
        def collide(space, start, end, mask, keep):
            values = [keep(73,0,item,22) for item in (1,2)]
            return (point, _Vector(0,1,0)) if any(values) else None
        bw = types.SimpleNamespace(wg_collideSegment=collide)
        with mock.patch.object(destructibles_sensor, 'resolve_native_item_name_1513',
                return_value=('exact', 'content/Environment/fence.model')):
            hit = destructibles_sensor._recover_shot_material_1513(
                lambda stage, function, *args: function(*args), bw, 1,
                _Vector(), _Vector(0,0,10), (point,_Vector()), original,
                lambda *surface: True)
        self.assertIs(original, hit)

    def test_anonymous_stone_skin_can_recover_its_exact_authored_identity(self):
        original = _mat_info_1513(True, _Vector(), _Vector(), 111, '', 58416, 1759988)
        point = _Vector(0, 0, 5)
        key = (111, 0, 38, 31618)
        bw = types.SimpleNamespace(wg_collideSegment=lambda space, start, end, mask, keep:
            (point, _Vector(0, 1, 0)) if keep(*key) else None)
        with mock.patch.object(destructibles_sensor, 'resolve_native_item_name_1513',
                return_value=('exact', 'content/Environment/wall.model')):
            result = destructibles_sensor._recover_shot_material_1513(
                lambda stage, function, *args: function(*args), bw, 1,
                _Vector(), _Vector(0, 0, 10), (point, _Vector()), original,
                lambda *surface: True)
        self.assertEqual((111, 'content/Environment/wall.model', 38, 31618), result[3:])

    def test_generic_material_with_pending_name_does_not_invent_a_descriptor(self):
        original = _mat_info_1513(True, _Vector(), _Vector(), 111, '', 58416, 1759988)
        point = _Vector(0, 0, 5)
        bw = types.SimpleNamespace(wg_collideSegment=lambda space, start, end, mask, keep:
            (point, _Vector()) if keep(111, 0, 38, 31618) else None)
        with mock.patch.object(destructibles_sensor, 'resolve_native_item_name_1513',
                return_value=('pending', None)):
            result = destructibles_sensor._recover_shot_material_1513(
                lambda stage, function, *args: function(*args), bw, 1,
                _Vector(), _Vector(0, 0, 10), (point, _Vector()), original,
                lambda *surface: True)
        self.assertIs(original, result)

    def test_anonymous_he_recovery_uses_the_real_bounded_observer(self):
        point = _Vector(0, 0, 5)
        key = (111, 0, 38, 31618)
        def collide(space, start, end, mask, keep=None):
            return (point, _Vector(0, 1, 0)) if keep is None or keep(*key) else None
        bw = types.SimpleNamespace(wg_collideSegment=collide,
            wg_getMatInfoNearPoint=lambda *args: _mat_info_1513(
                True, point, _Vector(), 111, '', 58416, 1759988))
        profiler_calls = []
        def profiled(stage, function, *args):
            profiler_calls.append(stage)
            return function(*args)
        # The real wrapper has call(), not append(). Exercise both layers,
        # including pending identity and accepted exact-resource recovery.
        for outer in (None, types.SimpleNamespace(call=profiled)):
            for status, filename in (('exact', 'content/Environment/wall.model'),
                                     ('pending', None)):
                with self.subTest(profiled=outer is not None, status=status):
                    with mock.patch.dict(destructibles_sensor.__dict__, {'_destructible_catalog': {}}), \
                            mock.patch.object(destructibles_sensor, '_catalog_shot_intersection', return_value=None), \
                            mock.patch.object(destructibles_sensor, '_stream_baked_shot_instance_1513', return_value=None), \
                            mock.patch.object(destructibles_sensor, '_validated_tree_shot_identity_1513', return_value=None), \
                            mock.patch.object(destructibles_sensor, '_already_broken_shot_surface_1513', return_value=None), \
                            mock.patch.object(destructibles_sensor, 'resolve_native_item_name_1513', return_value=(status, filename)), \
                            mock.patch.object(destructibles_sensor, '_try_destroy_destructible', return_value=False) as destroy:
                        result = destructibles_sensor.shot_world_distance(
                            bw, 1, _Vector(), _Vector(0, 0, 10), _Vector(0, 0, 1),
                            types.SimpleNamespace(shell=types.SimpleNamespace(kind='HIGH_EXPLOSIVE')), outer)
                    self.assertAlmostEqual(5., result['stop_distance'])
                    rows = [x for x in result['collision_evidence']
                            if x['stage'] == 'native.projectile.identity_resource']
                    self.assertEqual(1, len(rows))
                    self.assertEqual((31618, 38, status),
                                     (rows[0]['chunk'], rows[0]['item'], rows[0]['status']))
                    self.assertLessEqual(len(result['collision_evidence']), 24)
                    if status == 'exact':
                        self.assertEqual((111, filename, 38, 31618), destroy.call_args.args[1][3:])
        self.assertIn('native.projectile.identity', profiler_calls)

    def _standing_tree_shot(self, tree_health, item_scale, shell_kind):
        """Fire one shell at a single standing #1513 SpeedTree."""
        filename = 'speedtree/45_North_America/Maple.spt'
        tree_point = _Vector(0.0, 0.0, 5.0)
        wall = _Vector(0.0, 0.0, 9.0)
        matrix_queries = []
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        bigworld = types.ModuleType('BigWorld')

        def collide(unused_space, unused_start, unused_end, unused_mask,
                    collision_filter=None):
            if (collision_filter is None or
                    collision_filter(71, 0, 1, 22)):
                return tree_point, _Vector(0.0, 0.0, -1.0)
            return wall, _Vector(0.0, 0.0, -1.0)

        bigworld.wg_collideSegment = collide

        def material(unused_space, unused_start, unused_stop, point,
                     unused_callback):
            if abs(float(point.z) - 5.0) <= 0.01:
                return _mat_info_1513(
                    True, point, _Vector(0, 1, 0), 71, filename, 22, 1)
            return _mat_info_1513(
                True, point, _Vector(0, 1, 0), 5, '', 0, 0)

        bigworld.wg_getMatInfoNearPoint = material

        def item_matrix(space_id, chunk_id, item_index):
            matrix_queries.append((space_id, chunk_id, item_index))
            return _ItemMatrix(scale=item_scale)

        bigworld.wg_getDestructibleMatrix = item_matrix
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = _Manager()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 1, 'health': tree_health}
                if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))
        destructibles_sensor.set_event_sink(lambda unused: True)
        felled = []
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_tree=lambda *args: felled.append(args) or True)
        shot = types.SimpleNamespace(shell=types.SimpleNamespace(
            kind=shell_kind))
        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            result = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0, 0, 20),
                _Vector(0, 0, 1), shot)
        return result, felled, matrix_queries

    def test_standing_trees_are_transparent_to_all_shells_without_penalty(self):
        for shell_kind in ('ARMOR_PIERCING', 'ARMOR_PIERCING_CR',
                           'ARMOR_PIERCING_HE', 'HIGH_EXPLOSIVE', 'HOLLOW_CHARGE'):
            for health, scale in ((18, 1.0), (20, 1.0), (1000, 2.0)):
                result, felled, queries = self._standing_tree_shot(
                    health, scale, shell_kind)
                self.assertEqual([], felled, shell_kind)
                # The real wall behind the tree owns the stop. Ram health and
                # scale neither detonate HE/HEAT nor take 25 mm from AP.
                self.assertAlmostEqual(9.0, result['stop_distance'])
                self.assertIsNone(result['continue_from'])
                self.assertEqual(0.0, result['piercing_loss'])
                self.assertFalse(result['stopped_by_destructible'])
                self.assertEqual([], queries)

    def _falling_pole_shot_fixture(self, boxes, filename=None):
        """Register one exact #1513 falling atom with a live catalog OBB."""
        filename = filename or (
            'content/Environment/envAM_009_Poles/normal/lod0/'
            'envAM_009_Poles_01.model')
        destructibles_sensor.xrange = range
        destructibles_sensor.set_catalog(_catalog({
            filename: {'kind': 'falling', 'boxes': boxes},
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        instance = {
            'filename': filename.lower(),
            'descriptor_filename': filename,
            'kind': 'falling',
            'item_scale': 1.0,
            'boxes': destructibles_sensor._world_catalog_boxes(
                record, _ItemMatrix(), _Vector(), math_module),
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 1): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 1), instance)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 2, 'health': 18} if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))
        return filename, math_module, area, cache

    @staticmethod
    def _filtered_world_ray(surfaces):
        """Reproduce the #1513 filtered ``wg_collideSegment`` contract.

        ``surfaces`` are ``(distance, chunk, item, material)`` in ray order.
        The optional fifth argument is the engine's keep-callback, which is
        invoked with ``(matKind, collFlags, itemIndex, chunkID)``.
        """
        def collide(space_id, start, end, flags, keep=None):
            for distance, chunk, item, material in surfaces:
                if keep is not None and not keep(material, 0, item, chunk):
                    continue
                return (_Vector(0.0, 0.0, distance),
                        _Vector(0.0, 0.0, -1.0))
            return None
        return collide

    def test_native_standing_pole_and_lamp_do_not_detonate_he_or_heat(self):
        for shell_kind in ('ARMOR_PIERCING', 'HIGH_EXPLOSIVE', 'HOLLOW_CHARGE'):
            filename, math_module, area, cache = self._falling_pole_shot_fixture(
                [[-0.5, -1.0, 4.0, 0.5, 2.0, 6.0, None]])
            # Deliberately inside the pole's conservative OBB: skipping the
            # entire box would lose this real wall, so filter the exact skin.
            wall_z = 4.25
            bigworld = types.SimpleNamespace(time=lambda: 10.,
                wg_collideSegment=self._filtered_world_ray(
                    ((4., 22, 1, 72), (wall_z, 0, 0, 5))))
            bigworld.wg_getMatInfoNearPoint = lambda space, start, end, point, callback: (
                _mat_info_1513(True, point, _Vector(0, 1, 0), 72, filename, 22, 1)
                if point.z == 4. else
                _mat_info_1513(True, point, _Vector(0, 1, 0), 5, '', 0, 0))
            destroyed = set()
            orders = []
            def destroy(*args):
                orders.append(args)
                destroyed.add((args[1], args[2]))
                return True
            authority = types.SimpleNamespace(
                is_destroyed=lambda chunk, item, mat=None: (chunk, item) in destroyed,
                destroy_column=destroy)
            destructibles_sensor.set_event_sink(lambda unused: True)
            shot = types.SimpleNamespace(shell=types.SimpleNamespace(kind=shell_kind))
            with mock.patch.dict(sys.modules, {
                    'BigWorld': bigworld, 'AreaDestructibles': area,
                    'Math': math_module, 'DestructiblesCache': cache}), \
                    mock.patch.object(destructibles_sensor, '_get_destr_authority',
                                      return_value=authority):
                result = destructibles_sensor.shot_world_distance(
                    bigworld, 1, _Vector(), _Vector(0, 0, 20), _Vector(0, 0, 1), shot)
            self.assertEqual(1, len(orders))
            self.assertEqual(wall_z, result['stop_distance'])
            self.assertEqual(0., result['piercing_loss'])
            self.assertFalse(result['stopped_by_destructible'])

    def test_transparent_poles_require_exact_resource_family_and_falling_type(self):
        area = types.SimpleNamespace(DESTR_TYPE_FALLING_ATOM=2)
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            for family, model in (
                    ('env413_StreetLamp', 'env413_StreetLamp1.model'),
                    ('env414_Pole', 'env414_Pole.model'),
                    ('envAM_009_Poles', 'envAM_009_Poles_01.model'),
                    ('envF_001_FactoryClock', 'envF_008_FactoryLamppost.model')):
                name = 'content/Environment/%s/normal/lod0/%s' % (family, model)
                self.assertTrue(destructibles_sensor._shot_transparent_pole_1513(
                    {'type': 2, 'health': 1000}, name))
                self.assertFalse(destructibles_sensor._shot_transparent_pole_1513(
                    {'type': 3}, name))
            for name in (
                    'content/Environment/envAM_008_PostBox/normal/lod0/envAM_008_PostBox_01.model',
                    'content/GatesAndFences/gaf023_ForgedFence/normal/lod0/gaf023_ForgedFence_end.model',
                    'content/Environment/envF_001_FactoryClock/normal/lod0/envF_001_FactoryClock.model',
                    'content/Buildings/PoleHouse/normal/lod0/PoleHouse.model'):
                self.assertFalse(destructibles_sensor._shot_transparent_pole_1513(
                    {'type': 2}, name))

    def test_broken_falling_atom_skin_no_longer_stops_a_later_shell(self):
        """A felled pole keeps its native skin; retail stops colliding with it."""
        filename, math_module, area, cache = self._falling_pole_shot_fixture(
            [[-0.5, -1.0, 4.0, 0.5, 2.0, 6.0, None]])
        surfaces = ((4.0, 22, 1, 72), (9.0, 0, 0, 5))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = self._filtered_world_ray(surfaces)
        bigworld.time = lambda: 10.0

        def material(space_id, start, near, point, unused_filter):
            if abs(float(point.z) - 4.0) <= 0.01:
                return _mat_info_1513(
                    True, point, _Vector(0, 1, 0), 72, filename, 22, 1)
            return _mat_info_1513(
                True, point, _Vector(0, 1, 0), 5, '', 0, 0)

        bigworld.wg_getMatInfoNearPoint = material
        destructibles_sensor.set_event_sink(lambda unused: True)
        orders = []
        authority = types.SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: (
                (chunk, item) == (22, 1)),
            destroy_column=lambda *args: orders.append(args) or True)
        shot = types.SimpleNamespace(shell=types.SimpleNamespace(
            kind='ARMOR_PIERCING'))
        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            result = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0, 0, 20),
                _Vector(0, 0, 1), shot)

        # The wall behind the debris owns the stop, and the removed pole
        # neither charges penetration nor is destroyed a second time.
        self.assertEqual([], orders)
        self.assertAlmostEqual(9.0, result['stop_distance'])
        self.assertEqual(0.0, result['piercing_loss'])
        self.assertFalse(result['stopped_by_destructible'])

    def test_destroyed_item_without_exact_exit_still_passes_the_shell(self):
        """An admitted shot may not end on an item it has just removed."""
        filename, math_module, area, cache = self._falling_pole_shot_fixture(
            [[-0.5, -1.0, 12.0, 0.5, 2.0, 14.0, None]],
            filename='content/Environment/envAM_008_PostBox/normal/lod0/envAM_008_PostBox_01.model')
        surfaces = ((4.0, 22, 1, 72), (9.0, 0, 0, 5))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = self._filtered_world_ray(surfaces)
        bigworld.time = lambda: 10.0

        def material(space_id, start, near, point, unused_filter):
            if abs(float(point.z) - 4.0) <= 0.01:
                return _mat_info_1513(
                    True, point, _Vector(0, 1, 0), 72, filename, 22, 1)
            return _mat_info_1513(
                True, point, _Vector(0, 1, 0), 5, '', 0, 0)

        bigworld.wg_getMatInfoNearPoint = material
        destructibles_sensor.set_event_sink(lambda unused: True)
        destroyed = set()
        authority = types.SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: (
                (chunk, item) in destroyed),
            destroy_column=lambda space, chunk, item, yaw, vel, hit: (
                destroyed.add((chunk, item)) or True))
        shot = types.SimpleNamespace(shell=types.SimpleNamespace(
            kind='ARMOR_PIERCING'))
        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            result = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0, 0, 20),
                _Vector(0, 0, 1), shot)

        # The registered OBB does not cover this contact, so no exact exit
        # exists.  The proved next surface owns the resume distance instead.
        self.assertEqual({(22, 1)}, destroyed)
        self.assertIsNone(result['stop_distance'])
        self.assertEqual(25.0, result['piercing_loss'])
        self.assertAlmostEqual(4.0, result['loss_distance'])
        self.assertLess(result['continue_from'], 9.0)
        self.assertGreater(result['continue_from'], 8.99)

    def test_broken_surface_filter_hides_only_the_accepted_material(self):
        """A broken module may not make its intact siblings transparent."""
        item_wide = destructibles_sensor._transparent_shot_surface_filter_1513(
            {(22, 1, None)})
        self.assertFalse(item_wide(73, 0, 1, 22))
        self.assertFalse(item_wide(74, 0, 1, 22))
        self.assertTrue(item_wide(87, 0, 1, 22))
        self.assertTrue(item_wide(100, 0, 1, 22))
        self.assertTrue(item_wide(73, 0, 2, 22))
        module_only = \
            destructibles_sensor._transparent_shot_surface_filter_1513(
                {(22, 1, 73)})
        self.assertFalse(module_only(73, 0, 1, 22))
        self.assertTrue(module_only(74, 0, 1, 22))
        # A malformed native tuple never hides a surface.
        self.assertTrue(module_only('x', 0, 1, 22))
        self.assertTrue(module_only(73, 0))

    def test_unknown_shell_kind_and_missing_descriptor_stop_fail_closed(self):
        self.assertIsNone(destructibles_sensor._shot_kind_1513(
            types.SimpleNamespace(shell=types.SimpleNamespace(kind='LASER'))))
        self.assertIsNone(destructibles_sensor._shot_kind_1513(
            types.SimpleNamespace(shell=types.SimpleNamespace())))
        self.assertIsNone(
            destructibles_sensor._scaled_shot_through_health_1513(
                None, 73, 1.0))

    def test_direct_shot_resource_conflict_stays_on_the_native_surface(self):
        expected = 'content/test/expected-fence.model'
        alternate = 'content/test/alternate-fence.model'
        impact = _Vector(0.0, 0.0, 5.0)
        matrix = _ItemMatrix(impact)
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)
        destructibles_sensor.set_catalog(_catalog({
            expected: {
                'kind': 'fragile',
                'boxes': [[-1, -1, -1, 1, 2, 1, None]],
            },
            alternate: {
                'kind': 'fragile',
                'boxes': [[-1, -1, -1, 1, 2, 1, None]],
            },
        }, [list(signature) + [expected, 0, 22, 0, 1.0]]))
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        descriptors = {
            expected: {'type': 3, 'health': 15},
            alternate: {'type': 3, 'health': 15},
        }
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=descriptors.get)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = mock.Mock(return_value=(impact,))
        bigworld.wg_getMatInfoNearPoint = mock.Mock(return_value=
            _mat_info_1513(
                True, impact, _Vector(0, 1, 0), 75,
                alternate, 22, 0))
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (expected,)
        bigworld.wg_getChunkMatrix = lambda *unused: types.SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: matrix
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 3
        bigworld.time = lambda: 10.0
        authority = types.SimpleNamespace(
            is_destroyed=mock.Mock(return_value=False),
            destroy_fragile=mock.Mock(return_value=True))
        shot = types.SimpleNamespace(shell=types.SimpleNamespace(
            kind='ARMOR_PIERCING'))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            result = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0, 0, 20),
                _Vector(0, 0, 1), shot)

        self.assertEqual(5.0, result['world_distance'])
        self.assertEqual(5.0, result['stop_distance'])
        self.assertEqual(0.0, result['piercing_loss'])
        authority.destroy_fragile.assert_not_called()
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertNotIn(
            (22, 0), getattr(destructibles_sensor,
                            'g_offh_destr_instances', {}))

    def _streamed_fragile_fixture(self):
        filename = 'content/test/streamed-fragile.model'
        matrix = _ItemMatrix(_Vector(0.0, 0.0, 5.0))
        chunk_translation = _Vector()
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, chunk_translation, math_module, 1000)
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-1.0, -1.0, -1.0,
                           1.0, 2.0, 1.0, None]],
            },
        }, [list(signature) + [filename, 0, 22, 0, 1.0]]))
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 3, 'health': 15}
                if value == filename else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (filename,)
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=3)
        bigworld.wg_getChunkMatrix = mock.Mock(return_value=
            types.SimpleNamespace(translation=chunk_translation))
        bigworld.wg_getDestructibleMatrix = mock.Mock(return_value=matrix)
        destructibles_sensor.xrange = range
        return filename, area, bigworld, math_module

    def test_streamed_chunk_matrix_exception_isolates_the_chunk(self):
        unused_filename, area, bigworld, math_module = (
            self._streamed_fragile_fixture())
        bigworld.wg_getChunkMatrix.side_effect = RuntimeError(
            'chunk matrix unavailable')

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertIsNone(
                destructibles_sensor._stream_baked_shot_instance_1513(
                    1, (22, 0)))
            self.assertIsNone(
                destructibles_sensor._stream_baked_shot_instance_1513(
                    1, (22, 0)))

        bigworld.wg_getChunkMatrix.assert_called_once_with(1, 22)
        bigworld.wg_getDestructibleMatrix.assert_not_called()
        self.assertEqual(
            {22}, destructibles_sensor.g_offh_destr_isolated_chunks)
        self.assertEqual(
            {'native_chunk_matrix'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_streamed_missing_chunk_translation_retries_then_registers(self):
        unused_filename, area, bigworld, math_module = (
            self._streamed_fragile_fixture())
        bigworld.wg_getChunkMatrix.side_effect = (
            types.SimpleNamespace(translation=None),
            types.SimpleNamespace(translation=_Vector()))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}):
            first = destructibles_sensor._stream_baked_shot_instance_1513(
                1, (22, 0))
            second = destructibles_sensor._stream_baked_shot_instance_1513(
                1, (22, 0))

        self.assertIsNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(2, bigworld.wg_getChunkMatrix.call_count)
        self.assertEqual(1, bigworld.wg_getDestructibleMatrix.call_count)
        self.assertNotIn(
            'g_offh_destr_isolated_slots', destructibles_sensor.__dict__)

    def test_streamed_fragile_transform_exception_is_slot_local(self):
        unused_filename, area, bigworld, math_module = (
            self._streamed_fragile_fixture())

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_world_catalog_boxes',
                    side_effect=RuntimeError('OBB transform failed')), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertIsNone(
                destructibles_sensor._stream_baked_shot_instance_1513(
                    1, (22, 0)))

        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'native_matrix_transform'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)

    def test_streamed_signature_transform_exception_is_slot_local(self):
        unused_filename, area, bigworld, math_module = (
            self._streamed_fragile_fixture())

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor,
                    '_catalog_instance_for_matrix_1513',
                    side_effect=RuntimeError('signature transform failed')), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertIsNone(
                destructibles_sensor._stream_baked_shot_instance_1513(
                    1, (22, 0)))

        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'native_matrix_signature'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)

    def test_streamed_malformed_descriptor_is_slot_local(self):
        unused_filename, area, bigworld, math_module = (
            self._streamed_fragile_fixture())
        area.g_cache.getDescByFilename = mock.Mock(side_effect=(
            {'type': 3, 'health': 15}, object()))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertIsNone(
                destructibles_sensor._stream_baked_shot_instance_1513(
                    1, (22, 0)))

        self.assertEqual(2, area.g_cache.getDescByFilename.call_count)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'catalog_descriptor'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)

    def test_streamed_handlerless_effect_channel_keeps_exact_identity(self):
        unused_filename, area, bigworld, math_module = (
            self._streamed_fragile_fixture())
        # The compacted name loop omits a resolved item whose native group has
        # no registered name handler.  Its effect-category call returns -1.
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ()
        bigworld.wg_getDestructibleEffectCategory.return_value = -1
        writes = []

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    sys, 'stdout', types.SimpleNamespace(write=writes.append)):
            instance = (
                destructibles_sensor._stream_baked_shot_instance_1513(
                    1, (22, 0)))

        self.assertIsNotNone(instance)
        self.assertEqual('fragile', instance['kind'])
        self.assertEqual(
            [(1, 22, 0, -1), (1, 22, 0, -1)],
            [entry.args for entry in
             bigworld.wg_getDestructibleEffectCategory.call_args_list])
        self.assertNotIn(
            'g_offh_destr_isolated_slots', destructibles_sensor.__dict__)
        self.assertEqual(
            {'effect_category_unregistered'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual(1, len(writes))
        self.assertIn('DESTR accepted_native_identity', writes[0])
        self.assertIn('map=06_ensk', writes[0])
        self.assertIn('chunk=22 item=0', writes[0])
        self.assertIn('native=-1 wire=live_validated', writes[0])
        self.assertIn('repeats=suppressed_for_battle', writes[0])

    def test_unstreamed_baked_box_without_scene_contact_does_not_expire_shell(self):
        filename = 'content/MilitaryEnvironment/mle008_Canisters.model'
        matrix = _ItemMatrix(_Vector(0.0, 0.0, 5.0))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-1.0, -1.0, -1.0,
                           1.0, 2.0, 1.0, None]],
            },
        }, [list(signature) + [filename, 0, 22, 0, 1.0]]))
        manager = _Manager()
        manager.space_id = 1
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = lambda *unused: None
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *unused: self.fail(
                'unstreamed baked identity was destroyed'))
        shot = types.SimpleNamespace(shell=types.SimpleNamespace(
            kind='ARMOR_PIERCING'))

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(destructibles_sensor,
                    '_catalog_precise_shot_distance_1513', return_value=None):
            result = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0, 0, 20),
                _Vector(0, 0, 1), shot)
            self.assertIsNone(result['stop_distance'])
            self.assertFalse(result['stopped_by_destructible'])

        self.assertNotIn((22, 0), getattr(
            destructibles_sensor, 'g_offh_destr_instances', {}))

    def test_baked_slot_beyond_native_count_is_isolated_before_queries(self):
        filename = 'content/MilitaryEnvironment/mle008_Canisters.model'
        matrix = _ItemMatrix(_Vector(0.0, 0.0, 5.0))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-1.0, -1.0, -1.0,
                           1.0, 2.0, 1.0, None]],
            },
        }, [list(signature) + [filename, 0, 22, 1, 1.0]]))
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = mock.Mock(
            side_effect=AssertionError('queried past native count'))
        writes = []

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    sys, 'stdout', types.SimpleNamespace(write=writes.append)):
            self.assertIsNone(
                destructibles_sensor._stream_baked_shot_instance_1513(
                    1, (22, 1)))

        self.assertEqual({(22, 1)},
                         destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual({'native_count_range'},
                         destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual(1, len(writes))
        bigworld.wg_getChunkDestrFilenames.assert_not_called()

    def test_streamed_empty_names_unresolved_item_never_queries_matrix(self):
        filename = 'content/test/unnamed-fragile.model'
        matrix = _ItemMatrix(_Vector(0.0, 0.0, 5.0))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-1.0, -1.0, -1.0,
                           1.0, 2.0, 1.0, None]],
            },
        }, [list(signature) + [filename, 0, 22, 0, 1.0]]))
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda unused: {'type': 3, 'health': 15})
        category = mock.Mock(side_effect=ValueError('unresolved item'))
        matrix_query = mock.Mock(
            side_effect=AssertionError('unresolved slot reached matrix query'))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ()
        bigworld.wg_getDestructibleEffectCategory = category
        bigworld.wg_getDestructibleMatrix = matrix_query

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            instance = destructibles_sensor._stream_baked_shot_instance_1513(
                1, (22, 0))

        self.assertIsNone(instance)
        category.assert_called_once_with(1, 22, 0, -1)
        matrix_query.assert_not_called()
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'name_item_unresolved'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_fall_pitch_payload_is_strictly_two_items(self):
        manager = _Manager()
        area = _authority_environment(manager)
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            for payload in (None, (None,), (None, 0, 'extra')):
                destructibles_authority.BigWorld.wg_getDestructibleFallPitchConstr = (
                    lambda *unused, **unused_kwargs: payload)
                with self.assertRaisesRegex(
                        RuntimeError,
                        'fall-pitch payload must contain 2 items'):
                    destructibles_authority.destroy_tree(
                        1, 22, 37, 0.0, 6.0, (10.0, 2.0, 20.0))

    def test_missing_native_count_abi_isolates_multiple_chunks_with_one_log(self):
        manager = _Manager()
        manager.space_id = 1
        del manager._DestructiblesManager__loadedChunkIDs
        writes = []

        with mock.patch.object(
                sys, 'stdout', types.SimpleNamespace(write=writes.append)):
            self.assertIsNone(
                destructibles_sensor._native_chunk_destructible_count_1513(
                    manager, 22))
            self.assertIsNone(
                destructibles_sensor._native_chunk_destructible_count_1513(
                    manager, 23))

        self.assertEqual({22, 23},
                         destructibles_sensor.g_offh_destr_isolated_chunks)
        self.assertEqual({'native_count_abi'},
                         destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual(1, len(writes))
        self.assertIn('type=native_count_abi', writes[0])
        self.assertIn('repeats=suppressed_for_battle', writes[0])

    def test_soft_isolation_logs_have_a_strict_per_battle_cap(self):
        writes = []
        with mock.patch.object(
                sys, 'stdout', types.SimpleNamespace(write=writes.append)):
            for index in range(20):
                destructibles_sensor._isolate_destructible_1513(
                    'failure_%s' % index, 22, index)

        self.assertEqual(20, len(
            destructibles_sensor.g_offh_destr_isolated_slots))
        self.assertEqual(
            destructibles_sensor._ISOLATION_LOG_TYPE_LIMIT, len(
            destructibles_sensor.g_offh_destr_isolation_logs))
        self.assertEqual(
            destructibles_sensor._ISOLATION_LOG_TYPE_LIMIT + 1, len(writes))
        self.assertIn(
            'limit=%d additional_types=suppressed_for_battle' %
            destructibles_sensor._ISOLATION_LOG_TYPE_LIMIT,
            writes[-1])

    def test_isolated_wire_never_reaches_native_destroy(self):
        with mock.patch.object(
                sys, 'stdout', types.SimpleNamespace(write=lambda unused: None)):
            destructibles_sensor._isolate_destructible_1513(
                'wire_identity_mismatch', 22, 7)
        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority') as get_authority:
            self.assertFalse(destructibles_sensor._try_destroy_destructible(
                1, _mat_info_1513(
                    True, mat_kind=73, filename='unsafe.model',
                    chunk_id=22, item_index=7), 0.0, 10.0))

        get_authority.assert_not_called()

    def test_unregistered_isolation_does_not_scan_the_contact_index(self):
        class _NoScanDict(dict):
            def __iter__(self):
                raise AssertionError('unregistered isolation scanned bins')

        members = {(99, 1)}
        destructibles_sensor.g_offh_destr_contact_bins = _NoScanDict({
            (0, 0): members,
        })
        with mock.patch.object(
                sys, 'stdout', types.SimpleNamespace(write=lambda unused: None)):
            destructibles_sensor._isolate_destructible_1513(
                'wire_identity_mismatch', 22, 7)

        self.assertEqual({(99, 1)}, members)

    def test_chunk_without_native_count_retries_without_reading_names(self):
        manager = _Manager()
        manager.space_id = 1
        manager._DestructiblesManager__loadedChunkIDs = {}
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = mock.Mock(
            side_effect=AssertionError('names read before native load'))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=types.SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 0.25, type_descriptor)

        bigworld.wg_getChunkDestrFilenames.assert_not_called()
        self.assertNotIn(22, destructibles_sensor.g_offh_tree_state['chunks'])

    def test_duplicate_identical_candidates_use_the_live_native_wire(self):
        """A repeated compiled row is identity-equivalent, not ambiguous."""
        filename = 'content/test/normal/lod0/pak40.model'
        chunk_translation = _Vector()
        matrix = _ItemMatrix(_Vector(2.0, 0.0, 4.0), scale=0.94)
        other = _ItemMatrix(_Vector(50.0, 0.0, 50.0))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        signature = destructibles_sensor._locator_signature(
            matrix, chunk_translation, math_module, 1000)
        other_signature = destructibles_sensor._locator_signature(
            other, chunk_translation, math_module, 1000)
        catalog = _catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-1, 0, -1, 1, 2, 1, None]],
            },
        }, [list(other_signature) + [filename, 0, 23, 0, 1.0]], [
            list(signature) + [[[filename, 0], [filename, 0]]],
        ])

        destructibles_sensor.set_catalog(catalog)
        prepared = destructibles_sensor._destructible_catalog
        self.assertNotIn(signature, prepared['ambiguous_instances'])
        self.assertIn(signature, prepared['equivalent_instances'])

        live_signature, located = (
            destructibles_sensor._catalog_instance_for_matrix_1513(
                matrix, chunk_translation, math_module, (32897, 51)))
        self.assertEqual(signature, live_signature)
        self.assertEqual(filename.lower(), located['filename'])
        self.assertEqual(0, located['box_index'])
        self.assertEqual((32897, 51), located['wire'])

        # Without a streamed native wire the duplicate cannot enter the baked
        # broad phase; it remains unavailable rather than inventing an id.
        unused_signature, unbound = (
            destructibles_sensor._catalog_instance_for_matrix_1513(
                matrix, chunk_translation, math_module))
        self.assertEqual(signature, unused_signature)
        self.assertIsNone(unbound)

    def test_duplicate_equivalent_signature_is_rejected_fail_closed(self):
        filename = 'content/test/normal/lod0/pak40.model'
        signature = (2, 0, 4, 1000, 0, 0, 0, 1000, 0, 0, 0, 1000)
        other_signature = (50, 0, 50, 1000, 0, 0, 0, 1000, 0, 0, 0, 1000)
        duplicate = list(signature) + [
            [[filename, 0], [filename, 0]]]
        catalog = _catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-1, 0, -1, 1, 2, 1, None]],
            },
        }, [list(other_signature) + [filename, 0, 23, 0, 1.0]], [
            duplicate, duplicate,
        ])

        with self.assertRaisesRegex(
                ValueError, 'ambiguous destructible instance row is invalid'):
            destructibles_sensor.set_catalog(catalog)

    def test_dday_reported_pak40_duplicate_uses_observed_live_wire(self):
        """Pin the decorative cannon from report 20260916-174916."""
        data = json.loads((ROOT / 'destructibles' / '101_dday.json').read_text(
            encoding='utf-8'))
        signature = (
            183774, 74948, 208831, 313, 1, 886,
            -72, 937, 24, -884, -76, 312)
        filename = (
            'content/MilitaryEnvironment/mleSU_05_03_Pak40/normal/lod0/'
            'mleSU_05_03_Pak40_1.model')
        row = next(row for row in data['ambiguous_instances']
                   if tuple(row[:12]) == signature)
        self.assertEqual([[filename, 0], [filename, 0]], row[12])

        destructibles_sensor.set_catalog(data)
        prepared = destructibles_sensor._destructible_catalog
        self.assertNotIn(signature, prepared['ambiguous_instances'])
        self.assertEqual(filename.lower(),
                         prepared['equivalent_instances'][signature][
                             'filename'])

        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        matrix = _CatalogSignatureMatrix(signature)
        live_signature, located = (
            destructibles_sensor._catalog_instance_for_matrix_1513(
                matrix, _Vector(), math_module, (32897, 51)))
        self.assertEqual(signature, live_signature)
        self.assertEqual(filename.lower(), located['filename'])
        self.assertEqual((32897, 51), located['wire'])

    def test_native_float32_rounding_keeps_the_same_unnamed_destructible(self):
        filename, area, bigworld, math_module = self._streamed_fragile_fixture()
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ()
        # The error report differs by one quantized millimetre after native
        # chunk-local translation is added back to the compiled world pose.
        bigworld.wg_getDestructibleMatrix.return_value = _ItemMatrix(
            _Vector(0.0, 0.0, 5.001))
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area,
                'BigWorld': bigworld, 'Math': math_module}):
            instance = destructibles_sensor._stream_baked_shot_instance_1513(1, (22, 0))
        self.assertIsNotNone(instance)
        self.assertEqual(filename, instance['filename'])
        self.assertIn((22, 0), destructibles_sensor.g_offh_destr_instances)
        self.assertFalse(destructibles_sensor._destructible_isolated_1513(22, 0))

    def test_rounding_recovery_cannot_select_a_different_wire_or_transform(self):
        unused_filename, area, bigworld, math_module = self._streamed_fragile_fixture()
        for wire, shift in (((22, 1), 0.001), ((22, 0), 0.02)):
            with self.subTest(wire=wire, shift=shift):
                signature, instance = destructibles_sensor._catalog_instance_for_matrix_1513(
                    _ItemMatrix(_Vector(0, 0, 5 + shift)), _Vector(), math_module, wire)
                self.assertIsNone(instance)

    def test_streamed_shot_reaches_the_scan_decision_for_a_conflict(self):
        # Requirement: a streamed chunk and the proximity scanner must derive
        # the same identity for the same native item.
        poplar = 'speedtree/05_prohorovka/poplar.spt'
        toilet = ('content/Environment/env014_Toilet/normal/lod0/'
                  'env014_Toilet.model')
        matrix = _ItemMatrix()
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)
        destructibles_sensor.set_catalog(_catalog({
            toilet: {
                'kind': 'fragile',
                'boxes': [[-1, 0, -1, 1, 1, 1, None]],
            },
        }, [list(signature) + [toilet, 0, 22, 0, 1.0]]))
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        descriptors = {
            poplar: {'type': 1, 'health': 10},
            toilet: {'type': 3, 'health': 15},
        }
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=descriptors.get)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (poplar,)
        bigworld.wg_getChunkMatrix = lambda *unused: types.SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: matrix
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 1

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertIsNone(
                destructibles_sensor._stream_baked_shot_instance_1513(
                    1, (22, 0)))

        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'filename_identity_conflict'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_partial_alignment_isolates_only_the_unresolved_type(self):
        # A compacted fragile group is ambiguous, but its missing name cannot
        # belong to the independently typed and exactly aligned tree group.
        tree = 'speedtree/05_prohorovka/poplar.spt'
        fence = ('content/GatesAndFences/gaf001_WoodFence/normal/lod0/'
                 'gaf001_WoodFence.model')
        descriptors = {
            tree: {'type': 1, 'health': 10},
            fence: {'type': 3, 'health': 15},
        }
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 3)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=descriptors.get)
        bigworld = types.ModuleType('BigWorld')
        # Two fragile items but a single fragile name: that type cannot be
        # placed, while the tree type still aligns exactly.
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (fence, tree)
        bigworld.wg_getDestructibleEffectCategory = (
            lambda unused_space, unused_chunk, item, unused_module:
            3 if item < 2 else 1)
        scalar = mock.Mock(
            side_effect=AssertionError('unsafe scalar wrapper was called'))
        bigworld.wg_getDestructibleFilename = scalar

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            self.assertEqual(
                ('exact', tree),
                destructibles_sensor.resolve_native_item_name_1513(1, 22, 2))
            self.assertEqual(
                ('invalid', None),
                destructibles_sensor.resolve_native_item_name_1513(1, 22, 0))

            destructibles_sensor.g_offh_destr_item_names.clear()
            self.assertEqual(
                ('exact', tree),
                destructibles_sensor.resolve_native_item_name_1513(1, 22, 2))

        scalar.assert_not_called()
        self.assertEqual(
            {(22, 0), (22, 1)},
            destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertFalse(getattr(
            destructibles_sensor, 'g_offh_destr_isolated_chunks', ()))
        self.assertEqual(
            {'name_alignment'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_falling_catalog_locator_uses_nonstructure_selection(self):
        filename = 'content/Environment/pole/normal/lod0/pole.model'
        signature = [0, 0, 0,
                     1000, 0, 0, 0, 1000, 0, 0, 0, 1000]
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'falling',
                'boxes': [
                    [-0.2, 0.0, -0.2, 0.2, 2.0, 0.2, None],
                    [-0.4, 0.0, -0.4, 0.4, 5.0, 0.4, None],
                ],
                'locators': [signature + [1]],
            },
        }))

        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(), _Vector(),
            types.SimpleNamespace(Vector3=_Vector))

        self.assertEqual(1, len(boxes))
        self.assertEqual((0.0, 2.5, 0.0), boxes[0][0])
        self.assertEqual((0.4, 0.0, 0.0), boxes[0][1][0])

    def test_ambiguous_fragile_locator_uses_apply_vector_at_large_origin(self):
        filename = 'content/GatesAndFences/ambiguous/normal/lod0/fence.model'
        matrix = _ItemMatrix(_Vector(50000.0004, 0.0, -50000.0004))
        chunk_translation = _Vector(10000.0, 0.0, -10000.0)
        signature = [60000000, 0, -60000000,
                     1000, 0, 0, 0, 1000, 0, 0, 0, 1000]
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [
                    [-1, -1, -1, 1, 1, 1, None],
                    [-2, -1, -2, 2, 1, 2, None],
                ],
                'locators': [signature + [1]],
            },
        }))

        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, matrix, chunk_translation,
            types.SimpleNamespace(Vector3=_Vector))

        self.assertEqual(1, len(boxes))
        self.assertEqual((60000.0004, 0.0, -60000.0004), boxes[0][0])
        self.assertEqual((2.0, 0.0, 0.0), boxes[0][1][0])

    def test_hills_checkpoint_overlap_is_ambiguous_without_native_material(self):
        filename = (
            'content/MilitaryEnvironment/mle002_KPP/normal/lod0/'
            'mle002_KPP.model')
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'structure',
                'boxes': [
                    [-8.365126, -0.13108, -3.374999,
                     9.642537, 7.610279, 1.328597, 73],
                    [5.555273, -0.033259, -1.684319,
                     9.671488, 3.370548, 2.431895, 74],
                ],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(), _Vector(),
            types.SimpleNamespace(Vector3=_Vector))
        destructibles_sensor.g_offh_destr_instances = {
            (22, 37): {'filename': filename.lower(),
                       'kind': 'structure', 'boxes': boxes,
                       'item_scale': 1.0},
        }
        destructibles_sensor.g_offh_destr_contact_bins = {
            destructibles_sensor._destructible_bin_key(6.0, 0.0): {
                (22, 37)},
        }

        self.assertIsNone(
            destructibles_sensor._catalog_candidate_at_contact(
                _Vector(6.0, 1.0, 0.0)))

    def test_catalog_contact_respects_stock_kinetic_health_gate(self):
        filename = 'slow-fence.model'
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-1, -1, -1, 1, 1, 1, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(), _Vector(),
            types.SimpleNamespace(Vector3=_Vector))
        destructibles_sensor.g_offh_destr_instances = {
            (22, 37): {'filename': filename,
                       'kind': 'fragile', 'boxes': boxes,
                       'item_scale': 1.0},
        }
        destructibles_sensor.g_offh_destr_contact_bins = {
            destructibles_sensor._destructible_bin_key(0.0, 0.0): {
                (22, 37)},
        }
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getMatInfoNearPoint = (
            lambda *unused: _mat_info_1513(False))
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda unused: {
                'type': 3, 'health': 100,
                'kineticDamageCorrection': 1.0})
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: health * scale
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *unused: self.fail(
                'slow contact passed stock kinetic gate'))
        descriptor = _Strict1513Component(physics={'weight': 10000.0})

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertFalse(destructibles_sensor._try_destroy_solid_hit(
                1, _Vector(0, 0, -5), _Vector(), _Vector(0, 0, -1),
                0.0, 1.0, descriptor))

    def test_stock_kinetic_gate_uses_streamed_y_basis_item_scale(self):
        filename = 'scaled-fence.model'
        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda unused: {
                'type': 3, 'health': 100,
                'kineticDamageCorrection': 1.0})
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = (
            lambda scale, health: scale * scale * health)
        descriptor = _Strict1513Component(physics={'weight': 10000.0})
        mat_info = _mat_info_1513(
            True, _Vector(), _Vector(0, 0, -1), 73,
            filename, 22, 37)
        destructibles_sensor.g_offh_destr_instances = {
            (22, 37): {'filename': filename, 'kind': 'fragile',
                       'boxes': (), 'item_scale': 2.0},
        }

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'DestructiblesCache': cache}):
            self.assertTrue(destructibles_sensor._stock_crushable_1513(
                mat_info, 20.0, descriptor, 1.0))
            self.assertFalse(destructibles_sensor._stock_crushable_1513(
                mat_info, 20.0, descriptor))

        self.assertAlmostEqual(
            2.0, destructibles_sensor._matrix_item_scale_1513(
                _ItemMatrix(scale=2.0),
                types.SimpleNamespace(Vector3=_Vector)))

    def test_structure_crush_completes_dependencies_but_shots_keep_stages(self):
        for shot in (False, True):
            with self.subTest(shot=shot):
                bigworld, math_module, area, cache, authority, unused = self._direction_catalog_fixture(kind='structure')
                area.g_cache.getDescByFilename=lambda unused: dict(type=4,
                    modules={73:{'health':80},74:{'health':80},75:{'health':80}},
                    destroyDepends={73:set((74,))})
                filename=destructibles_sensor.g_offh_destr_instances[(22,37)]['filename']
                published=[];destructibles_sensor.set_event_sink(lambda event: published.append(event) or True)
                with mock.patch.dict(sys.modules,{'BigWorld':bigworld,'Math':math_module,
                        'AreaDestructibles':area,'DestructiblesCache':cache}), \
                        mock.patch.object(destructibles_sensor,'_get_destr_authority',return_value=authority):
                    self.assertTrue(destructibles_sensor._try_destroy_destructible(
                        1,_mat_info_1513(True,_Vector(0,0,4),_Vector(0,0,-1),73,filename,22,37),
                        0.0,20.0,shot))
                self.assertEqual([73] if shot else [73,74],
                    [call.args[3] for call in authority.destroy_module.call_args_list])
                self.assertEqual([73] if shot else [73,74],[e['mat_kind'] for e in published])
                self.assertTrue(all(e['is_shot']==shot for e in published))

    def test_structure_crush_dependency_dedup_and_invalid_module_are_safe(self):
        bigworld, math_module, area, cache, authority, unused = self._direction_catalog_fixture(kind='structure')
        desc=dict(type=4,modules={73:{'health':80},74:{'health':80}},destroyDepends={73:set((74,))})
        area.g_cache.getDescByFilename=lambda unused:desc
        filename=destructibles_sensor.g_offh_destr_instances[(22,37)]['filename']
        authority.is_destroyed.return_value=True
        with mock.patch.dict(sys.modules,{'AreaDestructibles':area}), \
                mock.patch.object(destructibles_sensor,'_get_destr_authority',return_value=authority):
            self.assertEqual((),destructibles_sensor._crush_structure_dependencies_1513(
                1,22,37,73,filename,_Vector(),0.0,20.0,10.0))
            authority.is_destroyed.return_value=False;desc['destroyDepends']={73:{99}}
            self.assertEqual((),destructibles_sensor._crush_structure_dependencies_1513(
                1,22,37,73,filename,_Vector(),0.0,20.0,10.0))
        authority.destroy_module.assert_not_called()

    def test_later_door_module_crush_removes_earlier_stage_but_not_frame(self):
        for shot in (False,True):
            with self.subTest(shot=shot):
                bigworld,math_module,area,cache,authority,unused=self._direction_catalog_fixture(kind='structure')
                # #1513 sorts material IDs 1,2,3: n_metal1_1_2 depends on
                # n_metal2_2; n_metal0_3 is the independent upper module.
                area.g_cache.getDescByFilename=lambda unused:dict(type=4,
                    modules={73:{'health':80},74:{'health':80},75:{'health':80}},
                    destroyDepends={73:{74}},inversedDestroyDepends={74:{73}})
                instance=destructibles_sensor.g_offh_destr_instances[(22,37)]
                instance['boxes']=tuple((box[0],box[1],74) for box in instance['boxes'])
                published=[];destructibles_sensor.set_event_sink(lambda event:published.append(event) or True)
                with mock.patch.dict(sys.modules,{'BigWorld':bigworld,'Math':math_module,
                        'AreaDestructibles':area,'DestructiblesCache':cache}), \
                        mock.patch.object(destructibles_sensor,'_get_destr_authority',return_value=authority):
                    self.assertTrue(destructibles_sensor._try_destroy_destructible(
                        1,_mat_info_1513(True,_Vector(0,0,4),_Vector(0,0,-1),74,instance['filename'],22,37),
                        0.0,20.0,shot))
                self.assertEqual([74] if shot else [74,73],
                    [call.args[3] for call in authority.destroy_module.call_args_list])
                self.assertEqual([74] if shot else [74,73],[e['mat_kind'] for e in published])

    def test_crush_dependency_cycle_is_bounded_and_deduplicated(self):
        bigworld,math_module,area,cache,authority,unused=self._direction_catalog_fixture(kind='structure')
        area.g_cache.getDescByFilename=lambda unused:dict(type=4,
            modules={73:{'health':80},74:{'health':80},75:{'health':80},76:{'health':80}},
            destroyDepends={73:{74},74:{75},75:{73}},
            inversedDestroyDepends={74:{73},75:{74},73:{75}})
        filename=destructibles_sensor.g_offh_destr_instances[(22,37)]['filename']
        with mock.patch.dict(sys.modules,{'AreaDestructibles':area}), \
                mock.patch.object(destructibles_sensor,'_get_destr_authority',return_value=authority), \
                mock.patch.object(destructibles_sensor,'note_destroyed'), \
                mock.patch.object(destructibles_sensor,'_publish_catalog_once_1513'):
            accepted=destructibles_sensor._crush_structure_dependencies_1513(
                1,22,37,73,filename,_Vector(),0.0,20.0,10.0)
        self.assertEqual(((22,37,74),(22,37,75)),accepted)

    def test_weak_crushed_panel_does_not_break_stronger_reverse_support(self):
        bigworld,math_module,area,cache,authority,unused=self._direction_catalog_fixture(kind='structure')
        area.g_cache.getDescByFilename=lambda unused:dict(type=4,
            modules={73:{'health':80},74:{'health':800}},
            destroyDepends={74:{73}},inversedDestroyDepends={73:{74}})
        filename=destructibles_sensor.g_offh_destr_instances[(22,37)]['filename']
        with mock.patch.dict(sys.modules,{'AreaDestructibles':area}), \
                mock.patch.object(destructibles_sensor,'_get_destr_authority',return_value=authority):
            self.assertEqual((),destructibles_sensor._crush_structure_dependencies_1513(
                1,22,37,73,filename,_Vector(),0.0,20.0,10.0))
        authority.destroy_module.assert_not_called()

    def test_direct_material_contact_uses_stock_low_and_high_speed_gate(self):
        filename = 'direct-fence.model'
        hit = _Vector(0, 0, 1)
        normal = _Vector(0, 0, -1)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getMatInfoNearPoint = lambda *unused: _mat_info_1513(
            True, hit, normal, 73, filename, 22, 37)
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda unused: {
                'type': 3, 'health': 100,
                'kineticDamageCorrection': 1.0})
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = (
            lambda scale, health: scale * scale * health)
        calls = []
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *args: calls.append(args) or True)
        descriptor = _Strict1513Component(physics={'weight': 10000.0})
        destructibles_sensor.g_offh_destr_instances = {
            (22, 37): {'filename': filename, 'kind': 'fragile',
                       'boxes': (), 'item_scale': 1.0},
        }
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertFalse(destructibles_sensor._try_destroy_solid_hit(
                1, _Vector(0, 0, -5), hit, normal,
                0.0, 1.0, descriptor))
            self.assertEqual([], calls)
            self.assertTrue(destructibles_sensor._try_destroy_solid_hit(
                1, _Vector(0, 0, -5), hit, normal,
                0.0, 20.0, descriptor))

        self.assertEqual(1, len(calls))
        self.assertEqual({}, getattr(
            destructibles_sensor, 'g_offh_destr_pending', {}))

    def _direction_catalog_fixture(self, kind='fragile', destroyed=False,
                                   impassable_wreck=False):
        filename = 'content/environment/test/normal/lod0/soft-item.model'
        mat_kind = 73 if kind == 'structure' else None
        destructibles_sensor.xrange = range
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': kind,
                'boxes': [[
                    -0.5, -0.2, -0.5, 0.5, 1.8, 0.5, mat_kind]],
            },
        }))
        if impassable_wreck:
            # The baker proved this placement's wreck can stop a hull; the
            # loader's validation is covered on real catalogs.
            destructibles_sensor._destructible_catalog[
                'impassable_wreck_instances'] = frozenset([(22, 37, mat_kind)])
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(_Vector(0.0, 0.0, 4.0)), _Vector(),
            math_module)
        instance = {
            'filename': filename, 'descriptor_filename': filename,
            'kind': kind, 'boxes': boxes, 'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 37): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 37), instance)

        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = mock.Mock(return_value=None)
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.DESTRUCTIBLE_HIDING_DELAY = 0.2
        area.g_cache = types.SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda unused: ({
                'type': 4, 'modules': {73: {'health': 5}},
            } if kind == 'structure' else {
                'type': 2 if kind == 'falling' else 3,
                'health': 5, 'kineticDamageCorrection': 1.0,
            }))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = (
            lambda scale, health: scale * health)
        authority = types.SimpleNamespace(
            is_destroyed=mock.Mock(return_value=destroyed),
            destroy_fragile=mock.Mock(return_value=True),
            destroy_module=mock.Mock(return_value=True),
            destroy_column=mock.Mock(return_value=True))
        descriptor = _Strict1513Component(
            physics={'weight': 10000.0},
            hull=_Strict1513Component(
                hitTester=types.SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        return (bigworld, math_module, area, cache, authority, descriptor)

    def test_stall_material_evidence_is_read_only_and_keeps_probe_distance(self):
        (bigworld, math_module, area, cache, authority,
         unused_descriptor) = self._direction_catalog_fixture()
        hit = _Vector(200.488, 3.941, -172.497)
        normal = _Vector(-0.4414, 0.0, -0.8973)
        bigworld.wg_getMatInfoNearPoint = mock.Mock(side_effect=(
            _mat_info_1513(True, hit, normal, 110,
                          'content/buildings/wall.model', 8, 33149),
            _mat_info_1513(True, hit + _Vector(2.0, 0.0, 0.0), normal,
                          73, 'content/buildings/neighbour.model', 9, 33149)))
        with mock.patch.dict(sys.modules, {'BigWorld': bigworld}):
            evidence = destructibles_sensor.static_contact_evidence(
                1, _Vector(198.491, 3.918, -175.371), hit, normal)
        self.assertEqual(2, bigworld.wg_getMatInfoNearPoint.call_count)
        self.assertEqual(110, evidence[0]['material'])
        self.assertEqual(0.0, evidence[0]['contact_distance'])
        self.assertEqual(2.0, evidence[1]['contact_distance'])
        authority.destroy_module.assert_not_called()
        authority.destroy_fragile.assert_not_called()

    def _assert_destroyed_stalingrad_item_releases_envelope(
            self, data, row, position=None, yaw=0.0, speed=1.0):
        record = data['resources'][row[12]]
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture(
             kind=record['kind'], destroyed=True)
        destructibles_sensor.set_catalog(data)
        boxes = destructibles_sensor._baked_world_boxes_1513(
            record, row[:12], row[13], data['locator_quantization'])
        identity = tuple(row[14:16])
        instance = {
            'filename': row[12].lower(), 'kind': record['kind'],
            'boxes': boxes, 'item_scale': row[16], 'box_index': row[13],
        }
        destructibles_sensor.g_offh_destr_instances = {identity: instance}
        destructibles_sensor.g_offh_destr_contact_bins = bins = {}
        destructibles_sensor._index_catalog_instance_1513(bins, identity, instance)
        destructibles_sensor.g_offh_destr_pending = {}
        # Probe towards the intact box's centre, so the obsolete outward-only
        # escape rule cannot mask this false block. This is not wreck geometry.
        if position is None:
            centre = boxes[0][0]
            position = (centre[0], centre[1],
                        centre[2] - (0.5 if speed > 0.0 else -0.5))
        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(destructibles_sensor,
                    '_stream_baked_motion_instances_1513', return_value=()), \
                mock.patch.object(destructibles_sensor,
                    '_get_destr_authority', return_value=authority):
            detail = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(position), yaw, speed, descriptor, 10.3,
                dt=0.04, kinetic_speed=20.0)
        self.assertEqual('crushed', detail['status'])
        self.assertEqual(record['kind'], detail['kinds'])
        self.assertFalse(detail['requires_commit'])
        self.assertNotIn('swap_pending', detail)
        authority.destroy_module.assert_not_called()
        authority.destroy_fragile.assert_not_called()

    def test_pending_face_never_skips_an_overlapping_active_piece(self):
        (unused_bigworld, math_module, unused_area, unused_cache, authority,
         unused_descriptor) = self._direction_catalog_fixture()
        filename = next(iter(
            destructibles_sensor._destructible_catalog['resources']))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(_Vector(0.0, 0.0, 4.45)), _Vector(),
            math_module)
        neighbour = {
            'filename': filename, 'descriptor_filename': filename,
            'kind': 'fragile', 'boxes': boxes, 'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances[(22, 38)] = neighbour
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 38), neighbour)
        authority.is_destroyed.side_effect = (
            lambda chunk_id, item_index, mat_kind:
            chunk_id == 22 and item_index == 37 and mat_kind is None)

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            candidate = (
                destructibles_sensor._catalog_candidate_on_ray_1513(
                    _Vector(0.0, 0.7, 4.0),
                    _Vector(0.0, 0.7, 0.0),
                    _Vector(0.0, 0.7, 10.0),
                    prefer_destroyed=True))

        self.assertIsNone(candidate)

    def _ground_filter_fixture(self, destroyed_keys):
        """Index one fence tile and answer with the given accepted keys."""
        destructibles_sensor.xrange = range
        filename = 'content/GatesAndFences/gaf010/normal/lod0/tile.model'
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-1.0, -0.04, -0.5, 1.0, 1.9, 0.5, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(_Vector(0.0, 0.0, 4.0)), _Vector(),
            types.SimpleNamespace(Vector3=_Vector))
        instance = {
            'filename': filename.lower(), 'kind': 'fragile',
            'boxes': boxes, 'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 37): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 37), instance)
        authority = types.SimpleNamespace(
            destroyed_keys=lambda chunk_id: (
                destroyed_keys if chunk_id == 22 else ()))
        return authority

    def test_ground_filter_is_absent_until_the_item_is_broken(self):
        authority = self._ground_filter_fixture(set())

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            self.assertIsNone(
                destructibles_sensor.ground_collision_filter(0.0, 4.0))
            self.assertIsNone(
                destructibles_sensor.ground_collision_filter(80.0, 80.0))

    def test_ground_filter_hides_only_the_broken_identity(self):
        authority = self._ground_filter_fixture(set([(37, None)]))

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            ground_filter = destructibles_sensor.ground_collision_filter(
                0.0, 4.0)
            self.assertIsNone(
                destructibles_sensor.ground_collision_filter(80.0, 80.0))

        destructibles_sensor.take_ground_skip_count()
        # The engine passes (matKind, collFlags, itemIndex, chunkID) and keeps
        # the surface when the filter answers True.
        self.assertFalse(ground_filter(75, 0, 37, 22))
        self.assertTrue(ground_filter(75, 0, 38, 22))
        self.assertTrue(ground_filter(75, 0, 37, 23))
        self.assertTrue(ground_filter(2, 0, -1, -1))
        self.assertTrue(ground_filter(2, 0, None, None))
        self.assertEqual(1, destructibles_sensor.take_ground_skip_count())
        self.assertEqual(0, destructibles_sensor.take_ground_skip_count())

    def test_ground_filter_hides_one_broken_structure_module(self):
        authority = self._ground_filter_fixture(set([(37, 74)]))

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            ground_filter = destructibles_sensor.ground_collision_filter(
                0.0, 4.0)

        self.assertTrue(ground_filter(73, 0, 37, 22))
        self.assertFalse(ground_filter(74, 0, 37, 22))

    def test_collision_filters_hide_accepted_tree_without_catalog_bins(self):
        destructibles_sensor.set_catalog(None)
        destructibles_sensor.g_offh_destr_runtime_space = 1
        # The extension's index mirrors the empty catalog: no catalog item
        # is a contact member of the ray's cells.
        self.assertTrue(destructibles_sensor.note_destroyed(
            'tree', 22, 37, None, 5.0))

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                side_effect=AssertionError('tree filter queried catalog authority')):
            ground_filter = destructibles_sensor.ground_collision_filter(
                80.0, 80.0)
            horizontal_filter = (
                destructibles_sensor.horizontal_collision_filter(
                    _Vector(-50.0, 0.6, -50.0),
                    _Vector(50.0, 0.6, 50.0)))

        self.assertIsNotNone(ground_filter)
        self.assertIsNotNone(horizontal_filter)
        for collision_filter in (ground_filter, horizontal_filter):
            self.assertFalse(collision_filter(75, 0, 37, 22))
            self.assertTrue(collision_filter(75, 0, 38, 22))
            self.assertTrue(collision_filter(75, 0, 37, 23))
            self.assertTrue(collision_filter(75, 0, None, None))

    def test_disabled_index_skips_no_destructible_surface(self):
        """No world, ground, sight or planning ray loses a destructible skin."""
        # The extension rejects every index operation (no index opens).
        native_fake.install(self)
        from gui.mods.offline_lan_0922.native_engine_query import EngineQuery
        authority = self._ground_filter_fixture(set([(37, None)]))
        authority.destroyed_identities = lambda: set([(22, 37)])
        broken = (75, 0, 37, 22)
        unregistered = (75, 0x80, 900, 22)
        point = _Vector(0.0, 0.6, 3.5)
        start = _Vector(0.0, 0.6, 0.0)
        end = _Vector(0.0, 0.6, 8.0)
        hit = (point, _Vector(0.0, 0.0, -1.0), 75)

        def native_ray(unused_space, unused_start, unused_end, unused_flags,
                       keep=None):
            return hit if keep is None or keep(*broken) else None

        writes = []
        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            ground = destructibles_sensor.ground_collision_filter(0.0, 4.0)
            # While the index is available every one of them skips the
            # accepted skin, and an unregistered compiled slot has an alias.
            self.assertFalse(ground(*broken))
            self.assertFalse(destructibles_sensor.sight_collision_filter()(
                *broken))
            self.assertFalse(destructibles_sensor.prepare_navigation_collision_filter(
                None, None)(*broken))
            self.assertFalse(destructibles_sensor._soft_static_original_filter_1513(
                set([(22, 37, None)]))(*broken))
            self.assertEqual((75, 0x80), destructibles_sensor.
                             _anonymous_original_surface_1513(unregistered))
            self.assertIsNone(destructibles_sensor.collide_motion_segment(
                1, start, end, ground, native_ray))
            with mock.patch.object(
                    sys, 'stdout', types.SimpleNamespace(write=writes.append)):
                # The unscripted extension creates no index, so the first
                # query disables it; later queries add no report.
                for unused in range(2):
                    self.assertIsNone(native_destructibles.contact_members(
                        destructibles_sensor, (0.0, 1.0, 0.0, 1.0)))
            self.assertFalse(native_destructibles.available())
            # A filter prepared earlier keeps every surface now.
            self.assertTrue(ground(*broken))
            self.assertTrue(EngineQuery._filter(ground, broken))
            # No new filter hides anything.
            self.assertIsNone(
                destructibles_sensor.ground_collision_filter(0.0, 4.0))
            self.assertIsNone(
                destructibles_sensor.ground_filter_batch_1513()(0.0, 4.0))
            self.assertIsNone(destructibles_sensor.
                              prepare_horizontal_collision_filter(start, end))
            self.assertIsNone(
                destructibles_sensor.horizontal_collision_filter(start, end))
            self.assertIsNone(destructibles_sensor.sight_collision_filter())
            self.assertTrue(destructibles_sensor.prepare_navigation_collision_filter(
                None, None)(*broken))
            self.assertTrue(destructibles_sensor._soft_static_original_filter_1513(
                set([(22, 37, None)]))(*broken))
            # No alias or compiled skin is resolved.
            self.assertIsNone(destructibles_sensor.
                              _anonymous_original_surface_1513(unregistered))
            self.assertIsNone(EngineQuery._alias(unregistered))
            self.assertIsNone(destructibles_sensor._compiled_motion_skin_1513(
                point, start, end, set([unregistered, broken]), hit[1]))
            # Motion and spotting rays stop on the broken skin.
            self.assertIs(hit, destructibles_sensor.collide_motion_segment(
                1, start, end, ground, native_ray))
            self.assertIs(hit, destructibles_sensor.collide_sight_segment(
                1, start, end, destructibles_sensor.sight_collision_filter(),
                native_ray))

        self.assertEqual(1, sum(
            'native destructible index disabled' in line for line in writes))

    def test_disabled_index_identifies_and_crushes_nothing_in_a_hull_sweep(self):
        """An empty sweep moves; the prop it reaches is left to the world sweep."""
        # The extension rejects every index operation (no index opens).
        native_fake.install(self)
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture()
        authority.event_sink = mock.Mock(return_value=True)
        destructibles_sensor.set_event_sink(authority.event_sink)
        ahead = _Vector(0.0, 0.0, 0.8)
        writes = []

        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(destructibles_sensor, '_get_destr_authority',
                                  return_value=authority), \
                mock.patch.object(
                    sys, 'stdout', types.SimpleNamespace(write=writes.append)):
            # The unscripted extension creates no index, so the first query
            # disables it. At 20 m/s an identified fragile would be crushed.
            committed = destructibles_sensor._catalog_motion_blocked(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0, dt=0.04,
                kinetic_speed=20.0, kinetic_commit=True)
            proposal = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 20.0, descriptor, 10.1, dt=0.04,
                kinetic_speed=20.0)
            contact = destructibles_sensor._catalog_hull_contact(
                _Vector(), 0.0, 20.0, descriptor, 0.04)
            tree = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), 0.0, ahead, 0.0, 20.0, descriptor, 10.2)
            tree_commit = destructibles_sensor.commit_tree_contacts(
                1, ((22, 9, None),), _Vector(), 0.0, ahead, 0.0, 20.0,
                descriptor, 10.3)

        self.assertFalse(native_destructibles.available())
        self.assertEqual(1, sum(
            'native destructible index disabled' in line for line in writes))
        for detail in (committed, proposal):
            self.assertEqual('clear', detail['status'])
            self.assertEqual('-', detail['kinds'])
            self.assertIsNone(detail['token'])
            self.assertFalse(detail['accepted_now'])
        self.assertFalse(proposal['requires_commit'])
        self.assertFalse(contact)
        self.assertEqual('clear', tree['status'])
        # A commit names an exact tree the disabled index cannot prove.
        self.assertEqual('hard', tree_commit['status'])
        authority.destroy_fragile.assert_not_called()
        authority.event_sink.assert_not_called()

    def test_unanswered_query_identifies_nothing_but_a_placed_model_blocks(self):
        """Only a model proved in the sweep stays hard while queries fail."""
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture()
        # No catalog item: only the placed, unresolved model can be swept.
        destructibles_sensor.g_offh_destr_instances = {}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        # The extension's index answers only the query opcodes each step
        # below admits; every other query is rejected.
        answered = set()
        real = native_host.load().destr_query
        native_host.install(self).script(
            'destr_query', lambda handle, opcode, payload: real(
                handle, opcode, payload) if opcode in answered else None)
        wagon = ((0.0, 0.5, 4.0), ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
                                   (0.0, 0.0, 0.5)), None)
        placed = (((22, 900), (wagon,)),)

        def run(function, unresolved=()):
            with mock.patch.dict(sys.modules, {
                    'BigWorld': bigworld, 'Math': math_module,
                    'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                    mock.patch.object(
                        destructibles_sensor, '_get_destr_authority',
                        return_value=authority), \
                    mock.patch.object(
                        destructibles_sensor,
                        '_stream_baked_motion_instances_1513',
                        return_value=unresolved), \
                    mock.patch.object(
                        sys, 'stdout', types.SimpleNamespace(write=len)):
                return function()

        def sweep(unresolved=()):
            return run(lambda: destructibles_sensor._catalog_motion_blocked(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0, dt=0.04,
                kinetic_speed=20.0, kinetic_commit=True), unresolved)

        def guard():
            return run(lambda: destructibles_sensor._catalog_hull_contact(
                _Vector(), 0.0, 20.0, descriptor, 0.04))

        # No hull box: nothing in the sweep is identified.
        self.assertEqual('clear', sweep()['status'])
        self.assertFalse(guard())
        # A hull box but no catalog answer: still nothing identified, and a
        # placed model whose intersection is unanswered is not in the sweep.
        answered.add(4)
        self.assertEqual('clear', sweep()['status'])
        self.assertEqual('clear', sweep(placed)['status'])
        # The intersection proves the placed model in the sweep: it blocks.
        answered.add(6)
        detail = sweep(placed)
        self.assertEqual('hard', detail['status'])
        self.assertEqual('unidentified', detail['kinds'])
        # The receipt-reuse guard follows the same rule for its cached model.
        destructibles_sensor.g_offh_destr_unresolved_obstacles = {
            (22, 900): (1, 0, (wagon,))}
        answered.add(0)
        self.assertTrue(guard())
        answered.discard(6)
        self.assertFalse(guard())
        self.assertTrue(native_destructibles.available())
        authority.destroy_fragile.assert_not_called()

    def test_native_fragile_callback_marks_only_successful_current_space_swaps(self):
        manager = types.SimpleNamespace(getSpaceID=lambda: 1)
        area = types.SimpleNamespace(g_destructiblesManager=manager)
        original = mock.Mock(return_value='done')
        handle = destructibles_compat._fragile_collision_boundary(area, original)
        with mock.patch.object(destructibles_sensor, 'note_native_fragile_replacement') as note:
            self.assertEqual('done', handle(manager, 1, 22, 37, True, False, False,
                                           None, delCallback=False))
            original.assert_called_once_with(manager, 1, 22, 37, True, False, False,
                                             None, delCallback=False)
            note.assert_called_once_with(1, 22, 37)
            note.reset_mock()
            handle(manager, 2, 22, 37)
            note.assert_not_called()
            original.side_effect = RuntimeError('native swap failed')
            with self.assertRaises(RuntimeError):
                handle(manager, 1, 22, 37)
            note.assert_not_called()

    def test_vehicle_body_bbox_mounts_hull_and_keeps_raw_hull_contract(self):
        raw_hull = (
            (-1.08788, -0.392689, -2.86745),
            (1.08921, 0.637632, 2.71439), None)
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=types.SimpleNamespace(bbox=raw_hull)),
            chassis=_Strict1513Component(
                hitTester=types.SimpleNamespace(bbox=(
                    (-1.382557988, 0.002, -2.789793),
                    (1.382557988, 1.175, 2.789793), None)),
                hullPosition=_Vector(0.0, 0.882831, 0.0)))

        self.assertIs(raw_hull,
                      destructibles_sensor._vehicle_hull_bbox(descriptor))
        body = destructibles_sensor._vehicle_body_bbox(descriptor)

        expected = ((-1.382557988, 0.002, -2.86745),
                    (1.382557988, 1.520463, 2.789793), None)
        for actual_point, expected_point in zip(body[:2], expected[:2]):
            for actual, wanted in zip(actual_point, expected_point):
                self.assertAlmostEqual(wanted, actual, places=6)
        self.assertIsNone(body[2])

    def test_reported_ruinberg_models_do_not_wait_for_whole_chunk_alignment(self):
        destructibles_sensor.xrange = range
        catalog = json.loads((ROOT / 'destructibles' / '08_ruinberg.json').read_text())
        destructibles_sensor.set_catalog(catalog)
        prepared = destructibles_sensor._destructible_catalog
        wires = ((32385, 7), (32385, 6), (33151, 3), (33151, 89))
        class Matrix(object):
            def __init__(self, signature):
                self.signature = signature
                self.translation = _Vector(*(value / 1000.0 for value in signature[:3]))
            def applyVector(self, vector):
                xyz = (vector.x, vector.y, vector.z)
                basis = self.signature[3:]
                return _Vector(*(sum(xyz[axis] * basis[axis * 3 + dim]
                                    for axis in range(3)) / 1000.0 for dim in range(3)))
            def applyPoint(self, vector):
                return self.translation + self.applyVector(vector)
        manager = _Manager()
        manager.space_id = 1
        for chunk, unused in wires:
            manager.set_chunk_count(chunk, 256)
        area = types.SimpleNamespace(g_destructiblesManager=manager,
            DESTR_TYPE_TREE=0, DESTR_TYPE_FALLING_ATOM=1,
            DESTR_TYPE_FRAGILE=2, DESTR_TYPE_STRUCTURE=3,
            g_cache=types.SimpleNamespace(getDescByFilename=lambda name: {'type': 2}))
        bigworld = types.SimpleNamespace(
            wg_getChunkDestrFilenames=mock.Mock(return_value=()),
            wg_getDestructibleEffectCategory=mock.Mock(return_value=-1),
            wg_getChunkMatrix=lambda *args: types.SimpleNamespace(translation=_Vector()),
            wg_getDestructibleMatrix=mock.Mock(side_effect=lambda space, chunk, item:
                Matrix(prepared['baked_instances'][(chunk, item)]['signature'])))
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area,
                'BigWorld': bigworld, 'Math': types.SimpleNamespace(Vector3=_Vector, Matrix=lambda x: x)}):
            # The new report has one previously isolated unnamed slot in a
            # compacted list. That failed alignment must not quarantine the
            # independent Mercedes/motorcycle proofs in the same chunk.
            destructibles_sensor.g_offh_destr_isolated_slots = {(33151, 0)}
            mapping, status = destructibles_sensor._chunk_native_names_1513(
                bigworld, area, 1, 33151, 256, ())
            self.assertIsNone(mapping)
            self.assertEqual('isolated_item', status)
            self.assertFalse(destructibles_sensor.is_isolated_1513(33151, 3))
            for index, wire in enumerate(wires):
                bigworld._offh_item_name_budget_tick = index
                # Exhaust the whole-map scan budget and retain another
                # chunk's focus before every close-contact probe.
                destructibles_sensor._release_item_name_query_focus_1513_for_chunk(33151)
                destructibles_sensor._item_name_query_allowance_1513(bigworld, (1, 99), 16)
                instance = destructibles_sensor._stream_baked_shot_instance_1513(1, wire)
                self.assertIsNotNone(instance)
                self.assertEqual('fragile', instance['kind'])
                self.assertEqual(('exact', instance['descriptor_filename']),
                    destructibles_sensor.resolve_native_item_name_1513(1, *wire))
                self.assertEqual((1, 99),
                    destructibles_sensor.g_offh_destr_item_name_budget['focus'])
            self.assertEqual(set(wires), set(tuple(call.args[1:]) for call in
                bigworld.wg_getDestructibleMatrix.call_args_list))
            # An unload expires independent proof even when the count is equal.
            chunk, item = wires[-1]
            destructibles_sensor._invalidate_chunk_native_names_1513(chunk)
            bigworld._offh_item_name_budget_tick = 10
            bigworld.wg_getDestructibleMatrix.side_effect = lambda *args: _ItemMatrix(_Vector(9999, 0, 9999))
            self.assertIsNone(destructibles_sensor._resolve_catalog_model_name_1513(
                bigworld, area, 1, chunk, item, 256, ()))

    def test_streamed_structure_requires_every_live_descriptor_module(self):
        area = types.SimpleNamespace(
            DESTRUCTIBLE_MATKIND=types.SimpleNamespace(
                NORMAL_MIN=73, NORMAL_MAX=86),
            DESTR_TYPE_TREE=0,
            DESTR_TYPE_FALLING_ATOM=1,
            DESTR_TYPE_FRAGILE=2,
            DESTR_TYPE_STRUCTURE=3)
        record = {
            'kind': 'structure',
            'boxes': [
                [-1, 0, -1, 0, 1, 1, 73],
                [0, 0, -1, 1, 1, 1, 74],
            ],
        }
        bigworld = types.SimpleNamespace(
            wg_getDestructibleEffectCategory=mock.Mock())

        with mock.patch.object(
                sys, 'stdout', types.SimpleNamespace(write=lambda unused: None)):
            self.assertFalse(
                destructibles_sensor._validate_native_effect_categories_1513(
                    bigworld, area, record,
                    {'type': 3, 'modules': {73: {'health': 15}}},
                    1, 32636, 25))

        bigworld.wg_getDestructibleEffectCategory.assert_not_called()
        self.assertTrue(destructibles_sensor.is_isolated_1513(32636, 25))

    def test_remote_destroy_note_never_creates_a_collision_deadline(self):
        area = types.ModuleType('AreaDestructibles')
        area.DESTRUCTIBLE_HIDING_DELAY = 0.2
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            destructibles_sensor.note_destroyed(
                'fragile', 22, 37, None, 5.0)
        self.assertNotIn('g_offh_destr_pending', destructibles_sensor.__dict__)
        authority = types.SimpleNamespace(reset=lambda unused=None: None)
        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            destructibles_sensor.reset(1)
        self.assertNotIn('g_offh_destr_pending', destructibles_sensor.__dict__)

    def test_local_prediction_filters_only_exact_registered_surfaces(self):
        destructibles_sensor.g_offh_destr_instances = {
            (22, 37): {'kind': 'fragile'},
            (22, 38): {'kind': 'structure'},
            (22, 39): {'kind': 'falling'},
        }

        self.assertTrue(destructibles_sensor.begin_local_prediction((
            (22, 37, None), (22, 38, 5), (22, 38, None),
            (22, 39, None), (22, 99, None))))
        self.assertEqual({(22, 37, None), (22, 38, 5)},
                         destructibles_sensor.g_offh_destr_speculative)
        authority = types.SimpleNamespace(
            destroyed_keys=lambda unused_chunk: ())
        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            collision_filter = destructibles_sensor._broken_collision_filter(
                {(22, 37), (22, 38), (22, 39)})

        self.assertFalse(collision_filter(73, 0, 37, 22))
        self.assertFalse(collision_filter(5, 0, 38, 22))
        self.assertTrue(collision_filter(6, 0, 38, 22))
        self.assertTrue(collision_filter(73, 0, 39, 22))
        self.assertTrue(collision_filter(73, 0, 99, 22))
        self.assertTrue(destructibles_sensor.clear_local_prediction(
            ((22, 37, None), (22, 38, 5))))
        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            self.assertIsNone(destructibles_sensor._broken_collision_filter(
                {(22, 37), (22, 38)}))

    def test_local_prediction_commits_exact_native_fragile_and_module(self):
        destructibles_sensor.g_offh_destr_instances = {
            (22, 37): {
                'kind': 'fragile',
                'boxes': [((1.0, 2.0, 3.0), None, None)],
            },
            (22, 38): {
                'kind': 'structure',
                'boxes': [((4.0, 5.0, 6.0), None, 73)],
            },
        }
        authority = types.SimpleNamespace(
            is_destroyed=mock.Mock(return_value=False),
            destroy_fragile=mock.Mock(return_value=True),
            destroy_module=mock.Mock(return_value=True))
        math_module = types.SimpleNamespace(Vector3=_Vector)

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority), mock.patch.dict(
                    sys.modules, {
                        'Math': math_module,
                        'BigWorld': types.SimpleNamespace(time=lambda: 10.0),
                        'AreaDestructibles': types.SimpleNamespace(
                            DESTRUCTIBLE_HIDING_DELAY=0.2),
                    }):
            self.assertTrue(destructibles_sensor.commit_local_prediction(
                1, ((22, 37, None), (22, 38, 73)),
                _Vector(), 0.25, 8.0))

        authority.destroy_fragile.assert_called_once()
        authority.destroy_module.assert_called_once()
        self.assertEqual(
            {(22, 37, None), (22, 38, 73)},
            destructibles_sensor.g_offh_destr_speculative)

    def test_isolation_clears_matching_local_prediction(self):
        destructibles_sensor.g_offh_destr_instances = {
            (22, 37): {'kind': 'fragile', 'bin_keys': []},
            (22, 38): {'kind': 'structure', 'bin_keys': []},
        }
        destructibles_sensor.g_offh_destr_speculative = {
            (22, 37, None), (22, 38, 5)}

        destructibles_sensor._drop_isolated_destructible_1513(22, 37)

        self.assertEqual({(22, 38, 5)},
                         destructibles_sensor.g_offh_destr_speculative)

    def test_catalog_unknown_candidate_fails_closed_even_when_legacy_close(self):
        filename = 'content/Environment/unknown/normal/lod0/prop.model'
        destructibles_sensor.set_catalog(_catalog({
            'known.model': {
                'kind': 'fragile',
                'boxes': [[-1, -1, -1, 1, 1, 1, None]],
            },
        }))
        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda value: {'type': 3, 'health': 3})

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertFalse(
                destructibles_sensor._solid_destructible_candidate_1513(
                    _mat_info_1513(
                        True, _Vector(0, 0, 0.1), _Vector(0, 0, 1), 73,
                        filename, 22, 37),
                    _Vector(), _Vector(0, 0, 1)))

    def test_installed_catalog_rejects_unknown_direct_fragile_hit(self):
        destructibles_sensor.set_catalog(_catalog({
            'known.model': {
                'kind': 'fragile',
                'boxes': [[-1, -1, -1, 1, 1, 1, None]],
            },
        }))
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda unused: {'type': 3, 'health': 3})
        authority = types.SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *unused: self.fail(
                'unknown catalog resource was destroyed'))

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertFalse(destructibles_sensor._try_destroy_destructible(
                1, _mat_info_1513(
                    True, _Vector(), _Vector(0, 1, 0), 73,
                    'unknown.model', 22, 37),
                0.0, 6.0))

    def test_reset_keeps_catalog_but_drops_native_instance_registry(self):
        destructibles_sensor.set_catalog(_catalog({
            'known.model': {
                'kind': 'fragile',
                'boxes': [[-1, -1, -1, 1, 1, 1, None]],
            },
        }))
        installed = destructibles_sensor._destructible_catalog
        destructibles_sensor.g_offh_destr_instances = {(1, 2): object()}
        authority = types.SimpleNamespace(reset=lambda unused=None: None)

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            destructibles_sensor.reset(1)

        self.assertIs(installed, destructibles_sensor._destructible_catalog)
        self.assertNotIn('g_offh_destr_instances', destructibles_sensor.__dict__)

    def test_runtime_reset_drops_an_unfinished_spatial_batch(self):
        destructibles_sensor._begin_spatial_mutation_batch_1513()
        destructibles_sensor._bump_spatial_revision_1513(
            bin_keys=((0, 0),))

        destructibles_sensor._clear_runtime_registry()

        self.assertNotIn(
            'g_offh_destr_spatial_mutation_batch',
            destructibles_sensor.__dict__)
        self.assertNotIn(
            'g_offh_destr_spatial_cell_generations',
            destructibles_sensor.__dict__)

    def _empty_catalog_scan_fixture(self, streamed=True):
        destructibles_sensor.set_catalog(_catalog({
            'known.model': {
                'kind': 'fragile',
                'boxes': [[-1, -1, -1, 1, 1, 1, None]],
            },
        }))
        manager = _Manager()
        manager.space_id = 1
        if streamed:
            manager.set_chunk_count(22, 0)
        mapper = mock.Mock(return_value=22)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = mapper
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=lambda unused: None)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = mock.Mock(return_value=())
        bigworld.wg_getChunkMatrix = mock.Mock(return_value=
            types.SimpleNamespace(translation=_Vector()))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=types.SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range
        return (manager, mapper, area, bigworld, math_module, descriptor)

    def _non_fellable_catalog_scan_fixture(self, kind, native_type):
        (manager, mapper, area, bigworld, math_module,
         descriptor) = self._empty_catalog_scan_fixture()
        material = 73 if kind == 'structure' else None
        destructibles_sensor.set_catalog(_catalog({
            'known.model': {'kind': kind,
                            'boxes': [[-1, -1, -1, 1, 1, 1, material]]},
        }))
        manager.set_chunk_count(22, 1)
        area.g_cache.getDescByFilename = lambda unused: {
            'type': native_type, 'health': 20, 'mass': 100,
            'modules': {73: {'health': 20}}}
        bigworld.wg_getChunkDestrFilenames.return_value = ('known.model',)
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(
            return_value=native_type)
        bigworld.wg_getDestructibleMatrix = mock.Mock(
            return_value=_ItemMatrix(_Vector(0., 0., 2.)))
        return manager, mapper, area, bigworld, math_module, descriptor

    def test_spatial_batch_publishes_partial_index_once_on_exception(self):
        destructibles_sensor.xrange = range
        contact_bins = {}

        def interrupted_registration():
            for item_index, x in enumerate((4.0, 20.0, 36.0)):
                instance = {
                    'boxes': (((x, 0.0, 4.0),
                               ((0.5, 0.0, 0.0), (0.0, 1.0, 0.0),
                                (0.0, 0.0, 0.5)), None),),
                }
                destructibles_sensor._index_catalog_instance_1513(
                    contact_bins, (22, item_index), instance)
            raise RuntimeError('interrupted chunk registration')

        operation = destructibles_sensor._batched_spatial_mutations_1513(
            interrupted_registration)
        with self.assertRaisesRegex(RuntimeError, 'interrupted chunk'):
            operation()

        counts = destructibles_sensor.registry_counts()
        self.assertEqual(1, counts['receipt_spatial_invalidations'])
        self.assertEqual(3, len(
            destructibles_sensor.g_offh_destr_spatial_cell_generations))

def _native_item_surface(items):
    """Build the exact pinned #1513 chunk destructible surface for a test.

    ``items`` is one ``(category, filename)`` pair per native item index:

    * ``category`` ``None`` models an unresolved item, which
      ``wg_getDestructibleEffectCategory`` reports by failing;
    * ``category`` ``-1`` models a resolved item whose native type owns no
      name handler;
    * ``filename`` ``None`` models an item that contributes no name.
    * ``filename`` ``''`` models a handled item that emits an empty C string.

    ``wg_getChunkDestrFilenames`` is then built exactly as
    ``WorldOfTanks.exe`` ``0x006b1a10`` builds it: it walks item indices in
    order and appends one string per handled item, including an empty string,
    while appending nothing at all for a skipped item.  A shorter result is
    compacted, so its positions are deliberately not native item indices.
    """
    names = tuple(filename for category, filename in items
                  if category is not None and category != -1
                  and filename is not None)

    def chunk_filenames(unused_space, unused_chunk):
        return names

    def effect_category(unused_space, unused_chunk, item_index, unused_module):
        if item_index < 0 or item_index >= len(items):
            raise RuntimeError('native item index is out of range')
        category = items[item_index][0]
        if category is None:
            raise RuntimeError('native item is unresolved')
        return category

    return names, chunk_filenames, effect_category


class NativeItemNameContractTests(unittest.TestCase):
    """Cover the exact #1513 compacted-name contract read from the client."""

    TREE = 1
    FALLING = 2
    FRAGILE = 3
    STRUCTURE = 4

    def setUp(self):
        self.descriptors = {}

    def tearDown(self):
        destructibles_sensor.__dict__.pop(
            'g_offh_destr_isolated_name_types', None)
        destructibles_sensor.__dict__.pop('g_offh_destr_item_names', None)
        destructibles_sensor.__dict__.pop(
            'g_offh_destr_native_name_lists', None)
        destructibles_sensor.__dict__.pop(
            'g_offh_destr_item_name_budget', None)
        destructibles_sensor.__dict__.pop(
            'g_offh_destr_item_name_cache_serial', None)
        destructibles_sensor.__dict__.pop(
            'g_offh_destr_isolation_logs', None)
        destructibles_sensor.__dict__.pop(
            'g_offh_destr_isolated_chunks', None)
        destructibles_sensor.__dict__.pop(
            'g_offh_destr_isolated_slots', None)
        destructibles_sensor.__dict__.pop(
            'g_offh_destr_name_unresolved_slots', None)

    def _area(self):
        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_TREE = self.TREE
        area.DESTR_TYPE_FALLING_ATOM = self.FALLING
        area.DESTR_TYPE_FRAGILE = self.FRAGILE
        area.DESTR_TYPE_STRUCTURE = self.STRUCTURE
        area.g_cache = types.SimpleNamespace(
            getDescByFilename=self.descriptors.get)
        return area

    def _align(self, items):
        for unused_category, filename in items:
            if filename and filename not in self.descriptors:
                self.fail('test must type every native name')
        names, chunk_filenames, effect_category = _native_item_surface(items)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = chunk_filenames
        bigworld.wg_getDestructibleEffectCategory = effect_category
        with mock.patch.object(sys, 'stdout', mock.Mock()):
            return names, destructibles_sensor._chunk_item_names_1513(
                bigworld, self._area(), 1, 22, len(items), names)

    def test_compacted_list_position_is_never_the_item_index(self):
        # A small synthetic analogue of the old diagnostic failure: a poplar's
        # name sits at list position 1 while native item 1 is unnamed.  The old
        # reports prove that direct indexing was unsound, but do not prove the
        # reconstructed name of real Prokhorovka item (31875, 70).
        poplar = 'speedtree/05_prohorovka/poplar.spt'
        toilet = ('content/Environment/env014_Toilet/normal/lod0/'
                  'env014_Toilet.model')
        self.descriptors[poplar] = {'type': self.TREE, 'health': 10}
        self.descriptors[toilet] = {'type': self.FRAGILE, 'health': 15}
        items = ((self.TREE, poplar), (self.FRAGILE, None),
                 (self.TREE, poplar))

        names, (mapping, status, anomalous) = self._align(items)

        self.assertEqual((poplar, poplar), names)
        self.assertEqual('exact', status)
        self.assertEqual((), anomalous)
        # Item 1 owns no name at all; it is emphatically not names[1].
        self.assertEqual({0: poplar, 2: poplar}, mapping)
        self.assertIsNone(mapping.get(1))

    def test_full_width_empty_name_preserves_native_slot_positions(self):
        first = 'content/GatesAndFences/test/normal/lod0/fence-a.model'
        second = 'content/GatesAndFences/test/normal/lod0/fence-b.model'
        self.descriptors[first] = {'type': self.FRAGILE, 'health': 15}
        self.descriptors[second] = {'type': self.FRAGILE, 'health': 15}
        items = ((self.FRAGILE, first), (self.FRAGILE, ''),
                 (self.FRAGILE, second))

        names, (mapping, status, anomalous) = self._align(items)

        self.assertEqual((first, '', second), names)
        self.assertEqual('exact', status)
        self.assertEqual((), anomalous)
        self.assertEqual({0: first, 2: second}, mapping)
        self.assertIsNone(mapping.get(1))

    def test_full_width_rebuild_keeps_a_slot_failure_local(self):
        first = 'content/GatesAndFences/test/normal/lod0/fence-a.model'
        tree = 'speedtree/test/oak.spt'
        self.descriptors[first] = {'type': self.FRAGILE, 'health': 15}
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        items = ((self.FRAGILE, first), (self.FRAGILE, ''),
                 (self.TREE, tree))
        names, unused_chunk_filenames, effect_category = (
            _native_item_surface(items))
        calls = []
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: calls.append(args[2]) or effect_category(*args))
        area = self._area()

        with mock.patch.object(sys, 'stdout', mock.Mock()):
            first_result = destructibles_sensor._chunk_item_names_1513(
                bigworld, area, 1, 22, len(items), names)
            # This models a catalog/matrix failure found while the first
            # registry was built.  Destroying its neighbour invalidates the
            # native-name cache and forces the runtime regression path.
            destructibles_sensor.g_offh_destr_isolated_slots = {(22, 1)}
            destructibles_sensor._invalidate_chunk_native_names_1513(22)
            rebuilt = destructibles_sensor._chunk_native_names_1513(
                bigworld, area, 1, 22, len(items), names)

        self.assertEqual(({0: first, 2: tree}, 'exact', ()), first_result)
        self.assertEqual((first_result[0], first_result[1]), rebuilt)
        self.assertEqual([0, 1, 2, 0, 2], calls)
        self.assertEqual(
            {(22, 1)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertNotIn(
            'g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)

    def test_full_width_named_isolated_slot_is_not_retyped_or_mapped(self):
        first = 'content/GatesAndFences/test/normal/lod0/fence-a.model'
        broken = 'content/GatesAndFences/test/normal/lod0/fence-b.model'
        tree = 'speedtree/test/oak.spt'
        self.descriptors[first] = {'type': self.FRAGILE, 'health': 15}
        self.descriptors[broken] = {'type': self.FRAGILE, 'health': 15}
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        items = ((self.FRAGILE, first), (self.FRAGILE, broken),
                 (self.TREE, tree))
        names, unused_chunk_filenames, effect_category = (
            _native_item_surface(items))
        calls = []
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: calls.append(args[2]) or effect_category(*args))
        area = self._area()
        destructibles_sensor.g_offh_destr_isolated_slots = {(22, 1)}
        # A descriptor failure on the already quarantined wire must not be
        # consulted again or poison the exact positional proof for neighbours.
        self.descriptors.pop(broken)

        with mock.patch.object(sys, 'stdout', mock.Mock()):
            mapping, status = destructibles_sensor._chunk_native_names_1513(
                bigworld, area, 1, 22, len(items), names)

        self.assertEqual('exact', status)
        self.assertEqual({0: first, 2: tree}, mapping)
        self.assertNotIn(1, mapping)
        self.assertEqual([0, 2], calls)
        self.assertEqual(
            {(22, 1)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertNotIn(
            'g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)

    def test_full_width_first_descriptor_failure_isolates_only_its_slot(self):
        first = 'content/GatesAndFences/test/normal/lod0/fence-a.model'
        broken = 'content/GatesAndFences/test/normal/lod0/fence-b.model'
        tree = 'speedtree/test/oak.spt'
        self.descriptors[first] = {'type': self.FRAGILE, 'health': 15}
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        items = ((self.FRAGILE, first), (self.FRAGILE, broken),
                 (self.TREE, tree))
        names, unused_chunk_filenames, effect_category = (
            _native_item_surface(items))
        calls = []
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: calls.append(args[2]) or effect_category(*args))

        with mock.patch.object(sys, 'stdout', mock.Mock()):
            mapping, status = destructibles_sensor._chunk_native_names_1513(
                bigworld, self._area(), 1, 22, len(items), names)

        self.assertEqual('exact', status)
        self.assertEqual({0: first, 2: tree}, mapping)
        self.assertEqual([0, 2], calls)
        self.assertEqual(
            {(22, 1)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertNotIn(
            'g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)
        self.assertEqual(
            {'name_descriptor'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_full_width_descriptor_lookup_exception_is_slot_local(self):
        first = 'content/GatesAndFences/test/normal/lod0/fence-a.model'
        broken = 'content/GatesAndFences/test/normal/lod0/fence-b.model'
        tree = 'speedtree/test/oak.spt'
        self.descriptors[first] = {'type': self.FRAGILE, 'health': 15}
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        items = ((self.FRAGILE, first), (self.FRAGILE, broken),
                 (self.TREE, tree))
        names, unused_chunk_filenames, effect_category = (
            _native_item_surface(items))
        calls = []
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: calls.append(args[2]) or effect_category(*args))
        area = self._area()

        def descriptor(filename):
            if filename == broken:
                raise RuntimeError('descriptor cache rejected one filename')
            return self.descriptors.get(filename)

        area.g_cache.getDescByFilename = descriptor
        with mock.patch.object(sys, 'stdout', mock.Mock()):
            mapping, status = destructibles_sensor._chunk_native_names_1513(
                bigworld, area, 1, 22, len(items), names)

        self.assertEqual('exact', status)
        self.assertEqual({0: first, 2: tree}, mapping)
        self.assertEqual([0, 2], calls)
        self.assertEqual(
            {(22, 1)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertNotIn(
            'g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)
        self.assertEqual(
            {'descriptor_cache'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_full_width_malformed_category_isolates_only_its_slot(self):
        first = 'content/GatesAndFences/test/normal/lod0/fence-a.model'
        broken = 'content/GatesAndFences/test/normal/lod0/fence-b.model'
        tree = 'speedtree/test/oak.spt'
        self.descriptors[first] = {'type': self.FRAGILE, 'health': 15}
        self.descriptors[broken] = {'type': self.FRAGILE, 'health': 15}
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        names = (first, broken, tree)
        calls = []
        bigworld = types.ModuleType('BigWorld')

        def category(unused_space, unused_chunk, item, unused_module):
            calls.append(item)
            return (self.FRAGILE, True, self.TREE)[item]

        bigworld.wg_getDestructibleEffectCategory = category
        with mock.patch.object(sys, 'stdout', mock.Mock()):
            mapping, status = destructibles_sensor._chunk_native_names_1513(
                bigworld, self._area(), 1, 22, 3, names)

        self.assertEqual('exact', status)
        self.assertEqual({0: first, 2: tree}, mapping)
        self.assertEqual([0, 1, 2], calls)
        self.assertEqual(
            {(22, 1)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertNotIn(
            'g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)
        self.assertEqual(
            {'category_abi'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_real_chunk_reload_retires_old_slot_quarantine_but_cache_eviction_does_not(self):
        tree = 'speedtree/test/oak.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        area = self._area()
        manager = types.SimpleNamespace(getSpaceID=lambda: 1)
        area.g_destructiblesManager = manager
        destructibles_sensor.g_offh_destr_isolated_slots = {(22, 0), (99, 1)}
        destructibles_sensor._invalidate_chunk_native_names_1513(22)
        self.assertIn((22, 0), destructibles_sensor.g_offh_destr_isolated_slots)
        original = mock.Mock()
        callback = destructibles_compat._chunk_identity_boundary(area, original)
        callback(manager, 22, 2)
        original.assert_called_once_with(manager, 22, 2)
        self.assertNotIn((22, 0), destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertIn((99, 1), destructibles_sensor.g_offh_destr_isolated_slots)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = lambda s, c, i, m: self.TREE if i else -1
        mapping, status = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 22, 2, (tree,))
        self.assertEqual('exact', status)
        self.assertEqual({1: tree}, mapping)

    def test_compacted_rebuild_with_unknown_isolated_slot_stays_unsafe(self):
        tree = 'speedtree/test/oak.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        names = (tree,)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: self.TREE
        destructibles_sensor.g_offh_destr_isolated_slots = {(22, 0)}

        with mock.patch.object(sys, 'stdout', mock.Mock()):
            mapping, status, anomalous = (
                destructibles_sensor._chunk_item_names_1513(
                    bigworld, self._area(), 1, 22, 2, names))

        self.assertIsNone(mapping)
        self.assertEqual('isolated_item', status)
        self.assertEqual((), anomalous)

    def test_compacted_rebuild_retains_type_proof_for_a_later_isolated_slot(self):
        tree = 'speedtree/test/oak.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        items = ((self.TREE, tree), (self.FRAGILE, None), (self.TREE, tree))
        names, (mapping, status, unused) = self._align(items)
        self.assertEqual('exact', status)
        self.assertEqual({0: tree, 2: tree}, mapping)
        destructibles_sensor.g_offh_destr_isolated_slots = {(22, 1)}
        destructibles_sensor.g_offh_destr_item_names = {}
        calls = []
        bigworld = types.ModuleType('BigWorld')

        def category(unused_space, unused_chunk, item, unused_module):
            calls.append(item)
            self.assertNotEqual(1, item)
            return self.TREE

        bigworld.wg_getDestructibleEffectCategory = category
        mapping, status = destructibles_sensor._chunk_native_names_1513(
            bigworld, self._area(), 1, 22, 3, names)
        self.assertEqual('exact', status)
        self.assertEqual({0: tree, 2: tree}, mapping)
        self.assertEqual([0, 2], calls)
        self.assertNotIn('g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)

    def test_compacted_rebuild_retains_handlerless_isolated_slot_proof(self):
        tree = 'speedtree/test/oak.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        items = ((-1, None), (self.TREE, tree))
        names, (mapping, status, unused) = self._align(items)
        self.assertEqual('exact', status)
        self.assertEqual({1: tree}, mapping)
        self.assertEqual(
            -1,
            destructibles_sensor.g_offh_destr_isolated_name_types[
                (1, 22)][0])

        # Ruinberg exposed this order of events: a handlerless slot is proved,
        # a later catalog/matrix check quarantines it, and a neighbouring
        # destruction rebuilds the compacted filename alignment. The rebuild
        # must retain the ``-1`` proof without calling into that slot again.
        destructibles_sensor.g_offh_destr_isolated_slots = {(22, 0)}
        destructibles_sensor.g_offh_destr_item_names = {}
        calls = []
        bigworld = types.ModuleType('BigWorld')

        def category(unused_space, unused_chunk, item, unused_module):
            calls.append(item)
            self.assertNotEqual(0, item)
            return self.TREE

        bigworld.wg_getDestructibleEffectCategory = category
        rebuilt, status = destructibles_sensor._chunk_native_names_1513(
            bigworld, self._area(), 1, 22, len(items), names)

        self.assertEqual('exact', status)
        self.assertEqual({1: tree}, rebuilt)
        self.assertEqual([1], calls)
        self.assertNotIn(
            'g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)

    def test_short_list_with_empty_name_never_uses_list_positions(self):
        first = 'speedtree/test/first.spt'
        second = 'speedtree/test/second.spt'
        self.descriptors[first] = {'type': self.TREE, 'health': 10}
        self.descriptors[second] = {'type': self.TREE, 'health': 10}
        items = ((self.FRAGILE, ''), (self.TREE, first),
                 (self.FRAGILE, None), (self.TREE, second))

        names, (mapping, status, anomalous) = self._align(items)

        self.assertEqual(('', first, second), names)
        self.assertEqual('exact', status)
        self.assertEqual((), anomalous)
        self.assertEqual({1: first, 3: second}, mapping)
        self.assertIsNone(mapping.get(0))
        self.assertIsNone(mapping.get(2))

    def test_unnamed_type_declines_quietly_and_named_type_still_aligns(self):
        tree = 'speedtree/11_murovanka/oak.spt'
        fence = ('content/GatesAndFences/gaf001_WoodFence/normal/lod0/'
                 'gaf001_WoodFence.model')
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        self.descriptors[fence] = {'type': self.FRAGILE, 'health': 15}
        items = ((self.FRAGILE, None), (self.TREE, tree),
                 (self.FRAGILE, None), (self.TREE, tree))

        unused_names, (mapping, status, anomalous) = self._align(items)

        self.assertEqual('exact', status)
        self.assertEqual((), anomalous)
        self.assertEqual({1: tree, 3: tree}, mapping)

    def test_partially_named_type_is_declined_for_that_type_only(self):
        tree = 'speedtree/33_fjord/pine.spt'
        fence = ('content/GatesAndFences/gaf012_Fence/normal/lod0/'
                 'gaf012_FenceTile1.model')
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        self.descriptors[fence] = {'type': self.FRAGILE, 'health': 15}
        # Two fragile items but only one fragile name: that type's compaction
        # cannot be reconstructed, so no fragile item is given a name.
        items = ((self.FRAGILE, fence), (self.FRAGILE, None),
                 (self.TREE, tree))

        unused_names, (mapping, status, anomalous) = self._align(items)

        self.assertEqual('partial', status)
        self.assertEqual((self.FRAGILE,), anomalous)
        self.assertEqual({2: tree}, mapping)

    def test_unresolved_and_handlerless_items_are_skipped_like_the_engine(self):
        tree = 'speedtree/18_cliff/birch.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        # Item 0 is unresolved (the category call fails) and item 1 has no
        # name handler (category -1); the engine's own loop skips both.
        items = ((None, None), (-1, None), (self.TREE, tree))

        names, (mapping, status, anomalous) = self._align(items)

        self.assertEqual((tree,), names)
        self.assertEqual('exact', status)
        self.assertEqual((), anomalous)
        self.assertEqual({2: tree}, mapping)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertNotIn(
            (22, 1), destructibles_sensor.g_offh_destr_isolated_slots)

    def test_unresolved_slot_is_never_requeried_after_cache_invalidation(self):
        tree = 'speedtree/18_cliff/birch.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        names = (tree,)
        calls = []
        bigworld = types.ModuleType('BigWorld')

        def category(unused_space, unused_chunk, item, unused_module):
            calls.append(item)
            if item == 0:
                raise RuntimeError('native item is unresolved')
            return self.TREE

        bigworld.wg_getDestructibleEffectCategory = category
        area = self._area()
        with mock.patch.object(sys, 'stdout', mock.Mock()):
            first = destructibles_sensor._chunk_item_names_1513(
                bigworld, area, 1, 22, 2, names)
            destructibles_sensor._invalidate_chunk_native_names_1513(22)
            second = destructibles_sensor._chunk_item_names_1513(
                bigworld, area, 1, 22, 2, names)

        self.assertEqual(({1: tree}, 'exact', ()), first)
        self.assertEqual(first, second)
        self.assertEqual([0, 1, 1], calls)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)

    def test_full_width_type_mismatch_isolates_only_its_slot(self):
        tree = 'speedtree/34_redshire/elm.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        names = (tree,)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: names
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *unused: self.FRAGILE)

        with mock.patch.object(sys, 'stdout', mock.Mock()):
            mapping, status = destructibles_sensor._chunk_native_names_1513(
                bigworld, self._area(), 1, 22, 1, names)

        self.assertEqual('exact', status)
        self.assertEqual({}, mapping)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertNotIn(
            'g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)
        self.assertEqual(
            {'name_type_mismatch'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_full_width_untypeable_name_isolates_only_its_slot(self):
        names = ('speedtree/unknown/mystery.spt',)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: names
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: self.TREE

        with mock.patch.object(sys, 'stdout', mock.Mock()):
            mapping, status = destructibles_sensor._chunk_native_names_1513(
                bigworld, self._area(), 1, 22, 1, names)

        self.assertEqual('exact', status)
        self.assertEqual({}, mapping)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertNotIn(
            'g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)
        self.assertEqual(
            {'name_descriptor'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_compacted_untypeable_name_stays_unsafe(self):
        names = ('speedtree/unknown/mystery.spt',)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: self.TREE

        with mock.patch.object(sys, 'stdout', mock.Mock()):
            mapping, status = destructibles_sensor._chunk_native_names_1513(
                bigworld, self._area(), 1, 22, 2, names)

        self.assertIsNone(mapping)
        self.assertEqual('name_descriptor', status)
        self.assertEqual(
            {22}, destructibles_sensor.g_offh_destr_isolated_chunks)
        self.assertNotIn(
            'g_offh_destr_isolated_slots', destructibles_sensor.__dict__)
        self.assertEqual(
            {'name_alignment'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_compacted_malformed_category_stays_unsafe(self):
        tree = 'speedtree/34_redshire/elm.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        names = (tree,)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = (
            lambda unused_space, unused_chunk, item, unused_module:
            True if item == 0 else self.TREE)

        with mock.patch.object(sys, 'stdout', mock.Mock()):
            mapping, status = destructibles_sensor._chunk_native_names_1513(
                bigworld, self._area(), 1, 22, 2, names)

        self.assertIsNone(mapping)
        self.assertEqual('category_abi', status)
        self.assertEqual(
            {22}, destructibles_sensor.g_offh_destr_isolated_chunks)
        self.assertNotIn(
            'g_offh_destr_isolated_slots', destructibles_sensor.__dict__)
        self.assertEqual(
            {'name_alignment'},
            destructibles_sensor.g_offh_destr_isolation_logs)

    def test_empty_name_list_still_enumerates_every_native_item_boundedly(self):
        queries = []
        tick = [1.0]
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ()
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: queries.append(args) or self.FRAGILE)
        bigworld.time = lambda: tick[0]
        result = None
        for unused in range(20):
            before = len(queries)
            result = destructibles_sensor._chunk_item_names_1513(
                bigworld, self._area(), 1, 22, 250, ())
            self.assertLessEqual(
                len(queries) - before,
                destructibles_sensor._ITEM_NAME_QUERY_BUDGET)
            if result[1] == 'exact':
                break
            self.assertEqual('pending_alignment', result[1])
            tick[0] += 1.0

        self.assertEqual(({}, 'exact', ()), result)
        self.assertEqual(250, len(queries))

    def test_shared_tick_budget_bounds_multiple_chunks_and_callers(self):
        tree = 'speedtree/06_ensk/poplar.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        budget = destructibles_sensor._ITEM_NAME_QUERY_BUDGET
        first_count = budget + 3
        second_count = 5
        first_names = (tree,) * first_count
        second_names = (tree,) * second_count
        queries = []
        tick = [10.0]
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: queries.append(args) or self.TREE)
        bigworld.time = lambda: tick[0]
        area = self._area()

        first = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 22, first_count, first_names)
        same_caller = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 22, first_count, first_names)
        other_chunk = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 23, second_count, second_names)

        self.assertEqual((None, 'pending_alignment'), first)
        self.assertEqual((None, 'pending_alignment'), same_caller)
        self.assertEqual((None, 'pending_alignment'), other_chunk)
        self.assertEqual(budget, len(queries))
        self.assertEqual({22}, set(call[1] for call in queries))

        tick[0] = 11.0
        second_waiting = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 23, second_count, second_names)
        first_done = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 22, first_count, first_names)
        second_done = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 23, second_count, second_names)
        after_completion = len(queries)
        cached = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 22, first_count, first_names)

        self.assertEqual((None, 'pending_alignment'), second_waiting)
        self.assertEqual('exact', second_done[1])
        self.assertEqual(second_count, len(second_done[0]))
        self.assertEqual('exact', first_done[1])
        self.assertEqual(first_count, len(first_done[0]))
        self.assertEqual(first_done, cached)
        self.assertEqual(budget + second_count + 3, after_completion)
        self.assertEqual(after_completion, len(queries))
        self.assertNotIn(
            'g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)

    def test_clockless_stub_advances_only_on_explicit_test_tick(self):
        tree = 'speedtree/06_ensk/poplar.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        budget = destructibles_sensor._ITEM_NAME_QUERY_BUDGET
        native_count = budget + 1
        names = (tree,) * native_count
        queries = []
        bigworld = types.ModuleType('BigWorld')
        bigworld._offh_item_name_budget_tick = 1
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: queries.append(args) or self.TREE)
        area = self._area()

        first = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 22, native_count, names)
        same_tick = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 22, native_count, names)

        self.assertEqual((None, 'pending_alignment'), first)
        self.assertEqual((None, 'pending_alignment'), same_tick)
        self.assertEqual(budget, len(queries))

        bigworld._offh_item_name_budget_tick = 2
        completed = destructibles_sensor._chunk_native_names_1513(
            bigworld, area, 1, 22, native_count, names)

        self.assertEqual('exact', completed[1])
        self.assertEqual(native_count, len(completed[0]))
        self.assertEqual(native_count, len(queries))

    def test_reload_with_identical_content_recovers_one_mapping(self):
        tree = 'speedtree/01_karelia/spruce.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        names, chunk_filenames, effect_category = _native_item_surface(
            ((self.TREE, tree), (self.FRAGILE, None)))
        queries = []
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = chunk_filenames
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: queries.append(args) or effect_category(*args))
        area = self._area()

        first = destructibles_sensor._chunk_item_names_1513(
            bigworld, area, 1, 22, 2, names)
        after_first = len(queries)
        second = destructibles_sensor._chunk_item_names_1513(
            bigworld, area, 1, 22, 2, names)

        self.assertEqual({0: tree}, first[0])
        self.assertEqual(first, second)
        # A reload of identical native content must not re-derive identities.
        self.assertEqual(after_first, len(queries))

    def test_chunk_reload_with_changed_name_list_re_derives_the_mapping(self):
        first_tree = 'speedtree/02_malinovka/willow.spt'
        second_tree = 'speedtree/02_malinovka/aspen.spt'
        self.descriptors[first_tree] = {'type': self.TREE, 'health': 10}
        self.descriptors[second_tree] = {'type': self.TREE, 'health': 10}
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: self.TREE
        area = self._area()

        first = destructibles_sensor._chunk_item_names_1513(
            bigworld, area, 1, 22, 1, (first_tree,))
        destructibles_sensor._invalidate_chunk_native_names_1513(22)
        second = destructibles_sensor._chunk_item_names_1513(
            bigworld, area, 1, 22, 1, (second_tree,))

        self.assertEqual({0: first_tree}, first[0])
        self.assertEqual({0: second_tree}, second[0])

    def test_chunk_cache_stays_bounded(self):
        tree = 'speedtree/06_ensk/poplar.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: self.TREE
        area = self._area()
        limit = destructibles_sensor._ITEM_NAME_CHUNK_CACHE_LIMIT

        for chunk_id in range(limit * 2 + 3):
            destructibles_sensor._chunk_item_names_1513(
                bigworld, area, 1, chunk_id, 1, (tree,))

        self.assertLessEqual(
            len(destructibles_sensor.g_offh_destr_item_names), limit)

    def test_abandoned_incomplete_cache_does_not_starve_new_chunk(self):
        tree = 'speedtree/06_ensk/poplar.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        budget = destructibles_sensor._ITEM_NAME_QUERY_BUDGET
        native_count = budget + 1
        names = (tree,) * native_count
        queries = []
        tick = [0.0]
        bigworld = types.ModuleType('BigWorld')
        bigworld.time = lambda: tick[0]
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: queries.append(args) or self.TREE)
        area = self._area()
        limit = destructibles_sensor._ITEM_NAME_CHUNK_CACHE_LIMIT

        for chunk_id in range(limit):
            if chunk_id:
                # One grace tick preserves a still-active focus; the following
                # tick proves the old partial job was abandoned and transfers it.
                tick[0] += 1.0
                before = len(queries)
                waiting = destructibles_sensor._chunk_item_names_1513(
                    bigworld, area, 1, chunk_id, native_count, names)
                self.assertEqual('pending_alignment', waiting[1])
                self.assertEqual(before, len(queries))
                tick[0] += 1.0
            before = len(queries)
            pending = destructibles_sensor._chunk_item_names_1513(
                bigworld, area, 1, chunk_id, native_count, names)
            self.assertEqual('pending_alignment', pending[1])
            self.assertEqual(budget, len(queries) - before)

        self.assertEqual(limit,
                         len(destructibles_sensor.g_offh_destr_item_names))
        active_chunk = limit
        tick[0] += 1.0
        before = len(queries)
        waiting = destructibles_sensor._chunk_item_names_1513(
            bigworld, area, 1, active_chunk, native_count, names)
        self.assertEqual('pending_alignment', waiting[1])
        self.assertEqual(before, len(queries))
        tick[0] += 1.0
        pending = destructibles_sensor._chunk_item_names_1513(
            bigworld, area, 1, active_chunk, native_count, names)
        self.assertEqual('pending_alignment', pending[1])
        tick[0] += 1.0
        completed = destructibles_sensor._chunk_item_names_1513(
            bigworld, area, 1, active_chunk, native_count, names)

        self.assertEqual('exact', completed[1])
        self.assertEqual(native_count, len(completed[0]))
        self.assertIn(
            (1, active_chunk), destructibles_sensor.g_offh_destr_item_names)
        self.assertLessEqual(
            len(destructibles_sensor.g_offh_destr_item_names), limit)

    def test_more_than_cache_limit_active_chunks_eventually_complete(self):
        tree = 'speedtree/06_ensk/poplar.spt'
        self.descriptors[tree] = {'type': self.TREE, 'health': 10}
        budget = destructibles_sensor._ITEM_NAME_QUERY_BUDGET
        native_count = budget + 1
        names = (tree,) * native_count
        queries = []
        tick = [0.0]
        bigworld = types.ModuleType('BigWorld')
        bigworld.time = lambda: tick[0]
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: queries.append(args) or self.TREE)
        area = self._area()
        limit = destructibles_sensor._ITEM_NAME_CHUNK_CACHE_LIMIT
        pending = set(range(limit + 1))

        for cycle in range((limit + 1) * 4):
            tick[0] = float(cycle)
            before = len(queries)
            ordered = sorted(pending)
            if ordered:
                offset = cycle % len(ordered)
                ordered = ordered[offset:] + ordered[:offset]
            completed = set()
            for chunk_id in ordered:
                result = destructibles_sensor._chunk_item_names_1513(
                    bigworld, area, 1, chunk_id, native_count, names)
                if result[1] == 'exact':
                    completed.add(chunk_id)
                else:
                    self.assertEqual('pending_alignment', result[1])
            self.assertLessEqual(len(queries) - before, budget)
            pending.difference_update(completed)
            if not pending:
                break

        self.assertEqual(set(), pending)
        self.assertLessEqual(
            len(destructibles_sensor.g_offh_destr_item_names), limit)
        self.assertNotIn(
            'g_offh_destr_isolated_chunks', destructibles_sensor.__dict__)

    def test_native_name_list_snapshot_is_shared_until_invalidation(self):
        query = mock.Mock(return_value=('tree',))
        bigworld = types.SimpleNamespace(
            wg_getChunkDestrFilenames=query)

        first = destructibles_sensor._chunk_native_name_list_1513(
            bigworld, 1, 22, 1)
        second = destructibles_sensor._chunk_native_name_list_1513(
            bigworld, 1, 22, 1)
        destructibles_sensor._invalidate_chunk_native_names_1513(22)
        third = destructibles_sensor._chunk_native_name_list_1513(
            bigworld, 1, 22, 1)

        self.assertEqual((('tree',), 'ready'), first)
        self.assertEqual(first, second)
        self.assertEqual(first, third)
        self.assertEqual(2, query.call_count)

    def test_native_name_snapshot_survives_mutation_until_chunk_drop(self):
        tree = 'speedtree/02_malinovka/birchfall.spt'
        query = mock.Mock(side_effect=((tree, tree), (tree,)))
        bigworld = types.SimpleNamespace(
            wg_getChunkDestrFilenames=query)
        area = types.ModuleType('AreaDestructibles')
        area.DESTRUCTIBLE_HIDING_DELAY = 0.2

        first = destructibles_sensor._chunk_native_name_list_1513(
            bigworld, 1, 22, 2)
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertTrue(destructibles_sensor.note_destroyed(
                'fragile', 22, 0, None, 1.0))
        after_mutation = destructibles_sensor._chunk_native_name_list_1513(
            bigworld, 1, 22, 2)
        destructibles_sensor._drop_streamed_chunk_registry_1513(
            {'chunks': {22: {}}}, 22)
        after_drop = destructibles_sensor._chunk_native_name_list_1513(
            bigworld, 1, 22, 2)

        self.assertEqual(((tree, tree), 'ready'), first)
        self.assertEqual(first, after_mutation)
        self.assertEqual(((tree,), 'ready'), after_drop)
        self.assertEqual(2, query.call_count)


class SightCollisionFilterTests(unittest.TestCase):
    """A spotting ray must stop treating a broken skin as cover."""

    def setUp(self):
        destructibles_authority.reset(1)
        self.addCleanup(destructibles_authority.reset)
        # Only an available index hides a skin; an earlier case may have
        # disabled it.
        native_destructibles.reset()
        self.addCleanup(native_destructibles.reset)
        # The callback reads the speculative ledger when it runs, not when it
        # is built, so these globals have to outlive the build.
        globals_dict = destructibles_sensor.__dict__
        previous = dict(
            (name, globals_dict.get(name)) for name in
            ('g_offh_destr_speculative', 'g_offh_destr_broken_cache'))

        def restore():
            for name, value in previous.items():
                if value is None:
                    globals_dict.pop(name, None)
                else:
                    globals_dict[name] = value

        self.addCleanup(restore)
        globals_dict['g_offh_destr_speculative'] = set()
        globals_dict['g_offh_destr_broken_cache'] = {}

    def _filter(self, speculative=()):
        destructibles_sensor.__dict__[
            'g_offh_destr_speculative'] = set(speculative)
        with mock.patch.object(
                destructibles_sensor, '_destructible_catalog', {}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=destructibles_authority), \
                mock.patch.object(
                    destructibles_sensor,
                    '_accepted_tree_collision_keys_1513',
                    return_value=frozenset()):
            return destructibles_sensor.sight_collision_filter()

    def test_no_accepted_item_needs_no_filter(self):
        self.assertIsNone(self._filter())

    def test_an_accepted_item_stops_blocking_but_its_neighbour_does_not(self):
        destructibles_authority._chunk(7)['keys'].add((3, None))

        reject = self._filter()

        self.assertTrue(callable(reject))
        # wg_collideSegment reports (matKind, ?, itemIndex, chunkID).
        self.assertFalse(reject(2, None, 3, 7))
        self.assertTrue(reject(2, None, 4, 7))
        self.assertTrue(reject(2, None, 3, 8))

    def test_a_locally_predicted_break_yields_before_the_canonical_event(self):
        reject = self._filter(speculative=[(7, 3, 2)])

        self.assertTrue(callable(reject))
        self.assertFalse(reject(2, None, 3, 7))
        self.assertTrue(reject(2, None, 4, 7))


if __name__ == '__main__':
    unittest.main()
