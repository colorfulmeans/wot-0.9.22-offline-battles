import math
from pathlib import Path
import sys
import types
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
CLIENT_SCRIPTS = (
    ROOT / 'src' / 'res' / 'scripts' / 'client')
sys.path.insert(0, str(CLIENT_SCRIPTS))

from gui.mods.offline_lan_0922 import destructibles_sensor, world_collision, tank_collision
from gui.mods.offline_lan_0922 import native_destructibles, native_world
import native_host

# The scenario contracts of the retired Python world law run against the
# native stage in tools/native_world_contracts.py. These cases test the
# Python engine frontier the stage dispatches to.


class _Vector(object):
    def __init__(self, x=0.0, y=0.0, z=0.0):
        if not isinstance(x, (int, float)):
            x, y, z = x.x, x.y, x.z
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, other):
        return _Vector(self.x + other.x, self.y + other.y,
                       self.z + other.z)

    def __sub__(self, other):
        return _Vector(self.x - other.x, self.y - other.y,
                       self.z - other.z)

    @property
    def length(self):
        return math.sqrt(self.x * self.x + self.y * self.y +
                         self.z * self.z)

    def scale(self, value):
        return _Vector(self.x * value, self.y * value, self.z * value)

    def normalise(self):
        length = self.length
        if length:
            self.x /= length
            self.y /= length
            self.z /= length


def _vertical_ray(start, end):
    return (abs(start.x - end.x) < 1.0e-9 and
            abs(start.z - end.z) < 1.0e-9)


class _Strict1513Component(object):
    """Attribute-only stand-in for #1513's ``NoLegacyStuff`` mixin."""

    def __init__(self, **values):
        self.__dict__.update(values)
        if 'hull' in values and 'chassis' not in values:
            self.chassis = _Strict1513Component(
                hullPosition=(0.0, 0.0, 0.0),
                hitTester=self.hull.hitTester)

    def _forbidden(self, *unused_args, **unused_kwargs):
        raise AssertionError('Operation is not allowed')

    get = _forbidden
    __contains__ = _forbidden
    __getitem__ = _forbidden
    __iter__ = _forbidden
    items = _forbidden
    keys = _forbidden
    values = _forbidden


def _miss_mat_info_1513(*unused):
    return False, _Vector(), _Vector(), 0, '', 0, 0


def _catalog(resources):
    return {
        'format': 'offline-lan-0922-destructible-catalog',
        'version': 1,
        'game_version': '0.9.22',
        'map': '06_ensk',
        'locator_quantization': 1000,
        'resources': resources,
    }


class _ItemMatrix(object):
    def __init__(self, translation=None):
        self.translation = translation or _Vector()

    def applyVector(self, point):
        return _Vector(point.x, point.y, point.z)

    def applyPoint(self, point):
        return self.translation + self.applyVector(point)


