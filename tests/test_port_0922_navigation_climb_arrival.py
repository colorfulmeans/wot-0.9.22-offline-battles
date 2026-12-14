"""Report 133334: supported shallow water on the reported climb keeps its cost.

The E-25 stop and terrain graph are real report inputs.
"""
import json
from pathlib import Path
import unittest

from gui.mods.offline_lan_0922.ai.navigation import BAKED_SHALLOW_WATER, TerrainGrid


ROOT = Path(__file__).resolve().parents[1]
# The onward point of the first reported E-25 stop's climb.
REPORT_ONWARD = (-138.0, -12.671, -126.0)


class ReportedClimbTests(unittest.TestCase):
    def test_supported_shallow_water_keeps_its_cost_and_hazard(self):
        graph = json.loads((ROOT / 'navgraphs/31_airfield.json').read_text())
        grid = TerrainGrid(lambda *unused: None, baked_graph=graph)
        cell=grid.cell_for(REPORT_ONWARD);index=grid._baked_flat_index(cell)
        before=grid._penalty(cell)
        hazards=list(grid._baked_hazards);hazards[index]|=BAKED_SHALLOW_WATER
        grid._baked_hazards=hazards
        self.assertGreater(grid._penalty(cell),before)
        self.assertTrue(grid.point_has_baked_hazard(REPORT_ONWARD,BAKED_SHALLOW_WATER))


if __name__ == '__main__':
    unittest.main()
