import json
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

import test_port_0922_destructibles as prop
import test_port_0922_battle_runtime as motion


class SpawnPropClearanceTests(unittest.TestCase):
    def setUp(self):
        self.fixture=prop.DestructiblesCompatibilityTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_worker_placement_clearance_retries_streaming_and_never_runs_after_departure(self):
        battle=motion.BattleRuntime.__new__(motion.BattleRuntime)
        battle._worker_mode=True;battle._generation=7;battle._battle_live=False
        battle._spawn_overlap_done=set();battle._spawn_overlap_retry={}
        battle._avatar=types.SimpleNamespace(spaceID=1);battle._vector=lambda value:value
        battle._formation_pose=lambda team,slot:((-2,13.4,318),-3.13)
        resolver=mock.Mock(side_effect=[{'status':'clear'},
            {'status':'crushed','accepted_now':True,'token':[(32386,18,None)]}])
        battle._destructibles=types.SimpleNamespace(_catalog_motion_blocked=resolver)
        state={'id':1,'team':1,'slot':0};descriptor=object()
        with mock.patch.object(motion.vehicle_physics,'derive_params',return_value={'speedFwd':13.889,'speedBwd':4.167}):
            self.assertFalse(battle._clear_spawn_destructible_overlap(state,descriptor,(-2,13.729,318),-3.13,1))
            self.assertFalse(battle._clear_spawn_destructible_overlap(state,descriptor,(-2,13.729,318),-3.13,1.5))
            self.assertTrue(battle._clear_spawn_destructible_overlap(state,descriptor,(-2,13.729,318),-3.13,2.1))
            self.assertFalse(battle._clear_spawn_destructible_overlap(state,descriptor,(-2,13.729,318),-3.13,4))
            self.assertEqual(2,resolver.call_count)
            self.assertEqual(0.0,resolver.call_args.args[3])
            self.assertTrue(resolver.call_args.kwargs['spawn_overlap'])
            state['id']=2
            self.assertFalse(battle._clear_spawn_destructible_overlap(state,descriptor,(2,13.729,318),-3.13,5))
            self.assertEqual(2,resolver.call_count)
            battle._worker_mode=False;state['id']=3
            self.assertFalse(battle._clear_spawn_destructible_overlap(state,descriptor,(-2,13.729,318),-3.13,6))
            self.assertEqual(2,resolver.call_count)

    def test_first_live_human_pose_can_finish_spawn_clearance_after_countdown(self):
        battle=motion.BattleRuntime.__new__(motion.BattleRuntime)
        battle._worker_mode=True;battle._generation=7;battle._battle_live=True
        battle._spawn_overlap_done=set();battle._spawn_overlap_retry={}
        battle._avatar=types.SimpleNamespace(spaceID=1);battle._vector=lambda value:value
        battle._formation_pose=lambda team,slot:((-2,13.4,318),-3.13)
        state={'id':1,'team':1,'slot':0,'x':-2,'y':13.729,'z':318,'yaw':-3.13}
        battle._authority_players=lambda:[state]
        battle._resolve_player_descriptor=lambda state:object()
        prewarm=mock.Mock(return_value={'status':'ready'})
        resolver=mock.Mock(return_value={'status':'crushed','accepted_now':True,'token':[(32386,18,None)]})
        battle._destructibles=types.SimpleNamespace(prewarm_tree_registry=prewarm,_catalog_motion_blocked=resolver)
        with mock.patch.object(motion.vehicle_physics,'derive_params',return_value={'speedFwd':13.889,'speedBwd':4.167}):
            self.assertEqual(1,battle._prewarm_player_tree_registries(2))
            self.assertEqual(0,battle._prewarm_player_tree_registries(3))
            prewarm.assert_called_once();resolver.assert_called_once()


if __name__=='__main__':unittest.main()
