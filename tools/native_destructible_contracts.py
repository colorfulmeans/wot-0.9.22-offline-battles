"""Destructible sensor contracts against the shipping extension (Python 2.7).

The sensor no longer keeps a Python implementation of the destructible index
or box geometry. These cases keep their original arrangement, inputs and
expected outcomes and now get every index and geometry answer from the
shipping native extension. tools/check_native_destructibles.py runs them.
"""
from __future__ import division, print_function
import json
import math
import os
import sys
import types

from native_contract_compat import ContractCase, Path, SimpleNamespace, mock

ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_bigworld_stub = types.ModuleType('BigWorld')
_math_stub = types.ModuleType('Math')
_math_stub.Vector3 = lambda value: value
with mock.patch.dict(
        sys.modules, {'BigWorld': _bigworld_stub, 'Math': _math_stub}):
    from gui.mods.offline_lan_0922 import destructibles_authority

from gui.mods.offline_lan_0922 import destructibles_compat
from gui.mods.offline_lan_0922 import destructibles_sensor
from gui.mods.offline_lan_0922 import native_destructibles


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
    area.g_destructiblesAnimator = SimpleNamespace(
        _DestructiblesAnimator__bodies=[],
        _DestructiblesAnimator__isUpdating=False,
        _DestructiblesAnimator__updateCallbackID=None,
        _DestructiblesAnimator__startUpdate=lambda: None)
    area.g_cache = SimpleNamespace(
        getDescByFilename=lambda filename: (
            {'type': 1, 'health': 10} if filename == 'tree' else None))
    area.encodeFragile = lambda item, shot: (int(item) << 8) | int(bool(shot))
    area.encodeFallenTree = lambda *args: ('tree',) + args
    area.encodeFallenColumn = lambda *args: ('column',) + args
    area.encodeDestructibleModule = lambda *args: ('module',) + args
    bigworld = SimpleNamespace(
        createEntity=lambda *unused: 900,
        wg_getChunkDestrFilenames=lambda unused_space, chunk: (
            ('tree',) * manager._DestructiblesManager__loadedChunkIDs.get(
                int(chunk), 0)),
        wg_getDestructibleEffectCategory=lambda *unused: 1,
        wg_getDestructibleMatrix=lambda *unused: _ItemMatrix(),
        wg_getDestructibleFallPitchConstr=lambda *unused: (None, 0))
    math_module = SimpleNamespace(Vector3=_Vector,
                                        Matrix=lambda value: value)
    destructibles_authority.BigWorld = bigworld
    destructibles_authority.Math = math_module
    destructibles_authority.reset()
    return area


class _DeclaredChunkBackend(object):
    """The shipping extension, except the chunk map each case declares.

    A case declares its one streamed chunk with a constant
    AreaDestructibles.chunkIDFromPosition. The chunk neighbourhood (query 7)
    and the swept-hull chunk plan answer that chunk as a fixed answer; every
    other operation reaches the extension.
    """

    def __init__(self, backend):
        self._backend = backend

    def __getattr__(self, name):
        return getattr(self._backend, name)

    def destr_query(self, handle, opcode, payload):
        if opcode != 7:
            return self._backend.destr_query(handle, opcode, payload)
        area = sys.modules['AreaDestructibles']
        chunk = area.chunkIDFromPosition(_Vector(*payload[0]))
        return chunk, chunk, ((chunk, 0.0, 0.0),) if payload[4] else ()

    def destr_required_chunks(self, sweep_boxes, tuning):
        if not sweep_boxes:
            return self._backend.destr_required_chunks(sweep_boxes, tuning)
        area = sys.modules['AreaDestructibles']
        chunk = area.chunkIDFromPosition(_Vector(*sweep_boxes[0][0]))
        return (1, ()) if chunk is None else (0, (int(chunk),))


