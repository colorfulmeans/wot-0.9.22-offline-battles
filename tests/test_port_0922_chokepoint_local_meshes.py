"""Three raster-misjudged chokepoints use exact two metre local meshes."""
import copy
import json
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import build_chokepoint_local_meshes as builder  # noqa: E402
from rebake_local_mesh_hazards import patch_region  # noqa: E402
from gui.mods.offline_lan_0922 import prebaked_navigation as pn  # noqa: E402
from gui.mods.offline_lan_0922.ai.navigation import TerrainGrid  # noqa: E402

EMPTY_LAYER = {'removed_nodes': 0, 'removed_node_indices': [],
               'removed_directed_links': 0}


def shipped(name):
    return json.loads((ROOT / 'navgraphs' / (name + '.json')).read_bytes())


def coarse(graph):
    """The graph as the obstacle re-measure left it, before its meshes."""
    result = copy.deepcopy(graph)
    del result['local_meshes']
    del result['bake']['local_meshes']
    del result['bake']['obstacle_remeasure']['layers'][1:]
    return result


class ChokepointLocalMeshesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graphs = dict((name, shipped(name)) for name in builder.CHOKEPOINTS)

    def test_bounded_two_metre_meshes_keep_the_four_metre_base(self):
        for name, entry in builder.CHOKEPOINTS.items():
            with self.subTest(map=name):
                graph = self.graphs[name]
                self.assertEqual(4., graph['cell_size'])
                patches = graph['local_meshes']
                self.assertEqual(list(entry['regions']),
                                 [patch_region(patch) for patch in patches])
                self.assertTrue(all(patch['cell_size'] == 2. for patch in patches))
                self.assertLess(sum(len(patch['heights_mm']) for patch in patches), 2000)
                meta = graph['bake']['local_meshes']
                self.assertEqual([list(region) for region in entry['regions']],
                                 meta['regions'])
                self.assertTrue(meta['base_geometry_unchanged'])
                self.assertEqual(sum(len(patch['heights_mm']) for patch in patches),
                                 meta['measured_local_cells'])

    def test_every_local_link_is_supported_reversible_and_inside_its_patch(self):
        for name, graph in self.graphs.items():
            directions = graph['directions']
            for patch in graph['local_meshes']:
                width, height = patch['width'], patch['height']
                for index, mask in enumerate(patch['links']):
                    if mask:
                        self.assertIsNotNone(patch['heights_mm'][index], name)
                    for bit, (dx, dz) in enumerate(directions):
                        if not mask & (1 << bit):
                            continue
                        x, z = index % width + dx, index // width + dz
                        self.assertTrue(0 <= x < width and 0 <= z < height, name)
                        other = z * width + x
                        self.assertIsNotNone(patch['heights_mm'][other], name)
                        self.assertTrue(patch['links'][other] &
                                        (1 << directions.index([-dx, -dz])), name)

    def test_reviewed_passages_complete_both_ways_without_a_detour(self):
        for name, entry in builder.CHOKEPOINTS.items():
            with self.subTest(map=name):
                rows = builder.prove_passages(self.graphs[name], entry['passages'])
                self.assertEqual(2 * len(entry['passages']), len(rows))
                for row in rows:
                    self.assertLess(row['length'],
                                    math.dist(row['start'], row['end']) * 1.8 + 12.)

    def test_the_coarse_lattice_alone_lacks_each_passage_or_anchor(self):
        # Without its meshes each map shows the misjudgment they correct.
        for name in ('59_asia_great_wall', '29_el_hallouf'):
            with self.subTest(map=name):
                with self.assertRaises(ValueError):
                    builder.prove_passages(coarse(self.graphs[name]),
                                           builder.CHOKEPOINTS[name]['passages'])
        with self.assertRaisesRegex(ValueError, 'route admission'):
            builder.prove_admission(coarse(self.graphs['19_monastery']))

    def test_the_monastery_base_keeps_its_own_supported_sample(self):
        graph = self.graphs['19_monastery']
        self.assertEqual([[18., -386.]], graph['bake']['local_meshes']['anchors'])
        builder.prove_anchors(graph, builder.CHOKEPOINTS['19_monastery']['anchors'])
        grid = TerrainGrid(lambda *unused: None, baked_graph=pn.with_shore_hazards(graph))
        cell = grid._local_meshes.cell((18., 0., -386.))
        self.assertEqual((18., -386.), tuple(grid.point_for(cell, 0.))[::2])

    def test_route_admission_accepts_every_default_route(self):
        for name, graph in self.graphs.items():
            with self.subTest(map=name):
                self.assertGreater(builder.prove_admission(graph), 0)

    def test_unsupported_samples_stay_closed(self):
        for name, graph in self.graphs.items():
            grid = TerrainGrid(lambda *unused: None, baked_graph=pn.with_shore_hazards(graph))
            closed = 0
            for number, patch in enumerate(graph['local_meshes']):
                for index, height in enumerate(patch['heights_mm']):
                    if height is not None:
                        continue
                    closed += 1
                    self.assertEqual(0, patch['links'][index])
                    self.assertIsNone(grid._baked_index(grid._local_meshes.keys[number][index]))
            self.assertGreater(closed, 0, name)

    def test_the_obstacle_receipt_has_one_empty_layer_per_mesh(self):
        for name, graph in self.graphs.items():
            layers = graph['bake']['obstacle_remeasure']['layers']
            self.assertEqual(1 + len(graph['local_meshes']), len(layers), name)
            self.assertEqual([EMPTY_LAYER] * len(graph['local_meshes']), layers[1:], name)


if __name__ == '__main__':
    unittest.main()
