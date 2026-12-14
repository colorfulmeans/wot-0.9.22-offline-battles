"""Bots plan around an item whose wreck can stop a hull, intact or destroyed.

The destructible catalog lists every placed fragile item and structure module
whose compiled #1513 wreck stands higher above the ground beneath it than a
hull's lowest native probe ray, within a hull's height.
Navigation keeps such a piece solid from the start, intact or destroyed; no
resource name decides it.
Motion needs no exception: the stock ram law breaks the item, and its native
replacement BSP stops the hull.
"""
import collections
import copy
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src/res/scripts/client'), str(ROOT / 'tools')]
import native_host
import test_port_0922_destructibles as fixture
from gui.mods.offline_lan_0922 import destructibles_sensor as sensor


def setUpModule():
    native_host.install_module()


def shipped_catalogs():
    for path in sorted((ROOT / 'destructibles').glob('*.json')):
        if path.name != 'manifest.json':
            yield path, json.loads(path.read_text())


def pieces(catalog):
    """Every placed fragile item, and every module of a placed structure."""
    for row in catalog['instances']:
        resource = catalog['resources'][row[12]]
        if resource['kind'] == 'fragile':
            yield row, (row[14], row[15], None)
        elif resource['kind'] == 'structure':
            for module in sorted(set(box[6] for box in resource['boxes'])):
                yield row, (row[14], row[15], module)


def ensk():
    return json.loads((ROOT / 'destructibles/06_ensk.json').read_text())


def carriage_wire(catalog):
    return next((row[14], row[15]) for row in catalog['instances']
                if 'rw004_carriage' in row[12].lower())