class DestructibleContractCases(ContractCase):

    def setUp(self):
        # One persistent native index serves every query of a case; a case
        # never sees another case's mirror.
        native_destructibles.reset()
        from gui.mods.offline_lan_0922 import native_math
        backend = native_math._backend
        native_math._backend = _DeclaredChunkBackend(backend)
        self.addCleanup(setattr, native_math, '_backend', backend)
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
        native_destructibles.reset()

    def test_untypeable_native_name_isolates_the_chunk(self):
        # A name the client cannot type cannot be assigned to any item: the
        # compacted list only says the chunk contains it.  The unknown owner
        # makes the whole compacted alignment unsafe, so no slot is admitted.
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 2)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda unused: None)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = (
            lambda *unused: ('missing-tree',))
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 1
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: _ItemMatrix()
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)

        self.assertNotIn(
            'g_offh_destr_isolated_slots', destructibles_sensor.__dict__)
        self.assertEqual(
            {22}, destructibles_sensor.g_offh_destr_isolated_chunks)
        self.assertEqual(
            {'name_alignment'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)

    def test_unbaked_slot_matrix_exception_is_contained_to_that_slot(self):
        tree = 'speedtree/test/oak.spt'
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
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 1, 'health': 10} if value == tree else None))
        category = mock.Mock(return_value=1)
        matrix_query = mock.Mock(side_effect=RuntimeError('matrix unavailable'))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (tree,)
        bigworld.wg_getDestructibleEffectCategory = category
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = matrix_query
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    side_effect=AssertionError(
                        'isolated matrix slot reached native destruction')), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)

        category.assert_called_once_with(1, 22, 0, -1)
        matrix_query.assert_called_once_with(1, 22, 0)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'native_matrix_query'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual(
            0, destructibles_sensor.g_offh_tree_state['chunks'][22]['count'])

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
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 1, 'health': 10, 'mass': 20}
                if value == tree else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = mock.Mock(return_value=(tree,))
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=1)
        bigworld.wg_getChunkMatrix = mock.Mock(return_value=
            SimpleNamespace(translation=_Vector()))
        bigworld.wg_getDestructibleMatrix = mock.Mock(return_value=
            _ItemMatrix(_Vector(50.0, 0.0, 50.0)))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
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

    def test_mode_excluded_tree_never_reaches_native_descriptor_or_registry(self):
        area, bigworld, math_module, vehicle, tree, unused = (
            self._authored_tree_identity_fixture())
        # The compiled slot still exists, but its scene tree does not.
        catalog = destructibles_sensor._destructible_catalog
        catalog['tree_instances'].pop((22, 1))
        catalog['excluded_instances'].add((22, 1))
        category = bigworld.wg_getDestructibleEffectCategory.side_effect
        matrix = bigworld.wg_getDestructibleMatrix.side_effect
        def category_guard(space, chunk, item, module):
            self.assertNotEqual(1, item, 'queried mode-excluded native slot')
            return category(space, chunk, item, module)
        def matrix_guard(space, chunk, item):
            self.assertNotEqual(1, item, 'queried nonexistent scene tree')
            return matrix(space, chunk, item)
        bigworld.wg_getDestructibleEffectCategory.side_effect = category_guard
        bigworld.wg_getDestructibleMatrix.side_effect = matrix_guard
        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area, 'BigWorld': bigworld,
                'Math': math_module}):
            self.assertEqual(('invalid', None),
                destructibles_compat.inspect_destructible_desc(area.g_cache, 1, 22, 1))
            self.assertEqual('ready', destructibles_sensor.prewarm_tree_registry(
                1, _Vector(), 0.0, vehicle, 1.0)['status'])
            self.assertEqual(('resolved', {'type': 1, 'health': 10, 'mass': 20}),
                destructibles_compat.inspect_destructible_desc(area.g_cache, 1, 22, 0))
        self.assertFalse(getattr(destructibles_sensor, 'g_offh_destr_isolated_slots', ()))

    def test_authored_tree_names_recover_compaction_without_blocking_fence(self):
        area, bigworld, math_module, vehicle, tree, unused = (
            self._authored_tree_identity_fixture())
        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area, 'BigWorld': bigworld,
                'Math': math_module}):
            result = destructibles_sensor.prewarm_tree_registry(
                1, _Vector(), 0.0, vehicle, 1.0)
            fence = destructibles_sensor._stream_baked_shot_instance_1513(
                1, (22, 2))
            second_tree = destructibles_compat.inspect_destructible_desc(
                area.g_cache, 1, 22, 1)
        self.assertEqual('ready', result['status'])
        self.assertEqual('fragile', fence['kind'])
        self.assertEqual('resolved', second_tree[0])
        self.assertFalse(getattr(
            destructibles_sensor, 'g_offh_destr_isolated_chunks', ()))
        self.assertFalse(getattr(
            destructibles_sensor, 'g_offh_destr_isolated_slots', ()))
        bigworld.wg_getDestructibleFilename.assert_not_called()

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
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 1, 'health': 10, 'mass': 20}
                if value in names else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.time = lambda: 1.0
        bigworld.wg_getChunkDestrFilenames = mock.Mock(return_value=names)
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=1)
        bigworld.wg_getChunkMatrix = mock.Mock(return_value=
            SimpleNamespace(translation=_Vector()))
        matrices = tuple(_ItemMatrix(position) for position in positions)
        bigworld.wg_getDestructibleMatrix = mock.Mock(
            side_effect=lambda unused_space, unused_chunk, index:
            matrices[index])
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=bbox or (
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

        authority = SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: (
                (int(chunk), int(item), mat) in destroyed),
            destroy_tree=destroy_tree,
            destroy_validated_tree=destroy_tree)
        destructibles_sensor.xrange = range
        return (manager, area, bigworld, math_module, descriptor,
                authority, destroyed, destroy_calls)

    def test_tree_prewarm_registers_without_destroy_or_publish(self):
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture((_Vector(0.0, 0.0, 0.0),)))
        events = []
        destructibles_sensor.set_event_sink(
            lambda event: events.append(event) or True)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()), \
                mock.patch.object(destructibles_sensor, '_vehicle_hull_bbox',
                    side_effect=AssertionError('registration has no hull query')), \
                mock.patch.object(destructibles_sensor, '_vehicle_swept_box',
                    side_effect=AssertionError('registration has no contact sweep')):
            detail = destructibles_sensor.prewarm_tree_registry(
                1, _Vector(), 0.0, descriptor, 1.0)

        self.assertEqual('ready', detail['status'])
        self.assertEqual((22,), detail['ready_chunks'])
        self.assertEqual([], destroy_calls)
        self.assertEqual([], events)
        self.assertEqual(
            1, destructibles_sensor.g_offh_tree_state['chunks'][22]['count'])

    def test_tree_prewarm_binds_stale_manager_before_countdown_retries(self):
        (manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture((_Vector(0.0, 0.0, 0.0),)))
        manager.space_id = 7
        start_calls = []

        def start_space(space_id):
            start_calls.append(space_id)
            manager.space_id = space_id
            # Stock startSpace() clears counts from the released space.  The
            # engine supplies fresh current-space counts on later stream ticks.
            manager._DestructiblesManager__loadedChunkIDs.clear()

        manager.startSpace = start_space
        events = []
        destructibles_sensor.set_event_sink(
            lambda event: events.append(event) or True)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            first = destructibles_sensor.prewarm_tree_registry(
                1, _Vector(), 0.0, descriptor, 1.0)
            manager.onChunkLoad(22, 1)
            second = destructibles_sensor.prewarm_tree_registry(
                1, _Vector(), 0.0, descriptor, 1.1)

        self.assertEqual([1], start_calls)
        self.assertEqual('pending', first['status'])
        self.assertEqual('ready', second['status'])
        self.assertEqual([], destroy_calls)
        self.assertEqual([], events)
        self.assertEqual(
            1, destructibles_sensor.g_offh_tree_state['chunks'][22]['count'])

    def test_tree_motion_runs_one_neighbourhood_prewarm_per_sweep(self):
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, unused_calls) = (
            self._tree_motion_fixture(()))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    destructibles_sensor, 'prewarm_tree_registry',
                    wraps=destructibles_sensor.prewarm_tree_registry) as prewarm:
            detail = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), 0.0, _Vector(0.0, 0.0, 40.0), 0.0,
                10.0, descriptor, 1.0, dt=0.1)

        self.assertEqual('clear', detail['status'])
        self.assertEqual(1, prewarm.call_count)

    def test_tree_motion_sweep_finds_midpath_and_lateral_contacts(self):
        positions = (_Vector(0.0, 0.0, 5.0),
                     _Vector(5.0, 0.0, 0.0))
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, unused_calls) = (
            self._tree_motion_fixture(positions))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            midpath = destructibles_sensor._tree_motion_proposal(
                1, _Vector(0.0, 0.0, 0.0), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, descriptor, 1.0)
            lateral = destructibles_sensor._tree_motion_proposal(
                1, _Vector(0.0, 0.0, 0.0), 0.0,
                _Vector(10.0, 0.0, 0.0), 0.0, 6.0, descriptor, 1.0)

        self.assertEqual({(22, 0, None)}, set(midpath['token']))
        self.assertEqual({(22, 1, None)}, set(lateral['token']))
        for detail in (midpath, lateral):
            self.assertEqual('crushed', detail['status'])
            self.assertFalse(detail['accepted_now'])
            self.assertEqual('tree', detail['kinds'])
            self.assertTrue(detail['requires_commit'])

    def test_tree_motion_sweep_finds_turning_contact_between_endpoints(self):
        tree = _Vector(3.55, 0.0, 2.15)
        bbox = ((-1.0, -1.0, -4.0), (1.0, 1.0, 4.0), None)
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, unused_calls) = (
            self._tree_motion_fixture((tree,), bbox=bbox))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            detail = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), 0.0, _Vector(), math.pi / 2.0,
                0.0, descriptor, 1.0)

        self.assertEqual('crushed', detail['status'])
        self.assertEqual(((22, 0, None),), detail['token'])

    def test_tree_motion_sweep_does_not_reach_beyond_endpoint(self):
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, unused_calls) = (
            self._tree_motion_fixture((_Vector(0.0, 0.0, 11.75),)))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            detail = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), 0.0, _Vector(0.0, 0.0, 10.0), 0.0,
                6.0, descriptor, 1.0)

        self.assertEqual({
            'status': 'clear', 'token': None, 'accepted_now': False,
            'kinds': 'tree', 'requires_commit': False,
        }, detail)

    def test_tree_motion_sweep_uses_short_yaw_path_across_wrap(self):
        bbox = ((-1.0, -1.0, -4.0), (1.0, 1.0, 4.0), None)
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, unused_calls) = (
            self._tree_motion_fixture(
                (_Vector(3.55, 0.0, 2.15),), bbox=bbox))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            detail = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), math.radians(179.0), _Vector(),
                math.radians(-179.0), 0.0, descriptor, 1.0)

        self.assertEqual('clear', detail['status'])
        self.assertIsNone(detail['token'])

    def test_tree_commit_applies_only_requested_subset_and_rejects_foreign(self):
        positions = (_Vector(0.0, 0.0, 4.0),
                     _Vector(0.0, 0.0, 6.0))
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture(positions))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            invalid = destructibles_sensor.commit_local_tree_prediction(
                1, ((22, 99, None),), _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, descriptor, 1.0)
            material = destructibles_sensor.commit_local_tree_prediction(
                1, ((22, 0, 73),), _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, descriptor, 1.0)
            committed = destructibles_sensor.commit_local_tree_prediction(
                1, ((22, 0, None),), _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, descriptor, 1.0)

        self.assertEqual('hard', invalid['status'])
        self.assertEqual('hard', material['status'])
        self.assertEqual('crushed', committed['status'])
        self.assertEqual(((22, 0, None),), committed['token'])
        self.assertTrue(committed['accepted_now'])
        self.assertEqual([0], [call[2] for call in destroy_calls])

    def test_local_tree_commit_keeps_names_for_next_tree_in_same_chunk(self):
        positions = (_Vector(0.0, 0.0, 4.0),
                     _Vector(0.0, 0.0, 12.0))
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, destroyed, unused_destroy_calls) = (
            self._tree_motion_fixture(positions))
        full_names = ('speedtree/test/motion-0.spt',
                      'speedtree/test/motion-1.spt')

        # #1513 omits the destroyed first item from later chunk-name reads,
        # while the surviving tree keeps native item index 1.
        bigworld.wg_getChunkDestrFilenames.side_effect = (
            lambda unused_space, unused_chunk:
            (full_names[1],) if destroyed else full_names)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            prewarmed = destructibles_sensor.prewarm_tree_registry(
                1, _Vector(), 0.0, descriptor, 1.0)
            first = destructibles_sensor.commit_local_tree_prediction(
                1, ((22, 0, None),), _Vector(), 0.0,
                _Vector(0.0, 0.0, 6.0), 0.0, 6.0,
                descriptor, 1.0, publish=False)
            destructibles_compat.reset_safe_descriptor_cache(1)
            status, second_desc = (
                destructibles_compat.inspect_destructible_desc(
                    area.g_cache, 1, 22, 1))

        self.assertEqual('ready', prewarmed['status'])
        self.assertEqual('crushed', first['status'])
        self.assertEqual('resolved', status)
        self.assertEqual(area.DESTR_TYPE_TREE, second_desc['type'])
        self.assertEqual(1, bigworld.wg_getChunkDestrFilenames.call_count)

    def test_local_tree_commit_does_not_publish_and_worker_commit_does(self):
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture((_Vector(0.0, 0.0, 5.0),)))
        token = ((22, 0, None),)
        events = []
        destructibles_sensor.set_event_sink(
            lambda event: events.append(event) or True)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            local = destructibles_sensor.commit_local_tree_prediction(
                1, token, _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, descriptor, 1.0,
                publish=False)
            settled = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), 0.0, _Vector(0.0, 0.0, 10.0), 0.0,
                6.0, descriptor, 1.0)
            worker = destructibles_sensor.commit_tree_contacts(
                1, token, _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, descriptor, 1.0,
                publish=True)
            duplicate = destructibles_sensor.commit_tree_contacts(
                1, token, _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, descriptor, 1.0,
                publish=True)

        self.assertEqual('crushed', local['status'])
        self.assertEqual('crushed', settled['status'])
        self.assertEqual(token, settled['token'])
        self.assertFalse(settled['requires_commit'])
        self.assertEqual('crushed', worker['status'])
        self.assertEqual('crushed', duplicate['status'])
        self.assertEqual(1, len(destroy_calls))
        self.assertEqual(1, len(events))
        self.assertEqual('tree', events[0]['destructible_kind'])

    def test_tree_publish_failure_retries_without_second_native_destroy(self):
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture((_Vector(0.0, 0.0, 5.0),)))
        token = ((22, 0, None),)
        attempts = []

        def event_sink(event):
            attempts.append(event)
            return len(attempts) > 1

        destructibles_sensor.set_event_sink(event_sink)
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            first = destructibles_sensor.commit_tree_contacts(
                1, token, _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, descriptor, 1.0)
            second = destructibles_sensor.commit_tree_contacts(
                1, token, _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, descriptor, 1.0)
            third = destructibles_sensor.commit_tree_contacts(
                1, token, _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0, descriptor, 1.0)

        self.assertEqual('pending', first['status'])
        self.assertIsNone(first['token'])
        self.assertEqual('crushed', second['status'])
        self.assertEqual(token, second['token'])
        self.assertEqual('crushed', third['status'])
        self.assertEqual(1, len(destroy_calls))
        self.assertEqual(2, len(attempts))
        state = destructibles_sensor.g_offh_tree_state
        self.assertEqual(set(), set(state['publish_pending']))
        self.assertEqual({(22, 0)}, state['canonical_published'])

    def test_tree_motion_pending_registry_does_not_mutate(self):
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture(
                (_Vector(0.0, 0.0, 5.0),), streamed=False))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            detail = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), 0.0, _Vector(0.0, 0.0, 10.0), 0.0,
                6.0, descriptor, 1.0)

        self.assertEqual({
            'status': 'pending', 'token': None, 'accepted_now': False,
            'kinds': 'tree', 'requires_commit': False,
        }, detail)
        self.assertEqual([], destroy_calls)

    def test_tree_motion_contains_bad_slot_without_hiding_valid_sibling(self):
        positions = (_Vector(40.0, 0.0, 40.0),
                     _Vector(0.0, 0.0, 5.0))
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture(positions))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor.prewarm_tree_registry(
                1, _Vector(), 0.0, descriptor, 1.0)
            destructibles_sensor.isolate_destructible_1513(
                'name_descriptor', 22, 0, 'position-proven bad sibling')
            sibling = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), 0.0, _Vector(0.0, 0.0, 10.0), 0.0,
                6.0, descriptor, 1.0)
            destructibles_sensor.isolate_destructible_1513(
                'name_alignment', 22, detail='compacted ambiguity')
            ambiguous = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), 0.0, _Vector(0.0, 0.0, 10.0), 0.0,
                6.0, descriptor, 1.0)
            invalid_commit = (
                destructibles_sensor.commit_local_tree_prediction(
                    1, ((22, 1, None),), _Vector(), 0.0,
                    _Vector(0.0, 0.0, 10.0), 0.0, 6.0,
                    descriptor, 1.0))

        self.assertEqual('crushed', sibling['status'])
        self.assertEqual(((22, 1, None),), sibling['token'])
        # A terminal compacted-list quarantine is not retryable and does not
        # prove that any particular tree occupies this sweep.
        self.assertEqual('clear', ambiguous['status'])
        self.assertIsNone(ambiguous['token'])
        self.assertEqual('hard', invalid_commit['status'])
        self.assertEqual([], destroy_calls)

    def test_tree_motion_contains_exact_isolated_hit_without_sibling_collateral(self):
        positions = (_Vector(0.0, 0.0, 5.0),
                     _Vector(0.0, 0.0, 9.0))
        (unused_manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture(positions))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor.prewarm_tree_registry(
                1, _Vector(), 0.0, descriptor, 1.0)
            destructibles_sensor.isolate_destructible_1513(
                'tree_descriptor', 22, 0, 'exact isolated contact')
            isolated_only = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), 0.0, _Vector(0.0, 0.0, 6.0), 0.0,
                6.0, descriptor, 1.0)
            with_sibling = destructibles_sensor._tree_motion_proposal(
                1, _Vector(), 0.0, _Vector(0.0, 0.0, 10.0), 0.0,
                6.0, descriptor, 1.0)
            committed = destructibles_sensor.commit_local_tree_prediction(
                1, with_sibling['token'], _Vector(), 0.0,
                _Vector(0.0, 0.0, 10.0), 0.0, 6.0,
                descriptor, 1.0)

        self.assertEqual('hard', isolated_only['status'])
        self.assertIsNone(isolated_only['token'])
        self.assertEqual('crushed', with_sibling['status'])
        self.assertEqual(((22, 1, None),), with_sibling['token'])
        self.assertEqual('crushed', committed['status'])
        self.assertEqual(with_sibling['token'], committed['token'])
        self.assertEqual([1], [call[2] for call in destroy_calls])

    def test_tree_motion_commits_ready_tree_beside_pending_chunk(self):
        (manager, area, bigworld, math_module, descriptor,
         authority, unused_destroyed, destroy_calls) = (
            self._tree_motion_fixture((_Vector(99.0, 0.0, 0.0),)))
        # The end hull overlaps chunk 23, whose stream/name registry is not
        # ready.  Chunk 22 nevertheless owns a complete exact tree identity.
        area.chunkIDFromPosition = lambda point: (
            22 if float(point.x) < 100.0 else 23)
        self.assertNotIn(
            23, manager._DestructiblesManager__loadedChunkIDs)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            proposal = destructibles_sensor._tree_motion_proposal(
                1, _Vector(96.0, 0.0, 0.0), 0.0,
                _Vector(99.0, 0.0, 0.0), 0.0, 6.0,
                descriptor, 1.0)
            committed = destructibles_sensor.commit_local_tree_prediction(
                1, proposal['token'], _Vector(96.0, 0.0, 0.0), 0.0,
                _Vector(99.0, 0.0, 0.0), 0.0, 6.0,
                descriptor, 1.0)
            destructibles_sensor.isolate_destructible_1513(
                'tree_descriptor', 22, 0, 'exact boundary conflict')
            isolated = destructibles_sensor._tree_motion_proposal(
                1, _Vector(96.0, 0.0, 0.0), 0.0,
                _Vector(99.0, 0.0, 0.0), 0.0, 6.0,
                descriptor, 1.0)

        self.assertEqual('crushed', proposal['status'])
        self.assertEqual(((22, 0, None),), proposal['token'])
        self.assertEqual('crushed', committed['status'])
        self.assertEqual(proposal['token'], committed['token'])
        self.assertEqual('hard', isolated['status'])
        self.assertIsNone(isolated['token'])
        self.assertEqual([0], [call[2] for call in destroy_calls])

    def test_scanner_chunk_matrix_exception_is_chunk_local(self):
        area, bigworld, math_module, descriptor = (
            self._scanner_tree_fixture())
        bigworld.wg_getChunkMatrix.side_effect = RuntimeError(
            'chunk matrix unavailable')

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    side_effect=AssertionError(
                        'chunk-matrix failure reached native destruction')), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)

        bigworld.wg_getChunkMatrix.assert_called_once_with(1, 22)
        bigworld.wg_getDestructibleMatrix.assert_not_called()
        self.assertEqual(
            {22}, destructibles_sensor.g_offh_destr_isolated_chunks)
        self.assertEqual(
            {'native_chunk_matrix'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)

    def test_uncataloged_tree_transform_exception_is_slot_local(self):
        area, bigworld, math_module, descriptor = (
            self._scanner_tree_fixture())
        # The raw named tree is legal without a catalog.  Failure to obtain its
        # local translation still belongs to this slot, not the whole callback.
        bigworld.wg_getDestructibleMatrix.return_value = (
            SimpleNamespace(translation=None))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    side_effect=AssertionError(
                        'bad tree transform reached native destruction')), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)

        bigworld.wg_getDestructibleMatrix.assert_called_once_with(1, 22, 0)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'native_matrix_transform'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual(
            0, destructibles_sensor.g_offh_tree_state['chunks'][22]['count'])

    def test_malformed_native_name_entry_isolates_the_chunk(self):
        # The engine's own name loop always appends a Python string.  An empty
        # string is legal, but a non-string is a chunk-level ABI violation.
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 2)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda unused: {'type': 1, 'health': 10})
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = (
            lambda *unused: ('missing-tree', None))
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 1
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: _ItemMatrix()
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)

        self.assertEqual(
            {22}, destructibles_sensor.g_offh_destr_isolated_chunks)
        self.assertEqual(
            {'filename_payload'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)

    def test_failed_destruction_publication_does_not_block_unrelated_hull(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture()
        sink = mock.Mock(return_value=False)
        destructibles_sensor.set_event_sink(sink)
        self.assertFalse(destructibles_sensor._publish_catalog_once_1513(
            'fragile', 22, 37, _Vector(), 0.25, 6.0))
        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache,
                }), mock.patch.object(destructibles_sensor,
                    '_get_destr_authority', return_value=authority):
            result = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(100, 0, 100), 0.0, 20.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=20.0)
        self.assertEqual('clear', result['status'])
        self.assertIsNone(result['token'])
        self.assertFalse(result['requires_commit'])
        self.assertIn((22, 37, None),
            destructibles_sensor.g_offh_destr_catalog_publish_pending)
        self.assertEqual(2, sink.call_count)
        authority.destroy_fragile.assert_not_called()

    def test_accepted_catalog_shot_second_descriptor_failure_is_terminal(self):
        destructibles_sensor.xrange = range
        filename = 'content/Environment/catalog_fragile.model'
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-1.0, -1.0, 4.0, 1.0, 2.0, 6.0, None]],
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
        destructibles_sensor.g_offh_destr_instances = {(22, 37): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 37), instance)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = lambda *unused: None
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
            if len(lookups) == 1:
                return descriptor
            raise RuntimeError('post-accept catalog descriptor unavailable')

        area.g_cache = SimpleNamespace(getDescByFilename=lookup)
        destroyed = []
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *args: destroyed.append(args) or True)
        events = []
        destructibles_sensor.set_event_sink(
            lambda event: events.append(event) or True)
        shot = SimpleNamespace(shell=SimpleNamespace(
            kind='ARMOR_PIERCING'))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            result = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0.0, 0.0, 20.0),
                _Vector(0.0, 0.0, 1.0), shot)

        self.assertEqual(2, len(lookups))
        self.assertEqual(1, len(destroyed))
        self.assertEqual(1, len(events))
        self.assertEqual(result['world_distance'], result['stop_distance'])
        self.assertTrue(result['stopped_by_destructible'])
        self.assertIn(
            (22, 37), destructibles_sensor.g_offh_destr_isolated_slots)

    def test_steppes_mixed_case_structure_uses_exact_descriptor_name(self):
        filename = (
            'content/Buildings/bld000_base/normal/lod0/'
            'bld000_base.model')
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'structure',
                'boxes': [[-0.085, -1.073, -1.562,
                           6.530, 6.680, 5.386, 73]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(), _Vector(), math_module)
        instance = {
            'filename': filename.lower(),
            'descriptor_filename': filename,
            'kind': 'structure', 'boxes': boxes, 'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(33147, 0): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (33147, 0), instance)

        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            unitVehicleMass=35000.0,
            getDescByFilename=lambda value: (
                {'type': 4, 'modules': {73: {'health': 15}}}
                if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = (
            lambda scale, health: int(scale * scale * health + 0.999999))
        descriptor = _Strict1513Component(
            physics={'weight': 21000.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        calls = []
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_module=lambda *args: calls.append(args) or True)
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertNotEqual('clear', destructibles_sensor._catalog_motion_blocked(
                1, _Vector(), 0.0, 4.783, descriptor, 10.0)['status'])

        self.assertEqual(1, len(calls))
        self.assertEqual((1, 33147, 0, 73), calls[0][:4])

    def test_typed_material_miss_continues_after_exact_thick_obb_exit(self):
        destructibles_sensor.xrange = range
        filename = (
            'content/Buildings/bld000_base/normal/lod0/'
            'bld000_base.model')
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'structure',
                'boxes': [[-2.0, -1.0, 4.0, 2.0, 2.0, 8.0, 73]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        instance = {
            'filename': filename.lower(),
            'descriptor_filename': filename,
            'kind': 'structure',
            'boxes': destructibles_sensor._world_catalog_boxes(
                record, _ItemMatrix(), _Vector(), math_module),
            'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 1): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 1), instance)
        impact = _Vector(0.0, 0.5, 4.0)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = lambda *unused: (
            impact, _Vector(0.0, 0.0, -1.0))
        bigworld.wg_getMatInfoNearPoint = (
            lambda *unused: _mat_info_1513(False))
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 4, 'modules': {73: {'health': 15}}}
                if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))
        destroyed = set()
        authority = SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: (
                (chunk, item, mat) in destroyed),
            destroy_module=lambda space, chunk, item, mat, point, is_shot: (
                destroyed.add((chunk, item, mat)) or True))
        shot = SimpleNamespace(shell=SimpleNamespace(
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
                bigworld, 1, _Vector(), _Vector(0, 0, 10),
                _Vector(0, 0, 1), shot)

        self.assertEqual((22, 1, 73), next(iter(destroyed)))
        self.assertEqual(25.0, result['piercing_loss'])
        self.assertGreater(result['continue_from'], 8.0)
        self.assertLess(result['continue_from'], 8.2)

    def test_typed_dynamic_ambiguous_obb_stops_without_destroying(self):
        destructibles_sensor.xrange = range
        filenames = ('content/Environment/a.model',
                     'content/Environment/b.model')
        destructibles_sensor.set_catalog(_catalog({
            filenames[0]: {
                'kind': 'fragile',
                'boxes': [[-1.0, -1.0, 4.0, 1.0, 2.0, 6.0, None]],
            },
            filenames[1]: {
                'kind': 'fragile',
                'boxes': [[-1.0, -1.0, 4.0, 1.0, 2.0, 6.0, None]],
            },
        }))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        instances = {}
        for index, filename in enumerate(filenames):
            record = destructibles_sensor._destructible_catalog[
                'resources'][filename.lower()]
            instances[(22, index)] = {
                'filename': filename.lower(),
                'descriptor_filename': filename,
                'kind': 'fragile',
                'boxes': destructibles_sensor._world_catalog_boxes(
                    record, _ItemMatrix(), _Vector(), math_module),
                'item_scale': 1.0,
            }
        destructibles_sensor.g_offh_destr_instances = instances
        destructibles_sensor.g_offh_destr_contact_bins = {}
        for identity, instance in instances.items():
            destructibles_sensor._index_catalog_instance_1513(
                destructibles_sensor.g_offh_destr_contact_bins,
                identity, instance)
        bigworld = SimpleNamespace(
            wg_collideSegment=lambda *unused: None,
            time=lambda: 10.0)
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *unused: self.fail(
                'ambiguous OBB must not be destroyed'))
        shot = SimpleNamespace(shell=SimpleNamespace(
            kind='ARMOR_PIERCING'))

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            result = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0, 0, 10),
                _Vector(0, 0, 1), shot)

        self.assertIsNotNone(result['stop_distance'])
        self.assertLess(result['stop_distance'], 4.1)
        self.assertEqual(result['stop_distance'], result['world_distance'])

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
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 1, 'health': tree_health}
                if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))
        destructibles_sensor.set_event_sink(lambda unused: True)
        felled = []
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_tree=lambda *args: felled.append(args) or True)
        shot = SimpleNamespace(shell=SimpleNamespace(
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

    def test_catalog_obstacle_stops_before_native_trees_are_destroyed(self):
        destructibles_sensor.xrange = range
        fence_filename = 'content/Environment/fence.model'
        tree_filenames = (
            'speedtree/45_North_America/Maple.spt',
            'speedtree/45_North_America/Oak.spt')
        destructibles_sensor.set_catalog(_catalog({
            fence_filename: {
                'kind': 'fragile',
                'boxes': [[-0.5, -1.0, 4.0, 0.5, 2.0, 4.5, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][fence_filename.lower()]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        fence_instance = {
            'filename': fence_filename.lower(),
            'descriptor_filename': fence_filename,
            'kind': 'fragile',
            'boxes': destructibles_sensor._world_catalog_boxes(
                record, _ItemMatrix(), _Vector(), math_module),
            'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {
            (22, 10): fence_instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 10), fence_instance)

        tree_hits = (
            (_Vector(0.0, 0.0, 5.0), 1, tree_filenames[0]),
            (_Vector(0.0, 0.0, 6.0), 2, tree_filenames[1]))
        bigworld = types.ModuleType('BigWorld')

        def collide(unused_space, unused_start, unused_end, unused_mask,
                    collision_filter=None):
            for point, item_index, unused_filename in tree_hits:
                if (collision_filter is None or
                        collision_filter(71, 0, item_index, 22)):
                    return point, _Vector(0.0, 0.0, -1.0)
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
        bigworld.time = lambda: 10.0
        manager = _Manager()
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4

        def descriptor(filename):
            if filename in tree_filenames:
                return {'type': 1, 'health': 20}
            if filename == fence_filename:
                return {'type': 3, 'health': 30}
            return None

        area.g_cache = SimpleNamespace(getDescByFilename=descriptor)
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))
        tree_calls = []
        fence_calls = []
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_tree=lambda *args: tree_calls.append(args) or True,
            destroy_fragile=lambda *args: fence_calls.append(args) or True)
        destructibles_sensor.set_event_sink(lambda unused: True)
        shot = SimpleNamespace(shell=SimpleNamespace(
            kind='HOLLOW_CHARGE'))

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

        self.assertEqual([], tree_calls)
        self.assertEqual(1, len(fence_calls))
        self.assertAlmostEqual(4.0, result['stop_distance'])
        self.assertTrue(result['stopped_by_destructible'])

    def test_typed_native_falling_mailbox_keeps_obstacle_shell_rules(self):
        destructibles_sensor.xrange = range
        filename = (
            'content/Environment/envAM_008_PostBox/normal/lod0/'
            'envAM_008_PostBox_01.model')
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'falling',
                'boxes': [[-0.5, -1.0, 4.0, 0.5, 2.0, 6.0, None]],
            },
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
        point = _Vector(0.0, 0.0, 4.0)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = lambda *unused: (
            point, _Vector(0.0, 0.0, -1.0))
        bigworld.wg_getMatInfoNearPoint = lambda *unused: _mat_info_1513(
            True, point, _Vector(0, 1, 0), 72, filename, 22, 1)
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 2, 'health': 18} if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))
        destructibles_sensor.set_event_sink(lambda unused: True)

        for shell_kind, should_continue in (
                ('ARMOR_PIERCING', True), ('HOLLOW_CHARGE', False)):
            calls = []
            authority = SimpleNamespace(
                is_destroyed=lambda *unused: False,
                destroy_column=lambda *args: calls.append(args) or True)
            shot = SimpleNamespace(shell=SimpleNamespace(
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

            self.assertEqual(1, len(calls), shell_kind)
            self.assertEqual((1, 22, 1), calls[0][:3])
            if should_continue:
                self.assertIsNone(result['stop_distance'])
                self.assertGreater(result['continue_from'], 6.0)
                self.assertLess(result['continue_from'], 6.01)
                self.assertEqual(25.0, result['piercing_loss'])
            else:
                self.assertAlmostEqual(4.0, result['stop_distance'])
                self.assertIsNone(result['continue_from'])
                self.assertEqual(0.0, result['piercing_loss'])
                self.assertTrue(result['stopped_by_destructible'])
                self.assertEqual('shell_family', result['stop_reason'])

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
        area.g_cache = SimpleNamespace(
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

    def test_catalog_only_pole_continues_just_past_contact_without_penalty(self):
        for shell_kind in ('HIGH_EXPLOSIVE', 'HOLLOW_CHARGE'):
            filename, math_module, area, cache = self._falling_pole_shot_fixture(
                [[-0.5, -1.0, 4.0, 0.5, 2.0, 6.0, None]])
            bigworld = SimpleNamespace(time=lambda: 10.,
                wg_collideSegment=lambda *args: None)
            orders = []
            authority = SimpleNamespace(is_destroyed=lambda *args: False,
                destroy_column=lambda *args: orders.append(args) or True)
            destructibles_sensor.set_event_sink(lambda unused: True)
            shot = SimpleNamespace(shell=SimpleNamespace(kind=shell_kind))
            with mock.patch.dict(sys.modules, {
                    'BigWorld': bigworld, 'AreaDestructibles': area,
                    'Math': math_module, 'DestructiblesCache': cache}), \
                    mock.patch.object(destructibles_sensor, '_get_destr_authority',
                                      return_value=authority):
                result = destructibles_sensor.shot_world_distance(
                    bigworld, 1, _Vector(), _Vector(0, 0, 20), _Vector(0, 0, 1), shot)
            self.assertEqual(1, len(orders))
            self.assertIsNone(result['stop_distance'])
            self.assertGreater(result['continue_from'], 4.)
            self.assertLess(result['continue_from'], 4.01)
            self.assertEqual(0., result['piercing_loss'])
            self.assertIsNone(result['loss_distance'])

    def test_broken_skin_resume_preserves_catalog_only_obstacles(self):
        """A native clear interval does not prove a catalog-only prop absent."""
        self._falling_pole_shot_fixture(
            [[-0.5, -1.0, 6.0, 0.5, 2.0, 7.0, None]])
        authority = SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: item == 99)
        for wall_distance, expected_next in ((9.0, 6.0), (None, 6.0),
                                             (5.0, 5.0)):
            with self.subTest(wall=wall_distance):
                surfaces = [(4.0, 22, 99, 71)]
                if wall_distance is not None:
                    surfaces.append((wall_distance, 0, 0, 5))
                bigworld = SimpleNamespace(
                    wg_collideSegment=self._filtered_world_ray(surfaces))
                ignored = set()
                keep = destructibles_sensor._transparent_shot_surface_filter_1513(
                    ignored)
                with mock.patch.object(destructibles_sensor,
                                       '_get_destr_authority',
                                       return_value=authority):
                    advance = destructibles_sensor._shot_broken_surface_advance_1513(
                        lambda stage, fn, *args: fn(*args), bigworld, 1,
                        _Vector(), _Vector(0, 0, 20), (22, 99, None),
                        4.0, ignored, keep)
                self.assertGreater(advance, expected_next - 0.01)
                self.assertLess(advance, expected_next)

    def test_native_module_continues_after_exact_thick_obb_exit(self):
        destructibles_sensor.xrange = range
        filename = (
            'content/Buildings/bld000_base/normal/lod0/'
            'bld000_base.model')
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'structure',
                'boxes': [[-2.0, -1.0, 4.0, 2.0, 2.0, 8.0, 73]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        instance = {
            'filename': filename.lower(),
            'descriptor_filename': filename,
            'kind': 'structure',
            'boxes': destructibles_sensor._world_catalog_boxes(
                record, _ItemMatrix(), _Vector(), math_module),
            'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 1): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 1), instance)
        impact = _Vector(0.0, 0.5, 4.0)
        collide_calls = []
        bigworld = types.ModuleType('BigWorld')

        def collide(unused_space, start, unused_end, unused_mask):
            collide_calls.append(start.z)
            return ((impact, _Vector(0.0, 0.0, -1.0))
                    if len(collide_calls) == 1 else None)

        bigworld.wg_collideSegment = collide
        material_calls = [0]

        def material_probe(*unused):
            material_calls[0] += 1
            if material_calls[0] == 1:
                return _mat_info_1513(
                    True, impact, _Vector(0, 1, 0), 73, filename, 22, 1)
            return _mat_info_1513(False)

        bigworld.wg_getMatInfoNearPoint = material_probe
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 4, 'modules': {73: {'health': 15}}}
                if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))
        destroyed = set()
        authority = SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: (
                (chunk, item, mat) in destroyed),
            destroy_module=lambda space, chunk, item, mat, point, is_shot: (
                destroyed.add((chunk, item, mat)) or True))
        shot = SimpleNamespace(shell=SimpleNamespace(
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

        self.assertIsNone(result['stop_distance'])
        self.assertEqual(25.0, result['piercing_loss'])
        self.assertGreater(result['continue_from'], 8.0)
        self.assertLess(result['continue_from'], 8.2)

    def test_native_module_exit_keeps_static_wall_authoritative(self):
        destructibles_sensor.xrange = range
        filename = (
            'content/Buildings/bld000_base/normal/lod0/'
            'bld000_base.model')
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'structure',
                'boxes': [[-2.0, -1.0, 4.0, 2.0, 2.0, 8.0, 73]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        instance = {
            'filename': filename.lower(),
            'descriptor_filename': filename,
            'kind': 'structure',
            'boxes': destructibles_sensor._world_catalog_boxes(
                record, _ItemMatrix(), _Vector(), math_module),
            'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 1): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 1), instance)
        impact = _Vector(0.0, 0.5, 4.0)
        # Static backing starts only 1 cm after the exact z=8.0 OBB exit.
        wall = _Vector(0.0, 0.5, 8.01)
        calls = []
        bigworld = types.ModuleType('BigWorld')

        def collide(unused_space, start, unused_end, unused_mask):
            calls.append(start.z)
            return ((impact, _Vector(0.0, 0.0, -1.0))
                    if len(calls) == 1 else
                    (wall, _Vector(0.0, 0.0, -1.0)))

        bigworld.wg_collideSegment = collide
        material_calls = [0]

        def material_probe(*unused):
            material_calls[0] += 1
            if material_calls[0] == 1:
                return _mat_info_1513(
                    True, impact, _Vector(0, 1, 0), 73, filename, 22, 1)
            return _mat_info_1513(False)

        bigworld.wg_getMatInfoNearPoint = material_probe
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 4, 'modules': {73: {'health': 15}}}
                if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))
        destroyed = set()
        authority = SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: (
                (chunk, item, mat) in destroyed),
            destroy_module=lambda space, chunk, item, mat, point, is_shot: (
                destroyed.add((chunk, item, mat)) or True))
        shot = SimpleNamespace(shell=SimpleNamespace(
            kind='ARMOR_PIERCING'))

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            first = destructibles_sensor.shot_world_distance(
                bigworld, 1, _Vector(), _Vector(0, 0, 20),
                _Vector(0, 0, 1), shot)
            cursor = _Vector(0, 0, first['continue_from'])
            second = destructibles_sensor.shot_world_distance(
                bigworld, 1, cursor, _Vector(0, 0, 20),
                _Vector(0, 0, 1), shot)

        self.assertGreater(first['continue_from'], 8.0)
        self.assertIsNotNone(second['stop_distance'])
        self.assertAlmostEqual((wall - cursor).length,
                               second['stop_distance'])
        self.assertFalse(second['stopped_by_destructible'])

    def test_shot_lazily_registers_far_baked_fragile_after_live_validation(self):
        filename = 'content/MilitaryEnvironment/mle033_WatchTower.model'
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
        self.assertEqual({}, getattr(
            destructibles_sensor, 'g_offh_destr_instances', {}))

        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 3, 'health': 5} if value == filename else None))
        category_calls = []
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = lambda *unused: None
        # A nonblank native name is an independent exact identity channel.
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (filename,)
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: matrix
        bigworld.wg_getDestructibleEffectCategory = (
            lambda *args: category_calls.append(args) or 3)
        bigworld.time = lambda: 10.0
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))
        calls = []
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *args: calls.append(args) or True)
        shot = SimpleNamespace(shell=SimpleNamespace(
            kind='ARMOR_PIERCING'))
        destructibles_sensor.xrange = range
        destructibles_sensor.set_event_sink(lambda unused: True)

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

        self.assertIsNone(result['stop_distance'])
        self.assertEqual(25.0, result['piercing_loss'])
        self.assertIn((22, 0), destructibles_sensor.g_offh_destr_instances)
        self.assertEqual(2, len(category_calls))
        self.assertEqual([(1, 22, 0, -1)] * 2, category_calls)
        self.assertEqual(1, len(calls))
        self.assertTrue(calls[0][-1])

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
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 3, 'health': 15}
                if value == filename else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (filename,)
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=3)
        bigworld.wg_getChunkMatrix = mock.Mock(return_value=
            SimpleNamespace(translation=chunk_translation))
        bigworld.wg_getDestructibleMatrix = mock.Mock(return_value=matrix)
        destructibles_sensor.xrange = range
        return filename, area, bigworld, math_module

    def test_shot_query_work_does_not_grow_with_distant_registered_props(self):
        destructibles_sensor.xrange = range
        axes = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        authority = SimpleNamespace(is_destroyed=lambda *unused: False)
        for distant_count in (0, 64, 1079):
            with self.subTest(distant_count=distant_count):
                centers = [(0.0, 0.0, 5.0)] + [
                    (1000.0 + index * 8.0, 0.0, 1000.0)
                    for index in range(distant_count)]
                instances = {
                    (22, index): {
                        'filename': 'test.model', 'kind': 'fragile',
                        'item_scale': 1.0, 'boxes': ((center, axes, None),),
                    } for index, center in enumerate(centers)}
                destructibles_sensor.g_offh_destr_instances = instances
                bins = destructibles_sensor.g_offh_destr_contact_bins = {}
                for identity, instance in instances.items():
                    destructibles_sensor._index_catalog_instance_1513(
                        bins, identity, instance)
                with mock.patch.object(
                        destructibles_sensor, '_get_destr_authority',
                        return_value=authority), mock.patch.object(
                        destructibles_sensor, '_segment_world_box_interval',
                        wraps=destructibles_sensor._segment_world_box_interval
                        ) as intersections:
                    hit = destructibles_sensor._catalog_shot_intersection(
                        1, _Vector(), _Vector(0.0, 0.0, 20.0))
                self.assertEqual((22, 0), hit['candidate'][:2])
                self.assertAlmostEqual(4.0, hit['distance'])
                self.assertEqual(2, intersections.call_count)

    def test_shot_query_keeps_live_modules_at_bin_edges_and_native_cap(self):
        destructibles_sensor.xrange = range
        axes = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        instance = {
            'filename': 'test.model', 'kind': 'structure', 'item_scale': 1.0,
            'boxes': (((8.0, 0.0, 40.0), axes, 73),
                      ((8.0, 0.0, 20.0), axes, 74)),
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 1): instance}
        bins = destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            bins, (22, 1), instance)
        destroyed = set()
        authority = SimpleNamespace(is_destroyed=lambda *key: (
            key in destroyed))
        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            # Reverse travel on an exact cell edge must include the module
            # touching the native endpoint, but nothing behind that endpoint.
            start, end = _Vector(8.0, 0.0, 60.0), _Vector(8.0, 0.0, 0.0)
            self.assertIsNone(destructibles_sensor._catalog_shot_intersection(
                1, start, end, 18.0))
            hit = destructibles_sensor._catalog_shot_intersection(
                1, start, end, 19.0)
            self.assertEqual((22, 1, 73), hit['candidate'][:3])
            self.assertAlmostEqual(19.0, hit['distance'])
            destroyed.add((22, 1, 73))
            self.assertIsNone(destructibles_sensor._catalog_shot_intersection(
                1, start, end, 19.0))
            hit = destructibles_sensor._catalog_shot_intersection(
                1, start, end)
            self.assertEqual((22, 1, 74), hit['candidate'][:3])
            self.assertAlmostEqual(39.0, hit['distance'])
            destructibles_sensor._drop_isolated_destructible_1513(22, 1)
            self.assertIsNone(destructibles_sensor._catalog_shot_intersection(
                1, start, end))

    def test_shot_query_native_cap_tolerance_crosses_a_spatial_bin_edge(self):
        destructibles_sensor.xrange = range
        instance = {
            'filename': 'test.model', 'kind': 'fragile', 'item_scale': 1.0,
            'boxes': (((0.0, 0.0, 9.0),
                       ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
                        (0.0, 0.0, 1.0)), None),),
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 1): instance}
        bins = destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            bins, (22, 1), instance)
        authority = SimpleNamespace(is_destroyed=lambda *unused: False)
        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            hit = destructibles_sensor._catalog_shot_intersection(
                1, _Vector(), _Vector(0.0, 0.0, 20.0), 8.0 - 0.5e-6)
        self.assertEqual((22, 1), hit['candidate'][:2])
        self.assertAlmostEqual(8.0, hit['distance'])

    def test_handlerless_effect_category_reaches_shot_intersection(self):
        unused_filename, area, bigworld, math_module = (
            self._streamed_fragile_fixture())
        # The name loop omits this resolved handlerless item.  The first -1
        # types the compacted alignment and the second validates final admission.
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ()
        bigworld.wg_getDestructibleEffectCategory.return_value = -1
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False)
        writes = []

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    sys, 'stdout', SimpleNamespace(write=writes.append)):
            result = destructibles_sensor._catalog_shot_intersection(
                1, _Vector(), _Vector(0, 0, 20))

        self.assertIsNotNone(result)
        self.assertEqual(
            [(1, 22, 0, -1), (1, 22, 0, -1)],
            [entry.args for entry in
             bigworld.wg_getDestructibleEffectCategory.call_args_list])
        self.assertNotIn(
            'g_offh_destr_isolated_slots', destructibles_sensor.__dict__)
        self.assertIn((22, 0), destructibles_sensor.g_offh_destr_instances)
        self.assertEqual(1, len(writes))
        self.assertIn('DESTR accepted_native_identity', writes[0])
        self.assertIn('map=06_ensk', writes[0])
        self.assertIn('chunk=22 item=0', writes[0])
        self.assertIn('native=-1 wire=live_validated', writes[0])
        self.assertIn('repeats=suppressed_for_battle', writes[0])

    def test_far_baked_fragile_effect_mismatch_fails_closed(self):
        filename = 'content/MilitaryEnvironment/mle011_GroupBoxes.model'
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
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 3, 'health': 5} if value == filename else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ()
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: matrix
        # The exact wire/signature says fragile, but the live native category
        # says structure.  Baked geometry must not authorize this mutation.
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 4
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False)

        writes = []
        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    sys, 'stdout', SimpleNamespace(write=writes.append)):
            result = destructibles_sensor._catalog_shot_intersection(
                1, _Vector(), _Vector(0, 0, 20))

        self.assertIsNone(result)
        self.assertEqual({(22, 0)},
                         destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual({'effect_category'},
                         destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual(1, len(writes))
        self.assertNotIn((22, 0), getattr(
            destructibles_sensor, 'g_offh_destr_instances', {}))

    def test_baked_broad_phase_covers_signature_quantization_at_bin_edge(self):
        filename = 'content/MilitaryEnvironment/mle008_Canisters.model'
        # The live origin still quantizes to 7.999, while this asymmetric box
        # crosses the 8 m bin edge only in the exact live transform.
        matrix = _ItemMatrix(_Vector(7.99949, 0.0, 5.0))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)
        record = {
            'kind': 'fragile',
            'boxes': [[-1.0, -1.0, -1.0,
                       0.0006, 2.0, 1.0, None]],
        }
        destructibles_sensor.set_catalog(_catalog({
            filename: record,
        }, [list(signature) + [filename, 0, 22, 0, 1.0]]))
        prepared = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        live = {
            'filename': filename.lower(),
            'descriptor_filename': filename,
            'kind': 'fragile',
            'boxes': destructibles_sensor._world_catalog_boxes(
                prepared, matrix, _Vector(), math_module, 0),
            'item_scale': 1.0,
            'box_index': 0,
        }
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False)

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority), mock.patch.object(
                destructibles_sensor, '_stream_baked_shot_instance_1513',
                return_value=live) as streamed:
            hit = destructibles_sensor._catalog_shot_intersection(
                1, _Vector(8.00005, 0.0, 0.0),
                _Vector(8.00005, 0.0, 20.0))

        self.assertIsNotNone(hit)
        self.assertFalse(hit['ambiguous'])
        self.assertEqual((22, 0), hit['candidate'][:2])
        streamed.assert_called_once_with(1, (22, 0))

    def test_typed_shot_uses_scaled_health_and_shell_family(self):
        destructibles_sensor.xrange = range
        filename = 'content/Environment/ScaledFragile.model'
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-1.0, -1.0, 4.0, 1.0, 2.0, 6.0, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        instance = {
            'filename': filename.lower(), 'descriptor_filename': filename,
            'kind': 'fragile', 'item_scale': 2.0,
            'boxes': destructibles_sensor._world_catalog_boxes(
                record, _ItemMatrix(scale=2.0), _Vector(), math_module),
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 1): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 1), instance)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = lambda *unused: None
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 3, 'health': 5} if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: int(
            math.ceil(scale * scale * health))

        for shell_kind, expected_stop, expected_loss in (
                ('ARMOR_PIERCING', True, 0.0),
                ('HOLLOW_CHARGE', True, 0.0),
                ('HIGH_EXPLOSIVE', True, 0.0)):
            destroyed = set()
            authority = SimpleNamespace(
                is_destroyed=lambda chunk, item, mat=None: (
                    (chunk, item, mat) in destroyed),
                destroy_fragile=lambda space, chunk, item, point, is_shot: (
                    destroyed.add((chunk, item, None)) or True))
            shot = SimpleNamespace(shell=SimpleNamespace(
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
            self.assertEqual(expected_stop, result['stop_distance'] is not None)
            self.assertEqual(expected_loss, result['piercing_loss'])
            self.assertIn((22, 1, None), destroyed)

        instance['item_scale'] = 1.9
        for shell_kind in ('ARMOR_PIERCING', 'ARMOR_PIERCING_CR',
                           'ARMOR_PIERCING_HE'):
            destroyed = set()
            authority = SimpleNamespace(
                is_destroyed=lambda chunk, item, mat=None: (
                    (chunk, item, mat) in destroyed),
                destroy_fragile=lambda space, chunk, item, point, is_shot: (
                    destroyed.add((chunk, item, None)) or True))
            shot = SimpleNamespace(shell=SimpleNamespace(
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
            self.assertIsNone(result['stop_distance'])
            self.assertEqual(25.0, result['piercing_loss'])

        instance['item_scale'] = None
        destroyed = set()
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
        self.assertIsNotNone(result['stop_distance'])
        self.assertEqual(0.0, result['piercing_loss'])

    def test_ensk_catalog_boxes_register_without_proximity_destruction(self):
        short_fence = (
            'content/GatesAndFences/gaf010_Fence/normal/lod0/'
            'gaf010_FenceTile1.model')
        long_fence = (
            'content/GatesAndFences/gaf011_Fence/normal/lod0/'
            'gaf011_FenceTile1.model')
        unknown = 'content/Environment/unknown/normal/lod0/small_prop.model'
        filenames = (short_fence, long_fence, unknown)
        destructibles_sensor.set_catalog(_catalog({
            short_fence: {
                'kind': 'fragile',
                'boxes': [[-0.148521, -0.034854, -2.234545,
                           0.018152, 1.88874, 0.006821, None]],
            },
            long_fence: {
                'kind': 'fragile',
                'boxes': [[-0.149872, -0.082076, -8.291013,
                           0.049425, 1.505759, 0.25288, None]],
            },
        }))
        descriptor = {'type': 3, 'health': 3}
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6),
                    (1.6, 1.0, 3.6), None))))
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 3)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda unused: descriptor)
        chunk_matrix = SimpleNamespace(translation=_Vector())

        item_matrices = (
            # The first is rotated across the hull; the long fence reaches it
            # from an origin outside the old 8 m gate.
            _ItemMatrix(_Vector(3.5, 0.0, 0.0), 1.5707963267948966),
            _ItemMatrix(_Vector(0.0, 0.0, 11.0)),
            _ItemMatrix(_Vector(0.0, 0.0, 3.0)))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: filenames
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 3
        bigworld.wg_getChunkMatrix = lambda *unused: chunk_matrix
        bigworld.wg_getDestructibleMatrix = (
            lambda unused_space, unused_chunk, index: item_matrices[index])
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        calls = []
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *args: calls.append(args) or True)
        destructibles_sensor.xrange = range
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 0.0, type_descriptor)

        self.assertEqual([], calls)
        self.assertEqual(
            [(22, 0), (22, 1)],
            sorted(destructibles_sensor.g_offh_destr_instances))

    def test_blank_native_slots_use_unique_v4_matrix_identities(self):
        fence = (
            'content/GatesAndFences/gaf022/normal/lod0/fence.model')
        pole = 'content/Environment/env414/normal/lod0/pole.model'
        chunk_translation = _Vector(100.0, 5.0, 200.0)
        matrices = (_ItemMatrix(_Vector(2.0, 0.0, 4.0)),
                    _ItemMatrix(_Vector(-3.0, 0.0, 6.0)))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signatures = [destructibles_sensor._locator_signature(
            matrix, chunk_translation, math_module, 1000)
            for matrix in matrices]
        destructibles_sensor.set_catalog(_catalog({
            fence: {
                'kind': 'fragile',
                'boxes': [[-0.2, 0.0, -2.0, 0.2, 1.5, 2.0, None]],
            },
            pole: {
                'kind': 'falling',
                'boxes': [[-0.3, 0.0, -0.3, 0.3, 9.0, 0.3, None]],
            },
        }, [list(signatures[0]) + [fence, 0, 22, 0, 1.0],
            list(signatures[1]) + [pole, 0, 22, 1, 1.0]]))
        descriptors = {
            fence: {'type': 3, 'health': 15},
            pole: {'type': 2, 'health': 1},
        }
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 2)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: descriptors.get(value))
        bigworld = types.ModuleType('BigWorld')
        # The exact client emits a full-width list here, with anonymous BSMI
        # slots represented by legal empty strings.
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ('', '')
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=chunk_translation)
        bigworld.wg_getDestructibleMatrix = (
            lambda unused_space, unused_chunk, index: matrices[index])
        bigworld.wg_getDestructibleEffectCategory = (
            lambda unused_space, unused_chunk, index, unused_module:
            (3, 2)[index])
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(102.0, 5.0, 204.0), 0.0, 0.25,
                type_descriptor)

        instances = destructibles_sensor.g_offh_destr_instances
        self.assertEqual([(22, 0), (22, 1)], sorted(instances))
        self.assertEqual('fragile', instances[(22, 0)]['kind'])
        self.assertEqual('falling', instances[(22, 1)]['kind'])
        self.assertEqual(fence.lower(), instances[(22, 0)]['filename'])
        self.assertEqual(pole.lower(), instances[(22, 1)]['filename'])
        # Both instance footprints and the completed chunk registry become
        # visible as one synchronous spatial mutation, not N+1 global flushes.
        self.assertEqual(
            1, destructibles_sensor.registry_counts()[
                'receipt_spatial_invalidations'])

    def test_native_count_registers_unnamed_slots_beside_named_trees(self):
        tree = 'content/Trees/tree/normal/lod0/tree.model'
        fence = 'content/GatesAndFences/fence/normal/lod0/fence.model'
        pole = 'content/Environment/pole/normal/lod0/pole.model'
        chunk_translation = _Vector(100.0, 5.0, 200.0)
        matrices = (_ItemMatrix(_Vector(40.0, 0.0, 40.0)),
                    _ItemMatrix(_Vector(2.0, 0.0, 4.0)),
                    _ItemMatrix(_Vector(-3.0, 0.0, 6.0)))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signatures = [destructibles_sensor._locator_signature(
            matrix, chunk_translation, math_module, 1000)
            for matrix in matrices[1:]]
        destructibles_sensor.set_catalog(_catalog({
            fence: {
                'kind': 'fragile',
                'boxes': [[-0.2, 0.0, -2.0, 0.2, 1.5, 2.0, None]],
            },
            pole: {
                'kind': 'falling',
                'boxes': [[-0.3, 0.0, -0.3, 0.3, 9.0, 0.3, None]],
            },
        }, [list(signatures[0]) + [fence, 0, 22, 1, 1.0],
            list(signatures[1]) + [pole, 0, 22, 2, 1.0]]))
        descriptors = {
            tree: {'type': 1, 'health': 10, 'mass': 20},
            fence: {'type': 3, 'health': 15},
            pole: {'type': 2, 'health': 1},
        }
        manager = _Manager()
        manager.space_id = 1
        manager._DestructiblesManager__loadedChunkIDs = {22: 3}
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: descriptors.get(value))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (tree,)
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=chunk_translation)
        bigworld.wg_getDestructibleMatrix = (
            lambda unused_space, unused_chunk, index: matrices[index])
        bigworld.wg_getDestructibleEffectCategory = (
            lambda unused_space, unused_chunk, index, unused_module:
            (1, 3, 2)[index])
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(102.0, 5.0, 204.0), 0.0, 0.25,
                type_descriptor)

        instances = destructibles_sensor.g_offh_destr_instances
        self.assertEqual([(22, 1), (22, 2)], sorted(instances))
        self.assertEqual('fragile', instances[(22, 1)]['kind'])
        self.assertEqual('falling', instances[(22, 2)]['kind'])
        # The named tree registers beside both catalog instances.
        self.assertEqual(
            3, destructibles_sensor.g_offh_tree_state['chunks'][22]['count'])

    def test_native_count_smaller_than_filename_prefix_isolates_chunk(self):
        manager = _Manager()
        manager.space_id = 1
        manager._DestructiblesManager__loadedChunkIDs = {22: 1}
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ('one', 'two')
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        writes = []
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    sys, 'stdout', SimpleNamespace(write=writes.append)):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 0.25, type_descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 0.25, type_descriptor)

        self.assertEqual({22}, destructibles_sensor.g_offh_destr_isolated_chunks)
        self.assertEqual({'filename_prefix'},
                         destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual(1, len(writes))
        self.assertIn('type=filename_prefix scope=chunk chunk=22', writes[0])
        self.assertIn('map=unknown', writes[0])
        self.assertIn('repeats=suppressed_for_battle', writes[0])
        self.assertEqual([], manager.orders)

    def test_loaded_chunk_without_names_retries(self):
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 3)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = mock.Mock(return_value=None)
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 0.25, type_descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 0.25, type_descriptor)

        self.assertEqual(2, bigworld.wg_getChunkDestrFilenames.call_count)
        self.assertNotIn(22, destructibles_sensor.g_offh_tree_state['chunks'])

    def test_blank_v4_distinct_ambiguous_slot_is_permanently_isolated(self):
        unique = 'content/test/normal/lod0/unique.model'
        ambiguous = 'content/test/normal/lod0/ambiguous.model'
        chunk_translation = _Vector()
        matrix = _ItemMatrix(_Vector(2.0, 0.0, 4.0))
        other = _ItemMatrix(_Vector(50.0, 0.0, 50.0))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, chunk_translation, math_module, 1000)
        other_signature = destructibles_sensor._locator_signature(
            other, chunk_translation, math_module, 1000)
        catalog = _catalog({
            unique: {
                'kind': 'fragile',
                'boxes': [[-1, 0, -1, 1, 1, 1, None]],
            },
            ambiguous: {
                'kind': 'falling',
                'boxes': [[-1, 0, -1, 1, 3, 1, None]],
            },
        }, [list(other_signature) + [unique, 0, 23, 0, 1.0]], [
            list(signature) + [[[ambiguous, 0], [unique, 0]]],
        ])
        destructibles_sensor.set_catalog(catalog)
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
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda unused: {'type': 2, 'health': 18})
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ()
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=chunk_translation)
        bigworld.wg_getDestructibleMatrix = mock.Mock(return_value=matrix)
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=2)
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    side_effect=AssertionError(
                        'ambiguous slot reached native destruction')), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor._fell_trees_near(
                1, _Vector(2.0, 0.0, 4.0), 0.0, 6.0,
                type_descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(2.0, 0.0, 4.0), 0.0, 6.0,
                type_descriptor)

        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'catalog_signature_ambiguous'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        bigworld.wg_getDestructibleMatrix.assert_called_once_with(1, 22, 0)
        bigworld.wg_getDestructibleEffectCategory.assert_called_once_with(
            1, 22, 0, -1)

    def test_v4_signature_miss_isolates_named_and_unnamed_slots(self):
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        for named in (True, False):
            with self.subTest(named=named):
                filename, area, bigworld, math_module = (
                    self._streamed_fragile_fixture())
                bigworld.wg_getChunkDestrFilenames = mock.Mock(
                    return_value=(filename,) if named else ())
                bigworld.wg_getDestructibleMatrix = mock.Mock(return_value=
                    _ItemMatrix(_Vector(40.0, 0.0, 40.0)))

                with mock.patch.dict(
                        sys.modules, {'AreaDestructibles': area,
                                      'BigWorld': bigworld,
                                      'Math': math_module}), \
                        mock.patch.object(
                            destructibles_sensor, '_get_destr_authority',
                            side_effect=AssertionError(
                                'signature miss reached native destruction')), \
                        mock.patch.object(sys, 'stdout', mock.Mock()):
                    destructibles_sensor._fell_trees_near(
                        1, _Vector(), 0.0, 6.0, type_descriptor)
                    destructibles_sensor._fell_trees_near(
                        1, _Vector(), 0.0, 6.0, type_descriptor)

                self.assertEqual(
                    {(22, 0)},
                    destructibles_sensor.g_offh_destr_isolated_slots)
                self.assertEqual(
                    {'catalog_signature_miss'},
                    destructibles_sensor.g_offh_destr_isolation_logs)
                bigworld.wg_getDestructibleMatrix.assert_called_once_with(
                    1, 22, 0)
                bigworld.wg_getDestructibleEffectCategory.assert_called_once_with(
                    1, 22, 0, -1)
                self.assertEqual(
                    {}, destructibles_sensor.g_offh_destr_instances)

    def test_v4_signature_transform_exception_is_slot_local(self):
        unused_filename, area, bigworld, math_module = (
            self._streamed_fragile_fixture())
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor,
                    '_catalog_instance_for_matrix_1513',
                    side_effect=RuntimeError('signature transform failed')), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    side_effect=AssertionError(
                        'signature failure reached native destruction')), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, type_descriptor)

        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'native_matrix_signature'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)

    def test_v4_fragile_obb_transform_exception_is_slot_local(self):
        unused_filename, area, bigworld, math_module = (
            self._streamed_fragile_fixture())
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_world_catalog_boxes',
                    side_effect=RuntimeError('OBB transform failed')), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    side_effect=AssertionError(
                        'OBB failure reached native destruction')), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, type_descriptor)

        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'native_matrix_transform'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)

    def test_v4_exact_resource_with_wrong_descriptor_kind_isolated(self):
        filename, area, bigworld, math_module = (
            self._streamed_fragile_fixture())
        area.g_cache.getDescByFilename = lambda value: (
            {'type': 1, 'health': 10} if value == filename else None)
        bigworld.wg_getDestructibleEffectCategory.return_value = 1
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    side_effect=AssertionError(
                        'wrong descriptor kind reached native destruction')), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, type_descriptor)

        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'catalog_kind_identity'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)

    def test_same_kind_different_filename_isolates_without_alias_proof(self):
        expected = 'content/test/normal/lod0/expected.model'
        matrix = _ItemMatrix()
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)
        destructibles_sensor.set_catalog(_catalog({
            expected: {
                'kind': 'fragile',
                'boxes': [[-1, 0, -1, 1, 1, 1, None]],
            },
        }, [list(signature) + [expected, 0, 22, 0, 1.0]]))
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
        area.g_cache = SimpleNamespace(getDescByFilename=lambda value: {
            'type': 3, 'health': 15})
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = (
            lambda *unused: ('content/test/normal/lod0/other.model',))
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: matrix
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 3
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        writes = []
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    sys, 'stdout', SimpleNamespace(write=writes.append)):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, type_descriptor)

        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'filename_identity_conflict'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual(1, len(writes))
        self.assertIn(
            'DESTR isolated type=filename_identity_conflict '
            'scope=slot chunk=22 item=0',
            writes[0])
        self.assertIn('native_kind=fragile catalog_kind=fragile', writes[0])
        self.assertIn('repeats=suppressed_for_battle', writes[0])

    def test_synthetic_tree_and_model_conflict_isolates_before_native_calls(self):
        # This one-item fixture proves the generic conflict policy using the
        # two filenames seen in old Prokhorovka diagnostics.  Those diagnostics
        # indexed a compacted list directly, so they do not prove that real
        # (31875, 70) still owns the poplar after exact reconstruction; that
        # mapping remains a Windows diagnostic boundary.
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
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = SimpleNamespace(
            getDescByFilename=descriptors.get)
        category_calls = []
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: (poplar,)
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: matrix
        bigworld.wg_getDestructibleEffectCategory = (
            lambda space, chunk, item, module:
            category_calls.append((space, chunk, item, module)) or 1)
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *unused: self.fail(
                'an isolated slot must not reach native destruction'),
            destroy_tree=lambda *unused: self.fail(
                'an isolated slot must not reach native destruction'))
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        writes = []
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    sys, 'stdout', SimpleNamespace(write=writes.append)):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, type_descriptor)
            # A repeated scan must stay bounded and must not re-log.
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, type_descriptor)

        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'filename_identity_conflict'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)
        self.assertEqual(1, len(writes))
        self.assertIn(
            'type=filename_identity_conflict scope=slot chunk=22 item=0',
            writes[0])
        # The synthetic exact-name disagreement retains the reported resources.
        self.assertIn(
            'native=%s catalog=%s' % (poplar, toilet.lower()), writes[0])
        self.assertIn('native_kind=None catalog_kind=fragile', writes[0])
        # Only the null-safe type query for the alignment ran; no module
        # effect-category query was made for the isolated slot.
        self.assertEqual([(1, 22, 0, -1)], category_calls)

    def test_blank_v4_structure_keeps_all_module_boxes(self):
        filename = 'content/Buildings/test/normal/lod0/house.model'
        matrix = _ItemMatrix(_Vector(3.0, 0.0, 4.0))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, _Vector(), math_module, 1000)
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'structure',
                'boxes': [
                    [-2, 0, -2, 0, 3, 2, 73],
                    [0, 0, -2, 2, 3, 2, 74],
                ],
            },
        }, [list(signature) + [filename, None, 22, 0, 1.0]]))
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.DESTRUCTIBLE_MATKIND = SimpleNamespace(
            NORMAL_MIN=73, NORMAL_MAX=86)
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: ({
                'type': 4,
                'modules': {73: {'health': 15}, 74: {'health': 15}},
            } if value == filename else None))
        category_calls = []
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ()
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = lambda *unused: matrix
        bigworld.wg_getDestructibleEffectCategory = (
            lambda space, chunk, item, module:
            category_calls.append((space, chunk, item, module)) or 4)
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(3.0, 0.0, 4.0), 0.0, 0.25,
                type_descriptor)

        instance = destructibles_sensor.g_offh_destr_instances[(22, 0)]
        self.assertEqual('structure', instance['kind'])
        self.assertEqual([73, 74], sorted(box[2] for box in instance['boxes']))
        self.assertEqual(
            [(1, 22, 0, -1), (1, 22, 0, 0), (1, 22, 0, 1)],
            category_calls)

    def test_installed_catalog_missing_falling_record_fails_closed(self):
        filename = 'content/Environment/pole/normal/lod0/missing.model'
        catalog = _catalog({
            'known.model': {
                'kind': 'fragile',
                'boxes': [[-1, -1, -1, 1, 1, 1, None]],
            },
        })
        catalog['version'] = 2
        destructibles_sensor.set_catalog(catalog)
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
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda unused: {
                'type': 2, 'health': 18,
                'kineticDamageCorrection': 1.0})
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = (
            lambda unused_space, unused_chunk: (filename,))
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=_Vector())
        bigworld.wg_getDestructibleMatrix = (
            lambda *unused: _ItemMatrix(_Vector(0.0, 0.0, 3.0)))
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=2)
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        authority = SimpleNamespace(
            destroy_column=lambda *unused: self.fail(
                'missing falling catalog record used origin fallback'))
        destructibles_sensor.xrange = range

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 20.0, descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 20.0, descriptor)

        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)
        self.assertEqual(
            {(22, 0)}, destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual(
            {'catalog_identity_missing'},
            destructibles_sensor.g_offh_destr_isolation_logs)
        bigworld.wg_getDestructibleEffectCategory.assert_called_once_with(
            1, 22, 0, -1)

    def test_bld002_material_proof_disambiguates_without_distance_or_normal(self):
        filename = (
            'content/Buildings/bld002_MiddleWoodShed/normal/lod0/'
            'bld002_MiddleWoodShed.model')
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'structure',
                'boxes': [
                    [-2.917333, -0.640957, -4.4654,
                     4.407133, 4.145072, 3.747997, 73],
                    [-6.440591, -0.610982, -2.974565,
                     1.528536, 4.150383, 4.832925, 74],
                ],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(), _Vector(),
            SimpleNamespace(Vector3=_Vector))
        destructibles_sensor.g_offh_destr_instances = {
            (22, 37): {'filename': filename.lower(),
                       'kind': 'structure', 'boxes': boxes},
        }
        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 4, 'modules': {73: {}, 74: {}}}
                if value == filename else None))
        contact = _Vector(-5.0, 1.0, 3.5)
        candidate = _Vector(-4.0, 1.0, 3.0)

        with mock.patch.dict(sys.modules, {'AreaDestructibles': area}):
            self.assertTrue(
                destructibles_sensor._solid_destructible_candidate_1513(
                    _mat_info_1513(
                        True, candidate, _Vector(1, 0, 0), 74,
                        filename, 22, 37),
                    contact, _Vector(0, 0, 1)))
            self.assertFalse(
                destructibles_sensor._solid_destructible_candidate_1513(
                    _mat_info_1513(
                        True, candidate, _Vector(1, 0, 0), 73,
                        filename, 22, 37),
                    contact, _Vector(0, 0, 1)))

    def test_hills_checkpoint_material_miss_uses_unique_catalog_contact(self):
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
            record, _ItemMatrix(_Vector(149.839, 19.999, -252.346)),
            _Vector(), SimpleNamespace(Vector3=_Vector))
        destructibles_sensor.g_offh_destr_instances = {
            (32129, 7): {'filename': filename.lower(),
                         'kind': 'structure', 'boxes': boxes,
                         'item_scale': 1.0},
        }
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (32129, 7),
            destructibles_sensor.g_offh_destr_instances[(32129, 7)])
        contact = _Vector(149.0, 21.0, -254.0)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getMatInfoNearPoint = (
            lambda *unused: _mat_info_1513(False))
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda value: (
                {'type': 4, 'modules': {
                    73: {'health': 1}, 74: {'health': 1}}}
                if value.lower() == filename.lower() else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: health * scale
        authority_calls = []
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_module=lambda *args: authority_calls.append(args) or True)
        descriptor = _Strict1513Component(physics={'weight': 25000.0})
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertTrue(destructibles_sensor._try_destroy_solid_hit(
                1, _Vector(149.0, 21.0, -259.0), contact,
                _Vector(0, 0, -1), 0.0, 20.0, descriptor))

        self.assertEqual((1, 32129, 7, 73), authority_calls[0][:4])

    def test_highway_pole_static_hit_uses_unique_falling_catalog_contact(self):
        # 45_north_america BSMO model 1 and its first BSMI instance.  #1513's
        # The direct material identity is accepted only because the installed
        # catalog registry proves the exact falling item and contact OBB.
        filename = (
            'content/Environment/envAM_009_Poles/normal/lod0/'
            'envAM_009_Poles_01.model')
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'falling',
                'boxes': [[-0.204969, 0.0, -1.125720,
                           0.204852, 9.046554, 1.125167, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        matrix = _ItemMatrix(
            _Vector(-504.473633, 2.969328, 448.742371),
            -2.2726274054670954)
        boxes = destructibles_sensor._world_catalog_boxes(
            record, matrix, _Vector(),
            SimpleNamespace(Vector3=_Vector))
        instance = {
            'filename': filename.lower(), 'kind': 'falling',
            'boxes': boxes, 'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(32129, 1): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (32129, 1), instance)

        contact = _Vector(-504.473633, 3.9, 448.742371)
        normal = _Vector(0.0, 0.0, -1.0)
        direct = _mat_info_1513(
            True, contact, normal, 73, filename, 32129, 1)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getMatInfoNearPoint = lambda *unused: direct
        bigworld.time = lambda: 10.0
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            unitVehicleMass=35000.0,
            getDescByFilename=lambda value: (
                {'type': 2, 'health': 18,
                 'kineticDamageCorrection': 0.0}
                if value.lower() == filename.lower() else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        descriptor = _Strict1513Component(physics={'weight': 21000.0})
        calls = []
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_column=lambda *args: calls.append(args) or True)
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertTrue(
                destructibles_sensor._solid_destructible_candidate_1513(
                    direct, contact, normal))
            self.assertTrue(destructibles_sensor._try_destroy_solid_hit(
                1, _Vector(-504.473633, 3.9, 442.742371), contact,
                normal, 0.0, 11.5, descriptor))

        self.assertEqual(1, len(calls))
        self.assertEqual((1, 32129, 1), calls[0][:3])
        self.assertEqual(11.5, calls[0][4])
        self.assertIs(contact, calls[0][5])

    def _direction_catalog_fixture(self, kind='fragile', destroyed=False):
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
        area.g_cache = SimpleNamespace(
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
        authority = SimpleNamespace(
            is_destroyed=mock.Mock(return_value=destroyed),
            destroy_fragile=mock.Mock(return_value=True),
            destroy_module=mock.Mock(return_value=True),
            destroy_column=mock.Mock(return_value=True))
        descriptor = _Strict1513Component(
            physics={'weight': 10000.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        return (bigworld, math_module, area, cache, authority, descriptor)

    def test_direction_soft_path_is_read_only_and_recasts_backing_wall(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture()
        start = _Vector(0.0, 0.7, 0.0)
        end = _Vector(0.0, 0.7, 10.0)
        normal = _Vector(0.0, 0.0, -1.0)
        soft_hit = (_Vector(0.0, 0.7, 3.5), normal)
        events = mock.Mock(return_value=True)
        destructibles_sensor.set_event_sink(events)
        instances_before = dict(destructibles_sensor.g_offh_destr_instances)
        bins_before = dict(
            (key, set(values)) for key, values in
            destructibles_sensor.g_offh_destr_contact_bins.items())

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    destructibles_sensor, 'note_destroyed') as note, \
                mock.patch.object(
                    destructibles_sensor, '_publish_destroyed') as publish:
            self.assertTrue(
                destructibles_sensor._catalog_soft_static_path(
                    1, start, end, soft_hit, 20.0, descriptor))
            self.assertEqual(1, bigworld.wg_collideSegment.call_count)
            recast_start = bigworld.wg_collideSegment.call_args[0][1]
            self.assertEqual(start.z, recast_start.z)

            bigworld.wg_collideSegment.reset_mock()
            bigworld.wg_collideSegment.return_value = (
                _Vector(0.0, 0.7, 8.0), normal)
            self.assertFalse(
                destructibles_sensor._catalog_soft_static_path(
                    1, start, end, soft_hit, 20.0, descriptor))
            self.assertEqual(1, bigworld.wg_collideSegment.call_count)

        authority.destroy_fragile.assert_not_called()
        authority.destroy_column.assert_not_called()
        note.assert_not_called()
        publish.assert_not_called()
        events.assert_not_called()
        self.assertEqual({}, getattr(
            destructibles_sensor, 'g_offh_destr_pending', {}))
        self.assertEqual(
            instances_before, destructibles_sensor.g_offh_destr_instances)
        self.assertEqual(
            bins_before, destructibles_sensor.g_offh_destr_contact_bins)

    def test_solid_destroyed_replacement_blocks_contact_and_obb_skip(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture()
        filename = next(iter(destructibles_sensor._destructible_catalog['resources']))
        record = destructibles_sensor._destructible_catalog['resources'][filename]
        record['retained_collision_boxes'] = frozenset((0,))
        bigworld.wg_collideSegment.return_value = (
            _Vector(0.0, 0.7, 3.6), _Vector(0.0, 0.0, -1.0))
        hit = (_Vector(0.0, 0.7, 3.5), _Vector(0.0, 0.0, -1.0))
        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(destructibles_sensor, '_get_destr_authority',
                                  return_value=authority):
            proposal = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=20.0)
            self.assertEqual('crushed', proposal['status'])
            self.assertTrue(proposal['requires_commit'])
            self.assertFalse(destructibles_sensor._catalog_soft_static_path(
                1, _Vector(), _Vector(0.0, 0.7, 10.0), hit, 20.0, descriptor))
            authority.is_destroyed.return_value = True
            during_hide = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=20.0)
            self.assertEqual('crushed', during_hide['status'])
            # The intact prop box is not the crushed wreck's geometry. Native
            # queries still see its solid replacement and may not OBB-skip it.
            after_hide = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 20.0, descriptor, 10.3,
                dt=0.04, kinetic_speed=20.0)
            self.assertEqual('crushed', after_hide['status'])
            self.assertEqual('pending_hard', destructibles_sensor._catalog_soft_static_path(
                1, _Vector(), _Vector(0.0, 0.7, 10.0), hit, 20.0, descriptor,
                require_pending_first=True))
            self.assertIsNone(destructibles_sensor._broken_shot_surface_key_1513(
                22, 37, 87))
        self.assertEqual(2, bigworld.wg_collideSegment.call_count)

    def test_collision_free_structure_never_pays_the_hide_timer(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture(
             kind='structure', destroyed=True)
        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            at_contact = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=20.0)
            before_swap_deadline = \
                destructibles_sensor._catalog_motion_proposal(
                    1, _Vector(), 0.0, 20.0, descriptor, 10.199,
                    dt=0.04, kinetic_speed=20.0)
            after_swap_deadline = \
                destructibles_sensor._catalog_motion_proposal(
                    1, _Vector(), 0.0, 20.0, descriptor, 10.201,
                    dt=0.04, kinetic_speed=20.0)

        self.assertEqual('crushed', at_contact['status'])
        self.assertEqual('crushed', before_swap_deadline['status'])
        self.assertEqual('crushed', after_swap_deadline['status'])
        self.assertNotIn('swap_pending', at_contact)
        self.assertNotIn('swap_pending', before_swap_deadline)
        self.assertNotIn('swap_pending', after_swap_deadline)

    def test_destroyed_structure_does_not_reuse_intact_translation_envelope(
            self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture(
             kind='structure', destroyed=True)
        record = next(iter(
            destructibles_sensor._destructible_catalog[
                'resources'].values()))
        record['retained_collision_boxes'] = frozenset((0,))
        destructibles_sensor.g_offh_destr_pending = {
            (22, 37, 73): 10.2,
        }

        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            entering = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(0.0, 0.0, -0.3), 0.0, 20.0,
                descriptor, 10.3, dt=0.04, kinetic_speed=20.0)
            escaping = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, -20.0,
                descriptor, 10.3, dt=0.04, kinetic_speed=20.0)

        self.assertEqual('crushed', entering['status'])
        self.assertEqual('crushed', escaping['status'])

    def test_structure_receipt_never_waits_for_a_visual_callback(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture(
             kind='structure', destroyed=True)
        record = next(iter(
            destructibles_sensor._destructible_catalog['resources'].values()))
        record['retained_collision_boxes'] = frozenset((0,))
        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(destructibles_sensor, '_get_destr_authority',
                                  return_value=authority):
            detail = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=20.0)
        self.assertEqual('crushed', detail['status'])
        self.assertEqual(False, detail.get('swap_pending', False))

    def test_ruinberg_report_buildings_and_tractor_do_not_keep_empty_boxes(self):
        data = json.loads((ROOT / 'destructibles' /
                           '103_ruinberg_winter.json').read_text())
        cases = (
            (32380, 88, (-80.550, 0.287, -278.346), 2.584, 6.417),
            (33147, 19, (286.136, 5.550, -377.437), 1.054, 4.554),
            (33147, 11, (282.000, 4.924, -381.314), 1.191, 1.0),
        )
        for chunk, item, position, yaw, speed in cases:
            with self.subTest(chunk=chunk, item=item):
                (bigworld, math_module, area, cache, authority,
                 descriptor) = self._direction_catalog_fixture(destroyed=True)
                row = next(row for row in data['instances']
                           if row[14:16] == [chunk, item])
                record = data['resources'][row[12]]
                destructibles_sensor.set_catalog(data)
                boxes = destructibles_sensor._baked_world_boxes_1513(
                    record, row[:12], row[13], data['locator_quantization'])
                identity = (chunk, item)
                instance = {
                    'filename': row[12].lower(), 'kind': record['kind'],
                    'boxes': boxes, 'item_scale': row[16], 'box_index': row[13],
                }
                destructibles_sensor.g_offh_destr_instances = {identity: instance}
                destructibles_sensor.g_offh_destr_contact_bins = bins = {}
                destructibles_sensor._index_catalog_instance_1513(
                    bins, identity, instance)
                destructibles_sensor.g_offh_destr_pending = {}
                with mock.patch.dict(sys.modules, {
                        'BigWorld': bigworld, 'Math': math_module,
                        'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                        mock.patch.object(destructibles_sensor,
                            '_stream_baked_motion_instances_1513', return_value=()), \
                        mock.patch.object(destructibles_sensor,
                            '_get_destr_authority', return_value=authority):
                    detail = destructibles_sensor._catalog_motion_proposal(
                        1, _Vector(position), yaw, speed, descriptor, 10.0,
                        dt=0.04, kinetic_speed=20.0)
                    self.assertEqual('crushed', detail['status'])
                    self.assertEqual(record['kind'], detail['kinds'])
                    self.assertNotIn('swap_pending', detail)

    def test_malinovka_report_broken_railings_release_the_intact_boxes(self):
        data = json.loads((ROOT / 'destructibles' /
                           '02_malinovka.json').read_text())
        cases = (
            (23, (13.593, 8.336, -277.556), 0.314, 0.736),
            (24, (24.374, 8.118, -270.528), 0.781, 1.0),
            (25, (27.540, 8.096, -268.595), 0.914, 1.0),
        )
        for item, position, yaw, speed in cases:
            with self.subTest(item=item):
                (bigworld, math_module, area, cache, authority,
                 descriptor) = self._direction_catalog_fixture(destroyed=True)
                row = next(row for row in data['instances']
                           if row[14:16] == [32636, item])
                record = data['resources'][row[12]]
                self.assertEqual('structure', record['kind'])
                self.assertEqual([0, 1], record['retained_collision_boxes'])
                self.assertTrue(row[12].endswith(
                    '/mil203_MilitaryDefences01.model'))
                destructibles_sensor.set_catalog(data)
                boxes = destructibles_sensor._baked_world_boxes_1513(
                    record, row[:12], row[13], data['locator_quantization'])
                identity = (32636, item)
                instance = {
                    'filename': row[12].lower(), 'kind': record['kind'],
                    'boxes': boxes, 'item_scale': row[16], 'box_index': row[13],
                }
                destructibles_sensor.g_offh_destr_instances = {identity: instance}
                destructibles_sensor.g_offh_destr_contact_bins = bins = {}
                destructibles_sensor._index_catalog_instance_1513(
                    bins, identity, instance)
                destructibles_sensor.g_offh_destr_pending = {}
                with mock.patch.dict(sys.modules, {
                        'BigWorld': bigworld, 'Math': math_module,
                        'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                        mock.patch.object(destructibles_sensor,
                            '_stream_baked_motion_instances_1513', return_value=()), \
                        mock.patch.object(destructibles_sensor,
                            '_get_destr_authority', return_value=authority):
                    for elapsed in (0.0, 0.3):
                        detail = destructibles_sensor._catalog_motion_proposal(
                            1, _Vector(position), yaw, speed, descriptor,
                            10.0 + elapsed, dt=0.04, kinetic_speed=20.0)
                        self.assertEqual('crushed', detail['status'])
                        self.assertEqual('structure', detail['kinds'])
                        self.assertFalse(detail['requires_commit'])
                        self.assertNotIn('swap_pending', detail)
                authority.destroy_module.assert_not_called()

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

    def test_stalingrad_report_warehouse_and_sheds_release_intact_envelopes(self):
        data = json.loads((ROOT / 'destructibles' / '92_stalingrad.json').read_text())
        # Hard/deflected poses in report 20260919-000847-92a20042a102.
        for item, position, yaw, speed in (
                (49, (-349.834, 0.043, -7.404), -3.013, 0.064),
                (23, (-382.174, 0.290, -65.227), -3.044, 1.903),
                (6, (-380.215, 0.514, -80.844), 2.793, 2.083)):
            with self.subTest(item=item):
                row = next(row for row in data['instances']
                           if row[14:16] == [31614, item])
                self.assertEqual('structure', data['resources'][row[12]]['kind'])
                self.assertTrue(data['resources'][row[12]]['retained_collision_boxes'])
                self._assert_destroyed_stalingrad_item_releases_envelope(
                    data, row, position, yaw, speed)

    def test_stalingrad_retained_props_release_boxes_across_vehicle_families(self):
        data = json.loads((ROOT / 'destructibles' / '92_stalingrad.json').read_text())
        names = {name for name, record in data['resources'].items()
                 if record['kind'] == 'fragile' and record.get('retained_collision_boxes')}
        for family in ('GazMM', 'SdKfz251', 'Tram', 'Carriage'):
            self.assertTrue(any(family in name for name in names), family)
        for name in sorted(names):
            row = next(row for row in data['instances'] if row[12] == name)
            for speed in (-1.0, 1.0):
                with self.subTest(model=name, speed=speed):
                    self._assert_destroyed_stalingrad_item_releases_envelope(
                        data, row, speed=speed)

    def test_ready_fragile_skin_releases_before_hide_deadline(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture(
             kind='fragile', destroyed=True)
        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            detail = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=20.0)

        self.assertEqual('crushed', detail['status'])

    def test_new_collision_free_structure_commit_allows_same_tick_motion(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture(kind='structure')
        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            detail = destructibles_sensor._catalog_motion_blocked(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=20.0,
                kinetic_commit=True, commit_enabled=True)

        self.assertEqual('crushed', detail['status'])
        self.assertTrue(detail['accepted_now'])
        self.assertNotIn('swap_pending', detail)
        self.assertEqual(((22, 37, 73),), detail['token'])
        self.assertEqual({}, getattr(
            destructibles_sensor, 'g_offh_destr_pending', {}))

    def test_broken_skin_covering_ray_endpoint_never_recasts_backwards(self):
        import struct

        class NativeVector(_Vector):
            def __add__(self, other):
                return NativeVector(*(struct.unpack('f', struct.pack('f', value))[0]
                    for value in (self.x + other.x, self.y + other.y,
                                  self.z + other.z)))

        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture(destroyed=True)
        start = NativeVector(0.0, 0.7, 3.0)
        end = NativeVector(0.0, 0.7, 4.0)
        hit = (_Vector(0.0, 0.7, 3.5), _Vector(0.0, 0.0, -1.0))
        # A reversed ray begins inside the native skin and hits it again.
        def native(space, a, b, flags, keep=None):
            self.assertGreater(b.z, a.z)
            return hit if keep is None or keep(73, 0, 37, 22) else None
        bigworld.wg_collideSegment.side_effect = native
        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(destructibles_sensor, '_get_destr_authority',
                                  return_value=authority):
            result = destructibles_sensor._catalog_soft_static_path(
                1, start, end, hit, 0.0, descriptor,
                require_pending_first=True)
        self.assertIs(True, result)
        bigworld.wg_collideSegment.assert_called_once()

    def test_pending_shared_fence_face_recasts_into_active_neighbour(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture()
        filename = next(iter(
            destructibles_sensor._destructible_catalog['resources']))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(_Vector(0.0, 0.0, 5.0)), _Vector(),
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
        start = _Vector(0.0, 0.7, 0.0)
        end = _Vector(0.0, 0.7, 10.0)
        normal = _Vector(0.0, 0.0, -1.0)
        shared_hit = (_Vector(0.0, 0.7, 4.5), normal)
        active_neighbour_hit = (_Vector(0.0, 0.7, 4.5002), normal)
        bigworld.wg_collideSegment.return_value = active_neighbour_hit

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            result = destructibles_sensor._catalog_soft_static_path(
                1, start, end, shared_hit, 0.0, descriptor,
                require_pending_first=True)

        self.assertEqual('pending_hard', result)
        self.assertEqual(1, bigworld.wg_collideSegment.call_count)
        recast_start = bigworld.wg_collideSegment.call_args[0][1]
        self.assertEqual(start.z, recast_start.z)
        self.assertIs(end, bigworld.wg_collideSegment.call_args[0][2])
        authority.destroy_fragile.assert_not_called()

    def test_direction_soft_path_defers_when_shared_recast_budget_is_empty(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture()
        start = _Vector(0.0, 0.7, 0.0)
        end = _Vector(0.0, 0.7, 10.0)
        collision = (
            _Vector(0.0, 0.7, 3.5), _Vector(0.0, 0.0, -1.0))
        budget = [0]

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertEqual(
                'deferred',
                destructibles_sensor._catalog_soft_static_path(
                    1, start, end, collision, 20.0, descriptor,
                    recast_budget=budget))

        self.assertEqual([0], budget)
        bigworld.wg_collideSegment.assert_not_called()
        authority.destroy_fragile.assert_not_called()
        authority.destroy_column.assert_not_called()

    def test_motion_sweep_reach_is_actual_frame_travel_in_both_directions(self):
        bbox = ((-1.0, -1.0, -3.0), (1.0, 1.0, 4.0), None)

        self.assertAlmostEqual(
            0.04, destructibles_sensor._motion_travel_reach(1.0, 0.04))
        self.assertAlmostEqual(
            1.0, destructibles_sensor._motion_travel_reach(10.0, 0.1))
        self.assertAlmostEqual(
            1.0, destructibles_sensor._motion_travel_reach(-10.0, 0.1))

        forward = destructibles_sensor._vehicle_swept_box(
            _Vector(), 0.0, 10.0, bbox, 1.0)
        reverse = destructibles_sensor._vehicle_swept_box(
            _Vector(), 0.0, -10.0, bbox, 1.0)
        forward_min, forward_max = destructibles_sensor._box_xz_bounds(
            forward)[2:]
        reverse_min, reverse_max = destructibles_sensor._box_xz_bounds(
            reverse)[2:]
        self.assertAlmostEqual(-3.0, forward_min)
        self.assertAlmostEqual(5.0, forward_max)
        self.assertAlmostEqual(-4.0, reverse_min)
        self.assertAlmostEqual(4.0, reverse_max)

    def test_explicit_zero_catalog_reach_excludes_drive_lookahead(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture()
        just_outside_hull = _Vector(0.0, 0.0, -0.15)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            exact_gap = destructibles_sensor._catalog_motion_proposal(
                1, just_outside_hull, 0.0, 0.0, descriptor, 10.0,
                dt=0.04, travel_reach=0.0)
            default_gap = destructibles_sensor._catalog_motion_proposal(
                1, just_outside_hull, 0.0, 0.0, descriptor, 10.0,
                dt=0.04)
            exact_contact = destructibles_sensor._catalog_motion_blocked(
                1, _Vector(), 0.0, 0.0, descriptor, 10.0,
                dt=0.04, travel_reach=0.0)

        self.assertEqual('clear', exact_gap['status'])
        self.assertEqual('clear', default_gap['status'])
        self.assertNotEqual('clear', exact_contact['status'])
        authority.destroy_fragile.assert_not_called()

    def test_direction_soft_path_drives_through_a_felled_column(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture(
             kind='falling', destroyed=True)
        start = _Vector(0.0, 0.7, 0.0)
        end = _Vector(0.0, 0.7, 10.0)
        collision = (
            _Vector(0.0, 0.7, 3.5), _Vector(0.0, 0.0, -1.0))

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    destructibles_sensor, 'note_destroyed') as note, \
                mock.patch.object(
                    destructibles_sensor, '_publish_destroyed') as publish:
            # Retail lets a vehicle drive over a felled column: once it is
            # destroyed its body stops braking and stops blocking.
            self.assertTrue(
                destructibles_sensor._catalog_soft_static_path(
                    1, start, end, collision, 20.0, descriptor))

        authority.is_destroyed.assert_called_once_with(22, 37, None)
        authority.destroy_column.assert_not_called()
        note.assert_not_called()
        publish.assert_not_called()

    def test_falling_catalog_proposal_commits_stock_column_locally(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture(kind='falling')
        events = mock.Mock(return_value=True)
        destructibles_sensor.set_event_sink(events)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            proposal = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.35, 20.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=20.0)
            committed = destructibles_sensor.commit_local_prediction(
                1, proposal['token'], _Vector(), 0.35, 20.0)

        self.assertEqual('crushed', proposal['status'])
        self.assertEqual(((22, 37, None),), proposal['token'])
        self.assertTrue(proposal['requires_commit'])
        self.assertTrue(committed)
        authority.destroy_fragile.assert_not_called()
        authority.destroy_module.assert_not_called()
        authority.destroy_column.assert_called_once()
        call = authority.destroy_column.call_args[0]
        self.assertEqual((1, 22, 37), call[:3])
        self.assertAlmostEqual(0.35, call[3])
        self.assertAlmostEqual(20.0, call[4])
        self.assertEqual((0.0, 0.8, 4.0),
                         (call[5].x, call[5].y, call[5].z))
        self.assertIn((22, 37),
                      destructibles_sensor.g_offh_destr_falling_active)
        events.assert_not_called()

    def test_pivot_contact_uses_reachable_edge_speed_only_as_kinetic_cap(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture()
        sink = mock.Mock(return_value=True)
        destructibles_sensor.set_event_sink(sink)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            proposal = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 2.33, descriptor, 10.0,
                dt=0.0, kinetic_speed=2.92)
            committed = destructibles_sensor._catalog_motion_blocked(
                1, _Vector(), 0.0, 2.33, descriptor, 10.0,
                dt=0.0, kinetic_speed=2.92, kinetic_commit=True)

        self.assertEqual('crushed', proposal['status'])
        self.assertEqual(((22, 37, None),), proposal['token'])
        self.assertTrue(proposal['requires_commit'])
        self.assertTrue(proposal['used_kinetic_speed'])
        self.assertEqual('crushed', committed['status'])
        self.assertEqual(proposal['token'], committed['token'])
        self.assertTrue(committed['used_kinetic_speed'])
        authority.destroy_fragile.assert_called_once()
        event = sink.call_args[0][0]
        self.assertAlmostEqual(2.33, event['speed'])

    def _stationary_contact_status(self, specs, current_speed=1.0,
                                   kinetic_speed=4.0, dt=0.1,
                                   kinetic_commit=False, motion_yaw=None,
                                   proposal_only=False):
        """Resolve one stationary hull contact with an independent speed cap."""
        destructibles_sensor.xrange = range
        resources = {}
        for index, spec in enumerate(specs):
            filename = (
                'content/stationary-contact/%d/normal/lod0/item.model' %
                index)
            spec['filename'] = filename
            resources[filename] = {
                'kind': spec.get('kind', 'fragile'),
                'boxes': spec.get('boxes', [
                    [-0.25, -0.2, -0.5, 0.25, 1.5, 0.5, None],
                ]),
            }
        destructibles_sensor.set_catalog(_catalog(resources))

        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        instances = {}
        bins = {}
        descriptions = {}
        for index, spec in enumerate(specs):
            filename = spec['filename']
            record = destructibles_sensor._destructible_catalog[
                'resources'][filename]
            boxes = destructibles_sensor._world_catalog_boxes(
                record,
                _ItemMatrix(_Vector(
                    spec.get('x', 0.0), 0.0, spec.get('z', 4.05))),
                _Vector(), math_module)
            kind = spec.get('kind', 'fragile')
            item_index = 37 + index
            instance = {
                'filename': filename, 'descriptor_filename': filename,
                'kind': kind, 'boxes': boxes, 'item_scale': 1.0,
            }
            instances[(22, item_index)] = instance
            destructibles_sensor._index_catalog_instance_1513(
                bins, (22, item_index), instance)
            if kind == 'structure':
                descriptions[filename] = {
                    'type': 4,
                    'modules': dict(
                        (int(box[6]), {'health': spec.get('health', 5)})
                        for box in spec['boxes']),
                }
            else:
                descriptions[filename] = {
                    'type': 2 if kind == 'falling' else 3,
                    'health': spec.get('health', 5),
                    'kineticDamageCorrection': 1.0,
                }
        destructibles_sensor.g_offh_destr_instances = instances
        destructibles_sensor.g_offh_destr_contact_bins = bins

        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.DESTRUCTIBLE_HIDING_DELAY = 0.2
        area.g_cache = SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda filename: descriptions.get(filename))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = (
            lambda scale, health: scale * health)
        descriptor = _Strict1513Component(
            physics={'weight': 10000.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        authority = SimpleNamespace(
            is_destroyed=mock.Mock(return_value=False),
            destroy_fragile=mock.Mock(return_value=True),
            destroy_module=mock.Mock(return_value=True),
            destroy_column=mock.Mock(return_value=True))
        authority.event_sink = mock.Mock(return_value=True)
        destructibles_sensor.set_event_sink(authority.event_sink)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            if proposal_only:
                detail = destructibles_sensor._catalog_motion_proposal(
                    1, _Vector(), 0.0, current_speed, descriptor, 10.0,
                    dt=dt, kinetic_speed=kinetic_speed,
                    motion_yaw=motion_yaw)
            else:
                detail = destructibles_sensor._catalog_motion_blocked(
                    1, _Vector(), 0.0, current_speed, descriptor, 10.0,
                    dt=dt, kinetic_speed=kinetic_speed,
                    kinetic_commit=kinetic_commit,
                    motion_yaw=motion_yaw)
        return detail, authority, descriptor

    def test_exact_contact_uses_complete_front_side_and_rear_hull(self):
        cases = (
            ('front', {'z': 4.05}),
            ('side', {'x': 2.0, 'z': 0.0, 'boxes': [
                [-0.5, -0.2, -0.5, 0.5, 1.5, 0.5, None]]}),
            ('rear', {'z': -4.05}),
        )
        for name, spec in cases:
            with self.subTest(name=name):
                detail, authority, unused_descriptor = (
                    self._stationary_contact_status([spec]))
                self.assertEqual('kinetic', detail['status'])
                self.assertEqual(((22, 37, None),), detail['token'])
                authority.destroy_fragile.assert_not_called()

    def test_exact_contact_sweeps_actual_lateral_frame_only(self):
        box = [[-0.1, -0.2, -0.1, 0.1, 1.5, 0.1, None]]
        detail, authority, unused_descriptor = (
            self._stationary_contact_status(
                [{'x': 1.8, 'z': 0.0, 'boxes': box}],
                motion_yaw=math.pi / 2.0))

        self.assertEqual('kinetic', detail['status'])
        self.assertEqual(((22, 37, None),), detail['token'])
        authority.destroy_fragile.assert_not_called()

        far, authority, unused_descriptor = (
            self._stationary_contact_status(
                [{'x': 2.35, 'z': 0.0, 'boxes': box}],
                kinetic_commit=True, motion_yaw=math.pi / 2.0))
        self.assertEqual('clear', far['status'])
        self.assertIsNone(far['token'])
        authority.destroy_fragile.assert_not_called()

    def test_stationary_exact_contact_classifies_kinetic_token_read_only(self):
        detail, authority, unused_descriptor = (
            self._stationary_contact_status([{}]))

        self.assertEqual({
            'status': 'kinetic',
            'token': ((22, 37, None),),
            'accepted_now': False,
            'used_kinetic_speed': False,
            'kinds': 'fragile',
        }, detail)
        authority.destroy_fragile.assert_not_called()
        authority.destroy_module.assert_not_called()
        authority.destroy_column.assert_not_called()
        authority.event_sink.assert_not_called()

    def test_stationary_contact_is_hard_when_speed_cap_cannot_pass_gate(self):
        detail, authority, unused_descriptor = (
            self._stationary_contact_status([{'health': 100}]))

        self.assertEqual('hard', detail['status'])
        authority.destroy_fragile.assert_not_called()
        authority.destroy_module.assert_not_called()
        authority.destroy_column.assert_not_called()

    def test_stationary_kinetic_gate_keeps_uncrushable_contacts_hard(self):
        cases = (
            ('falling-health', [{'kind': 'falling', 'health': 100}]),
            ('mixed-hard', [{}, {'health': 100, 'x': 0.5}]),
        )
        for name, specs in cases:
            with self.subTest(name=name):
                detail, authority, unused_descriptor = (
                    self._stationary_contact_status(specs))
                self.assertEqual('hard', detail['status'])
                authority.destroy_fragile.assert_not_called()
                authority.destroy_module.assert_not_called()
                authority.destroy_column.assert_not_called()

    def test_stationary_exact_kinetic_commit_uses_cap_but_publishes_real_speed(self):
        detail, authority, unused_descriptor = (
            self._stationary_contact_status(
                [{}], current_speed=1.0, kinetic_speed=4.0,
                kinetic_commit=True))

        self.assertEqual({
            'status': 'crushed',
            'token': ((22, 37, None),),
            'accepted_now': True,
            'used_kinetic_speed': True,
            'kinds': 'fragile',
        }, detail)
        authority.destroy_fragile.assert_called_once()
        authority.destroy_module.assert_not_called()
        authority.destroy_column.assert_not_called()
        authority.event_sink.assert_called_once()
        event = authority.event_sink.call_args[0][0]
        self.assertEqual('fragile', event['destructible_kind'])
        self.assertEqual((22, 37), (
            event['chunk_id'], event['item_index']))
        self.assertEqual(1.0, event['speed'])

    def test_stationary_adjacent_fragiles_are_kinetic_but_hard_backing_wins(self):
        adjacent = [
            {'x': -0.3, 'boxes': [
                [-0.4, -0.2, -0.5, 0.4, 1.5, 0.5, None]]},
            {'x': 0.3, 'boxes': [
                [-0.4, -0.2, -0.5, 0.4, 1.5, 0.5, None]]},
        ]
        detail, authority, unused_descriptor = (
            self._stationary_contact_status(adjacent))
        self.assertEqual('kinetic', detail['status'])
        authority.destroy_fragile.assert_not_called()

        backing = {
            'kind': 'structure', 'health': 100, 'z': 4.55,
            'boxes': [[-1.8, -0.2, -0.9, 1.8, 2.0, 0.9, 73]],
        }
        detail, authority, unused_descriptor = (
            self._stationary_contact_status(adjacent + [backing]))
        self.assertEqual('hard', detail['status'])
        authority.destroy_fragile.assert_not_called()
        authority.destroy_module.assert_not_called()

    def test_gap_beyond_actual_frame_travel_is_clear(self):
        detail, authority, descriptor = self._stationary_contact_status(
            [{'z': 4.3}], kinetic_commit=True)

        self.assertFalse(destructibles_sensor._catalog_hull_contact(
            _Vector(), 0.0, 1.0, descriptor, 0.1))
        self.assertEqual('clear', detail['status'])
        self.assertIsNone(detail['token'])
        self.assertFalse(detail['accepted_now'])
        self.assertFalse(detail['used_kinetic_speed'])
        authority.destroy_fragile.assert_not_called()
        authority.event_sink.assert_not_called()

    def test_far_swept_candidate_cannot_be_committed_at_speed_cap(self):
        detail, authority, unused_descriptor = (
            self._stationary_contact_status(
                [{'z': 5.5}], current_speed=1.0, kinetic_speed=20.0,
                dt=0.1, kinetic_commit=True))

        self.assertEqual('clear', detail['status'])
        self.assertIsNone(detail['token'])
        self.assertFalse(detail['accepted_now'])
        authority.destroy_fragile.assert_not_called()
        authority.event_sink.assert_not_called()

    def test_falling_pole_qualified_preview_proposes_without_any_native_mutation(self):
        proposal, authority, unused_descriptor = self._stationary_contact_status(
            [dict(kind='falling',health=20,z=3.7)],
            current_speed=5.5556, kinetic_speed=5.5556, proposal_only=True)
        self.assertEqual('crushed',proposal['status'])
        self.assertTrue(proposal['requires_commit'])
        self.assertFalse(proposal['accepted_now'])
        self.assertEqual(((22,37,None),),proposal['token'])
        authority.destroy_fragile.assert_not_called()
        authority.destroy_module.assert_not_called()
        authority.destroy_column.assert_not_called()
        authority.event_sink.assert_not_called()

    def test_exact_hard_mix_commits_crushable_subset_but_still_blocks(self):
        proposal, proposal_authority, unused_descriptor = (
            self._stationary_contact_status(
                [{}, {'health': 100, 'x': 0.5}],
                proposal_only=True))
        self.assertEqual('hard', proposal['status'])
        self.assertEqual(((22, 37, None),), proposal['token'])
        self.assertTrue(proposal['requires_commit'])
        proposal_authority.destroy_fragile.assert_not_called()
        proposal_authority.event_sink.assert_not_called()

        detail, authority, unused_descriptor = (
            self._stationary_contact_status(
                [{}, {'health': 100, 'x': 0.5}],
                kinetic_commit=True))

        self.assertEqual('hard', detail['status'])
        self.assertEqual(((22, 37, None),), detail['token'])
        self.assertTrue(detail['accepted_now'])
        self.assertTrue(detail['used_kinetic_speed'])
        authority.destroy_fragile.assert_called_once()
        self.assertEqual(37, authority.destroy_fragile.call_args[0][2])
        authority.destroy_module.assert_not_called()
        authority.destroy_column.assert_not_called()
        authority.event_sink.assert_called_once()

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
            SimpleNamespace(Vector3=_Vector))
        instance = {
            'filename': filename.lower(), 'kind': 'fragile',
            'boxes': boxes, 'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 37): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 37), instance)
        authority = SimpleNamespace(
            destroyed_keys=lambda chunk_id: (
                destroyed_keys if chunk_id == 22 else ()))
        return authority

    def test_horizontal_filter_covers_every_bin_crossed_by_the_hull_ray(self):
        authority = self._ground_filter_fixture(set([(37, None)]))

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            collision_filter = (
                destructibles_sensor.horizontal_collision_filter(
                    _Vector(0.0, 0.6, -1.0),
                    _Vector(0.0, 0.6, 10.0)))

        self.assertIsNotNone(collision_filter)
        self.assertFalse(collision_filter(75, 0, 37, 22))
        self.assertTrue(collision_filter(75, 0, 38, 22))
        self.assertTrue(collision_filter(75, 0, 37, 23))

    def test_prepared_horizontal_filter_observes_same_sweep_destruction(self):
        destroyed = set()
        authority = self._ground_filter_fixture(destroyed)

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            collision_filter = (
                destructibles_sensor.prepare_horizontal_collision_filter(
                    _Vector(-2.0, 0.6, -1.0),
                    _Vector(2.0, 1.6, 10.0)))
            self.assertTrue(collision_filter(75, 0, 37, 22))
            destroyed.add((37, None))
            self.assertFalse(collision_filter(75, 0, 37, 22))
            self.assertTrue(collision_filter(87, 0, 37, 22))
            self.assertTrue(collision_filter(75, 0, 38, 22))

    def test_fragile_native_callback_never_revives_broken_normal_materials(self):
        authority = self._ground_filter_fixture({(37, None)})
        destructibles_sensor.g_offh_destr_runtime_space = 1
        with mock.patch.object(destructibles_sensor, '_get_destr_authority',
                               return_value=authority):
            filters = (destructibles_sensor.ground_collision_filter(0, 4),
                destructibles_sensor.prepare_horizontal_collision_filter(
                    _Vector(-2, 0, -1), _Vector(2, 1, 10)))
        for callback in filters:
            self.assertFalse(callback(71, 0, 37, 22))
        destructibles_sensor.note_native_fragile_replacement(1, 22, 37)
        for callback in filters:
            for material in (71, 72, 73, 75, 86):
                for flags in (0, 0x80):
                    self.assertFalse(callback(material, flags, 37, 22))
                    # An intact neighbour or backing wall is not this item.
                    self.assertTrue(callback(material, flags, 38, 22))
                    self.assertTrue(callback(material, flags, 37, 23))
            for material in (87, 90, 100):
                self.assertTrue(callback(material, 0, 37, 22))
            # Real replacement geometry may use an ordinary material. The
            # native callback still releases that support for crushed cars.
            self.assertTrue(callback(2, 0, 37, 22))
        self.assertTrue(destructibles_sensor.native_replacement_bsp_active())
        destructibles_sensor._invalidate_chunk_native_names_1513(22)
        for callback in filters:
            self.assertFalse(callback(71, 0, 37, 22))
            self.assertFalse(callback(2, 0, 37, 22))

    def test_reported_flowerbeds_and_stone_fences_keep_broken_skin_hidden(self):
        cases = (
            ('08_ruinberg', 32637, 123,
             (24.33201789855957, 0.8024803996086121, -186.6285400390625)),
            ('08_ruinberg', 32637, 106,
             (27.580198287963867, 0.918630063533783, -180.2846221923828)),
            ('08_ruinberg', 32637, 102,
             (31.397663116455078, 1.0067789554595947, -170.6769256591797)),
            ('23_westfeld', 33153, 3,
             (297.80621337890625, 15.135435104370117, 248.66091918945312)),
            ('23_westfeld', 33409, 29,
             (302.6313171386719, 15.091239929199219, 243.82839965820312)),
        )
        for map_name, chunk_id, item_index, point in cases:
            with self.subTest(map=map_name, chunk=chunk_id, item=item_index):
                data = json.loads((ROOT / 'destructibles' /
                                   (map_name + '.json')).read_text())
                destructibles_sensor.set_catalog(data)
                row = next(row for row in data['instances']
                           if row[14:16] == [chunk_id, item_index])
                record = data['resources'][row[12]]
                boxes = destructibles_sensor._baked_world_boxes_1513(
                    record, row[:12], row[13], data['locator_quantization'])
                # The actual report hit intersects this authored object. The
                # report does not contain its native material; exercise the
                # normal/damaged contract independently below.
                self.assertTrue(any(destructibles_sensor._point_in_world_box(
                    _Vector(point), box) for box in boxes))
                identity = (chunk_id, item_index)
                instance = {'filename': row[12].lower(), 'kind': 'fragile',
                            'boxes': boxes, 'item_scale': row[16]}
                destructibles_sensor.g_offh_destr_runtime_space = 1
                destructibles_sensor.g_offh_destr_instances = {identity: instance}
                destructibles_sensor.g_offh_destr_contact_bins = bins = {}
                destructibles_sensor._index_catalog_instance_1513(
                    bins, identity, instance)
                authority = SimpleNamespace(
                    destroyed_keys=lambda chunk: {(item_index, None)}
                    if chunk == chunk_id else ())
                with mock.patch.object(destructibles_sensor,
                        '_get_destr_authority', return_value=authority):
                    filters = (
                        destructibles_sensor.ground_collision_filter(
                            point[0], point[2]),
                        destructibles_sensor.prepare_horizontal_collision_filter(
                            _Vector(point[0] - 4, point[1], point[2] - 4),
                            _Vector(point[0] + 4, point[1], point[2] + 4)))
                    destructibles_sensor.note_native_fragile_replacement(
                        1, chunk_id, item_index)
                    for callback in filters:
                        self.assertFalse(callback(73, 0, item_index, chunk_id))
                        self.assertFalse(callback(73, 0x80, item_index, chunk_id))
                        self.assertTrue(callback(87, 0, item_index, chunk_id))
                        self.assertTrue(callback(2, 0, -1, -1))

    def test_stationary_multi_module_structure_crushes_each_module(self):
        detail, authority, unused_descriptor = (
            self._stationary_contact_status([{
                'kind': 'structure',
                'boxes': [
                    [-1.0, -0.2, -0.5, 1.0, 2.0, 0.5, 73],
                    [-1.0, -0.2, -0.4, 1.0, 2.0, 0.6, 74],
                ],
            }], kinetic_commit=True))

        self.assertEqual('crushed', detail['status'])
        self.assertEqual('structure', detail['kinds'])
        self.assertNotIn('swap_pending', detail)
        self.assertEqual(2, authority.destroy_module.call_count)
        self.assertEqual(
            {(22, 37, 73), (22, 37, 74)},
            set(detail['token']))

    def test_structure_swap_does_not_mask_a_hard_sibling(self):
        detail, authority, unused_descriptor = (
            self._stationary_contact_status([{
                'kind': 'structure',
                'boxes': [
                    [-1.0, -0.2, -0.5, 1.0, 2.0, 0.5, 73],
                ],
            }, {
                'kind': 'structure', 'health': 100,
                'boxes': [
                    [-1.0, -0.2, -0.5, 1.0, 2.0, 0.5, 74],
                ],
            }], kinetic_commit=True))

        self.assertEqual('hard', detail['status'])
        self.assertEqual(((22, 37, 73),), detail['token'])
        self.assertTrue(detail['accepted_now'])
        self.assertNotIn('swap_pending', detail)
        authority.destroy_module.assert_called_once()
        self.assertIn(
            (22, 37, 73), detail['token'])

    def test_broken_structure_module_does_not_release_its_live_sibling(self):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self._direction_catalog_fixture(kind='structure')
        instance = destructibles_sensor.g_offh_destr_instances[(22, 37)]
        module = instance['boxes'][0]
        instance['boxes'] = module, (module[0], module[1], 74)
        authority.is_destroyed.side_effect = lambda chunk, item, mat: mat == 73
        with mock.patch.dict(sys.modules, {
                'BigWorld': bigworld, 'Math': math_module,
                'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(destructibles_sensor, '_get_destr_authority',
                                  return_value=authority), \
                mock.patch.object(destructibles_sensor, '_stock_crushable_1513',
                                  return_value=False):
            detail = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 1.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=1.0)
        self.assertEqual('hard', detail['status'])
        self.assertFalse(detail['requires_commit'])
        authority.destroy_module.assert_not_called()

    def test_catalog_motion_contact_clears_once_the_item_is_broken(self):
        destructibles_sensor.xrange = range
        filename = 'content/GatesAndFences/test/normal/lod0/fence.model'
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-0.2, -0.2, -0.5, 0.2, 1.5, 0.5, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(_Vector(0.0, 0.0, 4.0)), _Vector(),
            SimpleNamespace(Vector3=_Vector))
        instance = {
            'filename': filename.lower(), 'kind': 'fragile',
            'boxes': boxes, 'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 37): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 37), instance)

        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.DESTRUCTIBLE_HIDING_DELAY = 0.2
        area.g_cache = SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda unused: {
                'type': 3, 'health': 5,
                'kineticDamageCorrection': 1.0})
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        descriptor = _Strict1513Component(
            physics={'weight': 10000.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        calls = []
        destroyed = set()

        def destroy_fragile(*args):
            calls.append(args)
            destroyed.add((args[1], args[2], None))
            return True

        authority = SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: (
                (chunk, item, mat) in destroyed),
            destroy_fragile=destroy_fragile)
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertEqual('hard',
                destructibles_sensor._catalog_motion_blocked(
                    1, _Vector(), 0.0, 1.0, descriptor, 10.0)['status'])
            self.assertEqual([], calls)
            self.assertEqual('crushed',
                destructibles_sensor._catalog_motion_blocked(
                    1, _Vector(), 0.0, 10.0, descriptor, 11.0)['status'])
            # #1513 reports the item broken from here on, so it never resists
            # again - not while its skin hides, and not afterwards.
            for moment in (11.0, 11.199, 11.2, 30.0):
                self.assertEqual('crushed',
                    destructibles_sensor._catalog_motion_blocked(
                        1, _Vector(), 0.0, 1.0, descriptor, moment)['status'])

        self.assertEqual(1, len(calls))

    def test_catalog_motion_crushes_soft_module_beside_hard_module(self):
        destructibles_sensor.xrange = range
        filename = 'content/Buildings/test/normal/lod0/shed.model'
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'structure',
                'boxes': [
                    [-2.0, -0.2, 2.0, 2.0, 3.0, 5.0, 73],
                    [-2.0, -0.2, 3.0, 2.0, 3.0, 6.0, 74],
                ],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(), _Vector(),
            SimpleNamespace(Vector3=_Vector))
        instance = {
            'filename': filename.lower(), 'kind': 'structure',
            'boxes': boxes, 'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 37): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 37), instance)
        descriptor = _Strict1513Component(
            physics={'weight': 40000.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda unused: {
                'type': 4, 'modules': {
                    73: {'health': 5}, 74: {'health': 100000}}})
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_module=mock.Mock(return_value=True))
        event_sink = mock.Mock(return_value=True)
        destructibles_sensor.set_event_sink(event_sink)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            detail = destructibles_sensor._catalog_motion_blocked(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0)

        self.assertEqual('hard', detail['status'])
        self.assertEqual(((22, 37, 73),), detail['token'])
        authority.destroy_module.assert_called_once()
        self.assertEqual(73, authority.destroy_module.call_args[0][3])
        event_sink.assert_called_once()
        self.assertEqual(73, event_sink.call_args[0][0]['mat_kind'])

    def test_dday_vshed_live_upper_module_blocks_mounted_wz132_body(self):
        catalog = json.loads((
            ROOT / 'destructibles' / '101_dday.json').read_text())
        row = next(
            value for value in catalog['instances']
            if value[14:16] == [32896, 55])
        filename = row[12]
        self.assertTrue(filename.endswith('bld_101_05_VShed02.model'))
        record = catalog['resources'][filename]
        self.assertEqual(
            [73, 74, 75], [box[6] for box in record['boxes']])
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _CatalogSignatureMatrix(row[:12]), _Vector(),
            math_module)
        instance = {
            'filename': filename,
            'descriptor_filename': filename,
            'kind': 'structure',
            'boxes': boxes,
            'item_scale': row[16],
        }
        raw_hull = (
            (-1.08788, -0.392689, -2.86745),
            (1.08921, 0.637632, 2.71439), None)
        descriptor = _Strict1513Component(
            physics={'weight': 24312.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=raw_hull)),
            chassis=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.382557988, 0.002, -2.789793),
                    (1.382557988, 1.175, 2.789793), None)),
                hullPosition=_Vector(0.0, 0.882831, 0.0)))
        body_bbox = destructibles_sensor._vehicle_body_bbox(descriptor)
        # First native hard-contact pose from the attached 23:30 D-Day
        # reproduction.  The level catalog box misses the live upper module
        # by 11.5 mm, while the native -8.5 degree body pitch raises the front
        # of this 2.8 m hull through that module.  Using a later, higher pose
        # would hide the pitch/roll regression behind a level-box hit.
        report_position = _Vector(
            127.6112289428711, 75.79566955566406, 152.52215576171875)
        report_yaw = -2.8417213227910043
        report_pitch = -0.1477471205088672
        report_roll = -0.030620713052814226
        report_speed = 17.663220654751136
        report_dt = 0.009002685546875
        report_reach = destructibles_sensor._motion_travel_reach(
            report_speed, report_dt)
        level_sweep = destructibles_sensor._vehicle_swept_box(
            report_position, report_yaw, report_speed, body_bbox,
            report_reach)
        posed_sweep = destructibles_sensor._vehicle_swept_box(
            report_position, report_yaw, report_speed, body_bbox,
            report_reach, pitch=report_pitch, roll=report_roll)
        level_materials = set(
            box[2] for box in boxes
            if destructibles_sensor._boxes_intersect(level_sweep, box))
        posed_materials = set(
            box[2] for box in boxes
            if destructibles_sensor._boxes_intersect(posed_sweep, box))
        native_hit = _Vector(
            128.0406951904297, 77.80744171142578, 149.23081970214844)
        hit_materials = set(
            box[2] for box in boxes
            if destructibles_sensor._point_in_world_box(native_hit, box))

        self.assertEqual({75}, level_materials)
        self.assertEqual({73, 75}, posed_materials)
        self.assertEqual({73, 75}, hit_materials)
        level_top = level_sweep[0][1] + sum(
            abs(axis[1]) for axis in level_sweep[1])
        posed_top = posed_sweep[0][1] + sum(
            abs(axis[1]) for axis in posed_sweep[1])
        self.assertAlmostEqual(77.3161325557, level_top, places=6)
        self.assertAlmostEqual(77.7514155239, posed_top, places=6)
        self.assertLess(level_top, min(
            box[0][1] - sum(abs(axis[1]) for axis in box[1])
            for box in boxes if box[2] == 73))

        # First hard-contact pose from the attached 22:22 D-Day report.
        position = _Vector(126.4777527, 76.0503082, 146.2113342)
        yaw = 0.12306468
        speed = 13.3189335
        dt = 0.0109863
        reach = destructibles_sensor._motion_travel_reach(speed, dt)
        raw_sweep = destructibles_sensor._vehicle_swept_box(
            position, yaw, speed, raw_hull, reach)
        body_sweep = destructibles_sensor._vehicle_swept_box(
            position, yaw, speed, body_bbox, reach)
        raw_materials = set(
            box[2] for box in boxes
            if destructibles_sensor._boxes_intersect(raw_sweep, box))
        body_materials = set(
            box[2] for box in boxes
            if destructibles_sensor._boxes_intersect(body_sweep, box))

        self.assertNotIn(73, raw_materials)
        self.assertIn(73, body_materials)
        body_top = position.y + body_bbox[1][1]
        above_body = (
            (position.x, body_top + 0.11, position.z),
            ((0.1, 0.0, 0.0), (0.0, 0.1, 0.0),
             (0.0, 0.0, 0.1)), None)
        self.assertFalse(destructibles_sensor._boxes_intersect(
            body_sweep, above_body))

        destructibles_sensor.xrange = range
        destructibles_sensor.set_catalog(catalog)
        destructibles_sensor.g_offh_destr_instances = {
            (32896, 55): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (32896, 55), instance)
        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda value: ({
                'type': 4,
                'modules': {
                    73: {'health': 100000},
                    74: {'health': 100000},
                    75: {'health': 100000},
                },
            } if value == filename else None))
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        authority = SimpleNamespace(
            is_destroyed=lambda unused_chunk, unused_item, material:
                material in (74, 75),
            destroy_module=mock.Mock(side_effect=AssertionError(
                'the live upper module is not crushable')))

        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area,
                'DestructiblesCache': cache,
                'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    destructibles_sensor,
                    '_stream_baked_motion_instances_1513', return_value=()):
            report_detail = destructibles_sensor._catalog_motion_proposal(
                1, report_position, report_yaw, report_speed, descriptor,
                10.0, dt=report_dt, kinetic_speed=report_speed,
                pitch=report_pitch, roll=report_roll)
            detail = destructibles_sensor._catalog_motion_proposal(
                1, position, yaw, speed, descriptor, 10.0,
                dt=dt, kinetic_speed=speed)

        self.assertEqual('hard', report_detail['status'])
        self.assertEqual('structure', report_detail['kinds'])
        self.assertNotIn((32896, 55, 73), report_detail['token'] or ())
        self.assertFalse(report_detail['accepted_now'])
        self.assertFalse(report_detail['requires_commit'])
        self.assertEqual('hard', detail['status'])
        self.assertEqual('structure', detail['kinds'])
        self.assertNotIn((32896, 55, 73), detail['token'] or ())
        self.assertLessEqual(
            set(detail['token'] or ()),
            {(32896, 55, 74), (32896, 55, 75)})
        self.assertFalse(detail['accepted_now'])
        self.assertFalse(detail['requires_commit'])
        authority.destroy_module.assert_not_called()

    def test_karelia_player_proposal_streams_exact_multi_module_structure(self):
        catalog_path = ROOT / 'destructibles' / '01_karelia.json'
        catalog = json.loads(catalog_path.read_text())
        row = next(
            value for value in catalog['instances']
            if value[14:16] == [33411, 13])
        filename = row[12]

        class CatalogMatrix(object):
            def __init__(self, source_row):
                self.row = source_row
                self.translation = _Vector(*(
                    value / 1000.0 for value in source_row[:3]))

            def applyVector(self, point):
                basis = self.row[3:12]
                return _Vector(
                    (basis[0] * point.x + basis[6] * point.z) / 1000.0,
                    (basis[1] * point.x + basis[4] * point.y +
                     basis[7] * point.z) / 1000.0,
                    (basis[2] * point.x + basis[8] * point.z) / 1000.0)

            def applyPoint(self, point):
                return self.translation + self.applyVector(point)

        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(33411, 14)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.DESTRUCTIBLE_MATKIND = SimpleNamespace(
            NORMAL_MIN=73, NORMAL_MAX=86)
        area.g_cache = SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda value: ({
                'type': 4,
                'modules': {
                    73: {'health': 15},
                    74: {'health': 15},
                    75: {'health': 15},
                },
            } if value == filename else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = (
            lambda unused_space, unused_chunk: ())
        bigworld.wg_getChunkMatrix = (
            lambda unused_space, unused_chunk:
            SimpleNamespace(translation=_Vector()))
        rows_by_wire = {
            tuple(value[14:16]): value for value in catalog['instances']}
        bigworld.wg_getDestructibleMatrix = mock.Mock(
            side_effect=lambda unused_space, chunk, item: CatalogMatrix(
                rows_by_wire[(chunk, item)]))
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=4)
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        descriptor = _Strict1513Component(
            physics={'weight': 21000.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.403, -1.0, -2.771),
                    (1.403, 1.5, 2.771), None))))
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_module=lambda *unused: self.fail(
                'a player proposal must remain read-only'))
        destructibles_sensor.xrange = range
        destructibles_sensor.set_catalog(catalog)

        self.assertEqual(
            {}, getattr(destructibles_sensor, 'g_offh_destr_instances', {}))
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            detail = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(385.5, 58.0, 408.5), -math.pi, 1.0,
                descriptor, 10.0, dt=0.02, kinetic_speed=16.667)

        self.assertEqual('crushed', detail['status'])
        self.assertTrue(detail['requires_commit'])
        self.assertEqual(
            ((33411, 13, 73), (33411, 13, 75)), detail['token'])
        self.assertIn(
            (33411, 13), destructibles_sensor.g_offh_destr_instances)
        # Version 9 proves only the contacted placement, then resolves its
        # exact module geometry without scanning unrelated chunk items.
        self.assertEqual(
            [mock.call(1, 33411, 13)] * 2,
            bigworld.wg_getDestructibleMatrix.call_args_list)
        self.assertEqual(
            ([mock.call(1, 33411, 13, -1)] +
             [mock.call(1, 33411, 13, material)
              for material in (0, 1, 2)]),
            bigworld.wg_getDestructibleEffectCategory.call_args_list)

    def _prohorovka_wagon_environment(self, descriptor_available=False):
        """Build the exact #1513 girder flatcar the player drove through."""
        catalog_path = ROOT / 'destructibles' / '05_prohorovka.json'
        catalog = json.loads(catalog_path.read_text())
        row = next(
            value for value in catalog['instances']
            if value[14:16] == [32637, 56])
        filename = row[12]
        self.assertTrue(filename.endswith('rw004_Carriage1.model'))
        self.assertEqual('fragile', catalog['resources'][filename]['kind'])

        class CatalogMatrix(object):
            def __init__(self, source_row, offset=0.0):
                self.row = source_row
                self.translation = _Vector(*(
                    value / 1000.0 + offset for value in source_row[:3]))

            def applyVector(self, point):
                basis = self.row[3:12]
                return _Vector(
                    (basis[0] * point.x + basis[3] * point.y +
                     basis[6] * point.z) / 1000.0,
                    (basis[1] * point.x + basis[4] * point.y +
                     basis[7] * point.z) / 1000.0,
                    (basis[2] * point.x + basis[5] * point.y +
                     basis[8] * point.z) / 1000.0)

            def applyPoint(self, point):
                return self.translation + self.applyVector(point)

        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(32637, 61)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.DESTRUCTIBLE_MATKIND = SimpleNamespace(
            NORMAL_MIN=73, NORMAL_MAX=86)
        area.g_cache = SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda value: (
                {'type': 3, 'health': 15, 'kineticDamageCorrection': 0.0}
                if descriptor_available and value == filename else None))
        bigworld = types.ModuleType('BigWorld')
        # #1513 reports no resolvable name for this chunk, so the streamed
        # wire never reaches an identity of its own.
        bigworld.wg_getChunkDestrFilenames = (
            lambda unused_space, unused_chunk: ())
        bigworld.wg_getChunkMatrix = (
            lambda unused_space, unused_chunk:
            SimpleNamespace(translation=_Vector()))
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=3)
        # Chunk 32637 holds 61 destructibles and the shared per-tick native
        # name budget is 16, so alignment needs several rendered frames.
        clock = [10.0]
        bigworld.time = lambda: clock[0]
        rows_by_wire = dict(
            (tuple(value[14:16]), value) for value in catalog['instances'])
        elsewhere = [9000000, 0, 9000000, 1000, 0, 0, 0, 1000, 0, 0, 0, 1000]
        matrix_calls = []
        offset = [0.0]

        def destructible_matrix(unused_space, chunk, item):
            matrix_calls.append((chunk, item))
            source = rows_by_wire.get((chunk, item))
            if source is None:
                return CatalogMatrix(elsewhere)
            return CatalogMatrix(
                source,
                offset[0] if (chunk, item) == (32637, 56) else 0.0)

        bigworld.wg_getDestructibleMatrix = destructible_matrix
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        # An AMX M4 mle. 49 sized hull, standing where the screenshot puts it.
        hull = _Strict1513Component(
            hitTester=SimpleNamespace(bbox=(
                (-1.7, -1.0, -3.7), (1.7, 1.5, 3.7), None)))
        descriptor = _Strict1513Component(
            physics={'weight': 57000.0}, hull=hull)
        centre = _Vector(*(value / 1000.0 for value in row[:3]))
        destructibles_sensor.xrange = range
        destructibles_sensor.set_catalog(catalog)
        return {
            'row': row, 'filename': filename, 'matrix': CatalogMatrix,
            'manager': manager, 'area': area, 'bigworld': bigworld,
            'math': math_module, 'cache': cache,
            'descriptor': descriptor, 'centre': centre, 'clock': clock,
            'offset': offset, 'matrix_calls': matrix_calls,
        }

    def _wagon_sweep(self, environment, authority, offset=0.0,
                     position=None, commit_enabled=False):
        environment['offset'][0] = offset
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': environment['area'],
                              'BigWorld': environment['bigworld'],
                              'DestructiblesCache': environment['cache'],
                              'Math': environment['math']}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            return destructibles_sensor._catalog_motion_blocked(
                1, environment['centre'] if position is None else position,
                0.0, 3.3, environment['descriptor'], 10.0, dt=0.05,
                commit_enabled=commit_enabled)

    def test_unidentified_prohorovka_wagon_still_stops_the_hull(self):
        """A streamed model our rays can thread through must stay solid."""
        environment = self._prohorovka_wagon_environment()
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *unused: self.fail(
                'an unidentified model must never be destroyed'))
        writes = []

        with mock.patch.object(
                sys, 'stdout', SimpleNamespace(write=writes.append)):
            detail = self._wagon_sweep(environment, authority)

        self.assertEqual('hard', detail['status'])
        self.assertIn('unidentified', detail['kinds'])
        self.assertIsNone(detail['token'])
        self.assertNotIn(
            (32637, 56),
            getattr(destructibles_sensor, 'g_offh_destr_instances', {}))
        self.assertTrue(any(
            'DESTR blocking unidentified model' in line and
            'chunk=32637 item=56' in line and
            'rw004_Carriage1.model' in line
            for line in writes))

    def test_the_unidentified_placement_proof_is_queried_once(self):
        environment = self._prohorovka_wagon_environment()
        authority = SimpleNamespace(is_destroyed=lambda *unused: False)

        wire = (32637, 56)
        first = self._wagon_sweep(environment, authority)
        first_queries = environment['matrix_calls'].count(wire)
        second = self._wagon_sweep(environment, authority)

        self.assertEqual('hard', first['status'])
        self.assertEqual('hard', second['status'])
        # The confirmed placement is cached, so a later sweep over the same
        # unidentified model costs no further native query.
        self.assertEqual(
            first_queries, environment['matrix_calls'].count(wire))

    def test_exact_placement_avoids_pending_names_before_crush(self):
        """An exact wagon receipt releases its old box; native geometry owns the wreck."""
        environment = self._prohorovka_wagon_environment(
            descriptor_available=True)
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=mock.Mock(return_value=True))
        destructibles_sensor.set_event_sink(lambda unused_event: True)
        details = []

        for tick in range(8):
            environment['clock'][0] = 10.0 + tick
            details.append(self._wagon_sweep(
                environment, authority, commit_enabled=True))
            if details[-1]['accepted_now']:
                break

        self.assertEqual('crushed', details[0]['status'])
        self.assertNotIn('unidentified', details[0]['kinds'])
        self.assertEqual('crushed', details[-1]['status'])
        self.assertNotIn('unidentified', details[-1]['kinds'])
        self.assertEqual(((32637, 56, None),), details[-1]['token'])
        authority.destroy_fragile.assert_called_once()
        self.assertIn(
            (32637, 56), destructibles_sensor.g_offh_destr_instances)

    def test_identified_wagon_blocks_the_visible_player_without_crushing(self):
        environment = self._prohorovka_wagon_environment(
            descriptor_available=True)
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *unused: self.fail(
                'a visible-client sweep must not mutate native state'))
        detail = None

        for tick in range(8):
            environment['clock'][0] = 10.0 + tick
            detail = self._wagon_sweep(environment, authority)
            if (32637, 56) in getattr(
                    destructibles_sensor, 'g_offh_destr_instances', {}):
                break

        self.assertEqual('hard', detail['status'])
        self.assertNotIn('unidentified', detail['kinds'])
        self.assertEqual(((32637, 56, None),), detail['token'])

    def test_unstreamed_chunk_never_invents_a_wall(self):
        environment = self._prohorovka_wagon_environment()
        environment['manager']._DestructiblesManager__loadedChunkIDs.clear()
        authority = SimpleNamespace(is_destroyed=lambda *unused: False)

        detail = self._wagon_sweep(environment, authority)

        self.assertEqual('clear', detail['status'])

    def test_a_model_away_from_its_authored_pose_is_not_a_wall(self):
        """A live matrix that contradicts the catalog proves nothing."""
        environment = self._prohorovka_wagon_environment()
        authority = SimpleNamespace(is_destroyed=lambda *unused: False)

        detail = self._wagon_sweep(environment, authority, offset=4.0)

        self.assertEqual('clear', detail['status'])

    def test_a_destroyed_unidentified_model_stops_blocking(self):
        environment = self._prohorovka_wagon_environment()
        authority = SimpleNamespace(is_destroyed=lambda *unused: True)

        detail = self._wagon_sweep(environment, authority)

        self.assertEqual('clear', detail['status'])

    def test_an_unloaded_chunk_releases_its_unidentified_wall(self):
        """A cached placement dies with the streamed chunk that proved it."""
        environment = self._prohorovka_wagon_environment()
        authority = SimpleNamespace(is_destroyed=lambda *unused: False)

        blocked = self._wagon_sweep(environment, authority)
        environment['manager']._DestructiblesManager__loadedChunkIDs.clear()
        released = self._wagon_sweep(environment, authority)

        self.assertEqual('hard', blocked['status'])
        self.assertEqual('clear', released['status'])
        self.assertEqual(
            {}, destructibles_sensor.g_offh_destr_unresolved_obstacles)

    def test_chunk_unload_clears_the_receipt_reuse_obstacle_cache(self):
        environment = self._prohorovka_wagon_environment()
        authority = SimpleNamespace(is_destroyed=lambda *unused: False)
        self.assertEqual('hard', self._wagon_sweep(
            environment, authority)['status'])
        state = {'chunks': {32637: {}}}

        destructibles_sensor._drop_streamed_chunk_registry_1513(state, 32637)

        self.assertEqual(
            {}, destructibles_sensor.g_offh_destr_unresolved_obstacles)
        # A reload with the same slot count must prove its placement again.
        self.assertEqual('clear', self._wagon_sweep(
            environment, authority, offset=4.0)['status'])

    def test_registered_wire_drops_its_unidentified_obstacle_cache(self):
        environment = self._prohorovka_wagon_environment()
        authority = SimpleNamespace(is_destroyed=lambda *unused: False)
        self.assertEqual('hard', self._wagon_sweep(
            environment, authority)['status'])
        wire = (32637, 56)
        destructibles_sensor.g_offh_destr_instances[wire] = {}
        with mock.patch.object(
                destructibles_sensor, '_catalog_contact_candidates',
                return_value=([], None)):
            self.assertEqual('clear', self._wagon_sweep(
                environment, authority)['status'])
        self.assertNotIn(
            wire, destructibles_sensor.g_offh_destr_unresolved_obstacles)

    def test_malinovka_log_fence_streams_with_native_module_indices(self):
        catalog_path = ROOT / 'destructibles' / '02_malinovka.json'
        catalog = json.loads(catalog_path.read_text())
        row = next(
            value for value in catalog['instances']
            if value[14:16] == [32636, 25])
        filename = row[12]
        resource = catalog['resources'][filename]
        self.assertTrue(filename.endswith(
            'mil203_MilitaryDefences01.model'))
        self.assertEqual(
            [73, 74], [value[6] for value in resource['boxes']])

        class CatalogMatrix(object):
            def __init__(self, source_row):
                self.row = source_row
                self.translation = _Vector(*(
                    value / 1000.0 for value in source_row[:3]))

            def applyVector(self, point):
                basis = self.row[3:12]
                return _Vector(
                    (basis[0] * point.x + basis[6] * point.z) / 1000.0,
                    (basis[1] * point.x + basis[4] * point.y +
                     basis[7] * point.z) / 1000.0,
                    (basis[2] * point.x + basis[8] * point.z) / 1000.0)

            def applyPoint(self, point):
                return self.translation + self.applyVector(point)

        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(32636, 26)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        # Exact #1513 DestructiblesCache enum values.  The live failure returned
        # native category 0, which means tree, for raw BSP material kind 73.
        area.DESTR_TYPE_TREE = 0
        area.DESTR_TYPE_FALLING_ATOM = 1
        area.DESTR_TYPE_FRAGILE = 2
        area.DESTR_TYPE_STRUCTURE = 3
        area.DESTRUCTIBLE_MATKIND = SimpleNamespace(
            NORMAL_MIN=73, NORMAL_MAX=86)
        area.g_cache = SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda value: ({
                'type': 3,
                'modules': {
                    73: {'health': 15}, 74: {'health': 15},
                },
            } if value == filename else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = (
            lambda unused_space, unused_chunk: ())
        bigworld.wg_getChunkMatrix = (
            lambda unused_space, unused_chunk:
            SimpleNamespace(translation=_Vector()))
        rows_by_wire = {
            tuple(value[14:16]): value for value in catalog['instances']}
        bigworld.wg_getDestructibleMatrix = mock.Mock(
            side_effect=lambda unused_space, chunk, item: CatalogMatrix(
                rows_by_wire[(chunk, item)]))
        native_queries = []

        def native_category(unused_space, unused_chunk, item, token):
            native_queries.append((item, token))
            # The real #1513 API accepts the zero-based module index.  Passing
            # raw BSP material kind 73 was observed live as category 0 (tree).
            return 3 if token in (0, 1) else 0

        bigworld.wg_getDestructibleEffectCategory = native_category
        bigworld._offh_item_name_budget_tick = 1
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        descriptor = _Strict1513Component(
            physics={'weight': 21000.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.403, -1.0, -2.771),
                    (1.403, 1.5, 2.771), None))))
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_module=lambda *unused: self.fail(
                'a player proposal must remain read-only'))
        destructibles_sensor.xrange = range
        destructibles_sensor.set_catalog(catalog)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            pending_detail = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(29.5, 8.0, -267.5), 0.0, 1.0,
                descriptor, 10.0, dt=0.02, kinetic_speed=16.667)
            bigworld._offh_item_name_budget_tick = 2
            detail = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(29.5, 8.0, -267.5), 0.0, 1.0,
                descriptor, 10.0, dt=0.02, kinetic_speed=16.667)

        # A streamed model whose identity is still pending is real geometry.
        # It keeps stopping the hull until the next tick can name it, and only
        # then does the exact retail crush law get to decide.
        self.assertEqual('hard', pending_detail['status'])
        self.assertIn('unidentified', pending_detail['kinds'])
        # The receipt releases the original box immediately. The movement
        # adapter must still query the real damaged replacement in this tick.
        self.assertEqual('crushed', detail['status'])
        self.assertTrue(detail['requires_commit'])
        self.assertEqual(((32636, 25, 74),), detail['token'])
        self.assertEqual(
            [0, 1],
            [token for item, token in native_queries
             if item == 25 and token >= 0])
        self.assertFalse(any(
            token in (73, 74) for unused_item, token in native_queries))

    def test_catalog_motion_destroys_distinct_adjacent_fragile_items(self):
        destructibles_sensor.xrange = range
        filename = 'content/GatesAndFences/joint/normal/lod0/fence.model'
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-0.25, -0.2, -0.5, 0.25, 1.5, 0.5, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        instances = {}
        bins = {}
        for item_index, x in ((37, -0.2), (38, 0.2)):
            boxes = destructibles_sensor._world_catalog_boxes(
                record, _ItemMatrix(_Vector(x, 0.0, 4.0)), _Vector(),
                SimpleNamespace(Vector3=_Vector))
            instance = {
                'filename': filename.lower(), 'kind': 'fragile',
                'boxes': boxes, 'item_scale': 1.0,
            }
            instances[(22, item_index)] = instance
            destructibles_sensor._index_catalog_instance_1513(
                bins, (22, item_index), instance)
        destructibles_sensor.g_offh_destr_instances = instances
        destructibles_sensor.g_offh_destr_contact_bins = bins

        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.DESTRUCTIBLE_HIDING_DELAY = 0.2
        area.g_cache = SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda unused: {
                'type': 3, 'health': 5,
                'kineticDamageCorrection': 1.0})
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        descriptor = _Strict1513Component(
            physics={'weight': 40000.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        calls = []
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False,
            destroy_fragile=lambda *args: calls.append(args) or True)
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertNotEqual('clear', destructibles_sensor._catalog_motion_blocked(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0)['status'])

        self.assertEqual([37, 38], [call[2] for call in calls])

    def test_catalog_commit_receipt_covers_swept_ahead_proposal(self):
        destructibles_sensor.xrange = range
        filename = 'content/GatesAndFences/test/normal/lod0/fence.model'
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-0.25, -0.2, -0.1, 0.25, 1.5, 0.1, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        boxes = destructibles_sensor._world_catalog_boxes(
            record, _ItemMatrix(_Vector(0.0, 0.0, 4.0)), _Vector(),
            SimpleNamespace(Vector3=_Vector))
        instance = {
            'filename': filename.lower(), 'kind': 'fragile',
            'boxes': boxes, 'item_scale': 1.0,
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 37): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 37), instance)

        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.DESTRUCTIBLE_HIDING_DELAY = 0.2
        area.g_cache = SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda unused: {
                'type': 3, 'health': 5,
                'kineticDamageCorrection': 1.0})
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        descriptor = _Strict1513Component(
            physics={'weight': 40000.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destroyed = set()

        def destroy_fragile(unused_space, chunk, item, unused_point,
                             unused_is_shot):
            destroyed.add((chunk, item, None))
            return True

        authority = SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: (
                (chunk, item, mat) in destroyed),
            destroy_fragile=destroy_fragile)
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            distant = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0,
                dt=0.001, kinetic_speed=20.0)
            self.assertEqual('clear', distant['status'])
            self.assertFalse(destroyed)
            proposal = destructibles_sensor._catalog_motion_proposal(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0,
                dt=0.02, kinetic_speed=20.0)
            committed = destructibles_sensor._catalog_motion_blocked(
                1, _Vector(), 0.0, 20.0, descriptor, 10.0,
                dt=0.02, kinetic_speed=20.0,
                kinetic_commit=True, commit_enabled=True)

        self.assertEqual('crushed', proposal['status'])
        self.assertEqual(((22, 37, None),), proposal['token'])
        self.assertTrue(proposal['requires_commit'])
        self.assertEqual('crushed', committed['status'])
        self.assertEqual(proposal['token'], committed['token'])
        self.assertTrue(committed['accepted_now'])

    def test_felled_column_never_blocks_and_keeps_its_resting_obb(self):
        destructibles_sensor.xrange = range
        filename = 'content/Environment/test/normal/lod0/pole.model'
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'falling',
                'boxes': [[-0.25, 0.0, -0.25, 0.25, 8.0, 0.25, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename.lower()]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        chunk_translation = _Vector()
        initial_matrix = _ItemMatrix(_Vector(0.0, 0.0, 4.0))
        current = [initial_matrix]
        matrix_queries = []
        boxes = destructibles_sensor._world_catalog_boxes(
            record, initial_matrix, chunk_translation, math_module, 0)
        instance = {
            'filename': filename.lower(), 'kind': 'falling',
            'boxes': boxes, 'item_scale': 1.0, 'box_index': 0,
            'chunk_translation': (0.0, 0.0, 0.0),
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 37): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 37), instance)

        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        manager._DestructiblesManager__destrInitialMatrices = {
            (22, 37): initial_matrix,
        }
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.g_destructiblesAnimator = SimpleNamespace(
            _DestructiblesAnimator__bodies=[{
                'spaceID': 1, 'chunkID': 22, 'destrIndex': 37,
                'touchdownCallback': object(),
            }])
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = SimpleNamespace(
            unitVehicleMass=35000.0,
            getDescByFilename=lambda unused: {
                'type': 2, 'health': 18,
                'kineticDamageCorrection': 0.0})
        bigworld = types.ModuleType('BigWorld')
        def get_destructible_matrix(*unused):
            matrix_queries.append(tuple(unused))
            return current[0]

        bigworld.wg_getDestructibleMatrix = get_destructible_matrix
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        descriptor = _Strict1513Component(
            physics={'weight': 21000.0},
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destroyed = set()
        calls = []

        def destroy_column(*args):
            calls.append(args)
            destroyed.add((args[1], args[2], None))
            return True

        authority = SimpleNamespace(
            is_destroyed=lambda chunk, item, mat=None: (
                (chunk, item, mat) in destroyed),
            destroy_column=destroy_column)
        destructibles_sensor.set_event_sink(lambda unused: True)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld,
                              'DestructiblesCache': cache,
                              'Math': math_module}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            self.assertEqual('crushed',
                destructibles_sensor._catalog_motion_blocked(
                    1, _Vector(), 0.0, 11.5, descriptor, 10.0)['status'])
            self.assertNotIn(
                (22, 37, None),
                getattr(destructibles_sensor, 'g_offh_destr_pending', {}))
            current[0] = _ItemMatrix(
                _Vector(20.0, 0.0, 4.0), scale=1.2)
            writes = []
            with mock.patch.object(
                    sys, 'stdout',
                    SimpleNamespace(write=writes.append)):
                self.assertEqual('clear',
                    destructibles_sensor._catalog_motion_blocked(
                        1, _Vector(), 0.0, 11.5, descriptor, 10.02)['status'])
            self.assertEqual({(22, 37)},
                             destructibles_sensor.g_offh_destr_isolated_slots)
            self.assertNotIn(
                (22, 37), destructibles_sensor.g_offh_destr_instances)
            self.assertFalse(any(
                (22, 37) in members for members in
                destructibles_sensor.g_offh_destr_contact_bins.values()))
            self.assertNotIn(
                (22, 37), destructibles_sensor.g_offh_destr_falling_active)
            self.assertEqual(1, len(writes))
            self.assertIn('type=falling_scale_change', writes[0])
            current[0] = initial_matrix
            self.assertEqual('clear',
                destructibles_sensor._catalog_motion_blocked(
                    1, _Vector(), 0.0, 11.5, descriptor, 10.04)['status'])

        self.assertEqual(1, len(calls))
        self.assertNotIn(
            (22, 37), destructibles_sensor.g_offh_destr_falling_active)
        self.assertEqual(1, len(matrix_queries))

    def test_streamed_identity_mismatch_isolates_both_wires_once(self):
        fence = 'content/GatesAndFences/gaf022/normal/lod0/fence.model'
        chunk_translation = _Vector(100.0, 5.0, 200.0)
        matrix = _ItemMatrix(_Vector(2.0, 0.0, 4.0))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            matrix, chunk_translation, math_module, 1000)
        destructibles_sensor.set_catalog(_catalog({
            fence: {
                'kind': 'fragile',
                'boxes': [[-0.2, 0.0, -2.0, 0.2, 1.5, 2.0, None]],
            },
        }, [list(signature) + [fence, 0, 23, 5, 1.0]]))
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
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda unused: {'type': 3, 'health': 15})
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = lambda *unused: ()
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=chunk_translation)
        bigworld.wg_getDestructibleMatrix = lambda *unused: matrix
        bigworld.wg_getDestructibleEffectCategory = mock.Mock(return_value=3)
        type_descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range

        writes = []
        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    sys, 'stdout', SimpleNamespace(write=writes.append)):
            destructibles_sensor._fell_trees_near(
                1, _Vector(102.0, 5.0, 204.0), 0.0, 0.25,
                type_descriptor)

        self.assertEqual({(22, 0), (23, 5)},
                         destructibles_sensor.g_offh_destr_isolated_slots)
        self.assertEqual({'wire_identity_mismatch'},
                         destructibles_sensor.g_offh_destr_isolation_logs)
        self.assertEqual(1, len(writes))
        self.assertIn('live=(22, 0) baked=(23, 5)', writes[0])
        bigworld.wg_getDestructibleEffectCategory.assert_called_once_with(
            1, 22, 0, -1)
        self.assertEqual({}, destructibles_sensor.g_offh_destr_instances)

    def test_late_blank_column_registration_uses_native_initial_matrix(self):
        pole = 'content/Environment/env414/normal/lod0/pole.model'
        chunk_translation = _Vector(100.0, 5.0, 200.0)
        initial = _ItemMatrix(_Vector(-3.0, 0.0, 6.0))
        current = _ItemMatrix(_Vector(30.0, 0.0, 30.0))
        decoy = 'content/Environment/env999/normal/lod0/decoy.model'
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        signature = destructibles_sensor._locator_signature(
            initial, chunk_translation, math_module, 1000)
        current_signature = destructibles_sensor._locator_signature(
            current, chunk_translation, math_module, 1000)
        catalog = _catalog({
            pole: {
                'kind': 'falling',
                'boxes': [[-0.3, 0.0, -0.3, 0.3, 9.0, 0.3, None]],
            },
            decoy: {
                'kind': 'falling',
                'boxes': [[-2.0, 0.0, -2.0, 2.0, 2.0, 2.0, None]],
            },
        }, [list(signature) + [pole, 0, 22, 0, 1.0],
            list(current_signature) + [decoy, 0, 23, 0, 1.0]])
        manager = _Manager()
        manager.space_id = 1
        manager.set_chunk_count(22, 1)
        manager._DestructiblesManager__destrInitialMatrices = {
            (22, 0): initial,
        }
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = manager
        area.g_destructiblesAnimator = SimpleNamespace(
            _DestructiblesAnimator__bodies=[])
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.chunkIDFromPosition = lambda unused: 22
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda value: (
                {'type': 2, 'health': 18}
                if value in (pole, decoy) else None))
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkMatrix = lambda *unused: SimpleNamespace(
            translation=chunk_translation)
        bigworld.wg_getDestructibleMatrix = lambda *unused: current
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: 2
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range
        for chunk_names in ((), (pole,)):
            destructibles_sensor.set_catalog(catalog)
            destructibles_sensor.g_offh_destr_runtime_space = 1
            destructibles_sensor.note_destroyed(
                'column', 22, 0, None, 5.0)
            bigworld.wg_getChunkDestrFilenames = (
                lambda *unused: chunk_names)

            with mock.patch.dict(
                    sys.modules, {'AreaDestructibles': area,
                                  'BigWorld': bigworld, 'Math': math_module}):
                destructibles_sensor._fell_trees_near(
                    1, _Vector(97.0, 5.0, 206.0), 0.0, 0.25,
                    descriptor)

            instance = destructibles_sensor.g_offh_destr_instances[(22, 0)]
            self.assertEqual(pole.lower(), instance['filename'])
            self.assertEqual('falling', instance['kind'])
            self.assertEqual(0, instance['box_index'])
            self.assertEqual(
                (100.0, 5.0, 200.0), instance['chunk_translation'])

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
        area.g_cache = SimpleNamespace(
            getDescByFilename=lambda unused: None)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_getChunkDestrFilenames = mock.Mock(return_value=())
        bigworld.wg_getChunkMatrix = mock.Mock(return_value=
            SimpleNamespace(translation=_Vector()))
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        math_module.Matrix = lambda value: value
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None))))
        destructibles_sensor.xrange = range
        return (manager, mapper, area, bigworld, math_module, descriptor)

    def test_empty_swept_cells_avoid_repeating_full_chunk_scan_for_30_tanks(self):
        (unused_manager, mapper, area, bigworld, math_module,
         descriptor) = self._empty_catalog_scan_fixture()

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}):
            for index in range(30):
                destructibles_sensor._fell_trees_near(
                    1, _Vector(float(index) * 0.01, 0.0, 0.0),
                    0.0, 6.0, descriptor)

        # The first exact sweep maps current/forward and the surrounding 3x3
        # chunks. Later tanks only validate the native current chunk while the
        # complete streamed registry and the same empty swept cells are valid.
        bigworld.wg_getChunkDestrFilenames.assert_called_once_with(1, 22)
        bigworld.wg_getChunkMatrix.assert_called_once_with(1, 22)
        counts = destructibles_sensor.registry_counts()
        self.assertEqual(29, counts['receipt_proximity_hits'])
        self.assertEqual(1, counts['receipt_proximity_misses'])
        self.assertEqual(1, counts['receipt_proximity_stores'])
        self.assertEqual(1, counts['receipt_proximity_entries'])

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

    def test_below_speed_scan_keeps_registration_and_resumes_contact_on_acceleration(self):
        (manager, unused_mapper, area, bigworld, math_module,
         descriptor) = self._non_fellable_catalog_scan_fixture('fragile', 3)
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area,
                'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(destructibles_sensor._native_geometry, 'body',
                    return_value=([], 0, False)) as body:
            for speed in (0., .99, -.99):
                destructibles_sensor._fell_trees_near(1, _Vector(), 0., speed, descriptor)
            self.assertIn(22, destructibles_sensor.g_offh_tree_state['chunks'])
            body.assert_not_called()
            self.assertEqual(0, destructibles_sensor.registry_counts()['receipt_proximity_entries'])
            for speed in (1., -1.):
                destructibles_sensor._fell_trees_near(1, _Vector(), 0., speed, descriptor)
                self.assertGreater(body.call_count, 0)
                body.reset_mock()
                destructibles_sensor.g_offh_destr_empty_proximity_receipts = {
                    'entries': {}, 'order': []}
            destructibles_sensor.g_offh_tree_state['publish_pending'][(22, 123)] = {}
            destructibles_sensor._fell_trees_near(1, _Vector(), 0., 0., descriptor)
            self.assertGreater(body.call_count, 0)

    def test_non_fellable_receipt_retires_when_streaming_adds_a_nearby_tree(self):
        (manager, unused_mapper, area, bigworld, math_module,
         descriptor) = self._non_fellable_catalog_scan_fixture('fragile', 3)
        tree = 'speedtree/test/arriving-tree.spt'
        with mock.patch.dict(sys.modules, {
                'AreaDestructibles': area, 'BigWorld': bigworld,
                'Math': math_module}):
            destructibles_sensor._fell_trees_near(1, _Vector(), 0., 6., descriptor)
            destructibles_sensor._fell_trees_near(1, _Vector(), 0., 6., descriptor)
            manager.set_chunk_count(22, 2)
            bigworld.wg_getChunkDestrFilenames.return_value = ('known.model', tree)
            area.g_cache.getDescByFilename = lambda filename: {
                'type': 1 if filename == tree else 3, 'health': 20, 'mass': 100}
            bigworld.wg_getDestructibleEffectCategory.side_effect = (
                lambda space, chunk, item, module: 1 if item == 1 else 3)
            bigworld.wg_getDestructibleMatrix.side_effect = (
                lambda space, chunk, item: _ItemMatrix(
                    _Vector(6. if item == 1 else 0., 0., 2.)))
            # This tree is outside the occupied hull and speed is zero. It is
            # still a potential later contact and must prevent an empty receipt.
            destructibles_sensor._fell_trees_near(1, _Vector(), 0., 0., descriptor)
        self.assertEqual(2, destructibles_sensor.g_offh_tree_state['chunks'][22]['count'])
        counts = destructibles_sensor.registry_counts()
        self.assertEqual(1, counts['receipt_proximity_hits'])
        self.assertEqual(1, counts['receipt_proximity_invalidated'])
        self.assertEqual(1, counts['receipt_proximity_stores'])
        self.assertEqual(0, counts['receipt_proximity_entries'])

    def test_non_fellable_receipt_keeps_local_generation_and_active_column_guards(self):
        for mutation in ('local_cell', 'chunk', 'unload', 'active_column', 'catalog'):
            with self.subTest(mutation=mutation):
                (manager, mapper, area, bigworld, math_module,
                 descriptor) = self._non_fellable_catalog_scan_fixture('fragile', 3)
                with mock.patch.dict(sys.modules, {
                        'AreaDestructibles': area, 'BigWorld': bigworld,
                        'Math': math_module}):
                    destructibles_sensor._fell_trees_near(1, _Vector(), 0., 6., descriptor)
                    destructibles_sensor._fell_trees_near(1, _Vector(), 0., 6., descriptor)
                    if mutation == 'local_cell':
                        destructibles_sensor._bump_spatial_revision_1513(bin_keys=((0, 0),))
                    elif mutation == 'chunk':
                        destructibles_sensor._bump_spatial_revision_1513(chunk_ids=(22,))
                    elif mutation == 'unload':
                        manager._DestructiblesManager__loadedChunkIDs.pop(22)
                    elif mutation == 'active_column':
                        destructibles_sensor.g_offh_destr_falling_active = {
                            (22, 99): {'last_refresh': None}}
                    else:
                        destructibles_sensor.set_catalog(_catalog({
                            'known.model': {'kind': 'fragile',
                                'boxes': [[-2, -1, -1, 2, 1, 1, None]]}}))
                    destructibles_sensor._fell_trees_near(1, _Vector(), 0., 6., descriptor)

    def test_empty_swept_cell_receipt_waits_for_streaming_completion(self):
        (manager, mapper, area, bigworld, math_module,
         descriptor) = self._empty_catalog_scan_fixture(streamed=False)

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            manager.set_chunk_count(22, 0)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)

        # Pending scans must retry the full native mapping. Only the fourth
        # call may reuse the empty receipt created after streaming completed.
        bigworld.wg_getChunkDestrFilenames.assert_called_once_with(1, 22)

    def test_empty_swept_cell_receipt_drops_on_chunk_unload(self):
        (manager, mapper, area, bigworld, math_module,
         descriptor) = self._empty_catalog_scan_fixture()

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            del manager._DestructiblesManager__loadedChunkIDs[22]
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)

        self.assertNotIn(
            22, destructibles_sensor.g_offh_tree_state['chunks'])
        counts = destructibles_sensor.registry_counts()
        self.assertEqual(1, counts['receipt_proximity_hits'])
        self.assertEqual(2, counts['receipt_proximity_misses'])
        self.assertEqual(1, counts['receipt_proximity_invalidated'])
        self.assertEqual(0, counts['receipt_proximity_entries'])

    def test_empty_swept_cell_receipt_counts_native_count_change_as_miss(self):
        (manager, mapper, area, bigworld, math_module,
         descriptor) = self._empty_catalog_scan_fixture()
        bigworld.wg_getDestructibleMatrix = mock.Mock(
            return_value=_ItemMatrix())
        bigworld.wg_getDestructibleEffectCategory = lambda *unused: -1

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            manager.set_chunk_count(22, 1)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)

        counts = destructibles_sensor.registry_counts()
        self.assertEqual(1, counts['receipt_proximity_hits'])
        self.assertEqual(2, counts['receipt_proximity_misses'])
        self.assertEqual(2, counts['receipt_proximity_stores'])
        self.assertEqual(1, counts['receipt_proximity_invalidated'])
        self.assertEqual(1, counts['receipt_proximity_entries'])

    def test_empty_swept_cell_receipt_invalidates_on_own_chunk_change(self):
        (unused_manager, mapper, area, bigworld, math_module,
         descriptor) = self._empty_catalog_scan_fixture()

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            destructibles_sensor._bump_spatial_revision_1513(
                chunk_ids=(22,))
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)

        counts = destructibles_sensor.registry_counts()
        self.assertEqual(1, counts['receipt_proximity_hits'])
        self.assertEqual(1, counts['receipt_proximity_invalidated'])

    def test_empty_swept_cell_receipt_is_not_used_while_a_column_moves(self):
        (unused_manager, mapper, area, bigworld, math_module,
         descriptor) = self._empty_catalog_scan_fixture()

        with mock.patch.dict(
                sys.modules, {'AreaDestructibles': area,
                              'BigWorld': bigworld, 'Math': math_module}):
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)
            destructibles_sensor.g_offh_destr_falling_active = {
                (22, 7): {'last_refresh': None},
            }
            destructibles_sensor._fell_trees_near(
                1, _Vector(), 0.0, 6.0, descriptor)

        # A moving column can enter a previously empty cell. It therefore
        # keeps the complete scan live until its final indexed pose settles.

    def test_hull_guard_reads_generation_cache_after_empty_receipt_reuse(self):
        (unused_manager, unused_mapper, unused_area, unused_bigworld,
         unused_math, descriptor) = self._empty_catalog_scan_fixture()
        destructibles_sensor.g_offh_destr_instances = {}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        authority = SimpleNamespace(
            is_destroyed=lambda *unused: False)
        identity = (22, 7)
        boxes = (((0.0, 0.0, 3.0),
                  ((0.5, 0.0, 0.0), (0.0, 1.0, 0.0),
                   (0.0, 0.0, 0.5)), None),)

        with mock.patch.object(
                destructibles_sensor, '_get_destr_authority',
                return_value=authority):
            # The first empty scan installs the fast receipt used by player and
            # Bot pose guards.  A later full sweep can prove an unidentified
            # native model without adding it to the registered contact bins.
            self.assertFalse(destructibles_sensor._catalog_hull_contact(
                _Vector(), 0.0, 6.0, descriptor, 0.04))
            destructibles_sensor.g_offh_destr_unresolved_obstacles = {
                identity: (0, 0, boxes)}
            self.assertTrue(destructibles_sensor._catalog_hull_contact(
                _Vector(), 0.0, 6.0, descriptor, 0.04))
            self.assertTrue(destructibles_sensor._catalog_hull_contact(
                _Vector(), 0.0, 6.0, descriptor, 0.04))

        counts = destructibles_sensor.registry_counts()
        self.assertEqual(2, counts['receipt_contact_hits'])
        self.assertEqual(1, counts['receipt_contact_misses'])

    def test_new_exact_contact_invalidates_empty_catalog_hull_receipt(self):
        (unused_manager, unused_mapper, unused_area, unused_bigworld,
         unused_math, descriptor) = self._empty_catalog_scan_fixture()
        destructibles_sensor.g_offh_destr_instances = {}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        self.assertFalse(destructibles_sensor._catalog_hull_contact(
            _Vector(), 0.0, 6.0, descriptor, 0.04))
        instance = {
            'filename': 'known.model',
            'descriptor_filename': 'known.model',
            'kind': 'fragile',
            'item_scale': 1.0,
            'boxes': (((0.0, 0.0, 3.8),
                       ((0.25, 0.0, 0.0), (0.0, 0.5, 0.0),
                        (0.0, 0.0, 0.25)), None),),
        }
        destructibles_sensor.g_offh_destr_instances[(22, 7)] = instance
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 7), instance)

        self.assertTrue(destructibles_sensor._catalog_hull_contact(
            _Vector(), 0.0, 6.0, descriptor, 0.04))
        counts = destructibles_sensor.registry_counts()
        self.assertEqual(2, counts['receipt_contact_misses'])
        self.assertEqual(1, counts['receipt_contact_stores'])
        self.assertEqual(1, counts['receipt_contact_invalidated'])
        self.assertEqual(0, counts['receipt_contact_entries'])

    def test_lateral_catalog_sweep_excludes_rotated_hull_false_region(self):
        self._empty_catalog_scan_fixture()
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -4.0), (1.6, 1.0, 6.0), None))))
        instance = {
            'filename': 'known.model',
            'descriptor_filename': 'known.model',
            'kind': 'fragile',
            'item_scale': 1.0,
            'boxes': (((5.5, 0.0, 0.0),
                       ((0.25, 0.0, 0.0), (0.0, 0.5, 0.0),
                        (0.0, 0.0, 0.25)), None),),
        }
        destructibles_sensor.g_offh_destr_instances = {(22, 7): instance}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 7), instance)

        self.assertFalse(destructibles_sensor._catalog_hull_contact(
            _Vector(), 0.0, 5.0, descriptor, 0.2,
            motion_yaw=math.pi * 0.5))

    def test_lateral_catalog_sweep_keeps_long_hull_corner_in_both_directions(
            self):
        self._empty_catalog_scan_fixture()
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -4.0), (1.6, 1.0, 6.0), None))))

        for item_index, motion_yaw, contact_x in (
                (7, math.pi * 0.5, 2.5),
                (8, -math.pi * 0.5, -2.5)):
            instance = {
                'filename': 'known.model',
                'descriptor_filename': 'known.model',
                'kind': 'fragile',
                'item_scale': 1.0,
                'boxes': (((contact_x, 0.0, 5.5),
                           ((0.25, 0.0, 0.0), (0.0, 0.5, 0.0),
                            (0.0, 0.0, 0.25)), None),),
            }
            destructibles_sensor.g_offh_destr_instances = {
                (22, item_index): instance}
            destructibles_sensor.g_offh_destr_contact_bins = {}
            destructibles_sensor._index_catalog_instance_1513(
                destructibles_sensor.g_offh_destr_contact_bins,
                (22, item_index), instance)

            self.assertTrue(destructibles_sensor._catalog_hull_contact(
                _Vector(), 0.0, 5.0, descriptor, 0.2,
                motion_yaw=motion_yaw))

    def test_diagonal_swept_zonotope_excludes_its_empty_aabb_corner(self):
        bbox = ((-1.6, -1.0, -4.0), (1.6, 1.0, 6.0), None)
        swept = destructibles_sensor._vehicle_swept_box(
            _Vector(), 0.0, 5.0, bbox, 1.0, motion_yaw=0.55)
        bounds = destructibles_sensor._box_xz_bounds(swept)
        outside = (
            (-1.5, 0.0, 6.7),
            ((0.05, 0.0, 0.0), (0.0, 0.5, 0.0),
             (0.0, 0.0, 0.05)), None)

        self.assertLess(bounds[0], outside[0][0])
        self.assertGreater(bounds[1], outside[0][0])
        self.assertLess(bounds[2], outside[0][2])
        self.assertGreater(bounds[3], outside[0][2])
        self.assertFalse(destructibles_sensor._boxes_intersect(
            swept, outside))

    def test_lateral_catalog_contact_invalidates_warm_empty_receipt(self):
        self._empty_catalog_scan_fixture()
        descriptor = _Strict1513Component(
            hull=_Strict1513Component(
                hitTester=SimpleNamespace(bbox=(
                    (-1.6, -1.0, -4.0), (1.6, 1.0, 6.0), None))))
        destructibles_sensor.g_offh_destr_instances = {}
        destructibles_sensor.g_offh_destr_contact_bins = {}
        self.assertFalse(destructibles_sensor._catalog_hull_contact(
            _Vector(), 0.0, 5.0, descriptor, 0.2,
            motion_yaw=math.pi * 0.5))
        instance = {
            'filename': 'known.model',
            'descriptor_filename': 'known.model',
            'kind': 'fragile',
            'item_scale': 1.0,
            'boxes': (((2.5, 0.0, 5.5),
                       ((0.25, 0.0, 0.0), (0.0, 0.5, 0.0),
                        (0.0, 0.0, 0.25)), None),),
        }
        destructibles_sensor.g_offh_destr_instances[(22, 7)] = instance
        destructibles_sensor._index_catalog_instance_1513(
            destructibles_sensor.g_offh_destr_contact_bins,
            (22, 7), instance)

        self.assertTrue(destructibles_sensor._catalog_hull_contact(
            _Vector(), 0.0, 5.0, descriptor, 0.2,
            motion_yaw=math.pi * 0.5))
        counts = destructibles_sensor.registry_counts()
        self.assertEqual(1, counts['receipt_contact_invalidated'])
