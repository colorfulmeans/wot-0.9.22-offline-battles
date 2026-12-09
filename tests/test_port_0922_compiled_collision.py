"""Native #1513 report contacts with callback order deliberately reversed."""
import json
import math
import types
import unittest
from unittest import mock

from test_port_0922_destructibles import (
    ROOT, _Vector as V, _ItemMatrix, destructibles_sensor as sensor)
from gui.mods.offline_lan_0922 import vehicle_physics
from runtime_bundle_fixture import with_runtime


class CompiledCollisionTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(sensor.set_catalog, None)
        data = json.loads((ROOT / 'destructibles/02_malinovka.json').read_text())
        sensor.set_catalog(data)
        self.state = mock.patch.dict(sensor.__dict__, {
            'xrange': range, 'g_offh_destr_instances': {},
            'g_offh_destr_contact_bins': {}, 'g_offh_destr_speculative': set(),
            'g_offh_destr_isolated_chunks': set(),
            'g_offh_destr_isolated_slots': set()})
        self.state.start()
        self.addCleanup(self.state.stop)
        for row in data['instances']:
            if row[14] != 32636:
                continue
            record = data['resources'][row[12]]
            identity = tuple(row[14:16])
            instance = dict(filename=row[12].lower(), kind=record['kind'],
                boxes=sensor._baked_world_boxes_1513(
                    record, row[:12], row[13], data['locator_quantization']),
                item_scale=row[16], box_index=row[13])
            sensor.g_offh_destr_instances[identity] = instance
            sensor._index_catalog_instance_1513(
                sensor.g_offh_destr_contact_bins, identity, instance)
        self.broken = set((32636, item, material)
                          for item in range(23, 27) for material in (73, 74))
        authority = types.SimpleNamespace(is_destroyed=lambda *key: key in self.broken)
        patch = mock.patch.object(sensor, '_get_destr_authority', return_value=authority)
        patch.start()
        self.addCleanup(patch.stop)
        self.contacts = json.loads((ROOT / 'tests/fixtures/malinovka_073639_contacts.json').read_text())

    @staticmethod
    def native(surfaces):
        def collide(space, start, end, flags, keep=None):
            direction = end - start
            length = direction.length
            if not length:
                return None
            direction.normalise()
            found = []
            for point, identity in reversed(surfaces):
                delta = point - start
                distance = delta.x * direction.x + delta.y * direction.y + delta.z * direction.z
                if -1e-7 <= distance <= length + 1e-7 and (keep is None or keep(*identity)):
                    found.append((distance, point))
            return (min(found, key=lambda value: value[0])[1], V(1, 0, 0)) if found else None
        return collide

    def evidence(self, contact):
        start, end, hit = (V(contact[name]) for name in ('ray_start', 'ray_end', 'hit'))
        candidate = sensor._catalog_candidate_on_ray_1513(hit, start, end)
        alias = next(tuple(value[:4]) for value in contact['native_surface_candidates']
                     if value[0] == candidate[2] and value[1] & 128)
        return start, end, hit, candidate, alias

    def query(self, start, end, surfaces):
        return sensor.collide_motion_segment(1, start, end, lambda *hit: True,
                                             self.native(surfaces))

    def test_mannerheim_deflection_cannot_enter_primary_wall_plane(self):
        cases = ((-2.82414586, (.941174, .051361, .333996)),
                 (-2.82414586, (.965634, .052242, -.254601)),
                 (-2.497337, (.541966, .052745, .838744)))
        for yaw, normal in cases:
            for speed in (13.894536, 1.04):
                candidates = vehicle_physics.hard_contact_candidate_yaws(yaw, speed, normal)
                for candidate in candidates:
                    self.assertGreaterEqual(math.sin(candidate) * normal[0] +
                                            math.cos(candidate) * normal[2], -1e-9)
        self.assertNotIn(cases[0][0] - .55,
                         vehicle_physics.hard_contact_candidate_yaws(
                             cases[0][0], 13.894536, cases[0][1]))

    def test_glance_and_reverse_preserve_outward_motion(self):
        for speed, yaw in ((4.0, -0.2), (-4.0, math.pi - 0.2)):
            choices = vehicle_physics.hard_contact_candidate_yaws(yaw, speed, (1, 0, 0))
            self.assertTrue(choices)
            self.assertTrue(all(math.sin(value) * speed >= 0 for value in choices))


