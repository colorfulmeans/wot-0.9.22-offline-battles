"""One obstacle law from native hull motion to the baked navigation graphs.

native/world_stage.cpp probes a hull's way with horizontal rays at fixed
heights above its ground contact. Planning casts the same rays, natively and in
Python, and the baked graphs and the impassable-wreck listing treat collision
from the lowest of them up to a hull's height as an obstacle.
tools/remeasure_navigation_obstacles_0922.py brings a graph measured under an
earlier law to the current one.
"""
import copy
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src/res/scripts/client'), str(ROOT / 'tools')]
from gui.mods.offline_lan_0922.ai.driver import HULL_PROBE_HEIGHTS  # noqa: E402
import remeasure_navigation_obstacles_0922 as remeasure  # noqa: E402

navgrid = remeasure.navgrid


class HullProbeHeightTests(unittest.TestCase):
    def test_native_motion_probes_at_the_hull_probe_heights(self):
        source = (ROOT / 'native' / 'world_stage.cpp').read_text()
        lanes = re.findall(r'i == 0 \? ([0-9.]+) : '
                           r'\(i == 1 \? ([0-9.]+) : ([0-9.]+)\)', source)
        self.assertEqual([HULL_PROBE_HEIGHTS],
                         [tuple(map(float, lane)) for lane in lanes])
        lower = re.findall(r'posed\(l, lp, ls, le, ([0-9.]+), ga, gaY, a, b\);'
                           r'\s*Ray lower = horizontal\(a, b\);', source)
        self.assertEqual([HULL_PROBE_HEIGHTS[0]], [float(h) for h in lower])
        upper = re.findall(r'posed\(l, lp, ls, le, i \? ([0-9.]+) : ([0-9.]+), '
                           r'ga, gaY, a, b\);', source)
        self.assertEqual(2, len(upper))
        for high, middle in upper:
            self.assertEqual(HULL_PROBE_HEIGHTS[1:],
                             (float(middle), float(high)))

    def test_native_planning_casts_the_same_rays(self):
        source = (ROOT / 'native' / 'navigation_query_stage.cpp').read_text()
        rows = re.findall(r'for \(double height : \{([^}]*)\}\)', source)
        self.assertEqual([HULL_PROBE_HEIGHTS], [
            tuple(float(value) for value in row.split(',')) for row in rows])

    def test_the_graphs_count_collision_from_the_lowest_ray(self):
        self.assertEqual(HULL_PROBE_HEIGHTS[0], navgrid.OBSTACLE_FLOOR_HEIGHT)
        for path in sorted((ROOT / 'navgraphs').glob('*.json')):
            if path.name == 'manifest.json':
                continue
            bake = json.loads(path.read_bytes())['bake']
            self.assertEqual(navgrid.OBSTACLE_FLOOR_HEIGHT,
                             bake['obstacle_floor_height'], path.name)
            self.assertIn(remeasure.RECEIPT, bake, path.name)

    def test_every_link_keeps_its_reverse_but_the_pit_s_spawn_ramps(self):
        # navigation_grid.bake_graph keeps a link only while its reverse
        # stands. The stock spawns of The Pit enter down one-way ramps.
        for path in sorted((ROOT / 'navgraphs').glob('*.json')):
            if path.name == 'manifest.json':
                continue
            graph = json.loads(path.read_bytes())
            directions = graph['directions']
            ramps = set()
            for record in graph.get('spawn_ingress', {}).values():
                cells = record['cell_indices']
                ramps.update(zip(cells, cells[1:]))
            for number, layer in enumerate([graph] +
                                           graph.get('local_meshes', [])):
                width, links = layer['width'], layer['links']
                one_way = set()
                for index, mask in enumerate(links):
                    for bit, (dx, dz) in enumerate(directions):
                        other = index + dz * width + dx
                        back = directions.index([-dx, -dz])
                        if mask & (1 << bit) and not links[other] & (1 << back):
                            one_way.add((index, other))
                self.assertEqual(ramps if number == 0 else set(), one_way,
                                 (path.name, number))