class ImpassableWreckCatalogTests(unittest.TestCase):
    def setUp(self):
        owner = fixture.DestructiblesCompatibilityTests()
        owner.setUp()
        self.addCleanup(owner.tearDown)
        self.addCleanup(owner.doCleanups)
        self.owner = owner

    def test_planning_keeps_exactly_the_baked_wrecks_before_streaming(self):
        maps = collections.Counter()
        total = collections.Counter()
        for path, catalog in shipped_catalogs():
            sensor.set_catalog(catalog)
            listed = set(map(tuple, catalog['impassable_wreck_instances']))
            keep = sensor.prepare_navigation_collision_filter(
                fixture._Vector(), fixture._Vector(0, 0, 10))
            self.assertFalse(getattr(sensor, 'g_offh_destr_instances', {}))
            seen = set()
            for row, key in pieces(catalog):
                seen.add(key)
                expected = key in listed
                chunk, item, module = key
                # A fragile item owns every original surface of its identity;
                # a structure module only the surfaces of its material kind.
                for material in ((71, 73, 85) if module is None else (module,)):
                    self.assertEqual(expected, keep(material, 0, item, chunk),
                                     (path.name, row[12], module))
                if module is not None:
                    self.assertFalse(keep(71, 0, item, chunk))
                skip = sensor._soft_static_original_filter_1513({key})
                self.assertEqual(expected, skip(module or 73, 0, item, chunk))
            for material in (0, 70, 86, 87, 100):
                self.assertTrue(keep(material, 0, 0, 0))
            self.assertLessEqual(listed, seen)
            for kind, count in collections.Counter(
                    'fragile' if key[2] is None else 'module'
                    for key in listed).items():
                maps[kind] += 1
                total[kind] += count
        self.assertEqual({'fragile': 37, 'module': 29}, dict(maps))
        self.assertEqual({'fragile': 1490, 'module': 1863}, dict(total))

    def test_the_rule_is_per_placement_not_per_resource(self):
        # A scaled, tilted or differently grounded copy of a resource can
        # leave a wreck a hull climbs or passes beneath.
        mixed = collections.Counter()
        for unused_path, catalog in shipped_catalogs():
            listed = set(map(tuple, catalog['impassable_wreck_instances']))
            placements = {}
            for row, key in pieces(catalog):
                placements.setdefault((row[12], key[2]), set()).add(
                    key in listed)
            for (unused_name, module), flags in placements.items():
                if flags == {True, False}:
                    mixed['fragile' if module is None else 'module'] += 1
        self.assertEqual({'fragile': 79, 'module': 139}, dict(mixed))

    def test_no_resource_name_decides_a_registered_carriage(self):
        catalog = ensk()
        wire = carriage_wire(catalog)
        name = next(row[12] for row in catalog['instances']
                    if (row[14], row[15]) == wire)
        sensor.set_catalog(catalog)
        keep = sensor.prepare_navigation_collision_filter(None, None)
        self.assertTrue(keep(73, 0, wire[1], wire[0]))
        unlisted = copy.deepcopy(catalog)
        unlisted['impassable_wreck_instances'].remove(list(wire) + [None])
        sensor.set_catalog(unlisted)
        sensor.g_offh_destr_instances = {wire: dict(
            filename=name, kind='fragile', boxes=(), item_scale=1.)}
        keep = sensor.prepare_navigation_collision_filter(None, None)
        self.assertFalse(keep(73, 0, wire[1], wire[0]))

    def test_loader_accepts_only_baked_pieces(self):
        catalog = ensk()
        listed = catalog['impassable_wreck_instances']
        first = next(row for row in listed if row[2] is None)
        module = next(row for row in listed if row[2] is not None)
        name = next(row[12] for row in catalog['instances']
                    if [row[14], row[15]] == module[:2])
        absent = min(set(range(73, 86)) - set(
            box[6] for box in catalog['resources'][name]['boxes']))
        falling = next([row[14], row[15], None] for row in catalog['instances']
                       if catalog['resources'][row[12]]['kind'] == 'falling')
        for rows in ([first, first], [falling], [first[:2] + [73]],
                     [module[:2] + [None]], [module[:2] + [absent]],
                     [module[:2] + [float(module[2])]], [module[:2] + [True]],
                     [[first[0], 1 << 20, None]], [first[:2]], [first + [0]],
                     [[float(first[0]), first[1], None]], ['x'], {}):
            broken = copy.deepcopy(catalog)
            broken['impassable_wreck_instances'] = rows
            with self.subTest(rows=rows), \
                    self.assertRaisesRegex(ValueError, 'impassable wreck'):
                sensor.set_catalog(broken)
        del catalog['impassable_wreck_instances']
        with self.assertRaisesRegex(ValueError, 'impassable wreck index'):
            sensor.set_catalog(catalog)

    def test_registered_carriage_breaks_under_the_stock_ram_law(self):
        name = 'CONTENT\\Railway\\RW004_Carriage\\normal\\lod0\\rw004_Carriage3.model'
        area = types.ModuleType('AreaDestructibles')
        area.DESTR_TYPE_FRAGILE = 3
        area.DESTR_TYPE_STRUCTURE = 4
        # Stock destructibles.xml lists rw004_Carriage3 as a fragile of health 26.
        area.g_cache = types.SimpleNamespace(
            unitVehicleMass=35000.,
            getDescByFilename=lambda unused: {
                'type': 3, 'health': 26, 'kineticDamageCorrection': 1.})
        cache = types.ModuleType('DestructiblesCache')
        cache.scaledDestructibleHealth = lambda scale, health: scale * health
        descriptor = fixture._Strict1513Component(physics={'weight': 35000.})
        mat_info = fixture._mat_info_1513(
            True, fixture._Vector(), fixture._Vector(0, 0, -1), 73, name, 22, 3)
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area,
                                           'DestructiblesCache': cache}):
            # 0.5*35000*v*v*0.00015 = 2.625*v*v against health 26.
            self.assertFalse(sensor._stock_crushable_1513(
                mat_info, 3., descriptor, 1.))
            for speed in (3.5, -10.):
                self.assertTrue(sensor._stock_crushable_1513(
                    mat_info, speed, descriptor, 1.))

    def _sweep(self, impassable_wreck=False, destroyed=False):
        (bigworld, math_module, area, cache, authority,
         descriptor) = self.owner._direction_catalog_fixture(
            destroyed=destroyed, impassable_wreck=impassable_wreck)
        sensor.set_event_sink(mock.Mock(return_value=True))
        with mock.patch.dict(sys.modules, {
                    'BigWorld': bigworld, 'Math': math_module,
                    'AreaDestructibles': area, 'DestructiblesCache': cache}), \
                mock.patch.object(sensor, '_get_destr_authority',
                                  return_value=authority), \
                mock.patch.object(sys, 'stdout',
                                  types.SimpleNamespace(write=len)):
            detail = sensor._catalog_motion_blocked(
                1, fixture._Vector(), 0., 20., descriptor, 10.,
                dt=.04, kinetic_speed=20., kinetic_commit=True)
        return detail, authority

    def test_motion_treats_an_impassable_wreck_like_any_prop(self):
        # A real ram breaks it. Once broken, its intact envelope yields to the
        # native replacement BSP, which translation and rotation still meet;
        # a box stop here would be invented collision.
        for impassable_wreck in (False, True):
            detail, authority = self._sweep(impassable_wreck)
            self.assertEqual('crushed', detail['status'])
            authority.destroy_fragile.assert_called_once()
            detail, authority = self._sweep(impassable_wreck, destroyed=True)
            self.assertEqual('crushed', detail['status'])
            authority.destroy_fragile.assert_not_called()

    def _probe(self, catalog, candidate, destroyed):
        sensor.set_catalog(catalog)
        start, end = fixture._Vector(0., 1., 0.), fixture._Vector(0., 1., 10.)
        hit = (fixture._Vector(0., 1., 4.), fixture._Vector(0., 0., -1.))
        trace = {}
        with mock.patch.dict(sys.modules, {'BigWorld': types.SimpleNamespace(),
                                           'Math': types.SimpleNamespace()}), \
                mock.patch.object(sensor, '_planning_catalog_candidate_1513',
                                  return_value=candidate), \
                mock.patch.object(sensor, '_get_destr_authority',
                                  return_value=types.SimpleNamespace(
                                      is_destroyed=lambda *unused: destroyed)):
            self.assertIs(False, sensor._catalog_soft_static_path(
                1, start, end, hit, 100., object(), kinetic_speed=100.,
                trace=trace))
        return trace

    def test_broken_wreck_cannot_use_the_broken_prop_clearance_shortcut(self):
        catalog = ensk()
        wire = carriage_wire(catalog)
        name = next(row[12] for row in catalog['instances']
                    if (row[14], row[15]) == wire)
        trace = self._probe(catalog, wire + (None, name, 'fragile', 1.), True)
        self.assertEqual('impassable_wreck', trace['reason'])
        self.assertEqual(name, trace['objects'][0]['model'])

    def test_the_probe_names_a_structure_wreck_by_its_module(self):
        catalog = ensk()
        key = next(tuple(row) for row in catalog['impassable_wreck_instances']
                   if row[2] is not None)
        name = next(row[12] for row in catalog['instances']
                    if (row[14], row[15]) == key[:2])
        for destroyed in (False, True):
            trace = self._probe(
                catalog, key + (name, 'structure', 1.), destroyed)
            self.assertEqual('impassable_wreck', trace['reason'])
            self.assertEqual(key, trace['objects'][0]['identity'])


if __name__ == '__main__':
    unittest.main()