class WorldCollisionTests(unittest.TestCase):

    def test_combat_timing_preserves_recasts_and_every_native_argument(self):
        from gui.mods.offline_lan_0922 import worker_diagnostics

        def snapshot(result):
            verdict, native = result
            calls = []
            for call in native.call_args_list:
                calls.append(tuple(
                    (value.x, value.y, value.z) if isinstance(value, _Vector)
                    else tuple(value(*key) for key in
                               [(75, 0, 37 + i, 22) for i in range(5)] +
                               [(111, 0, 50000, 22)]) if callable(value)
                    else value for value in call.args))
            return verdict, calls

        for centers, wall in (((2.0,), None), ((2.0, 5.0), 8.0),
                              ((2.0, 3.0, 4.0, 5.0, 6.0), None)):
            with self.subTest(centers=centers, wall=wall):
                baseline = snapshot(self._run_soft_recast(centers, wall))
                diagnostic = worker_diagnostics.WorkerCombatDiagnostics(
                    lambda: 1.0)
                diagnostic.begin_frame(1, 10.0, 'collision')
                measured = snapshot(worker_diagnostics.call(
                    diagnostic, 'bot.physics', self._run_soft_recast,
                    centers, wall))
                row = diagnostic.finish_frame()
                self.assertEqual(baseline, measured)
                self.assertEqual(len(measured[1]),
                                 sum(value['calls'] for name, value in
                                     row['stages'].items() if name in (
                                         'native.motion.ray',
                                         'native.destructible.ray')))
                self.assertIn('motion.destroy_recast', row['stages'])
                self.assertIsNone(worker_diagnostics.current())

    def tearDown(self):
        destructibles_sensor.set_event_sink(None)
        destructibles_sensor.set_catalog(None)

    def _soft_recast_fixture(self, centers, hard_wall=None, hard_wall_flags=0):
        """Install exact soft OBBs and a native ray that retains their skins."""
        filename = 'content/environment/test/normal/lod0/soft-item.model'
        destructibles_sensor.xrange = range
        destructibles_sensor.set_catalog(_catalog({
            filename: {
                'kind': 'fragile',
                'boxes': [[-0.4, -0.2, -0.5, 0.4, 1.5, 0.5, None]],
            },
        }))
        record = destructibles_sensor._destructible_catalog[
            'resources'][filename]
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector
        instances = {}
        bins = {}
        for index, center_z in enumerate(centers):
            boxes = destructibles_sensor._world_catalog_boxes(
                record, _ItemMatrix(_Vector(0.0, 0.0, center_z)),
                _Vector(), math_module)
            identity = (22, 37 + index)
            instance = {
                'filename': filename,
                'descriptor_filename': filename,
                'kind': 'fragile',
                'boxes': boxes,
                'item_scale': 1.0,
            }
            instances[identity] = instance
            destructibles_sensor._index_catalog_instance_1513(
                bins, identity, instance)
        destructibles_sensor.g_offh_destr_instances = instances
        destructibles_sensor.g_offh_destr_contact_bins = bins

        normal = _Vector(0.0, 0.0, -1.0)

        def collide(unused_space, start, end, mask, keep=None):
            if end.z <= start.z:
                return None
            hits = []
            for index, center_z in enumerate(centers):
                entry = float(center_z) - 0.5
                exit_point = float(center_z) + 0.5
                if (start.z <= exit_point and end.z >= entry and
                        (keep is None or keep(75, 0, 37 + index, 22))):
                    hits.append(max(start.z, entry))
            if (hard_wall is not None and
                    not hard_wall_flags & mask and
                    start.z <= float(hard_wall) <= end.z and
                    (keep is None or keep(111, hard_wall_flags, 50000, 22))):
                hits.append(float(hard_wall))
            if not hits:
                return None
            hit_z = min(hits)
            return (_Vector(start.x, start.y, hit_z), normal, 75)

        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = mock.Mock(side_effect=collide)
        # The extension's index mirrors this catalog and its box probe
        # measures the fixture's boxes.
        self.native = native_host.install(self)
        native_destructibles.reset()
        self.addCleanup(native_destructibles.reset)
        area = types.ModuleType('AreaDestructibles')
        area.g_destructiblesManager = object()
        area.DESTR_TYPE_TREE = 1
        area.DESTR_TYPE_FALLING_ATOM = 2
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        area.g_cache = types.SimpleNamespace(
            unitVehicleMass=10000.0,
            getDescByFilename=lambda unused: {
                'type': area.DESTR_TYPE_FRAGILE,
                'health': 5,
                'kineticDamageCorrection': 1.0,
            })
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = (
            lambda scale, health: scale * health)
        # The accepted-key ledger stays empty unless a case fills it, so no
        # broken skin is hidden from a recast by default.
        authority = types.SimpleNamespace(
            is_destroyed=mock.Mock(return_value=False),
            destroyed_keys=lambda unused_chunk_id: set(),
            destroy_fragile=mock.Mock(return_value=True))
        descriptor = _Strict1513Component(physics={'weight': 10000.0})
        return (bigworld, math_module, area, cache, authority,
                descriptor, normal)

    def _run_soft_recast(self, centers, hard_wall=None, hard_wall_flags=0):
        (bigworld, math_module, area, cache, authority,
         descriptor, normal) = self._soft_recast_fixture(
             centers, hard_wall, hard_wall_flags)
        start = _Vector(0.0, 0.7, 0.0)
        end = _Vector(0.0, 0.7, 10.0)
        collision = (_Vector(0.0, 0.7, float(centers[0]) - 0.5),
                     normal, 75)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    world_collision, '_try_destroy_solid_hit',
                    return_value=True) as destroy, \
                mock.patch.object(
                    destructibles_sensor, 'note_destroyed') as note, \
                mock.patch.object(
                    destructibles_sensor, '_publish_destroyed') as publish:
            cleared = world_collision._destroy_and_recast(
                1, start, end, collision, 0.0, 20.0, descriptor)

        destroy.assert_called_once_with(
            1, start, collision[0], normal, 0.0, 20.0, descriptor)
        authority.destroy_fragile.assert_not_called()
        note.assert_not_called()
        publish.assert_not_called()
        return cleared, bigworld.wg_collideSegment

    def _run_pending_recast(self, centers, pending_indices=(),
                            destroyed_indices=(), hard_wall=None,
                            now=100.0, deadline=100.2,
                            first_kind=None):
        """Revisit a native skin after its authoritative destroy callback."""
        (bigworld, math_module, area, cache, authority,
         descriptor, normal) = self._soft_recast_fixture(
             centers, hard_wall)
        identities = tuple((22, 37 + index)
                           for index in range(len(centers)))
        pending_identities = set(identities[index]
                                 for index in pending_indices)
        destroyed_identities = set(identities[index]
                                   for index in destroyed_indices)
        destructibles_sensor.g_offh_destr_pending = dict(
            ((identity[0], identity[1], None), float(deadline))
            for identity in pending_identities)
        authority.is_destroyed.side_effect = (
            lambda chunk_id, item_index, unused_mat_kind:
            (chunk_id, item_index) in destroyed_identities)
        bigworld.time = mock.Mock(return_value=float(now))
        if first_kind is not None:
            destructibles_sensor.g_offh_destr_instances[
                identities[0]]['kind'] = first_kind

        start = _Vector(0.0, 0.7, 0.0)
        end = _Vector(0.0, 0.7, 10.0)
        collision = (_Vector(0.0, 0.7, float(centers[0]) - 0.5),
                     normal, 75)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    world_collision, '_try_destroy_solid_hit',
                    return_value=False) as destroy, \
                mock.patch.object(
                    destructibles_sensor, 'note_destroyed') as note, \
                mock.patch.object(
                    destructibles_sensor, '_publish_destroyed') as publish:
            cleared = world_collision._destroy_and_recast(
                1, start, end, collision, 0.0, 0.0, descriptor)

        return (cleared, bigworld.wg_collideSegment, authority, destroy,
                note, publish)

    def test_disabled_index_leaves_every_prop_solid_to_the_world_stage(self):
        """A disabled index hides, identifies and crushes nothing.

        The stage's own dispatch sees the accepted prop's skin as a hit and
        its destroy/recast verdict is hard, while empty space stays clear.
        """
        (bigworld, math_module, area, cache, authority,
         descriptor, normal) = self._soft_recast_fixture((4.0,))
        # The prop is already accepted as broken: an available index hides
        # its skin from the sweep.
        authority.is_destroyed.return_value = True
        authority.destroyed_keys = (
            lambda chunk_id: {(37, None)} if chunk_id == 22 else set())
        bigworld.wg_getMatInfoNearPoint = mock.Mock(
            return_value=_miss_mat_info_1513())
        start = _Vector(0.0, 0.7, 0.0)
        end = _Vector(0.0, 0.7, 10.0)
        a, b, short = (0.0, 0.7, 0.0), (0.0, 0.7, 10.0), (0.0, 0.7, 3.0)
        writes = []

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            live = destructibles_sensor.prepare_horizontal_collision_filter(
                start, end)
            self.assertFalse(live(75, 0, 37, 22))
            self.assertIsNone(world_collision._collide_horizontal(
                1, start, end))
            # A rejected mutation disables the index until the registry
            # resets; it is reported once.
            self.native.script(
                'destr_update', lambda handle, opcode, payload: 0)
            with mock.patch.object(
                    sys, 'stdout', types.SimpleNamespace(write=writes.append)):
                native_destructibles.drop(22, 37)
                native_destructibles.drop(22, 37)
            self.assertFalse(native_destructibles.available())
            # A filter prepared earlier now keeps the skin too.
            self.assertTrue(live(75, 0, 37, 22))
            # The native stage's calls: prepare the lane filter, cast the
            # lanes, then ask the frontier to destroy and recast the hit.
            state = [world_collision._UNPREPARED_COLLISION_FILTER, None]
            dispatch = native_world._WorldDispatch((
                world_collision, None, state, _Vector, start, 0.0,
                (-1.6, 1.6, 3.6, 3.6), None, None, 1, 20.0, descriptor,
                [False], True, 20.0, True, None, {},
                destructibles_sensor.ground_filter_batch_1513(),
                bigworld)).dispatch
            prepared = dispatch(1, ((a, b),))
            lanes = dispatch(3, ((a, b, 0), (a, short, 0)))
            verdict = dispatch(5, ((a, b, lanes[0][2]),))

        self.assertEqual(1, sum(
            'native destructible index disabled' in line for line in writes))
        self.assertIsNone(prepared)
        self.assertIsNone(state[0])
        self.assertEqual((0.0, 0.7, 3.5), lanes[0][0])
        self.assertEqual((None, None, 0, a, short), lanes[1])
        self.assertEqual((0,), verdict)
        authority.destroy_fragile.assert_not_called()
        bigworld.wg_getMatInfoNearPoint.assert_not_called()

    def test_destroyed_skin_filter_queries_the_complete_world_ray(self):
        cleared, collide = self._run_soft_recast((4.0,))

        self.assertTrue(cleared)
        self.assertEqual(2, collide.call_count)
        helper_start = collide.call_args_list[1][0][1]
        self.assertEqual(0.0, helper_start.z)

    def test_destroyed_hide_skin_then_second_soft_prop_can_clear_world_ray(self):
        cleared, collide = self._run_soft_recast((4.0, 5.1))

        self.assertTrue(cleared)
        self.assertEqual(3, collide.call_count)
        self.assertEqual(0.0, collide.call_args_list[1][0][1].z)
        self.assertEqual(0.0, collide.call_args_list[2][0][1].z)

    def test_soft_chain_keeps_wall_one_centimetre_behind_second_prop_solid(self):
        cleared, collide = self._run_soft_recast(
            (4.0, 5.1), hard_wall=5.61)

        self.assertFalse(cleared)
        self.assertEqual(3, collide.call_count)
        final_recast_start = collide.call_args_list[-1][0][1].z
        self.assertEqual(0.0, final_recast_start)
        self.assertLess(final_recast_start, 5.61)

    def test_soft_chain_recast_keeps_vehicle_only_backing_wall(self):
        # The first two hits use ordinary colliders. Changing just the initial
        # hull ray is insufficient: the recast must still see the 0x80 guard.
        cleared, collide = self._run_soft_recast(
            (4.0, 5.1), hard_wall=5.61, hard_wall_flags=0x80)
        self.assertFalse(cleared)
        self.assertEqual(3, collide.call_count)
        cleared, unused = self._run_soft_recast(
            (4.0, 5.1), hard_wall=5.61, hard_wall_flags=0x10)
        self.assertTrue(cleared)

    def test_soft_chain_over_world_recast_limit_stays_blocked(self):
        cleared, collide = self._run_soft_recast(
            (4.0, 5.1, 6.2, 7.3, 8.4))

        self.assertFalse(cleared)
        self.assertEqual(5, collide.call_count)

    def test_later_hull_lane_reuses_authority_without_second_destroy(self):
        (bigworld, math_module, area, cache, authority,
         descriptor, normal) = self._soft_recast_fixture((4.0,))
        start = _Vector(0.0, 0.7, 0.0)
        end = _Vector(0.0, 0.7, 10.0)
        collision = (_Vector(0.0, 0.7, 3.5), normal, 75)
        crush_state = [False]

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    world_collision, '_try_destroy_solid_hit',
                    return_value=True) as destroy:
            first = world_collision._destroy_and_recast(
                1, start, end, collision, 0.0, 20.0, descriptor,
                crush_state)
            second = world_collision._destroy_and_recast(
                1, start, end, collision, 0.0, 20.0, descriptor,
                crush_state)

        self.assertTrue(first)
        self.assertTrue(second)
        self.assertEqual([True], crush_state)
        destroy.assert_called_once()
        authority.destroy_fragile.assert_not_called()

    def test_pending_hide_skin_clears_next_tick_without_repeat_destroy(self):
        (cleared, collide, authority, destroy,
         note, publish) = self._run_pending_recast(
             (4.0,), pending_indices=(0,), destroyed_indices=(0,))

        self.assertTrue(cleared)
        destroy.assert_not_called()
        authority.destroy_fragile.assert_not_called()
        note.assert_not_called()
        publish.assert_not_called()
        self.assertEqual(1, collide.call_count)
        self.assertEqual(0.0, collide.call_args[0][1].z)

    def test_native_horizontal_filter_skips_only_the_broken_identity(self):
        (bigworld, math_module, area, cache, authority,
         unused_descriptor, normal) = self._soft_recast_fixture((4.0,))
        authority.destroyed_keys = lambda chunk_id: (
            set([(37, None)]) if chunk_id == 22 else set())
        start = _Vector(0.0, 0.6, 0.0)
        end = _Vector(0.0, 0.6, 10.0)
        broken_hit = (_Vector(0.0, 0.6, 3.5), normal, 75)
        wall_hit = (_Vector(0.0, 0.6, 4.8), normal, 1)

        def collide(unused_space, unused_start, unused_end, unused_mask,
                    collision_filter=None):
            if collision_filter is None:
                return broken_hit
            if collision_filter(75, 0, 37, 22):
                return broken_hit
            # The same callback keeps every unrelated native identity, so the
            # engine can return a real backing wall instead of a false clear.
            self.assertTrue(collision_filter(1, 0, -1, -1))
            return wall_hit

        bigworld.wg_collideSegment = mock.Mock(side_effect=collide)
        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            result = world_collision._collide_horizontal(1, start, end)

        self.assertIs(result, wall_hit)
        self.assertEqual(5, len(bigworld.wg_collideSegment.call_args[0]))

    def test_first_destroy_recasts_with_native_filter_without_hide_delay(self):
        (bigworld, math_module, area, cache, authority,
         descriptor, normal) = self._soft_recast_fixture((4.0,))
        accepted_keys = set()
        authority.destroyed_keys = lambda chunk_id: (
            accepted_keys if chunk_id == 22 else set())
        start = _Vector(0.0, 0.6, 0.0)
        end = _Vector(0.0, 0.6, 10.0)
        collision = (_Vector(0.0, 0.6, 3.5), normal, 75)

        def accept_destroy(*unused_args):
            accepted_keys.add((37, None))
            return True

        def collide(unused_space, unused_start, unused_end, unused_mask,
                    collision_filter=None):
            self.assertIsNotNone(collision_filter)
            self.assertFalse(collision_filter(75, 0, 37, 22))
            return None

        bigworld.wg_collideSegment = mock.Mock(side_effect=collide)
        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority), \
                mock.patch.object(
                    world_collision, '_try_destroy_solid_hit',
                    side_effect=accept_destroy) as destroy:
            cleared = world_collision._destroy_and_recast(
                1, start, end, collision, 0.0, 20.0, descriptor)

        self.assertTrue(cleared)
        destroy.assert_called_once()
        self.assertEqual(set([(37, None)]), accepted_keys)
        self.assertEqual(1, bigworld.wg_collideSegment.call_count)
        self.assertEqual(5, len(bigworld.wg_collideSegment.call_args[0]))

    def test_empty_prepared_filter_still_recasts_first_lane_fail_closed(self):
        start = _Vector(0.0, 0.6, 0.0)
        end = _Vector(0.0, 0.6, 10.0)
        normal = _Vector(0.0, 0.0, -1.0)
        collision = (_Vector(0.0, 0.6, 3.5), normal, 75)
        backing = (_Vector(0.0, 0.6, 4.8), normal, 1)
        bigworld = types.ModuleType('BigWorld')
        bigworld.wg_collideSegment = mock.Mock(return_value=backing)
        math_module = types.ModuleType('Math')
        math_module.Vector3 = _Vector

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(
                    world_collision, '_try_destroy_solid_hit',
                    return_value=True), \
                mock.patch.object(
                    world_collision, '_catalog_soft_static_path',
                    return_value=False) as classify:
            cleared = world_collision._destroy_and_recast(
                1, start, end, collision, 0.0, 20.0, object(),
                collision_filter=None)

        self.assertFalse(cleared)
        self.assertEqual(2, classify.call_count)
        self.assertEqual(1, bigworld.wg_collideSegment.call_count)
        self.assertEqual(4, len(bigworld.wg_collideSegment.call_args[0]))

    def test_pending_hide_skin_cannot_skip_wall_one_centimetre_behind(self):
        (cleared, collide, authority, unused_destroy,
         unused_note, unused_publish) = self._run_pending_recast(
             (4.0,), pending_indices=(0,), destroyed_indices=(0,),
             hard_wall=4.51)

        self.assertFalse(cleared)
        authority.destroy_fragile.assert_not_called()
        self.assertEqual(1, collide.call_count)
        recast_start = collide.call_args[0][1].z
        self.assertEqual(0.0, recast_start)
        self.assertLess(recast_start, 4.51)

    def test_broken_skin_stays_transparent_after_the_hide_window(self):
        (cleared, collide, authority, unused_destroy,
         unused_note, unused_publish) = self._run_pending_recast(
             (4.0,), pending_indices=(0,), destroyed_indices=(0,),
             now=100.2, deadline=100.2)

        self.assertTrue(cleared)
        authority.destroy_fragile.assert_not_called()
        self.assertEqual(1, collide.call_count)

    def test_broken_skin_with_kinetic_hint_never_probes_material(self):
        (bigworld, math_module, area, cache, authority,
         descriptor, normal) = self._soft_recast_fixture((4.0,))
        destructibles_sensor.g_offh_destr_pending = {
            (22, 37, None): 100.2,
        }
        authority.is_destroyed.return_value = True
        bigworld.time = mock.Mock(return_value=100.2)
        material_probe = mock.Mock(return_value=_miss_mat_info_1513())
        bigworld.wg_getMatInfoNearPoint = material_probe
        start = _Vector(0.0, 0.7, 0.0)
        end = _Vector(0.0, 0.7, 10.0)
        collision = (_Vector(0.0, 0.7, 3.5), normal, 75)

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            status = world_collision._destroy_and_recast(
                1, start, end, collision, 0.0, 1.0, descriptor,
                allow_kinetic=True, kinetic_speed=20.0)

        self.assertTrue(status)
        material_probe.assert_not_called()
        authority.destroy_fragile.assert_not_called()

    def test_world_kinetic_hint_at_hull_front_does_not_commit_catalog_prop(self):
        (bigworld, math_module, area, cache, authority,
         descriptor, normal) = self._soft_recast_fixture((4.3,))
        descriptor.hull = _Strict1513Component(
            hitTester=types.SimpleNamespace(bbox=(
                (-1.6, -1.0, -3.6), (1.6, 1.0, 3.6), None)))
        bigworld.time = mock.Mock(return_value=10.0)
        bigworld.wg_collideSegment = mock.Mock(side_effect=lambda unused_space,
            start, end, unused_mask, keep=None: (
                (_Vector(start.x, start.y, 3.8), normal, 75)
                if (end.z > start.z and start.z <= 4.8 and
                    abs(start.x) < 0.5 and
                    (keep is None or keep(75, 0, 37, 22))) else None))
        bigworld.wg_getMatInfoNearPoint = mock.Mock(
            return_value=_miss_mat_info_1513())

        with mock.patch.dict(
                sys.modules, {'BigWorld': bigworld, 'Math': math_module,
                              'AreaDestructibles': area,
                              'DestructiblesCache': cache}), \
                mock.patch.object(
                    destructibles_sensor, '_get_destr_authority',
                    return_value=authority):
            world_status = world_collision._destroy_and_recast(
                1, _Vector(0.0, 0.6, -0.5),
                _Vector(0.0, 0.6, 4.0),
                (_Vector(0.0, 0.6, 3.8), normal, 75),
                0.0, 1.0, descriptor,
                allow_kinetic=True, kinetic_speed=20.0)
            detail = destructibles_sensor._catalog_motion_blocked(
                1, _Vector(), 0.0, 1.0, descriptor, 10.0,
                dt=0.04, kinetic_speed=20.0, kinetic_commit=True)

        self.assertIn(world_status, ('kinetic', False))
        self.assertIn(detail['status'], ('approach', 'clear'))
        self.assertFalse(detail['accepted_now'])
        authority.destroy_fragile.assert_not_called()

    def test_a_felled_column_stops_blocking_the_vehicle(self):
        """Retail lets a vehicle drive over a knocked-down pole, so the
        refreshed catalog OBB must not keep acting as an obstacle."""
        (cleared, unused_collide, authority, unused_destroy,
         unused_note, unused_publish) = self._run_pending_recast(
             (4.0,), pending_indices=(0,), destroyed_indices=(0,),
             first_kind='falling')

        self.assertTrue(cleared)
        authority.destroy_fragile.assert_not_called()

    def test_a_standing_column_still_blocks_the_vehicle(self):
        (cleared, unused_collide, authority, unused_destroy,
         unused_note, unused_publish) = self._run_pending_recast(
             (4.0,), pending_indices=(), destroyed_indices=(),
             first_kind='falling')

        self.assertFalse(cleared)
        authority.destroy_fragile.assert_not_called()

    def test_active_first_contact_cannot_reach_later_pending_skin(self):
        (cleared, collide, authority, unused_destroy,
         unused_note, unused_publish) = self._run_pending_recast(
             (4.0, 5.1), pending_indices=(1,), destroyed_indices=(1,))

        self.assertFalse(cleared)
        authority.destroy_fragile.assert_not_called()
        collide.assert_not_called()

    def test_two_continuous_broken_skins_clear_with_exact_native_keys(self):
        (cleared, collide, authority, unused_destroy,
         unused_note, unused_publish) = self._run_pending_recast(
             (4.0, 5.0), pending_indices=(0, 1),
             destroyed_indices=(0, 1))

        self.assertTrue(cleared)
        authority.destroy_fragile.assert_not_called()
        self.assertEqual(2, collide.call_count)
        self.assertEqual(0.0, collide.call_args_list[0][0][1].z)
        self.assertEqual(0.0, collide.call_args_list[1][0][1].z)

    def test_report_su122a_contact_log_distinguishes_existing_edge_from_safe_departure(self):
        pos=(-196.8437635,1.4555323,-228.0199790)
        trace=dict(position=pos,yaw=-2.4260271601,pitch=.04100092,roll=-1.12e-5,
            motion_yaw=.71556549346,speed=-5.,dt=.1,
            lateral_bounds=(-1.3567670584,1.3567670584),
            extents=(1.3567670584,2.4903841019,2.2507559657))
        hit=(_Vector(-199.265976,1.9671428,-228.7384033),
             _Vector(.0091512,-.0350958,-.9993421),0)
        world_collision._record_hard_contact(trace,'solid_lane',_Vector(*pos),
                                            _Vector(-195.96,2.15,-224.94),hit)
        geometry=trace['contact_geometry']
        self.assertEqual('inward',geometry['relation'])
        self.assertLess(geometry['signed_normal_displacement'],-.3)
        self.assertAlmostEqual(1.3567670584,geometry['local_hit'][0],places=4)
        self.assertTrue(geometry['observed_only'])
        # Being inside the current footprint does not alone authorize crossing
        # a solid. The existing departure law still rejects inward movement.
        release=world_collision._translation_departing_contact(_Vector(*pos),trace['yaw'],
            (-1.3567670584,1.3567670584,2.4903841019,2.2507559657),
            world_collision._hull_pose_y(trace['pitch'],trace['roll']),
            math.sin(trace['motion_yaw'])*.5,math.cos(trace['motion_yaw'])*.5,
            height_bounds=(0.6,1.6))
        self.assertFalse(release(hit))

    def test_departing_wall_retains_inward_corner_and_unwitnessed_face(self):
        departing = world_collision._translation_departing_contact(
            _Vector(), 0.0, (-1.5, 1.5, 3.0, 3.0),
            (0.0, 1.0, 0.0), -0.4, 0.1, height_bounds=(0.6, 1.6))
        self.assertTrue(departing((_Vector(1.4, 0.6, 0), _Vector(-1, 0, 0))))
        self.assertFalse(departing((_Vector(0, 0.6, 2.9), _Vector(0, 0, -1))))
        # A new face beyond the old body has no existing-overlap proof.
        self.assertFalse(departing((_Vector(1.6, 0.6, 0), _Vector(-1, 0, 0))))
        # 164103: the centre can still be on the bridge while the occupied
        # track overlaps its edge. Outward motion reduces that overlap too.
        self.assertTrue(departing((_Vector(-1.4, 0.6, 0), _Vector(-1, 0, 0))))
        scene = types.SimpleNamespace(wg_collideSegment=mock.Mock(side_effect=(
            (_Vector(1.4, 0.6, 0), _Vector(-1, 0, 0), 0),
            (_Vector(0, 0.6, 2.9), _Vector(0, 0, -1), 0))))
        with mock.patch.dict(sys.modules, {'BigWorld': scene}):
            hit = world_collision._collide_horizontal(
                1, _Vector(1.5, 0.6, -0.1), _Vector(-0.1, 0.6, 3.0),
                collision_filter=None, departing_contact=departing)
        self.assertEqual(2, scene.wg_collideSegment.call_count)
        self.assertEqual(-1.0, hit[1].z)

    def test_near_vertical_departure_uses_rigid_inverse_and_outward_sweep(self):
        for pitch in (math.pi/2, -math.pi/2):
            axes = tank_collision.pose_axes(.7,pitch,.25)
            # A material point on a corner leaves an already overlapped wall.
            local = (1.5,.6,3.)
            start = _Vector(*[sum(local[j]*axes[j][i] for j in range(3)) for i in range(3)])
            dx,dz = .12,-.08
            hit = start+_Vector(dx*.5,0.,dz*.5)
            release = world_collision._translation_departing_contact(
                _Vector(),.7,(-1.5,1.5,3.,3.),world_collision._hull_pose_y(pitch,.25),
                dx,dz,(0.,2.),pose_axes=axes)
            self.assertTrue(release((hit,_Vector(dx,0.,dz))))
            self.assertFalse(release((hit,_Vector(-dx,0.,-dz))))

    def test_native_surface_trace_is_bounded_and_keeps_verdicts(self):
        trace = {}
        native_filter = mock.Mock(side_effect=lambda material, *unused: material % 2)
        traced = world_collision._trace_collision_filter(native_filter, trace)
        for repeat in range(2):
            for index in range(24):
                self.assertEqual(index % 2, traced(index, 0, index, 22))
        self.assertEqual(48, native_filter.call_count)
        self.assertEqual(16, len(trace['native_surface_candidates']))
        self.assertIs(native_filter,
                      world_collision._trace_collision_filter(native_filter, None))
        self.assertIsNone(world_collision._trace_collision_filter(None, {}))

    def test_unprintable_world_error_still_records_the_rejection(self):
        # A guard skipped the whole trace update when str() of the error
        # raised, as it does on Python 2 for a non-ASCII message, so the
        # blocked motion carried no reason.
        non_ascii = 'missing ' + chr(0x6e38) + chr(0x620f) + ' file'

        class Python2Text(RuntimeError):
            def __str__(self):
                raise UnicodeEncodeError(
                    'ascii', non_ascii, 8, 9, 'ordinal not in range(128)')

        trace = {}
        with mock.patch.object(native_world, 'run',
                               side_effect=Python2Text()), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            verdict = world_collision.check_horizontal_collision(
                types.ModuleType('BigWorld'), types.ModuleType('Math'), 1,
                _Vector(), 0.0, _Vector(0.0, 0.0, 1.0), return_status=True,
                trace=trace)
        self.assertEqual('hard', verdict)
        self.assertEqual('native_world_error', trace.get('reason'))
        self.assertEqual('Python2Text', trace.get('error'))

if __name__ == '__main__':
    unittest.main()