class Field(object):
    """A raster stand-in whose blocked() is a predicate."""

    def __init__(self, blocked=None, cells=((0, 0),), decks=()):
        self.raster_size = 1.0
        self.height_intervals = dict.fromkeys(cells, [(0.0, 2.0)])
        self.predicate = blocked or (lambda x, z, y, margin: False)
        self.decks = set(decks)
        self.impassable_wreck_instance_count = 1

    def blocked(self, x, z, ground_y, margin):
        return self.predicate(x, z, ground_y, margin)

    def surface_height(self, x, z):
        return 0.0 if (x, z) in self.decks else None


FLAT = types.SimpleNamespace(height=lambda x, z: 0.0,
                             water_depth=lambda x, z, height=None: 0.0)


def swept(terrain, field, start, end):
    """A link test that samples the segment every quarter metre; a terrain
    ``cliff`` x fails it whatever the collision."""
    steps = 32
    xs = [start[0] + (end[0] - start[0]) * step / steps
          for step in range(steps + 1)]
    zs = [start[2] + (end[2] - start[2]) * step / steps
          for step in range(steps + 1)]
    cliff = getattr(terrain, 'cliff', None)
    if cliff is not None and min(xs) <= cliff <= max(xs):
        return False
    return not any(field.blocked(x, z, 0.0, 2.15) for x, z in zip(xs, zs))


def lattice(links, heights=None, width=None):
    width = width or len(links)
    return dict(width=width, height=len(links) // width, cell_size=8.,
                origin=[-4., 0.], links=list(links),
                heights_mm=list(heights or [0] * len(links)),
                hazards=[0] * len(links))


def across(position):
    return lambda x, z, y, margin: abs(x - position) < .2