class CrossMapRailingCollisionTests(unittest.TestCase):
    """Use shipped placements; native aliases are simulated, not playtest data."""

    def setUp(self):
        self.addCleanup(sensor.set_catalog, None)
        self.broken = set()
        authority = types.SimpleNamespace(
            is_destroyed=lambda *key: key in self.broken,
            destroyed_identities=lambda: set(key[:2] for key in self.broken),
            destroyed_keys=lambda chunk: set(key[1:] for key in self.broken
                                             if key[0] == chunk))
        patch = mock.patch.object(sensor, '_get_destr_authority', return_value=authority)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.dict(sensor.__dict__, {'xrange': range})
        patch.start()
        self.addCleanup(patch.stop)

    def install(self, data, row):
        self.broken.clear()
        for name in ('instances', 'contact_bins', 'broken_cache'):
            sensor.__dict__['g_offh_destr_' + name] = {}
        sensor.g_offh_destr_speculative = set()
        record = data['resources'][row[12]]
        identity = tuple(row[14:16])
        instance = dict(filename=row[12].lower(), kind=record['kind'],
            boxes=sensor._baked_world_boxes_1513(
                record, row[:12], row[13], data['locator_quantization']),
            item_scale=row[16], box_index=row[13])
        sensor.g_offh_destr_instances[identity] = instance
        sensor._index_catalog_instance_1513(sensor.g_offh_destr_contact_bins,
                                           identity, instance)
        return identity, instance

    @staticmethod
    def ray(box):
        centre, axis = V(box[0]), V(box[1][0])
        # Use an interior sample to avoid an ambiguous shared module edge;
        # the captured contact and overlapping-neighbour tests cover edges.
        return centre - axis.scale(1.2), centre + axis.scale(1.2), centre

    @staticmethod
    def query(start, end, surfaces):
        collision_filter = sensor.horizontal_collision_filter(start, end)
        return sensor.collide_motion_segment(1, start, end, collision_filter,
                                             CompiledCollisionTests.native(surfaces))

    def paris(self):
        data = json.loads((ROOT / 'destructibles/112_eiffel_tower_ctf.json').read_text())
        sensor.set_catalog(data)
        row = next(row for row in data['instances']
                   if row[12].endswith('/gaf_112_04_BridgeFence_Tile.model'))
        identity, instance = self.install(data, row)
        return identity, instance, self.ray(instance['boxes'][0])

    @staticmethod
    def pruned_native(surfaces):
        # A native BSP traversal can prune farther callbacks once it finds a
        # near hit. The second key then appears ONLY after filtering the first.
        def collide(space, a, b, flags, keep=None):
            delta = b - a
            length = delta.length
            delta.normalise()
            for point, key in surfaces:
                distance = sum(getattr(point - a, axis) * getattr(delta, axis)
                               for axis in ('x', 'y', 'z'))
                if -1e-7 <= distance <= length + 1e-7:
                    if keep is None or keep(*key):
                        return point, V(1, 0, 0)
        return collide

