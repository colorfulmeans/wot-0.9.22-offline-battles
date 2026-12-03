"""Shared static navigation policy replaces vehicle/gear crush capabilities.

Physical collision still checks the actual tank. These fixtures exercise only
planning proofs, deferred queries and consumer ownership.
"""
import unittest
from test_port_0922_navigation import (
    TerrainGrid, TerrainNavigator, baked_flat_graph)
from test_port_0922_bot_runtime import _flat_open_graph
from gui.mods.offline_lan_0922.ai.navigation import STATIC_PLANNING_POLICY

class CapabilityNavigationTests(unittest.TestCase):
    def test_legacy_vehicle_policy_is_rejected_before_any_world_query(self):
        calls=[]
        grid=TerrainGrid(lambda *a:0.,lambda *a:calls.append(a) or False,
                         baked_graph=baked_flat_graph(((0.,0.,0.),(4.,0.,0.)),cell_size=4.))
        for policy in ((('stock1513',10000.,2.),10000.,2.),
                       (('stock1513',30000.,-10.),30000.,-10.),()):
            with self.subTest(policy=policy),self.assertRaises(ValueError):
                grid.segment_clear((0.,0.,0.),(4.,0.,0.),policy)
        self.assertEqual([],calls)
    def test_invalid_policy_does_not_create_or_replace_a_pending_consumer(self):
        nav=TerrainNavigator(lambda *a:0.,lambda *a:False,baked_graph=_flat_open_graph())
        with self.assertRaises(ValueError):
            nav.next_target(7,(0.,0.,0.),(20.,0.,0.),('route',1,'lane'),0.,native_capability=(('stock1513',),1.,1.))
        self.assertEqual({},nav.bot_states)
        self.assertEqual({},nav.searches)
    def test_same_static_request_shares_work_between_consumers(self):
        nav=TerrainNavigator(lambda *a:0.,lambda *a:False,baked_graph=_flat_open_graph())
        start,goal=(0.,0.,0.),(20.,0.,0.);request=('route',1,'shared')
        nav.begin_frame(0.)
        try:
            nav.next_target(7,start,goal,request,0.,native_capability=STATIC_PLANNING_POLICY)
            nav.next_target(8,start,goal,request,0.,native_capability=None)
        finally:nav.end_frame()
        self.assertEqual(nav.bot_states[7]['request_key'],nav.bot_states[8]['request_key'])
        self.assertEqual(1,len(nav.searches)+len(nav.paths))