def neighbours(width, height, diagonal=True):
    """Every neighbour joined both ways, in the baker's eight directions."""
    links = []
    for index in range(width * height):
        mask = 0
        for bit, (dx, dz) in enumerate(navgrid.DIRECTIONS):
            if ((diagonal or not (dx and dz)) and
                    0 <= index % width + dx < width and
                    0 <= index // width + dz < height):
                mask |= 1 << bit
        links.append(mask)
    return links


class ObstacleRemeasureTests(unittest.TestCase):
    def measure(self, layer, recorded, current, wrecks=None,
                directions=((1, 0), (-1, 0)), deck_diagonals=False,
                terrain=FLAT):
        return remeasure.remeasure_layer(
            layer, list(directions),
            remeasure.Fields(terrain, recorded, current, wrecks or Field()),
            swept, deck_diagonals)

    def test_an_unrelated_one_way_ingress_stays(self):
        layer = lattice([1, 0])
        report, kept = self.measure(layer, Field(), Field())
        self.assertEqual(([1, 0], [0, 0]), (layer['links'],
                                            layer['heights_mm']))
        self.assertEqual((0, {}), (report['removed_directed_links'], kept))

    def test_a_link_cut_one_way_takes_its_reverse(self):
        # The baker's two-metre samples start at the source node, so the two
        # directions of a link sample different points. Here only the
        # eastward samples meet the post at x = 0.
        def eastward_samples(terrain, field, start, end):
            return end[0] < start[0] or not field.blocked(0., 0., 0., 2.15)
        layer = lattice([1, 2])
        report, kept = remeasure.remeasure_layer(
            layer, [(1, 0), (-1, 0)],
            remeasure.Fields(FLAT, Field(), Field(across(0.)), Field()),
            eastward_samples, False)
        self.assertEqual(([0, 0], [0, 0]), (layer['links'],
                                            layer['heights_mm']))
        self.assertEqual((0, 2), (report['removed_nodes'],
                                  report['removed_directed_links']))
        self.assertEqual({}, kept)

    def test_a_link_only_the_current_law_blocks_is_cut(self):
        layer = lattice([1, 2])
        report, kept = self.measure(layer, Field(), Field(across(0.)))
        self.assertEqual(([0, 0], [0, 0]), (layer['links'],
                                            layer['heights_mm']))
        self.assertEqual((0, 2), (report['removed_nodes'],
                                  report['removed_directed_links']))
        self.assertEqual({}, kept)

    def test_what_the_recorded_law_already_blocked_stays(self):
        # That collision was there when the graph was built.
        layer = lattice([1, 2])
        report, kept = self.measure(layer, Field(across(0.)),
                                    Field(across(0.)))
        self.assertEqual(([1, 2], {'failing_links': 2}), (layer['links'],
                                                           kept))
        report, kept = self.measure(layer, Field(across(4.)),
                                    Field(across(4.)))
        self.assertEqual(([1, 2], [0, 0]), (layer['links'],
                                            layer['heights_mm']))
        self.assertEqual({'blocked_nodes': 1, 'failing_links': 2}, kept)
        self.assertEqual(0, report['removed_directed_links'])

    def test_what_a_wreck_blocks_goes_whatever_else_blocks_it(self):
        layer = lattice([1, 2])
        report, kept = self.measure(layer, Field(across(0.)),
                                    Field(across(0.)), Field(across(0.)))
        self.assertEqual(([0, 0], [0, 0], {}), (
            layer['links'], layer['heights_mm'], kept))
        layer = lattice([1, 2])
        report, kept = self.measure(layer, Field(across(4.)),
                                    Field(across(4.)), Field(across(4.)))
        self.assertEqual(([0, None], [0, 0], {}), (
            layer['heights_mm'], layer['links'], kept))
        self.assertEqual(([1], 2), (report['removed_node_indices'],
                                    report['removed_directed_links']))

    def test_a_link_the_terrain_fails_is_no_wreck_s(self):
        layer = lattice([1, 2])
        cliff = types.SimpleNamespace(cliff=0.)
        report, kept = self.measure(layer, Field(), Field(across(.5)),
                                    Field(across(.5)), terrain=cliff)
        self.assertEqual(([1, 2], {'failing_links': 2}), (layer['links'],
                                                           kept))

    def test_a_node_only_the_current_law_blocks_is_removed(self):
        layer = lattice([1, 2])
        report, kept = self.measure(layer, Field(across(-4.)),
                                    Field(lambda x, z, y, m: x in (-4., 4.)))
        self.assertEqual(([0, None], [0, 0]), (layer['heights_mm'],
                                               layer['links']))
        self.assertEqual(([1], 2), (report['removed_node_indices'],
                                    report['removed_directed_links']))
        self.assertEqual({'blocked_nodes': 1}, kept)

    def test_a_removed_corner_cuts_the_diagonal_beside_it(self):
        # Nodes 0..3 form a 2x2 square; only node 1 is newly blocked, yet the
        # diagonal from 0 to 3 passes its corner and must go too.
        corner = Field(lambda x, z, y, margin: (x, z) == (4., 0.))
        layer = lattice([1, 0, 0, 2], width=2)
        report, unused_kept = self.measure(layer, Field(), corner,
                                           directions=((1, 1), (-1, -1)))
        self.assertEqual([0, None, 0, 0], layer['heights_mm'])
        self.assertEqual([0, 0, 0, 0], layer['links'])
        self.assertEqual([1], report['removed_node_indices'])
        # Like the baker's main lattice, a diagonal between two bridge-deck
        # ends stands without its side nodes.
        corner.decks = {(-4., 0.), (4., 8.)}
        layer = lattice([1, 0, 0, 2], width=2)
        self.measure(layer, Field(), corner, directions=((1, 1), (-1, -1)),
                     deck_diagonals=True)
        self.assertEqual(([0, None, 0, 0], [1, 0, 0, 2]),
                         (layer['heights_mm'], layer['links']))

    def test_nothing_far_from_occupied_cells_is_tested(self):
        def unexpected(*unused):
            raise AssertionError('tested far from every occupied cell')
        layer = lattice([1, 2])
        far = Field(unexpected, cells=((400, 400),))
        self.assertEqual(0, self.measure(layer, far, far, far)[0][
            'removed_directed_links'])

    def graph(self, links, width=None):
        # Shipped graphs use the baker's eight directions: in a row of nodes
        # 8 m apart, bit 4 is +x and bit 3 is -x.
        graph = lattice(links, width=width)
        graph.update(map='test', bases=[[-4., 0.], [4., 0.]],
                     directions=[list(direction) for direction in
                                 navgrid.DIRECTIONS])
        return graph

    def test_a_pocket_the_removals_seal_off_is_pruned(self):
        # 0-1-2-3 are joined both ways, and 4 enters 3 one way only.
        graph = self.graph([16, 24, 24, 8, 8])
        before = remeasure.base_reach(graph)
        self.assertEqual(({0, 1, 2, 3}, {0, 1, 2, 3, 4}), before)
        graph['heights_mm'][2] = None
        graph['links'][1] &= ~16
        graph['links'][2] = 0
        graph['links'][3] &= ~8
        pocket = remeasure.prune_new_pockets(graph, before)
        self.assertEqual({3, 4}, pocket)
        self.assertEqual([0, 0, None, None, None], graph['heights_mm'])
        self.assertEqual([16, 8, 0, 0, 0], graph['links'])

    def test_a_node_left_one_way_is_pruned(self):
        # 0 1 2 over 3 4 5, joined both ways along rows and columns; node 0
        # is the first base. A node that can only be left, or a dead end that
        # can only be entered, serves no route.
        ways_in, ways_out = ((1, 4), (5, 1)), ((2, 3), (2, 6))
        for cut in (ways_in, ways_out):
            graph = self.graph(neighbours(3, 2, diagonal=False), width=3)
            graph['bases'] = [[-4., 0.], [12., 8.]]
            before = remeasure.base_reach(graph)
            for index, bit in cut:
                graph['links'][index] &= ~(1 << bit)
            with self.subTest(cut=cut):
                self.assertEqual({2}, remeasure.prune_new_pockets(graph,
                                                                  before))
                self.assertEqual([0, 0, None, 0, 0, 0], graph['heights_mm'])
                self.assertFalse(any(graph['links'][index] & (1 << bit)
                                     for index, bit in ways_in + ways_out))

    def test_pockets_already_apart_and_one_way_ingresses_stay(self):
        # Nodes 3 and 4 were apart from the bases before this pass.
        graph = self.graph([16, 8, 0, 0, 8])
        graph['heights_mm'][2] = None
        before = remeasure.base_reach(graph)
        self.assertEqual(({0, 1}, {0, 1}), before)
        self.assertEqual(set(), remeasure.prune_new_pockets(graph, before))
        self.assertEqual([0, 0, None, 0, 0], graph['heights_mm'])
        self.assertEqual([16, 8, 0, 0, 8], graph['links'])
        # Node 4 only enters node 3, yet it leads to the network.
        graph = self.graph([16, 24, 24, 8, 8])
        self.assertEqual(set(), remeasure.prune_new_pockets(
            graph, remeasure.base_reach(graph)))
        self.assertEqual([0] * 5, graph['heights_mm'])
        self.assertEqual([16, 24, 24, 8, 8], graph['links'])

    def test_the_himmelsdorf_seasons_keep_one_local_topology(self):
        # build_local_navigation_meshes publishes a local node or link only
        # where both seasons prove it. Summer lost node 1 to its own
        # re-measure; winter keeps its own ground heights.
        def season(heights, links, removed):
            untouched = {'removed_node_indices': [], 'removed_nodes': 0,
                         'removed_directed_links': 0}
            layer = {'removed_node_indices': removed,
                     'removed_nodes': len(removed),
                     'removed_directed_links': 4 * len(removed)}
            return {'local_meshes': [lattice(links, heights)],
                    'bake': {remeasure.RECEIPT: {'layers': [untouched,
                                                            layer]}}}
        summer = season([0, None, 0], [0, 0, 0], [1])
        winter = season([5, 3, 0], [16, 24, 8], [])
        self.assertEqual([0, 1], remeasure.intersect_seasons([summer, winter]))
        mesh = winter['local_meshes'][0]
        self.assertEqual(([5, None, 0], [0, 0, 0]),
                         (mesh['heights_mm'], mesh['links']))
        self.assertEqual({'removed_node_indices': [1], 'removed_nodes': 1,
                          'removed_directed_links': 4},
                         winter['bake'][remeasure.RECEIPT]['layers'][1])
        self.assertEqual(([0, None, 0], [0, 0, 0]),
                         (summer['local_meshes'][0]['heights_mm'],
                          summer['local_meshes'][0]['links']))

    def test_the_graph_records_its_removals_and_a_rerun_changes_nothing(self):
        graph = self.graph([16, 24, 24, 8, 8])
        graph.update(spawn_formations={'1': [], '2': []},
                     spawn_anchors=[[-4., 0.], [4., 0.]],
                     bake={'obstacle_floor_height': 0.65},
                     validation={'spawn_vehicle_half_width_metres': 2.,
                                 'spawn_vehicle_half_length_metres': 3.})
        fields = remeasure.Fields(FLAT, Field(cells=((12, 0),)),
                                  Field(across(12.), cells=((12, 0),)),
                                  Field())
        with mock.patch.object(remeasure.baker, 'spawn_clearance_failures',
                               return_value=()):
            remeasure.remeasure_graph(graph, fields, None, 'sha')
            first = copy.deepcopy(graph)
            remeasure.remeasure_graph(graph, fields, None, 'sha')
        self.assertEqual(first, graph)
        self.assertEqual([0, 0, None, None, None], graph['heights_mm'])
        self.assertEqual([16, 8, 0, 0, 0], graph['links'])
        receipt = graph['bake'][remeasure.RECEIPT]
        # Node 2 is newly blocked; 3 and 4 reached the bases only through it.
        self.assertEqual(dict(removed_nodes=3, removed_node_indices=[2, 3, 4],
                              pocket_nodes=2, removed_directed_links=5),
                         receipt['layers'][0])
        self.assertEqual((0.65, 'sha', 1), (
            receipt['recorded_obstacle_floor_height'],
            receipt['destructible_catalog_sha256'],
            receipt['impassable_wreck_instances']))
        self.assertEqual(navgrid.OBSTACLE_FLOOR_HEIGHT,
                         graph['bake']['obstacle_floor_height'])
        # The graph's own summary describes the re-measured graph.
        summary = graph['validation']
        self.assertEqual((1, 2, 1.0, 8.0), (
            summary['components'], summary['largest_component'],
            summary['largest_fraction'], summary['base_path_metres']))
        self.assertEqual([], summary[remeasure.SPAWN_RECEIPT]['changes'])

    def spawn_graph(self):
        # A 3x3 lattice, 8 m apart, every neighbour joined both ways.
        graph = self.graph(neighbours(3, 3), width=3)
        graph.update(origin=[0., 0.], bases=[[0., 0.], [16., 16.]],
                     spawn_anchors=[[0., 0.], [16., 16.]],
                     spawn_formations={'1': [[0., 0., 0., 0.]],
                                       '2': [[16., 0., 16., 0.]]},
                     validation={'spawn_vehicle_half_width_metres': 1.,
                                 'spawn_vehicle_half_length_metres': 2.})
        return graph

    def recheck(self, graph, failures):
        shipped = ([0., 0., 0., 0.], [16., 0., 16., 0.])
        fields = remeasure.Fields(None, Field(), Field(), Field())
        with mock.patch.object(remeasure.baker, 'spawn_clearance_failures',
                               lambda formations, field, envelope, law:
                               failures(formations, field, fields)), \
                mock.patch.object(remeasure.baker, 'spawn_pose_blocked',
                                  lambda field, pose, *unused:
                                  list(pose) in shipped):
            before = remeasure.spawn_state(graph, fields.recorded, None)
            return remeasure.recheck_spawns(graph, before, fields)

    def test_only_a_slot_the_current_law_newly_blocks_moves(self):
        def failures(formations, field, fields):
            found = []
            if formations['2'][0] == [16., 0., 16., 0.]:
                found.append(('compiled_bsp', 2, 0))
            if field is fields.current and formations['1'][0] == [0.] * 4:
                found.append(('compiled_bsp', 1, 0))
            return [] if field is fields.wrecks else found

        graph = self.spawn_graph()
        changes, receipt = self.recheck(graph, failures)
        self.assertEqual([{'team': '1', 'slot': 0, 'before': [0.] * 4,
                           'after': [0., 0., 8., 0.]}], changes)
        self.assertEqual([16., 0., 16., 0.], graph['spawn_formations']['2'][0])
        self.assertEqual([['compiled_bsp', 2, 0]],
                         receipt['preexisting_clearance_failures'])

    def test_a_slot_a_wreck_blocks_moves_whatever_blocked_it_before(self):
        def failures(formations, field, fields):
            if formations['2'][0] == [16., 0., 16., 0.]:
                return [('compiled_bsp', 2, 0)]
            return []

        graph = self.spawn_graph()
        changes, receipt = self.recheck(graph, failures)
        self.assertEqual([{'team': '2', 'slot': 0, 'before': [16., 0., 16., 0.],
                           'after': [8., 0., 16., 0.]}], changes)
        self.assertEqual([], receipt['preexisting_clearance_failures'])

if __name__ == '__main__':
    unittest.main()
