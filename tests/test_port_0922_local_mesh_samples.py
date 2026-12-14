"""Local-mesh samples: their data shape and the one nearest-sample lookup.

No check here can tell whether a sample without a height is really blocked;
only a rebake on the exact client measures that
(tools/rebake_local_mesh_hazards.py).
"""
import json
from pathlib import Path
import unittest

from gui.mods.offline_lan_0922 import prebaked_navigation as pn
from gui.mods.offline_lan_0922.ai.navigation import TerrainGrid

ROOT = Path(__file__).resolve().parents[1]
# Water, cliff edge and shallow water. The shore bit is added at run time.
BAKED_HAZARD_BITS = 1 | 2 | 4


def shipped_graphs_with_local_meshes():
    for path in sorted((ROOT / 'navgraphs').glob('*.json')):
        if path.name != 'manifest.json':
            graph = json.loads(path.read_bytes())
            if graph.get('local_meshes'):
                yield graph


def owner(graph, patch):
    return next(number for number, value in enumerate(graph['local_meshes'])
                if value is patch)


class LocalMeshSampleTests(unittest.TestCase):
    def test_shipped_local_meshes_have_one_typed_value_per_sample(self):
        checked = 0
        for graph in shipped_graphs_with_local_meshes():
            for number, patch in enumerate(graph['local_meshes']):
                with self.subTest(map=graph['map'], patch=number):
                    self.assertIn(patch['cell_size'], (1.0, 2.0))
                    self.assertEqual(2, len(patch['origin']))
                    count = patch['width'] * patch['height']
                    self.assertGreater(count, 0)
                    for key in ('heights_mm', 'links', 'hazards'):
                        self.assertEqual(count, len(patch[key]), key)
                    bad = [index for index, (height, links, hazards) in enumerate(
                        zip(patch['heights_mm'], patch['links'], patch['hazards']))
                        if not (height is None or type(height) is int) or
                        type(links) is not int or not 0 <= links < 256 or
                        (height is None and links) or
                        type(hazards) is not int or hazards & ~BAKED_HAZARD_BITS]
                    self.assertEqual([], bad[:5])
                    checked += count
        self.assertGreater(checked, 0)

    def test_local_cell_at_returns_the_sample_even_without_height(self):
        graph = dict(width=3, height=3, cell_size=4.0, origin=[0., 0.],
                     heights_mm=[0] * 9, links=[0] * 9, hazards=[0] * 9)
        graph['hazards'][4] = 1
        first = dict(origin=[3., 3.], cell_size=1., width=3, height=3,
                     heights_mm=[0] * 9, links=[0] * 9, hazards=[0] * 9)
        first['heights_mm'][4] = None
        later = dict(origin=[2., 2.], cell_size=2., width=3, height=3,
                     heights_mm=[0] * 9, links=[0] * 9, hazards=[2] * 9)
        pose = (4.2, 0., 3.9)
        # As in LocalMeshes.cell, the first patch owns the pose; neither a
        # later patch nor the parent cell's water reads through its sample.
        for patches in ([first, later], [first]):
            graph['local_meshes'] = patches
            self.assertEqual((first, 4), pn.local_cell_at(graph, pose))
            self.assertTrue(pn.pose_is_safe(graph, pose))
        first['hazards'][4] = 2
        self.assertFalse(pn.pose_is_safe(graph, pose))
        self.assertTrue(pn.pose_is_safe(graph, pose, hazard_mask=1))
        self.assertIsNone(pn.local_cell_at(graph, (8., 0., 0.)))

    def test_local_cell_at_matches_local_meshes_cell_on_shipped_graphs(self):
        for graph in shipped_graphs_with_local_meshes():
            mesh = TerrainGrid(lambda *unused: None, baked_graph=graph)._local_meshes
            mismatches = []
            for patch in graph['local_meshes']:
                size = float(patch['cell_size'])
                for index in range(patch['width'] * patch['height']):
                    for offset in (0., .49):
                        point = (patch['origin'][0] + (index % patch['width'] + offset) * size, 0.,
                                 patch['origin'][1] + (index // patch['width'] + offset) * size)
                        local = pn.local_cell_at(graph, point)
                        expected = (None if local is None else
                                    mesh.keys[owner(graph, local[0])][local[1]])
                        if mesh.cell(point) != expected:
                            mismatches.append(point)
            self.assertEqual([], mismatches[:5], graph['map'])


if __name__ == '__main__':
    unittest.main()
