"""Independent customization, empty-ammo and host-owned class filters."""
import copy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/res/scripts/client'))
from gui.mods.offline_lan_0922 import bot_tactics as tactics, bot_fittings as fittings, ammo_policy as ammo
from gui.mods.offline_lan_0922.bot_fitting_data import PLANS
from test_port_0922_server_team_size import BattleState,_Connection,_hello,_attach_worker
import bot_tactics_fixture
import vehicle_catalog_fixture

class CustomizationTests(unittest.TestCase):
    def test_presets_roundtrip_and_independent_inheritance(self):
        doc=tactics.empty('Custom');doc['behavior']=[dict(team=0,class_tag='all',slot=-1,values=dict(skill='regular',equipment='improved',consumables='repeat',crew_preset='all',ammo_ratios=[0,0,0])),dict(team=1,class_tag='heavyTank',slot=0,values=dict(development='full'))]
        values=tactics.effective(tactics.canonical(doc),1,'heavyTank',0)
        self.assertEqual('full',values['development']);self.assertEqual('improved',values['equipment'])
        selected=fittings.plan('ussr:R45_IS-7',values['skill'],values)
        self.assertEqual(PLANS['ussr:R45_IS-7']['elite']['modules'],selected['modules'])
        self.assertEqual(100,selected['crew']);self.assertEqual(3,len(selected['devices']))
        self.assertEqual('regular',values['skill'])
    def test_overweight_is_refused_before_native_installation(self):
        v,d,e='ussr:R45_IS-7','stock','improved'
        with self.assertRaisesRegex(ValueError,'Stock development'):fittings.plan(v,'regular',dict(development=d,equipment=e))
        profile=tactics.empty('Custom');profile['behavior']=[dict(team=0,class_tag='all',slot=-1,values=dict(development=d,equipment=e))]
        with self.assertRaises(tactics.TacticsError):fittings.validate_profile(profile)
    def test_all_digit_ratios_fill_and_zero_never_reappears(self):
        shells=[dict(index=0,name='AP',kind='ARMOR_PIERCING'),dict(index=1,name='HEAT',kind='HOLLOW_CHARGE'),dict(index=2,name='HE',kind='HIGH_EXPLOSIVE')]
        for clip in (1,3,10):
            for a in range(10):
                for b in range(10):
                    for c in (0,1,9):
                        profile=dict(vehicle_name='unknown',shells=shells,ammo_ratios=[a,b,c],clip_size=clip)
                        actual=ammo.allocation(profile,clip*7,3)
                        self.assertEqual(clip*7 if a+b+c else 0,sum(actual))
                        for w,n in zip((a,b,c),actual):
                            if not w:self.assertEqual(0,n)
                            else:self.assertGreater(n,0)
                            self.assertEqual(0,n%clip)
        self.assertEqual([4,2,1],ammo.apportion(7,(6,3,1)))
    def test_empty_manual_inventory_cannot_launch_or_consume(self):
        from gui.mods.offline_lan_0922 import bot_runtime
        from gui.mods.offline_lan_0922.bot_runtime import _BotAmmoState
        from test_port_0922_bot_ammo import _native_weapon_state,_native_launch
        profile=dict(vehicle_name='test',shells=[dict(index=i,name=str(i),kind='HIGH_EXPLOSIVE') for i in range(3)],ammo_ratios=[0,0,0])
        descriptor=dict(gun=dict(shots=[{}, {}, {}],maxAmmo=60,clip=(3,0.1),reloadTime=1.,shotDispersionAngle=.03))
        state=_BotAmmoState(descriptor,profile)
        self.assertEqual([0,0,0],state.remaining)
        unused_gun,ammo,weapons=_native_weapon_state(self,bot_runtime,descriptor,profile)
        self.assertFalse(ammo.can_fire());self.assertEqual((),weapons.begin(11,1,0.,1.))
        # Nor does the store debit the round a trigger would have armed.
        edge=dict(shot_seq=1,burst_group_seq=1,burst_index=0,burst_count=1,shell_index=ammo.loaded,final=True,due_offset=0.)
        self.assertFalse(weapons.commit(11,_native_launch(bot_runtime,weapons,11,edge),edge,1.))

    def test_bad_digits_and_booleans_are_not_ratios(self):
        for raw in ([10,1,0],[-1,1,0],[True,0,0],[1.5,0,0]):
            with self.assertRaises(tactics.TacticsError):tactics.normalize_values(dict(ammo_ratios=raw))
    def test_host_only_and_resize_preserves_manual_choices(self):
        state=BattleState(team1_size=15, team2_size=15, bot_tactics_path=bot_tactics_fixture.EMPTY_PATH, bot_excluded_vehicles=[])
        host,error=state.add_player(_Connection(),('127.0.0.1',1001),_hello(1))
        other,error=state.add_player(_Connection(),('127.0.0.1',1002),_hello(2))
        self.assertFalse(state.set_team_class(other.player_id,1,'random',False))
        self.assertTrue(state.set_team_class(host.player_id,1,'random',False))
        self.assertTrue(state.set_team_class(host.player_id,1,'heavyTank',False))
        self.assertTrue(state.set_team_size(host.player_id,1,2)[0])
        chosen=copy.deepcopy(state.team_classes['1'])
        self.assertTrue(state.set_team_size(host.player_id,1,15)[0])
        self.assertEqual(chosen,state.team_classes['1'])
        state.phase='loading';self.assertFalse(state.set_team_class(host.player_id,1,'SPG',True))
    def test_full_human_teams_need_no_automatic_classes(self):
        state=BattleState(team1_size=1, team2_size=1, bot_tactics_path=bot_tactics_fixture.EMPTY_PATH, bot_excluded_vehicles=[]);_attach_worker(state)
        host,error=state.add_player(_Connection(),('127.0.0.1',1001),_hello(1))
        other,error=state.add_player(_Connection(),('127.0.0.1',1002),_hello(2))
        for team in (1,2):
            for tag in tactics.CLASSES:state.set_team_class(host.player_id,team,tag,False)
        vehicle_catalog_fixture.publish(state,host.player_id)
        start,error=state.request_start(host.player_id)
        self.assertIsNone(error);self.assertEqual([],start['bots'])
    def test_profile_preserves_supported_magazines_above_one_hundred(self):
        state=BattleState(team1_size=1, team2_size=1, bot_tactics_path=bot_tactics_fixture.EMPTY_PATH, bot_excluded_vehicles=[])
        self.assertEqual(200,state._sanitize_bot_profile({'clip_size':200})['clip_size'])

    def test_empty_manual_selection_returns_to_random_and_training_bots_off_starts(self):
        state=BattleState(team1_size=2, team2_size=2, bot_tactics_path=bot_tactics_fixture.EMPTY_PATH, bot_excluded_vehicles=[]);_attach_worker(state)
        host,error=state.add_player(_Connection(),('127.0.0.1',1001),_hello(1))
        for team in (1,2):
            state.set_team_class(host.player_id,team,'random',False)
            for tag in tactics.CLASSES:state.set_team_class(host.player_id,team,tag,False)
            self.assertTrue(state.team_classes[str(team)]['random'])
        vehicle_catalog_fixture.publish(state,host.player_id)
        start,error=state.request_start(host.player_id,battle_mode='training')
        self.assertIsNone(error);self.assertEqual([],start['bots'])

if __name__=='__main__':unittest.main()
