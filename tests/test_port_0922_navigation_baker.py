import importlib.util
import hashlib
import copy
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import types
import math
import unittest
import zipfile
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(ROOT / 'src' / 'res' / 'scripts' / 'client'))

from gui.mods.offline_lan_0922 import capture_circles
from gui.mods.offline_lan_0922 import prebaked_navigation


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


space = load_module('space_bin_0922')
baker = load_module('bake_navigation_0922')
packed = load_module('packed_xml')
# The reviewed navigation grid source; an edit to it updates this pin.
NAVIGATION_GRID_SHA256 = '1dcb863e2486fb402173ecae84fd6329c4e5c5bee24f1d93c5570184fd38c59b'


def section(name, version, offset, size, rows=0):
    return struct.pack('<4s5I', name.encode('ascii'), version, offset, 0, size, rows)


def compiled_space(sections):
    header_size = 24 * (1 + len(sections))
    offset = header_size
    directory = []
    payloads = []
    for name, version, payload in sections:
        directory.append(section(name, version, offset, len(payload)))
        payloads.append(payload)
        offset += len(payload)
    return (struct.pack('<4s5I', b'BWTB', 1, header_size, 0, 0, len(sections)) +
            b''.join(directory) + b''.join(payloads))


class CompiledSpace0922Test(unittest.TestCase):

    def test_installed_map_wtcp_supplies_each_team_capture_radius(self):
        graph = json.loads((ROOT / 'navgraphs/63_tundra.json').read_text())
        points = []
        for team, (x, z) in enumerate(graph['objective_bases'], 1):
            row = bytearray(124)
            struct.pack_into('<f', row, 48, x)
            struct.pack_into('<f', row, 56, z)
            struct.pack_into('<fI', row, 64, 30.0 + team, team)
            points.append(bytes(row))
        payload = struct.pack('<II', 124, 2) + b''.join(points)
        raw_space = compiled_space([('WTCP', 2, payload)])
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / 'res/packages/63_tundra.pkg'
            package.parent.mkdir(parents=True)
            with zipfile.ZipFile(package, 'w') as archive:
                archive.writestr('spaces/63_tundra/space.bin', raw_space)
            self.assertEqual([31.0, 32.0], capture_circles.installed_radii(
                temporary, '63_tundra', graph['objective_bases']))
            config_dir = Path(temporary) / 'mods/configs/offline_lan_0922'
            nav_dir = config_dir / 'navgraphs'
            nav_dir.mkdir(parents=True)
            legacy_graph = dict(graph)
            legacy_graph.pop('objective_base_radii', None)
            (nav_dir / '63_tundra.json').write_text(json.dumps(legacy_graph))
            with mock.patch.object(prebaked_navigation, 'mod_dir',
                                   return_value=str(config_dir)):
                loaded = prebaked_navigation.load_graph('63_tundra')
            self.assertEqual([31.0, 32.0], loaded['objective_base_radii'])
        with self.assertRaisesRegex(ValueError, 'both objectives'):
            capture_circles.radii_from_space(
                raw_space, [[500.0, 500.0], graph['objective_bases'][1]])

    def test_authored_mittengard_capture_circles_match_ctf_objectives(self):
        data = json.loads((ROOT / 'tests/fixtures/thepit_wtcp_circles.json').read_text())
        graph = json.loads((ROOT / 'navgraphs/100_thepit.json').read_text())
        points = data['control_points']
        self.assertEqual([30.0, 30.0], baker.ctf_base_radii(
            points, graph['objective_bases']))
        self.assertEqual(graph['objective_base_radii'], baker.ctf_base_radii(
            list(reversed(points)), graph['objective_bases']))
        for invalid in (points[:1], points + [dict(points[1], radius=50.0)]):
            with self.assertRaises(baker.UnsafeBakeInputError):
                baker.ctf_base_radii(invalid, graph['objective_bases'])

    def test_validation_reports_no_route_statistics(self):
        navgrid = baker.navgrid
        graph = {
            'cell_size': 4.0,
            'origin': (0.0, 0.0),
            'bounds': (0.0, 0.0, 8.0, 0.0),
            'width': 3,
            'height': 1,
            'heights_mm': [0, 0, 0],
            'links': [1 << 4, (1 << 3) | (1 << 4), 1 << 3],
            'hazards': [0, 0, 0],
            'directions': [list(direction)
                           for direction in navgrid.DIRECTIONS],
        }
        result = navgrid.validate_graph(graph, {'bases': ((0.0, 0.0), (8.0, 0.0))})
        self.assertEqual(1, result['components'])
        self.assertEqual(3, result['base_path_nodes'])
        self.assertEqual([], [key for key in result if 'route' in key])

    def test_bake_config_carries_the_objectives_and_no_routes(self):
        graph = json.loads((ROOT / 'navgraphs' / '06_ensk.json').read_text())
        objectives = tuple(tuple(point) for point in graph['objective_bases'])
        config = baker._bake_config(graph['bounds'], objectives)
        self.assertEqual(objectives, config['bases'])
        self.assertEqual({'bounds', 'bases'}, set(config))
        self.assertEqual(tuple(graph['bounds']), config['bounds'])

    def test_navigation_grid_is_pinned_by_its_own_hash(self):
        # A checkout may use CRLF; the pin is over the LF-normalized source.
        source = (TOOLS / 'navigation_grid.py').read_bytes().replace(b'\r\n', b'\n')
        self.assertEqual(NAVIGATION_GRID_SHA256, hashlib.sha256(source).hexdigest())
        self.assertIs(baker.navgrid, sys.modules['navigation_grid'])
        self.assertEqual(['wot_space_bin_utils'],
                         sorted(path.name for path in (TOOLS / 'vendor').iterdir()))

    @staticmethod
    def _vehicle_chassis_visual(minimum, maximum):
        bounds = packed.PackedElement(children=[
            (b'min', packed.PackedValue(
                packed.TYPE_VECTOR, struct.pack('<3f', *minimum))),
            (b'max', packed.PackedValue(
                packed.TYPE_VECTOR, struct.pack('<3f', *maximum))),
        ])
        root = packed.PackedElement(children=[
            (b'boundingBox', packed.PackedValue(
                packed.TYPE_ELEMENT, bounds)),
        ])
        return packed.write_packed_xml(root)

    def test_vehicle_spawn_envelope_is_measured_from_pinned_chassis_bounds(self):
        with tempfile.TemporaryDirectory() as temporary:
            packages = Path(temporary) / 'res' / 'packages'
            packages.mkdir(parents=True)
            with zipfile.ZipFile(packages / 'scripts.pkg', 'w'):
                pass
            with zipfile.ZipFile(packages / 'vehicles_level_06.pkg', 'w') as archive:
                archive.writestr(
                    'vehicles/british/Long/collision_client/'
                    'Chassis.visual_processed',
                    self._vehicle_chassis_visual(
                        (-1.4, 0.0, -5.46), (1.4, 1.6, 4.7)))
            with zipfile.ZipFile(packages / 'vehicles_level_07.pkg', 'w') as archive:
                archive.writestr(
                    'vehicles/japan/Wide/collision_client/'
                    'Chassis.visual_processed',
                    self._vehicle_chassis_visual(
                        (-2.24, 0.0, -4.9), (2.24, 1.7, 4.6)))
            # HD render packages do not own the collision-client body and must
            # not change the deterministic standard-resource measurement.
            with zipfile.ZipFile(
                    packages / 'vehicles_level_10_hd.pkg', 'w') as archive:
                archive.writestr('ignored', b'')

            envelope = baker.representative_vehicle_chassis_envelope(
                temporary)

        self.assertAlmostEqual(2.24, envelope['half_width'], places=5)
        self.assertAlmostEqual(5.46, envelope['half_length'], places=5)
        self.assertIn('/Wide/', envelope['width_source'])
        self.assertIn('/Long/', envelope['length_source'])
        self.assertEqual(2, envelope['resources_scanned'])

    def test_full_hull_bounds_include_donated_chassis_mount(self):
        element=lambda children: packed.PackedValue(packed.TYPE_ELEMENT,packed.PackedElement(children=children))
        mount=packed.PackedValue(packed.TYPE_VECTOR,struct.pack('<3f',0.,1.,2.))
        definition=packed.write_packed_xml(packed.PackedElement(children=[
            (b'chassis',element([(b'one',element([(b'hullPosition',mount)]))]))]))
        with tempfile.TemporaryDirectory() as temporary:
            packages=Path(temporary)/'res/packages';packages.mkdir(parents=True)
            with zipfile.ZipFile(packages/'scripts.pkg','w') as archive:
                archive.writestr('scripts/item_defs/vehicles/usa/Test.xml',definition)
            with zipfile.ZipFile(packages/'vehicles_level_06.pkg','w') as archive:
                for part,bounds in [('Chassis',((-1.,0.,-2.),(1.,2.,2.))),
                                    ('Hull',((-2.,0.,-3.),(2.,2.,4.)))]:
                    archive.writestr('vehicles/american/Test/collision_client/'+part+'.visual_processed',
                                     self._vehicle_chassis_visual(*bounds))
            result=baker.representative_vehicle_chassis_envelope(temporary)
        self.assertEqual(2.,result['half_width'])
        self.assertEqual(6.,result['half_length'])
        self.assertEqual([],result['undonated_hull_resources'])
        self.assertTrue(result['length_source'].endswith('Hull.visual_processed'))

    def test_spawn_clearance_uses_yaw_oriented_maximum_chassis_obb(self):
        obstacles = types.SimpleNamespace(
            raster_size=1.0, cells={(0, 4): [0.6, 2.4]})
        navgrid = types.SimpleNamespace(
            OBSTACLE_FLOOR_HEIGHT=0.6,
            VEHICLE_CLEARANCE_HEIGHT=2.4)

        self.assertTrue(baker.spawn_obstacle_obb_blocked(
            obstacles, 0.0, 0.0, 0.0, 0.0, 2.24, 5.46, navgrid))
        self.assertFalse(baker.spawn_obstacle_obb_blocked(
            obstacles, 0.0, 0.0, 0.0, math.pi / 2.0,
            2.24, 5.46, navgrid))

    def test_spawn_clearance_rejects_overlapping_maximum_chassis_obbs(self):
        first = (0.0, 0.0, 0.0, 0.0)
        self.assertTrue(baker.spawn_obbs_overlap(
            first, (0.0, 0.0, 10.0, 0.0), 2.24, 5.46))
        self.assertFalse(baker.spawn_obbs_overlap(
            first, (0.0, 0.0, 12.0, 0.0), 2.24, 5.46))
        self.assertFalse(baker.spawn_obbs_overlap(
            first, (14.0, 0.0, 0.0, 0.0), 2.24, 5.46))

    def test_runtime_loader_ignores_manifest_identity_and_validates_graph(self):
        graph = ROOT / 'navgraphs' / '06_ensk.json'
        self.assertTrue(graph.is_file(), 'baked Ensk graph is missing')
        loader_path = (ROOT / 'src' / 'res' / 'scripts' /
                       'client' / 'gui' / 'mods' / 'offline_lan_0922' /
                       'prebaked_navigation.py')
        spec = importlib.util.spec_from_file_location('prebaked_navigation_test',
                                                      loader_path)
        loader = importlib.util.module_from_spec(spec)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / 'navgraphs'
            directory.mkdir()
            shutil.copy2(graph, directory / graph.name)
            manifest_path = directory / 'manifest.json'
            shutil.copy2(
                ROOT / 'navgraphs' / 'manifest.json',
                manifest_path)
            manifest = json.loads(manifest_path.read_text())
            manifest['game_version'] = 'locally-repacked-client'
            next(record for record in manifest['maps']
                 if record['map'] == '06_ensk')['sha256'] = 'stale metadata'
            manifest_path.write_text(json.dumps(manifest))
            graph_path = directory / graph.name
            graph_value = json.loads(graph_path.read_text())
            graph_value['game_version'] = 'locally-repacked-client'
            graph_path.write_text(json.dumps(graph_value))
            package_names = ('gui', 'gui.mods',
                             'gui.mods.offline_lan_0922')
            config_name = 'gui.mods.offline_lan_0922.config'
            schema_name = 'gui.mods.offline_lan_0922.navigation_graph_schema'
            names = package_names + (config_name, schema_name)
            saved = {name: sys.modules.get(name) for name in names}
            try:
                for name in package_names:
                    package = types.ModuleType(name)
                    package.__path__ = []
                    sys.modules[name] = package
                sys.modules[package_names[-1]].__path__ = [
                    str(loader_path.parent)]
                config = types.ModuleType(config_name)
                config.CONFIG_PATH = str(Path(temporary) / 'config.json')
                sys.modules[config_name] = config
                spec.loader.exec_module(loader)
                loaded = loader.load_graph('06_ensk')

                manifest = json.loads(manifest_path.read_text())
                selected = next(
                    record for record in manifest['maps']
                    if record['map'] == '06_ensk')
                selected['file'] = 'missing.json'
                manifest_path.write_text(json.dumps(manifest))
                loaded_without_manifest_identity = loader.load_graph(
                    '06_ensk')

                graph_value = json.loads(graph_path.read_text())
                graph_value['format'] = 'invalid-navigation-graph'
                graph_path.write_text(json.dumps(graph_value))
                with self.assertRaises(ValueError):
                    loader.load_graph('06_ensk')
            finally:
                for name, previous in saved.items():
                    if previous is None:
                        sys.modules.pop(name, None)
                    else:
                        sys.modules[name] = previous
        self.assertEqual('offline-lan-0922-navgraph', loaded['format'])
        self.assertEqual(
            'offline-lan-0922-navgraph',
            loaded_without_manifest_identity['format'])
        self.assertNotIn('routes', loaded)

    def test_real_lakeville_graph_marks_compiled_water_cells_fatal(self):
        graph = ROOT / 'navgraphs' / '07_lakeville.json'
        self.assertTrue(graph.is_file(), 'baked Lakeville graph is missing')
        data = json.loads(graph.read_text())
        cells = data['bake']['water_cell_bounds']
        self.assertEqual(15, len(cells))
        self.assertEqual('BWWa-cell-surface-depth', data['bake']['water_mode'])
        water_indexes = [index for index, hazard in enumerate(data['hazards'])
                         if hazard & 1]
        self.assertGreater(len(water_indexes), 0)
        self.assertEqual(len(water_indexes), data['bake']['rejected_water_nodes'])
        self.assertTrue(all(data['heights_mm'][index] is None
                            for index in water_indexes))

    def test_real_dday_graph_uses_packed_ctf_bases(self):
        graph = ROOT / 'navgraphs' / '101_dday.json'
        self.assertTrue(graph.is_file(), 'baked D-Day graph is missing')
        data = json.loads(graph.read_text())

        self.assertEqual([-400.0, -500.0, 600.0, 500.0], data['bounds'])
        self.assertAlmostEqual(150.1754150390625,
                               data['objective_bases'][0][0], places=5)
        self.assertAlmostEqual(-398.8663635253906,
                               data['objective_bases'][0][1], places=5)
        self.assertAlmostEqual(150.79135131835938,
                               data['objective_bases'][1][0], places=5)
        self.assertAlmostEqual(399.0930480957031,
                               data['objective_bases'][1][1], places=5)
        self.assertEqual([[], []], data['ctf_spawn_points'])
        self.assertEqual('ctf objectives projected onto validated graph',
                         data['spawn_anchor_source'])
        self.assertGreater(data['bake']['rejected_obstacle_nodes'], 0)
        self.assertEqual(sum(bool(v&1) for v in data['hazards']),data['bake']['rejected_water_nodes'])
        self.assertEqual(1.2,data['bake']['water_depth_limit'])

    def test_real_thepit_spawns_use_verified_one_way_ingress(self):
        graph = ROOT / 'navgraphs' / '100_thepit.json'
        self.assertTrue(graph.is_file(), 'baked The Pit graph is missing')
        data = json.loads(graph.read_text())

        self.assertTrue(data['bake']['directed_spawn_ingress'])
        for team in ('1', '2'):
            ingress = data['validation']['spawn_ingress'][team]
            self.assertTrue(ingress['forward_connected'])
            self.assertTrue(ingress['reverse_links_absent'])
            self.assertGreater(ingress['one_way_links'], 0)

    def test_real_eiffel_graph_uses_ctf_objectives_and_mature_obstacle_rules(self):
        graph = (ROOT / 'navgraphs' /
                 '112_eiffel_tower_ctf.json')
        self.assertTrue(graph.is_file(), 'baked Eiffel graph is missing')
        data = json.loads(graph.read_text())

        self.assertEqual([-400.0, -400.0, 400.0, 400.0], data['bounds'])
        self.assertAlmostEqual(-346.07440185546875,
                               data['objective_bases'][0][0], places=5)
        self.assertAlmostEqual(-22.52288818359375,
                               data['objective_bases'][0][1], places=5)
        self.assertAlmostEqual(341.26910400390625,
                               data['objective_bases'][1][0], places=5)
        self.assertAlmostEqual(-19.86383056640625,
                               data['objective_bases'][1][1], places=5)
        self.assertEqual([[], []], data['ctf_spawn_points'])
        self.assertEqual('ctf objectives projected onto validated graph',
                         data['spawn_anchor_source'])
        self.assertGreater(data['bake']['soft_model_instances'], 0)
        self.assertGreater(data['bake']['bridge_model_instances'], 0)
        self.assertGreater(data['bake']['bridge_surface_triangles'], 0)
        # Exact BSP2 v2 decoding exposes the authored Eiffel collision that
        # the legacy-header interpretation skipped.  Pin the resulting graph
        # census so a return to the falsely sparse obstacle raster cannot pass
        # behind the old 90 percent retained-node threshold.
        self.assertEqual(29888, data['bake']['source_navigable_nodes'])
        self.assertEqual(24418+data['bake']['continuous_terrain_nodes_added']+
                         data['bake']['water_policy_rebake']['base']['revived_cells'],
                         data['bake']['retained_nodes'])
        self.assertEqual(5470, data['bake']['pruned_nodes'])
        self.assertEqual(384, data['bake']['source_components'])
        self.assertEqual(287775, data['bake']['obstacle_raster_cells'])
        self.assertEqual(0, data['bake']['skipped_models'])
        self.assertAlmostEqual(0.81698,
                               data['bake']['retained_fraction'], places=5)
        self.assertEqual(1, data['validation']['components'])
        self.assertLessEqual(max(data['validation']['spawn_start_reach_metres']),
                             data['cell_size'])

    def test_every_shipped_map_has_a_complete_validated_spawn_formation(self):
        graph_root = ROOT / 'navgraphs'
        paths = sorted(path for path in graph_root.glob('*.json')
                       if path.name != 'manifest.json')
        self.assertEqual(41, len(paths))
        for path in paths:
            with self.subTest(map=path.stem):
                data = json.loads(path.read_text())
                self.assertEqual(2, data['version'])
                self.assertEqual({'1', '2'}, set(data['spawn_formations']))
                self.assertEqual(15, len(data['spawn_formations']['1']))
                self.assertEqual(15, len(data['spawn_formations']['2']))
                self.assertTrue(all(len(point) == 4
                                    for team in data['spawn_formations'].values()
                                    for point in team))
                validation = data['validation']
                self.assertEqual(15, validation['spawn_slots_per_team'])
                self.assertGreaterEqual(
                    validation['spawn_minimum_spacing_metres'], 10.5)
                self.assertGreaterEqual(
                    validation['spawn_minimum_team_separation_metres'], 80.0)
                self.assertLessEqual(
                    validation['spawn_maximum_projection_metres'], 32.0)
                self.assertIs(
                    True, validation['spawn_compiled_bsp_obb_clearance'])
                self.assertIs(
                    True, validation['spawn_pairwise_obb_clearance'])
                # Eleven graphs were revalidated with every chassis and
                # mounted hull; the rest keep the chassis-only envelope.
                mounted = validation['spawn_vehicle_bounds_source'] == (
                    '#1513 collision_client chassis and mounted hull boundingBox')
                if not mounted:
                    self.assertEqual(
                        '#1513 collision_client chassis visual boundingBox',
                        validation['spawn_vehicle_bounds_source'])
                self.assertAlmostEqual(
                    2.418090105 if mounted else 2.239622,
                    validation['spawn_vehicle_half_width_metres'], places=6)
                self.assertAlmostEqual(
                    6.408896923 if mounted else 5.462265,
                    validation['spawn_vehicle_half_length_metres'], places=6)
                self.assertEqual(1068 if mounted else 534,
                    validation['spawn_vehicle_resources_scanned'])
                self.assertEqual(
                    'vehicles/japan/J24_Mi_To_130_tons/collision_client/' +
                    ('Hull' if mounted else 'Chassis') + '.visual_processed',
                    validation['spawn_vehicle_width_source'])
                self.assertEqual(
                    ('vehicles/german/G45_G_Tiger/collision_client/Hull'
                     if mounted else
                     'vehicles/british/GB63_TOG_II/collision_client/Chassis') +
                    '.visual_processed', validation['spawn_vehicle_length_source'])
                # The obstacle re-measure checks every slot with the graph's
                # own published envelope.
                remeasure = validation['spawn_obstacle_revalidation']
                self.assertEqual(30, remeasure['slots_checked'])
                self.assertEqual(
                    {'half_width': validation['spawn_vehicle_half_width_metres'],
                     'half_length': validation['spawn_vehicle_half_length_metres']},
                    remeasure['vehicle_envelope'])
                self.assertEqual([], remeasure['preexisting_unreachable_slots'])
                self.assertNotIn(
                    'fallback', data['spawn_formation_source'].lower())

    def test_murovanka_soft_spawn_overlaps_have_startup_clearance_owner(self):
        graph = json.loads(
            (ROOT / 'navgraphs' / '11_murovanka.json').read_text())
        catalog = json.loads(
            (ROOT / 'destructibles' / '11_murovanka.json').read_text())
        quantization = float(catalog['locator_quantization'])
        records = []
        for instance in catalog['instances']:
            resource = catalog['resources'][instance[12]]
            if resource['kind'] not in ('falling', 'fragile'):
                continue
            values = [float(value) / quantization
                      for value in instance[:12]]
            transform = (
                values[3], values[4], values[5], 0.0,
                values[6], values[7], values[8], 0.0,
                values[9], values[10], values[11], 0.0,
                values[0], values[1], values[2], 1.0,
            )
            bounds = resource['boxes'][instance[13]][:6]
            records.append(baker._soft_destructible_spawn_obb(
                transform, bounds))
        navgrid = types.SimpleNamespace(
            OBSTACLE_FLOOR_HEIGHT=0.6,
            VEHICLE_CLEARANCE_HEIGHT=2.4)
        obstacles = types.SimpleNamespace(
            raster_size=1.0, cells={}, soft_spawn_obbs=records)
        validation = graph['validation']
        half_width = validation['spawn_vehicle_half_width_metres']
        half_length = validation['spawn_vehicle_half_length_metres']

        # The captured M41 90 birth pose is inside wire (32386, 24).
        self.assertTrue(baker.spawn_soft_destructible_obb_blocked(
            obstacles, -26.0, 386.0, 3.829, math.pi,
            half_width, half_length, navgrid))
        failures = []
        for team in ('1', '2'):
            for slot, pose in enumerate(graph['spawn_formations'][team]):
                if baker.spawn_soft_destructible_obb_blocked(
                        obstacles, pose[0], pose[2], pose[1], pose[3],
                        half_width, half_length, navgrid):
                    failures.append((team, slot))

        # Soft objects at exact decoded spawns are cleared during startup;
        # they are no longer a reason to relocate stock spawn formations.
        self.assertEqual([('1',9),('1',10),('1',12),('2',8)],failures)
        import inspect
        from test_port_0922_battle_runtime import BattleRuntime
        self.assertIn('_clear_spawn_destructible_overlap',inspect.getsource(
            BattleRuntime._prewarm_bot_destructible_registries))
        self.assertEqual(30, sum(
            len(formation)
            for formation in graph['spawn_formations'].values()))
        self.assertNotIn('spawn_soft_destructible_obb_clearance',validation)
        self.assertNotIn('spawn_soft_destructible_clearance_metres',validation)

    def test_shipped_manifest_hashes_the_complete_rebaked_batch(self):
        graph_root = ROOT / 'navgraphs'
        manifest = json.loads((graph_root / 'manifest.json').read_text())
        records = manifest['maps']
        self.assertEqual(41, len(records))
        self.assertEqual(
            sorted(path.stem for path in graph_root.glob('*.json')
                   if path.name != 'manifest.json'),
            sorted(record['map'] for record in records))
        for record in records:
            graph_path = graph_root / record['file']
            with self.subTest(map=record['map']):
                self.assertEqual(record['map'], graph_path.stem)
                graph = json.loads(graph_path.read_text())
                # All retained layers now carry a real all-cell water rebake,
                # rather than relabelling the old .9 m catalog as 1.2 m.
                self.assertEqual(baker.SHALLOW_WATER_THRESHOLD,
                                 graph['bake']['shallow_water_threshold'])
                proof=graph['bake']['water_policy_rebake']
                self.assertTrue(proof['all_cells_measured'])
                self.assertEqual(graph['width']*graph['height'],proof['base']['cells_measured'])
                self.assertEqual(
                    record['sha256'],
                    hashlib.sha256(graph_path.read_bytes()).hexdigest())

    def test_every_shipped_map_keeps_its_topology_and_carries_no_routes(self):
        graph_root = ROOT / 'navgraphs'
        paths = sorted(path for path in graph_root.glob('*.json')
                       if path.name != 'manifest.json')
        self.assertEqual(41, len(paths))
        navigation_baker = load_module('bake_navigation_0922')
        navgrid = navigation_baker.navgrid
        baker_policy = navigation_baker.NAVIGATION_COLLISION_POLICY
        chokepoints = load_module('build_chokepoint_local_meshes')

        identity_history = ('capture_coordinate_previous_sha256', 'terrain_edge_previous_sha256',
                            'navigation_previous_sha256', 'navigation_previous_sha256s',
                            'route_previous_sha256')

        def route_fields(node, path=''):
            found = []
            if isinstance(node, dict):
                for key, value in node.items():
                    child = path + '.' + key if path else key
                    if 'route' in key or 'previous_sha256' in key:
                        found.append(child)
                    found.extend(route_fields(value, child))
            elif isinstance(node, list):
                for item in node:
                    found.extend(route_fields(item, path))
            return found

        def without_routes(graph):
            # Exactly what removing the old routes and old identities deleted.
            result = copy.deepcopy(graph)
            del result['routes']
            route_statistics = ('route_segments', 'maximum_route_detour',
                                'maximum_opening_regression', 'maximum_anchor_offset')
            for key in route_statistics + ('water_rebake_layered_routes',):
                result['validation'].pop(key, None)
            for key in ('canonical_reversible_routes', 'maximum_route_projection',
                        'soft_route_fallbacks', 'soft_route_fallback_causes'):
                del result['bake'][key]
            railway = result['bake'].get('railway_obstacles')
            for record in (result['bake'].get('continuous_terrain_validation'),
                           (railway or {}).get('validation')):
                for key in route_statistics:
                    (record or {}).pop(key, None)
            if railway:
                del railway['routes_preserved']
            # Collision proofs recorded for the old route segments.
            (result['bake'].get('local_meshes') or {}).pop('geometry_provenance', None)
            for key in identity_history:
                result.pop(key, None)
            return result

        def with_local_hazard_rebake(graph, current):
            # tools/rebake_local_mesh_hazards.py measured water and cliff
            # edges only on local samples with no height and no hazard bit.
            for patch, rebaked in zip(graph.get('local_meshes', ()), current.get('local_meshes', ())):
                for index, height in enumerate(patch['heights_mm']):
                    if (height is None and not patch['hazards'][index] and
                            rebaked['hazards'][index] in (navgrid.HAZARD_WATER, navgrid.HAZARD_EDGE)):
                        patch['hazards'][index] = rebaked['hazards'][index]
            return graph

        def with_chokepoint_meshes(graph, current):
            # tools/build_chokepoint_local_meshes.py later added local meshes
            # to three re-measured graphs, with one empty re-measure receipt
            # layer each (test_port_0922_chokepoint_local_meshes checks the
            # meshes). They have no re-measure removals to replay.
            if graph['map'] in chokepoints.CHOKEPOINTS:
                self.assertNotIn('local_meshes', graph)
                self.assertNotIn('local_meshes', graph['bake'])
                graph['local_meshes'] = copy.deepcopy(current['local_meshes'])
                graph['bake']['local_meshes'] = copy.deepcopy(
                    current['bake']['local_meshes'])
            return graph

        def with_obstacle_remeasure(graph, current):
            # tools/remeasure_navigation_obstacles_0922.py removed the nodes
            # it lists, and links only; it folded in the retired railway
            # receipts.
            catalog = (ROOT / 'destructibles' / (graph['map'] + '.json')).read_bytes()
            listed = json.loads(catalog)['impassable_wreck_instances']
            receipt = current['bake']['obstacle_remeasure']
            self.assertEqual(baker_policy, receipt['policy'])
            self.assertEqual(hashlib.sha256(catalog).hexdigest(),
                             receipt['destructible_catalog_sha256'])
            self.assertEqual(len(listed), receipt['impassable_wreck_instances'])
            # The floor the graph was measured with, under its former names,
            # and the counts of the local-obstacle pass deleted in e0ff0027.
            bake = graph['bake']
            floor = bake.pop('vehicle_ground_clearance')
            self.assertEqual(floor, bake.pop('local_obstacle_max_height'))
            self.assertEqual(floor, bake.pop('compiled_local_obstacles')[
                'maximum_local_height'])
            del bake['local_obstacle_instances']
            self.assertEqual(floor, receipt['recorded_obstacle_floor_height'])
            bake['obstacle_floor_height'] = navgrid.OBSTACLE_FLOOR_HEIGHT
            layers = [graph] + list(graph.get('local_meshes', ()))
            current_layers = [current] + list(current.get('local_meshes', ()))
            self.assertEqual(len(layers), len(current_layers))
            self.assertEqual(len(layers), len(receipt['layers']))
            railway = graph['bake'].pop('railway_obstacles', None)
            railway_layers = list((railway or {}).get('layers', ()))
            # Stalingrad's local meshes came after the railway pass, which
            # removed nothing from them.
            railway_layers += [
                {'removed_node_indices': [], 'removed_directed_links': 0}
                for unused in layers[len(railway_layers):]]
            for layer, now, done, earlier in zip(
                    layers, current_layers, receipt['layers'], railway_layers):
                removed = set(done['removed_node_indices'])
                self.assertLessEqual(set(earlier['removed_node_indices']), removed)
                for index in removed - set(earlier['removed_node_indices']):
                    self.assertIsNotNone(layer['heights_mm'][index])
                    layer['heights_mm'][index] = None
                self.assertEqual([], [index for index, (old, new) in enumerate(
                    zip(layer['links'], now['links'])) if new & ~old])
                self.assertEqual(
                    done['removed_directed_links'] - earlier['removed_directed_links'],
                    sum(bin(old).count('1') - bin(new).count('1')
                        for old, new in zip(layer['links'], now['links'])))
                layer['links'] = list(now['links'])
            spawn = current['validation']['spawn_obstacle_revalidation']
            earlier = graph['validation'].pop('spawn_railway_revalidation', None)
            earlier = (earlier or {}).get('changes', [])
            self.assertEqual(earlier, spawn['changes'][:len(earlier)])
            for change in spawn['changes'][len(earlier):]:
                slot = graph['spawn_formations'][change['team']]
                self.assertEqual(change['before'], slot[change['slot']])
                slot[change['slot']] = change['after']
            # The graph's own summary describes the re-measured graph.
            summary = navgrid.validate_graph(current, {'bases': current['bases']})
            self.assertEqual(summary, dict(
                (key, current['validation'][key]) for key in summary))
            graph['validation'].update(summary)
            graph['validation']['spawn_obstacle_revalidation'] = spawn
            graph['bake']['obstacle_remeasure'] = receipt
            graph['bake']['navigation_collision_policy'] = receipt['policy']
            return graph

        for path in paths:
            with self.subTest(map=path.stem):
                data = json.loads(path.read_text())
                # Railway pruning already left some disconnected static
                # pockets in the retained input. Compare actual topology,
                # not its stale pre-pruning "one component" summary.
                prior=json.loads(subprocess.check_output(['git','show',
                    '100bac61:navgraphs/'+path.name],cwd=ROOT))
                before=navgrid._connected_components(prior)
                after=navgrid._connected_components(data)
                self.assertEqual(len(before),len(after),(path.stem,'new disconnected pocket'))
                self.assertEqual(len(after),data['validation']['components'])
                self.assertGreaterEqual(data['validation']['largest_fraction'],
                    round(before[0]/float(sum(before)),5))
                # Bot routes come from the built-in Default tactics, and a
                # graph names only its own identity.
                self.assertEqual([], route_fields(data))
                shipped=subprocess.check_output(['git','show',
                    '54c995f9:navgraphs/'+path.name],cwd=ROOT)
                self.assertEqual(with_obstacle_remeasure(with_chokepoint_meshes(
                    with_local_hazard_rebake(without_routes(json.loads(shipped)), data),
                    data), data), data)

    def test_reads_0920_bwt2_chunk_vector(self):
        settings = struct.pack('<f4i3I', 100.0, -4, 3, -4, 3, 0, 0, 0)
        chunks = struct.pack('<II', 8, 2)
        chunks += struct.pack('<Ihh', 1, -4, -4)
        chunks += struct.pack('<Ihh', 2, 3, 3)
        data = compiled_space((('BWT2', 2, struct.pack('<I', 32) + settings + chunks),))

        terrain = space.CompiledSpace(data).terrain_info_0920()

        self.assertEqual(100.0, terrain.chunk_size)
        self.assertEqual((-4, 3, -4, 3), terrain.bounds)
        self.assertEqual(((1, -4, -4), (2, 3, 3)), terrain.chunks)

    def test_truncated_or_unknown_terrain_layout_fails_closed(self):
        bad = compiled_space((('BWT2', 2, struct.pack('<II', 31, 0)),))
        with self.assertRaises(space.CompiledSpaceError):
            space.CompiledSpace(bad).terrain_info_0920()

    def test_navigation_requires_decoded_collision_and_water(self):
        data = compiled_space(tuple((name, 2, b'') for name in
                                    ('BWSG', 'BSGD', 'BWWa', 'WTCP')))
        with self.assertRaises(space.UnsafeBakeInputError) as error:
            space.CompiledSpace(data).require_safe_navigation_sources()
        self.assertIn('refusing', str(error.exception))

    def test_soft_spawn_clearance_honours_rotated_half_metre_boundary(self):
        identity = (1.0, 0.0, 0.0, 0.0,
                    0.0, 1.0, 0.0, 0.0,
                    0.0, 0.0, 1.0, 0.0,
                    0.0, 0.0, 0.0, 1.0)
        touching = baker._soft_destructible_spawn_obb(
            identity, (2.5, 0.7, -0.25, 3.5, 2.0, 0.25))
        inside_clearance = baker._soft_destructible_spawn_obb(
            identity, (2.49, 0.7, -0.25, 3.5, 2.0, 0.25))
        navgrid = types.SimpleNamespace(
            OBSTACLE_FLOOR_HEIGHT=0.6,
            VEHICLE_CLEARANCE_HEIGHT=2.4)

        # At 90 degrees the 2 m half-length lies on X.  Its clearance shell
        # ends at x=2.5, where exact contact is allowed but 1 cm inside is not.
        self.assertFalse(baker.spawn_soft_destructible_obb_blocked(
            types.SimpleNamespace(soft_spawn_obbs=(touching,)),
            0.0, 0.0, 0.0, math.pi / 2.0, 1.0, 2.0, navgrid))
        self.assertTrue(baker.spawn_soft_destructible_obb_blocked(
            types.SimpleNamespace(soft_spawn_obbs=(inside_clearance,)),
            0.0, 0.0, 0.0, math.pi / 2.0, 1.0, 2.0, navgrid))
        # Without the rotation the 1 m half-width lies on X, so the same body
        # remains a full metre outside the expanded chassis footprint.
        self.assertFalse(baker.spawn_soft_destructible_obb_blocked(
            types.SimpleNamespace(soft_spawn_obbs=(inside_clearance,)),
            0.0, 0.0, 0.0, 0.0, 1.0, 2.0, navgrid))

    def test_compiled_bridge_keeps_walkable_deck_and_blocks_body(self):
        deck = ((0.0, 2.0, 0.0), (4.0, 2.0, 0.0), (0.0, 2.0, 4.0))
        body = ((0.0, 0.0, 0.0), (0.0, 4.0, 0.0), (0.0, 0.0, 4.0))

        class Obstacles(object):
            def __init__(self):
                self.bridge_instance_count = 0
                self.bridge_surface_triangle_count = 0
                self.surfaces = []
                self.blockers = []

            def _bridge_deck_triangles(self, triangles):
                return {id(triangles[0])}

            def _raster_surface_triangle(self, triangle):
                self.surfaces.append(triangle)

            def _raster_triangle(self, triangle):
                self.blockers.append(triangle)

        obstacles = Obstacles()
        navgrid = types.SimpleNamespace(
            _is_bridge_model=lambda name: 'bridge' in name.lower())

        baker._raster_compiled_collision_instance(
            obstacles, 'content/WideBridge.primitives_processed',
            [deck, body], navgrid)

        self.assertEqual(1, obstacles.bridge_instance_count)
        self.assertEqual(1, obstacles.bridge_surface_triangle_count)
        self.assertEqual([deck], obstacles.surfaces)
        self.assertEqual([body], obstacles.blockers)

    @staticmethod
    def _bsp2_v2(triangles, node_count=1, shared_count=0,
                 plane_size=16, triangle_size=40, node_size=40):
        values = [coordinate
                  for triangle in triangles
                  for point in triangle
                  for coordinate in point]
        minimum = tuple(min(point[axis]
                            for triangle in triangles
                            for point in triangle)
                        if triangles else 0.0
                        for axis in range(3))
        maximum = tuple(max(point[axis]
                            for triangle in triangles
                            for point in triangle)
                        if triangles else 0.0
                        for axis in range(3))
        header = struct.pack(
            '<4I3I6f2I', 0x02505342, plane_size, triangle_size, node_size,
            len(triangles), node_count, shared_count,
            *(minimum + maximum + (0, 0)))
        triangle_data = b''.join(
            # WorldTriangle::Flags flags_, WorldTriangle::Padding padding_.
            struct.pack('<9fHH', *values[index:index + 9], 0, 0)
            for index in range(0, len(values), 9))
        return (header + triangle_data + b'\x00' * (shared_count * 4) +
                b'\x00' * (node_count * node_size))

    def test_bsp2_v2_uses_exact_current_layout_not_legacy_header_counts(self):
        triangles = [
            ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0), (7.0, 8.0, 9.0)),
            ((-1.0, -2.0, -3.0), (-4.0, -5.0, -6.0),
             (-7.0, -8.0, -9.0)),
        ]
        navgrid = types.SimpleNamespace(
            _bsp_triangles=lambda unused_section, unused_names, unused_flags:
            self.fail('version 2 must not use the legacy parser'))

        decoded = baker._bsp_triangles_0922(
            self._bsp2_v2(triangles, node_count=3, shared_count=2), navgrid)

        self.assertEqual(triangles, decoded)

    def test_bsp2_v2_rejects_wrong_abi_counts_and_trailing_bytes(self):
        triangle = ((0.0, 0.0, 0.0),
                    (1.0, 0.0, 0.0),
                    (0.0, 1.0, 0.0))
        navgrid = types.SimpleNamespace(_bsp_triangles=None)
        wrong_triangle_count = bytearray(self._bsp2_v2([triangle]))
        struct.pack_into('<I', wrong_triangle_count, 16, 2)
        malformed = (
            self._bsp2_v2([triangle], plane_size=12),
            self._bsp2_v2([triangle], node_count=0),
            bytes(wrong_triangle_count),
            self._bsp2_v2([triangle])[:-1],
            self._bsp2_v2([triangle]) + b'\x00',
        )

        for section_data in malformed:
            with self.subTest(length=len(section_data)):
                with self.assertRaises(ValueError):
                    baker._bsp_triangles_0922(section_data, navgrid)

    def test_bsp2_legacy_layout_remains_compatible(self):
        triangle = ((0.0, 1.0, 2.0),
                    (3.0, 4.0, 5.0),
                    (6.0, 7.0, 8.0))
        section_data = (struct.pack('<4I', 0x00505342, 1, 1, 0) +
                        struct.pack('<9fI',
                                    *(triangle[0] + triangle[1] + triangle[2] +
                                      (0,))))
        navgrid = types.SimpleNamespace(
            _bsp_triangles=lambda value, names, flags:
            [('legacy', value, names, flags)])

        decoded = baker._bsp_triangles_0922(section_data, navgrid)

        self.assertEqual([('legacy', section_data, (), {})], decoded)

    def test_great_wall_4m_grid_phase_changes_only_x_and_is_recorded(self):
        original = (-500.0, -500.0, 500.0, 500.0)
        self.assertEqual(
            (-501.0, -501.0, 501.0, 501.0),
            baker._target_sampling_bounds(
                '59_asia_great_wall', {'bounds': original}, 3.0))
        self.assertEqual(
            original,
            baker._target_sampling_bounds(
                '07_lakeville', {'bounds': original}, 4.0))

        phased = baker._target_sampling_bounds(
            '59_asia_great_wall', {'bounds': original}, 4.0)

        self.assertEqual((-502.0, -500.0, 502.0, 500.0), phased)
        self.assertEqual(original[1::2], phased[1::2])
        graph = {
            'cell_size': 4.0,
            'bounds': list(phased),
            'origin': [-500.0, -498.0],
            'width': 251,
            'height': 250,
            'directions': [
                [-1, -1], [0, -1], [1, -1], [-1, 0],
                [1, 0], [-1, 1], [0, 1], [1, 1],
            ],
            'heights_mm': [None] * (251 * 250),
            'hazards': [0] * (251 * 250),
            'links': [0] * (251 * 250),
            'bake': {},
        }
        def index(x, z):
            column = int((x + 500.0) / 4.0)
            row = int((z + 498.0) / 4.0)
            return row * 251 + column
        north = 1 << graph['directions'].index([0, 1])
        south = 1 << graph['directions'].index([0, -1])
        for z in (-150.0, -146.0, -142.0):
            graph['heights_mm'][index(404.0, z)] = 1000
        graph['links'][index(404.0, -150.0)] |= north
        graph['links'][index(404.0, -146.0)] |= north | south
        graph['links'][index(404.0, -142.0)] |= south
        self.assertTrue(baker._record_target_grid_phase(
            graph, '59_asia_great_wall', 4.0))
        self.assertEqual(list(original), graph['bounds'])
        self.assertEqual(-500.0, graph['origin'][0])
        self.assertEqual(
            500.0,
            graph['origin'][0] +
            (graph['width'] - 1) * graph['cell_size'])
        self.assertEqual({
            'map': '59_asia_great_wall',
            'axis': 'x',
            'cell_size': 4.0,
            'original_expanded_bounds': list(original),
            'applied_sampling_bounds': list(phased),
            'public_gameplay_bounds': list(original),
            'origin': [-500.0, -498.0],
            'dimensions': [251, 250],
            'passage_x': 404.0,
            'passage_x_index': 226,
            'passage_nodes': [
                [404.0, -150.0], [404.0, -146.0], [404.0, -142.0],
            ],
            'reason': '#1513 gatehouse passage requires an x=404m graph centre',
        }, graph['bake']['grid_phase_override'])

    def test_sampling_grid_stays_inside_the_stock_arena_rectangle(self):
        arena = (-500.0, -500.0, 500.0, 500.0)
        config = {
            'bounds': arena,
            # An objective at the arena's east edge. A 16 m margin used to
            # push the sampled rectangle out to x=512, and Bot A* reached
            # every cell baked out there.
            'bases': ((496.0, -316.0), (54.0, -446.0)),
        }

        self.assertEqual(
            arena, baker._target_sampling_bounds('05_prohorovka', config, 4.0))

    def test_sampling_grid_rounds_outward_without_moving_the_grid_phase(self):
        # Stalingrad's stock rectangle is not a multiple of the 4 m cell.
        arena = (-500.0, -500.0, 450.0, 450.0)

        sampled = baker._target_sampling_bounds(
            '92_stalingrad', {'bounds': arena}, 4.0)

        self.assertEqual(arena[:2], sampled[:2])
        self.assertGreaterEqual(sampled[2], arena[2])
        self.assertLess(sampled[2] - arena[2], 4.0)
        self.assertLess(sampled[3] - arena[3], 4.0)

    def test_sampling_grid_refuses_an_objective_outside_the_play_area(self):
        config = {'bounds': (-500.0, -500.0, 500.0, 500.0),
                  'bases': ((504.0, 0.0), (0.0, 0.0))}

        with self.assertRaises(space.UnsafeBakeInputError):
            baker._target_sampling_bounds('05_prohorovka', config, 4.0)

    def test_published_bounds_are_the_stock_rectangle_not_the_sampled_grid(self):
        arena = (-8.0, -4.0, 4.0, 4.0)
        graph = {
            'cell_size': 4.0,
            'bounds': [-8.0, -4.0, 8.0, 4.0],
            'origin': [-6.0, -2.0],
            'width': 4,
            'height': 2,
            'heights_mm': [0, 0, 0, None, 0, 0, 0, None],
        }

        baker._publish_gameplay_bounds(graph, {'bounds': arena})

        self.assertEqual(list(arena), graph['bounds'])
        graph['heights_mm'][3] = 0
        with self.assertRaises(space.UnsafeBakeInputError):
            baker._publish_gameplay_bounds(graph, {'bounds': arena})

    def test_great_wall_4m_grid_phase_rejects_any_contract_drift(self):
        original = (-500.0, -500.0, 500.0, 500.0)
        with self.assertRaises(space.UnsafeBakeInputError):
            baker._target_sampling_bounds(
                '59_asia_great_wall',
                {'bounds': (-499.0,) + original[1:]}, 4.0)
        with self.assertRaises(space.UnsafeBakeInputError):
            baker._target_sampling_bounds(
                '59_asia_great_wall',
                {'bounds': (-500.0, -500.0, 502.0, 500.0)}, 4.0)

        valid = {
            'cell_size': 4.0,
            'bounds': [-502.0, -500.0, 502.0, 500.0],
            'origin': [-500.0, -498.0],
            'width': 251,
            'height': 250,
            'directions': [
                [-1, -1], [0, -1], [1, -1], [-1, 0],
                [1, 0], [-1, 1], [0, 1], [1, 1],
            ],
            'heights_mm': [None] * (251 * 250),
            'hazards': [0] * (251 * 250),
            'links': [0] * (251 * 250),
            'bake': {},
        }
        def index(x, z):
            column = int((x + 500.0) / 4.0)
            row = int((z + 498.0) / 4.0)
            return row * 251 + column
        north = 1 << valid['directions'].index([0, 1])
        south = 1 << valid['directions'].index([0, -1])
        for z in (-150.0, -146.0, -142.0):
            valid['heights_mm'][index(404.0, z)] = 1000
        valid['links'][index(404.0, -150.0)] |= north
        valid['links'][index(404.0, -146.0)] |= north | south
        valid['links'][index(404.0, -142.0)] |= south
        mutations = (
            ('cell_size', 3.999),
            ('bounds', [-500.0, -500.0, 500.0, 500.0]),
            ('origin', [-498.0, -498.0]),
            ('width', 250),
            ('height', 251),
            ('bake', None),
        )
        for key, value in mutations:
            with self.subTest(key=key):
                graph = dict(valid)
                graph[key] = value
                with self.assertRaises(space.UnsafeBakeInputError):
                    baker._record_target_grid_phase(
                        graph, '59_asia_great_wall', 4.0)

        passage_mutations = ('node', 'hazard', 'link', 'side')
        for name in passage_mutations:
            with self.subTest(passage=name):
                graph = dict(valid)
                graph['heights_mm'] = list(valid['heights_mm'])
                graph['hazards'] = list(valid['hazards'])
                graph['links'] = list(valid['links'])
                graph['bake'] = {}
                if name == 'node':
                    graph['heights_mm'][index(404.0, -146.0)] = None
                elif name == 'hazard':
                    graph['hazards'][index(404.0, -146.0)] = 2
                elif name == 'link':
                    graph['links'][index(404.0, -146.0)] &= ~north
                else:
                    graph['heights_mm'][index(400.0, -146.0)] = 1000
                with self.assertRaises(space.UnsafeBakeInputError):
                    baker._record_target_grid_phase(
                        graph, '59_asia_great_wall', 4.0)

    def test_bwwa_cell_ranges_are_half_open_at_exact_boundary(self):
        record = {'start_id': 0, 'end_id': 2}
        self.assertEqual([(record, 'a'), (record, 'b')],
                         baker.bwwa_regions([record], ['a', 'b']))
        with self.assertRaises(space.UnsafeBakeInputError):
            baker.bwwa_regions([{'start_id': 0, 'end_id': 3}], ['a', 'b'])

    def test_bwwa_cells_transform_from_record_local_to_world_space(self):
        record = {'start_id': 0, 'end_id': 1, 'position': (10.0, -2.0, 20.0),
                  'orientation': 0.0}
        self.assertEqual([(record, (10.0, 0.0, 20.0, 14.0, 0.0, 26.0))],
                         baker.bwwa_world_regions([record], [(0, 0, 0, 4, 0, 6)]))

    def test_bwwa_rotated_aabb_corner_is_not_water(self):
        record = {'start_id': 0, 'end_id': 1, 'position': (0.0, 0.0, 0.0),
                  'orientation': math.pi / 4.0}
        cell = (0.0, 0.0, 0.0, 2.0, 0.0, 2.0)
        unused_record, bounds = baker.bwwa_world_regions([record], [cell])[0]
        self.assertFalse(baker.bwwa_contains(record, cell, bounds[0], bounds[5]))
        self.assertTrue(baker.bwwa_contains(record, cell, 0.0, 0.0))

    @staticmethod
    def _lakeville_corner_graph():
        return {
            'origin': [-122.0, 42.0], 'cell_size': 4.0,
            'width': 2, 'height': 2,
            'directions': [
                [-1, -1], [0, -1], [1, -1], [-1, 0],
                [1, 0], [-1, 1], [0, 1], [1, 1],
            ],
            'heights_mm': [None, 10000, 11000, 10000],
            'hazards': [2, 0, 0, 0],
            'links': [0, 0, 0, 0],
        }

    @staticmethod
    def _lakeville_corner_dependencies(segment_clear=None, ground_height=None,
                                        water_depth=None, blocked=None,
                                        edge_clear=None):
        class Terrain(object):
            def water_depth(self, x, z, ground):
                if water_depth is None:
                    return 0.0
                return water_depth(x, z, ground)

        class Obstacles(object):
            def surface_height(self, unused_x, unused_z):
                return None

            def blocked(self, x, z, ground, margin):
                if blocked is None:
                    return False
                return blocked(x, z, ground, margin)

        navgrid = types.SimpleNamespace(
            HAZARD_EDGE=2, HAZARD_WATER=1, WATER_DEPTH_LIMIT=0.9,
            BRIDGE_OBSTACLE_MARGIN=1.0, VEHICLE_HALF_WIDTH=2.15,
            MAX_GRADE_UP=0.38, MAX_GRADE_DOWN=0.38,
            _segment_clear=segment_clear or (
                lambda unused_terrain, unused_obstacles,
                unused_start, unused_end: True),
            _ground_height=lambda unused_terrain, unused_obstacles, x, z:
            ground_height(x, z) if ground_height is not None else 10.0,
            _has_safe_edge_clearance=lambda unused_terrain, unused_obstacles,
            x, z, ground: edge_clear(x, z, ground)
            if edge_clear is not None else True,
        )
        return Terrain(), Obstacles(), navgrid

    def test_lakeville_corner_link_changes_only_the_proved_two_bits(self):
        graph = self._lakeville_corner_graph()
        segments = []
        samples = []
        terrain, obstacles, navgrid = self._lakeville_corner_dependencies(
            segment_clear=lambda unused_terrain, unused_obstacles, start, end:
            segments.append((start, end)) or True,
            edge_clear=lambda x, z, ground:
            samples.append((x, z, ground)) or True,
        )

        added = baker.install_lakeville_narrow_corner_link(
            graph, terrain, obstacles, navgrid)

        self.assertEqual(1, added)
        self.assertEqual(2, len(segments))
        self.assertEqual(8, len(samples))
        for first, second in zip(samples[:4], samples[1:4]):
            self.assertLessEqual(
                math.hypot(second[0] - first[0],
                           second[1] - first[1]), 2.0)
        self.assertEqual([0, 1 << 5, 1 << 2, 0], graph['links'])

    def test_lakeville_corner_link_rejects_contract_drift(self):
        cases = ('endpoint', 'corner_hazard', 'one_way', 'water',
                 'blocked', 'edge', 'grade')
        for name in cases:
            with self.subTest(name=name):
                graph = self._lakeville_corner_graph()
                if name == 'endpoint':
                    graph['heights_mm'][1] = None
                if name == 'corner_hazard':
                    graph['hazards'][0] = 3
                calls = []
                terrain, obstacles, navgrid = self._lakeville_corner_dependencies(
                    segment_clear=lambda unused_terrain, unused_obstacles,
                    start, unused_end: calls.append(start) or
                    not (name == 'one_way' and len(calls) == 2),
                    water_depth=lambda unused_x, unused_z, unused_ground:
                    1.0 if name == 'water' else 0.0,
                    blocked=lambda unused_x, unused_z, unused_ground,
                    unused_margin: name == 'blocked',
                    edge_clear=lambda unused_x, unused_z, unused_ground:
                    name != 'edge',
                    ground_height=lambda x, unused_z:
                    x * 10.0 if name == 'grade' else 10.0,
                )

                with self.assertRaises(space.UnsafeBakeInputError):
                    baker.install_lakeville_narrow_corner_link(
                        graph, terrain, obstacles, navgrid)

                self.assertEqual([0, 0, 0, 0], graph['links'])

    @staticmethod
    def _reviewed_adapter_dependencies(height=None, water=None, blocked=None,
                                       edge=None, surface=None,
                                       segment_clear=None):
        class Terrain(object):
            def height(self, x, z):
                return height(x, z) if height is not None else 0.0

            def water_depth(self, x, z, ground):
                return water(x, z, ground) if water is not None else 0.0

        class Obstacles(object):
            def blocked(self, x, z, ground, margin):
                return (blocked(x, z, ground, margin)
                        if blocked is not None else False)

            def surface_height(self, x, z):
                return surface(x, z) if surface is not None else None

        terrain = Terrain()
        obstacles = Obstacles()
        navgrid = types.SimpleNamespace(
            HAZARD_WATER=1,
            HAZARD_EDGE=2,
            HAZARD_SHALLOW_WATER=4,
            # The shipped baker keeps this on the navigable water limit, so
            # only a reviewed ford's scoped depth can raise the shallow class.
            SHALLOW_WATER_THRESHOLD=0.9,
            WATER_DEPTH_LIMIT=0.9,
            VEHICLE_HALF_WIDTH=2.15,
            BRIDGE_OBSTACLE_MARGIN=1.0,
            MAX_GRADE_UP=0.38,
            MAX_GRADE_DOWN=0.38,
            _ground_height=lambda current_terrain, current_obstacles, x, z:
            max(value for value in (
                current_terrain.height(x, z),
                current_obstacles.surface_height(x, z))
                if value is not None),
            _has_safe_edge_clearance=lambda unused_terrain, unused_obstacles,
            x, z, ground: edge(x, z, ground) if edge is not None else True,
            _segment_clear=segment_clear or (
                lambda unused_terrain, unused_obstacles,
                unused_start, unused_end: True),
        )
        return terrain, obstacles, navgrid

    @staticmethod
    def _reviewed_adapter_graph(origin=(0.0, 0.0), width=3, height=3):
        return {
            'origin': list(origin),
            'cell_size': 4.0,
            'width': width,
            'height': height,
            'directions': [
                [-1, -1], [0, -1], [1, -1], [-1, 0],
                [1, 0], [-1, 1], [0, 1], [1, 1],
            ],
            'heights_mm': [None] * (width * height),
            'hazards': [0] * (width * height),
            'links': [0] * (width * height),
        }

    @staticmethod
    def _adapter_index(graph, point):
        column = int(round(
            (point[0] - graph['origin'][0]) / graph['cell_size']))
        row = int(round(
            (point[1] - graph['origin'][1]) / graph['cell_size']))
        return row * graph['width'] + column

    def test_reviewed_narrow_corner_adds_only_the_safe_diagonal(self):
        graph = self._reviewed_adapter_graph(width=2, height=2)
        graph['heights_mm'][self._adapter_index(graph, (0.0, 0.0))] = 0
        graph['heights_mm'][self._adapter_index(graph, (4.0, 4.0))] = 0
        for point in ((4.0, 0.0), (0.0, 4.0)):
            graph['hazards'][self._adapter_index(graph, point)] = 2
        contract = {
            'id': 'test_safe_diagonal',
            'points': ((0.0, 0.0), (4.0, 4.0)),
            'side_states': {(4.0, 0.0): 2, (0.0, 4.0): 2},
        }
        terrain, obstacles, navgrid = self._reviewed_adapter_dependencies()

        record = baker.install_reviewed_narrow_corner_link(
            graph, terrain, obstacles, navgrid, contract)

        self.assertEqual('safe_diagonal', record['kind'])
        self.assertEqual(2, record['directed_links_added'])
        self.assertEqual([1 << 7, 0, 0, 1], graph['links'])
        self.assertEqual([0, 2, 2, 0], graph['hazards'])
        self.assertEqual([0, None, None, 0], graph['heights_mm'])

    def test_reviewed_narrow_corner_rejects_side_cell_drift_before_mutation(self):
        graph = self._reviewed_adapter_graph(width=2, height=2)
        graph['heights_mm'][0] = 0
        graph['heights_mm'][3] = 0
        graph['hazards'][1] = 2
        graph['hazards'][2] = 3
        original = copy.deepcopy(graph)
        terrain, obstacles, navgrid = self._reviewed_adapter_dependencies()
        contract = {
            'id': 'test_safe_diagonal',
            'points': ((0.0, 0.0), (4.0, 4.0)),
            'side_states': {(4.0, 0.0): 2, (0.0, 4.0): 2},
        }

        with self.assertRaises(space.UnsafeBakeInputError):
            baker.install_reviewed_narrow_corner_link(
                graph, terrain, obstacles, navgrid, contract)

        self.assertEqual(original, graph)

    def test_reviewed_terrain_path_revives_only_listed_edge_cell(self):
        graph = self._reviewed_adapter_graph(width=3, height=2)
        points = ((0.0, 4.0), (4.0, 4.0), (8.0, 4.0))
        graph['heights_mm'][self._adapter_index(graph, points[0])] = 0
        graph['heights_mm'][self._adapter_index(graph, points[2])] = 0
        middle = self._adapter_index(graph, points[1])
        graph['hazards'][middle] = 2
        side = self._adapter_index(graph, (4.0, 0.0))
        graph['hazards'][side] = 2
        contract = {
            'id': 'test_edge_path',
            'kind': 'edge_erosion',
            'points': points,
            'missing_states': {(4.0, 4.0): 2},
            'side_states': {(4.0, 0.0): 2},
            'maximum_water_depth': 0.9,
        }
        terrain, obstacles, navgrid = self._reviewed_adapter_dependencies(
            edge=lambda x, unused_z, unused_ground: x != 4.0)

        record = baker.install_reviewed_terrain_path(
            graph, terrain, obstacles, navgrid, contract)

        self.assertEqual('edge_erosion', record['kind'])
        self.assertEqual(1, record['revived_nodes'])
        self.assertEqual(4, record['directed_links_added'])
        self.assertEqual(0, graph['heights_mm'][middle])
        self.assertEqual(0, graph['hazards'][middle])
        self.assertIsNone(graph['heights_mm'][side])
        self.assertEqual(2, graph['hazards'][side])
        east = 1 << graph['directions'].index([1, 0])
        west = 1 << graph['directions'].index([-1, 0])
        self.assertTrue(graph['links'][self._adapter_index(
            graph, points[0])] & east)
        self.assertTrue(graph['links'][middle] & east)
        self.assertTrue(graph['links'][middle] & west)
        self.assertTrue(graph['links'][self._adapter_index(
            graph, points[2])] & west)

    def test_reviewed_ford_marks_revived_water_as_shallow_only(self):
        graph = self._reviewed_adapter_graph(width=3, height=2)
        points = ((0.0, 4.0), (4.0, 4.0), (8.0, 4.0))
        graph['heights_mm'][self._adapter_index(graph, points[0])] = 0
        graph['heights_mm'][self._adapter_index(graph, points[2])] = 0
        middle = self._adapter_index(graph, points[1])
        graph['hazards'][middle] = 3
        side = self._adapter_index(graph, (4.0, 0.0))
        graph['hazards'][side] = 1
        contract = {
            'id': 'test_ford',
            'kind': 'ford',
            'points': points,
            'missing_states': {(4.0, 4.0): 3},
            'side_states': {(4.0, 0.0): 1},
            'maximum_water_depth': 1.1,
        }
        terrain, obstacles, navgrid = self._reviewed_adapter_dependencies(
            water=lambda x, unused_z, unused_ground:
            1.0 if 2.0 <= x <= 6.0 else 0.0,
            edge=lambda x, unused_z, unused_ground:
            not (2.0 <= x <= 6.0))

        record = baker.install_reviewed_terrain_path(
            graph, terrain, obstacles, navgrid, contract)

        self.assertEqual(1.0, record['maximum_water_depth'])
        self.assertEqual(4, graph['hazards'][middle])
        self.assertIsNone(graph['heights_mm'][side])
        self.assertEqual(1, graph['hazards'][side])

    def test_shallow_water_class_shares_the_baseline_navigable_limit(self):
        # Ordinary navigable water must not also be a route hazard.  A split
        # between these two constants is what made bots queue on the dry bank
        # of a twenty-centimetre ditch while the native probe was willing to
        # drive it, so the baker refuses to bake when they disagree.
        navgrid = baker.navgrid

        self.assertEqual(navgrid.WATER_DEPTH_LIMIT,
                         baker.SHALLOW_WATER_THRESHOLD)
        self.assertEqual(1.2, baker.SHALLOW_WATER_THRESHOLD)

    def test_reviewed_contracts_never_expect_shallow_water_on_a_closed_cell(self):
        # A cell the baker rejected carries only deep water and edge state.
        # Ordinary navigable water no longer sets HAZARD_SHALLOW_WATER, so a
        # contract that still expected it would describe a graph this baker
        # cannot produce and would fail its own pre-mutation assertion.
        navgrid = baker.navgrid
        contracts = []
        for records in baker._REVIEWED_TERRAIN_PATH_CONTRACTS.values():
            contracts.extend(records)
        for records in baker._REVIEWED_NARROW_CORNER_CONTRACTS.values():
            contracts.extend(records)
        self.assertTrue(contracts)
        for contract in contracts:
            for key in ('missing_states', 'side_states'):
                for point, hazard in (contract.get(key) or {}).items():
                    with self.subTest(contract=contract['id'], point=point):
                        self.assertFalse(
                            int(hazard) & navgrid.HAZARD_SHALLOW_WATER)

    def test_reviewed_ford_leaves_ordinary_navigable_water_unflagged(self):
        # One ford, both sides of the limit: the deep cell keeps the shallow
        # class and its controlled-ford discipline, while the knee-deep cell
        # the runtime probe would drive without complaint becomes plain ground.
        graph = self._reviewed_adapter_graph(width=5, height=2)
        points = ((0.0, 4.0), (4.0, 4.0), (8.0, 4.0), (12.0, 4.0), (16.0, 4.0))
        for point in (points[0], points[2], points[4]):
            graph['heights_mm'][self._adapter_index(graph, point)] = 0
        deep = self._adapter_index(graph, points[1])
        knee = self._adapter_index(graph, points[3])
        graph['hazards'][deep] = 1
        graph['hazards'][knee] = 2
        side = self._adapter_index(graph, (4.0, 0.0))
        graph['hazards'][side] = 1
        contract = {
            'id': 'test_ford',
            'kind': 'ford',
            'points': points,
            'missing_states': {(4.0, 4.0): 1, (12.0, 4.0): 2},
            'side_states': {(4.0, 0.0): 1},
            'maximum_water_depth': 1.1,
        }

        def water(x, unused_z, unused_ground):
            if 2.0 <= x <= 6.0:
                return 1.0
            if 10.0 <= x <= 14.0:
                return 0.5
            return 0.0

        terrain, obstacles, navgrid = self._reviewed_adapter_dependencies(
            water=water,
            edge=lambda x, unused_z, unused_ground: not 2.0 <= x <= 14.0)

        record = baker.install_reviewed_terrain_path(
            graph, terrain, obstacles, navgrid, contract)

        self.assertEqual(1.0, record['maximum_water_depth'])
        self.assertEqual(2, record['revived_nodes'])
        self.assertEqual(navgrid.HAZARD_SHALLOW_WATER, graph['hazards'][deep])
        self.assertEqual(0, graph['hazards'][knee])
        self.assertEqual(0, graph['heights_mm'][deep])
        self.assertEqual(0, graph['heights_mm'][knee])
        self.assertIsNone(graph['heights_mm'][side])
        self.assertEqual(1, graph['hazards'][side])

    def test_reviewed_terrain_path_rejects_drift_before_mutation(self):
        contract = {
            'id': 'test_edge_path',
            'kind': 'edge_erosion',
            'points': ((0.0, 4.0), (4.0, 4.0), (8.0, 4.0)),
            'missing_states': {(4.0, 4.0): 2},
            'side_states': {(4.0, 0.0): 2},
            'maximum_water_depth': 0.9,
        }
        for name in ('water', 'blocked', 'grade', 'side'):
            with self.subTest(name=name):
                graph = self._reviewed_adapter_graph(width=3, height=2)
                graph['heights_mm'][self._adapter_index(
                    graph, (0.0, 4.0))] = 0
                graph['heights_mm'][self._adapter_index(
                    graph, (8.0, 4.0))] = 0
                graph['hazards'][self._adapter_index(
                    graph, (4.0, 4.0))] = 2
                graph['hazards'][self._adapter_index(
                    graph, (4.0, 0.0))] = (3 if name == 'side' else 2)
                original = copy.deepcopy(graph)
                terrain, obstacles, navgrid = self._reviewed_adapter_dependencies(
                    height=(lambda x, unused_z: x)
                    if name == 'grade' else None,
                    water=(lambda unused_x, unused_z, unused_ground: 1.0)
                    if name == 'water' else None,
                    blocked=(lambda unused_x, unused_z, unused_ground,
                             unused_margin: True)
                    if name == 'blocked' else None,
                    edge=lambda unused_x, unused_z, unused_ground: False,
                )

                with self.assertRaises(space.UnsafeBakeInputError):
                    baker.install_reviewed_terrain_path(
                        graph, terrain, obstacles, navgrid, contract)

                self.assertEqual(original, graph)

    def test_munchen_underpass_replaces_only_the_centre_bridge_layer(self):
        graph = self._reviewed_adapter_graph(
            origin=(-202.0, 70.0), width=4, height=9)
        path = (
            (-198.0, 74.0), (-194.0, 78.0), (-194.0, 82.0),
            (-194.0, 86.0), (-194.0, 90.0), (-194.0, 94.0),
            (-190.0, 98.0), (-190.0, 102.0),
        )
        for point in (path[0], path[-2], path[-1]):
            graph['heights_mm'][self._adapter_index(graph, point)] = 0
        centre_decks = ((-194.0, 82.0), (-194.0, 86.0),
                        (-194.0, 90.0))
        side_decks = (
            (-198.0, 82.0), (-190.0, 82.0),
            (-198.0, 86.0), (-190.0, 86.0),
            (-198.0, 90.0), (-190.0, 90.0),
        )
        east = 1 << graph['directions'].index([1, 0])
        west = 1 << graph['directions'].index([-1, 0])
        for point in centre_decks:
            graph['heights_mm'][self._adapter_index(graph, point)] = 8500
        for point in side_decks:
            index = self._adapter_index(graph, point)
            graph['heights_mm'][index] = 8500
            graph['links'][index] = east if point[0] == -198.0 else west
        terrain, obstacles, navgrid = self._reviewed_adapter_dependencies(
            surface=lambda x, z: 8.5
            if 80.0 <= z <= 92.0 and -198.0 <= x <= -190.0 else None)

        record = baker.install_munchen_underpass(
            graph, terrain, obstacles, navgrid)

        self.assertEqual('underpass_layer', record['kind'])
        self.assertEqual(3, record['replaced_upper_layer_nodes'])
        self.assertEqual(2, record['revived_nodes'])
        self.assertEqual(8.5, record['minimum_overhead_clearance'])
        for point in centre_decks + ((-194.0, 78.0), (-194.0, 94.0)):
            self.assertEqual(0, graph['heights_mm'][
                self._adapter_index(graph, point)])
        for point in side_decks:
            index = self._adapter_index(graph, point)
            self.assertEqual(8500, graph['heights_mm'][index])
            self.assertEqual(0, graph['links'][index] &
                             (east if point[0] == -198.0 else west))
        for point in ((-198.0, 78.0), (-190.0, 78.0),
                      (-198.0, 94.0), (-190.0, 94.0)):
            self.assertIsNone(graph['heights_mm'][
                self._adapter_index(graph, point)])

    def test_reviewed_adapter_inventory_stays_map_local(self):
        self.assertEqual(
            {'31_airfield', '84_winter', '92_stalingrad'},
            set(baker._REVIEWED_NARROW_CORNER_CONTRACTS))
        self.assertEqual(
            {'29_el_hallouf', '45_north_america',
             '59_asia_great_wall'},
            set(baker._REVIEWED_TERRAIN_PATH_CONTRACTS))
        highway = baker._REVIEWED_TERRAIN_PATH_CONTRACTS[
            '45_north_america']
        self.assertEqual([1.01, 1.25],
                         [item['maximum_water_depth'] for item in highway])

    def test_stock_spawn_ingress_is_downhill_and_one_way(self):
        directions = ((-1, -1), (0, -1), (1, -1), (-1, 0),
                      (1, 0), (-1, 1), (0, 1), (1, 1))
        graph = {
            'origin': [0.0, 0.0], 'cell_size': 1.0,
            'width': 5, 'height': 1,
            'heights_mm': [None, None, None, None, 0],
            'links': [0, 0, 0, 0, 0],
            'hazards': [2, 2, 2, 2, 0],
        }

        class Terrain(object):
            def height(self, x, unused_z):
                return 4.0 - float(x)

            def water_depth(self, unused_x, unused_z, unused_height):
                return 0.0

        class Obstacles(object):
            def surface_height(self, unused_x, unused_z):
                return None

            def blocked(self, unused_x, unused_z, unused_height, margin):
                return False

        navgrid = types.SimpleNamespace(
            DIRECTIONS=directions,
            WATER_DEPTH_LIMIT=0.9,
            VEHICLE_HALF_WIDTH=2.15,
            HAZARD_WATER=1,
            HAZARD_EDGE=2,
            _ground_height=lambda terrain, unused_obstacles, x, z:
                terrain.height(x, z),
            _node_point=lambda value, index: (
                value['origin'][0] + index % value['width'] * value['cell_size'],
                value['origin'][1] + index // value['width'] * value['cell_size']),
        )

        record = baker.find_downhill_spawn_ingress(
            graph, Terrain(), Obstacles(), (0.0, 0.0), (10.0, 0.0), navgrid)
        validation = baker.install_downhill_spawn_ingress(graph, record, navgrid)

        self.assertEqual([[0, 0], [1, 0], [2, 0], [3, 0], [4, 0]],
                         record['cells'])
        self.assertEqual([4000, 3000, 2000, 1000, 0], graph['heights_mm'])
        self.assertEqual(4, validation['one_way_links'])
        self.assertTrue(validation['forward_connected'])
        self.assertTrue(validation['reverse_links_absent'])
        east = 1 << directions.index((1, 0))
        west = 1 << directions.index((-1, 0))
        self.assertTrue(all(graph['links'][index] & east for index in range(4)))
        self.assertTrue(all(not graph['links'][index] & west for index in range(1, 5)))

    def test_stock_spawn_ingress_rejects_an_uphill_step(self):
        graph = {
            'origin': [0.0, 0.0], 'cell_size': 1.0,
            'width': 3, 'height': 1,
            'heights_mm': [None, None, 0],
            'links': [0, 0, 0], 'hazards': [2, 2, 0],
        }

        class Terrain(object):
            def height(self, x, unused_z):
                return (2.0, 3.0, 0.0)[int(x)]

            def water_depth(self, unused_x, unused_z, unused_height):
                return 0.0

        class Obstacles(object):
            def surface_height(self, unused_x, unused_z):
                return None

            def blocked(self, unused_x, unused_z, unused_height, margin):
                return False

        directions = ((-1, -1), (0, -1), (1, -1), (-1, 0),
                      (1, 0), (-1, 1), (0, 1), (1, 1))
        navgrid = types.SimpleNamespace(
            DIRECTIONS=directions, WATER_DEPTH_LIMIT=0.9,
            VEHICLE_HALF_WIDTH=2.15, HAZARD_WATER=1, HAZARD_EDGE=2,
            _ground_height=lambda terrain, unused_obstacles, x, z:
                terrain.height(x, z),
            _node_point=lambda value, index: (float(index), 0.0),
        )
        with self.assertRaises(space.UnsafeBakeInputError):
            baker.find_downhill_spawn_ingress(
                graph, Terrain(), Obstacles(), (0.0, 0.0), (10.0, 0.0), navgrid)


if __name__ == '__main__':
    unittest.main()