class NativeFenceFollowupTests(unittest.TestCase):
    """Replay the reported native face, bounds and accepted module state."""

    setUp = CrossMapRailingCollisionTests.setUp
    install = CrossMapRailingCollisionTests.install
    paris = CrossMapRailingCollisionTests.paris
    ray = staticmethod(CrossMapRailingCollisionTests.ray)

    def install_report(self, contact, map_name='112_eiffel_tower_ctf'):
        sensor.set_catalog(json.loads(
            (ROOT / ('destructibles/%s.json' % map_name)).read_text()))
        sensor.g_offh_destr_instances = {}
        sensor.g_offh_destr_contact_bins = {}
        sensor.g_offh_destr_speculative = set()
        sensor.g_offh_destr_broken_cache = {}
        self.broken.clear()
        for owner in contact['native_contact_evidence']['nearby_owners']:
            identity = tuple(owner['identity'])
            instance = dict(filename=owner['filename'], kind=owner['kind'],
                boxes=[(b['center'], b['axes'], b['material']) for b in owner['boxes']])
            sensor.g_offh_destr_instances[identity] = instance
            sensor._index_catalog_instance_1513(
                sensor.g_offh_destr_contact_bins, identity, instance)
            self.broken.update(identity + (b['material'],)
                               for b in owner['boxes'] if b['broken'])




    def test_sight_mask_keeps_vehicle_only_faces_out_of_spotting(self):
        a, b, point = V(0, 1, 0), V(5, 1, 0), V(2, 1, 0)
        key = (111, 128, 50000, 32635)
        calls = []

        def native(space, start, end, flags, callback=None):
            calls.append(flags)
            return CompiledCollisionTests.native([
                (point, key)] if not key[1] & flags else [])(
                    space, start, end, flags, callback)

        self.assertIsNone(sensor.collide_sight_segment(1, a, b, None, native))
        self.assertIs(point, sensor.collide_motion_segment(
            1, a, b, None, native)[0])
        self.assertEqual([128, 80], calls)

    def test_default_sight_diagnostic_is_rate_limited_and_preserves_obstacle_state(self):
        identity, instance, (a, b, point) = self.paris()
        key = (111, 0, 50000, identity[0])
        queries = []
        clock = [10.0]
        native = CompiledCollisionTests.native([(point, key)])
        def query(*args):
            queries.append(args)
            return native(*args)
        messages = []
        broken_before = set(self.broken)
        with mock.patch.dict(sensor.__dict__, {
                'g_offh_destr_contact_diagnostic_times': {}}), \
                mock.patch('sys.stdout', types.SimpleNamespace(
                    write=messages.append)), \
                mock.patch.object(sensor, 'static_contact_evidence', return_value=[]), \
                mock.patch.dict('sys.modules', {
                    'BigWorld': types.SimpleNamespace(wg_collideSegment=query,
                                                      time=lambda: clock[0]),
                    'Math': types.SimpleNamespace(Vector3=V)}):
            sensor.report_sight_contact(1, a, b, (point, V(1, 0, 0)))
            count = len(queries)
            sensor.report_sight_contact(1, a, b, (point, V(1, 0, 0)))
            self.assertEqual(count, len(queries))
            self.assertEqual(1, len(messages))
            payload = json.loads(messages[0].split('SIGHT CONTACT ', 1)[1])
            self.assertEqual(128, payload['native_contact_evidence']['skip_flags'])
            witnesses = payload['native_contact_evidence']['surface_witnesses']
            self.assertEqual([list(key)], [value['key'] for value in witnesses])
            self.assertEqual([point.x, point.y, point.z], payload['hit'])
            clock[0] += 5.0
            sensor.report_sight_contact(1, a, b, (point, V(1, 0, 0)))
            self.assertEqual(2, len(messages))
        self.assertEqual(broken_before, self.broken)

    def test_unresolved_original_surface_diagnostic_records_live_slot_read_only(self):
        row = json.loads((ROOT / 'tests/fixtures/westfield_114133_contacts.json').read_text())[2]
        self.install_report(row, '23_westfeld')
        catalog = sensor._destructible_catalog
        manager = types.SimpleNamespace(getSpaceID=lambda: 1,
            _DestructiblesManager__loadedChunkIDs={32639: 112})
        matrix_query = mock.Mock(return_value=_ItemMatrix(V(3, 4, 5)))
        native = types.SimpleNamespace(
            wg_getChunkMatrix=lambda *unused: _ItemMatrix(V(100, 0, 200)),
            wg_getDestructibleMatrix=matrix_query,
            wg_getDestructibleEffectCategory=lambda *unused: -1)
        isolate = mock.Mock(side_effect=AssertionError('diagnostic mutated identity'))
        with mock.patch.dict('sys.modules', {
                'BigWorld': native,
                'AreaDestructibles': types.SimpleNamespace(g_destructiblesManager=manager),
                'Math': types.SimpleNamespace(Vector3=V, Matrix=lambda value: value)}), \
                mock.patch.object(sensor, '_isolate_destructible_1513', isolate):
            result = sensor._native_contact_slot_evidence_1513(1, (73, 0, 8, 32639))
            # Fixed baked identities no longer inherit runtime remap quarantine.
            self.assertFalse(result['excluded'])
            self.assertNotIn('layout_generation', result)
            self.assertEqual(-1, result['native_category'])
            self.assertEqual((103000, 4000, 205000), result['native_signature'][:3])
            matrix_query.reset_mock()
            manager._DestructiblesManager__loadedChunkIDs = None
            result = sensor._native_contact_slot_evidence_1513(1, (73, 0, 8, 32639))
            self.assertNotIn('native_signature', result)
            matrix_query.assert_not_called()
            isolate.assert_not_called()

    @staticmethod
    def transient_native(surfaces):
        calls = [0]
        def collide(space, start, end, flags, keep=None):
            calls[0] += 1
            current = [(point, (key[0], key[1], key[2] + calls[0],
                key[3] + calls[0]) if key[3] > 100000 else key)
                for point, key in surfaces]
            result = CompiledCollisionTests.native(current)(
                space, start, end, flags, keep)
            return None if result is None else (result[0], V(0, 0, 1))
        return collide

    def test_projected_owner_does_not_hide_stacked_live_or_unregistered_items(self):
        row = json.loads((ROOT / 'tests/fixtures/paris_191002_contacts.json').read_text())[0]
        for registered in (True, False):
            with self.subTest(registered=registered):
                self.install_report(row)
                a, b, point = [V(row[k]) for k in ('ray_start', 'ray_end', 'hit')]
                identity = (32384, 999)
                extra = dict(next(iter(sensor.g_offh_destr_instances.values())))
                extra['boxes'] = [(tuple(c[i] + (30 if i == 1 else 0)
                    for i in range(3)), axes, mat) for c, axes, mat in extra['boxes']]
                if registered:
                    sensor.g_offh_destr_instances[identity] = extra
                    sensor._index_catalog_instance_1513(
                        sensor.g_offh_destr_contact_bins, identity, extra)
                else:
                    sensor._destructible_catalog['baked_instances'][identity] = extra
                    for key in sensor._baked_bin_keys_for_bounds_1513(
                            point.x, point.x, point.z, point.z):
                        sensor._destructible_catalog['baked_shot_bins'].setdefault(key,set()).add(identity)
                cast = self.transient_native([(point, (74, 131, 60000, 1700000))])
                self.assertIs(point, sensor.collide_motion_segment(1, a, b,
                    sensor.horizontal_collision_filter(a, b), cast)[0])

    def test_above_bounds_projection_preserves_ground_and_real_wire_identity(self):
        row = json.loads((ROOT / 'tests/fixtures/paris_191002_contacts.json').read_text())[0]
        self.install_report(row)
        a, b, point = [V(row[k]) for k in ('ray_start', 'ray_end', 'hit')]
        aliases = {(74, 131, 60000, 1700000)}
        self.assertIsNone(sensor._compiled_motion_skin_1513(
            point, a, b, aliases, V(0, 1, 0)))
        self.assertIsNone(sensor._compiled_motion_skin_1513(
            point, point + V(0, 1, 0), point - V(0, 1, 0), aliases, V(1, 0, 0)))
        live = next(key for key in sensor._destructible_catalog['baked_instances']
                    if key not in sensor.g_offh_destr_instances)
        self.assertIsNone(sensor._anonymous_original_surface_1513(
            (74, 131, live[1], live[0])))
