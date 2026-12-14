import sys
from pathlib import Path
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src/res/scripts/client'), str(ROOT/'server'), str(ROOT/'tests')]
from gui.mods.offline_lan_0922 import default_loadouts as policy
from gui.mods.offline_lan_0922 import default_crew
from gui.mods.offline_lan_0922.bot_profile import vehicle_profile
from server_bot_ai import BotPlanner
from lan_battle_server import BattleState


class SpecialDefaultsTests(unittest.TestCase):
    def descriptor(self, vehicle='usa:A100_T49'):
        gun_name = policy.VEHICLE_GUNS[vehicle]
        names = policy.GUN_AMMUNITION.get(vehicle.split(':')[0]+':'+gun_name, ())
        if vehicle.startswith('usa:'):
            names = ('_152mm_HE_XM657E2', '_152mm_HEAT_XM409', '_152mm_HE_XM657E3')
            kinds = ('HIGH_EXPLOSIVE', 'HOLLOW_CHARGE', 'HIGH_EXPLOSIVE')
        elif vehicle == 'ussr:R49_SU100Y':
            names = ('_130mm_PB-46', '_130mm_PB-46A', '_130mm_OF-46')
            kinds = ('ARMOR_PIERCING', 'ARMOR_PIERCING', 'HIGH_EXPLOSIVE')
        else:
            kinds = ('HIGH_EXPLOSIVE',) * len(names)
        shots = [types.SimpleNamespace(shell=types.SimpleNamespace(
            name=name, compactDescr=100+i, kind=kinds[i],
            piercingPower=(100-i*10, 100-i*10), damage=(300+i*30, 300+i*30)), speed=700)
                 for i, name in enumerate(names)]
        return types.SimpleNamespace(type=types.SimpleNamespace(name=vehicle, tags={'lightTank'}),
                                     gun=types.SimpleNamespace(name=gun_name, shots=shots, maxAmmo=23))

    def test_centurion_vii_bot_uses_hesh_then_apcr_without_silver_he(self):
        from gui.mods.offline_lan_0922.bot_runtime import _BotAmmoState
        vehicle = 'uk:GB24_Centurion_Mk3'
        self.assertEqual('_105mm_Gun_L7', policy.gun_override(vehicle))
        descriptor = self.descriptor(vehicle)
        names = ('_105mm_APCR_L7', '_105mm_HESH_L7', '_105mm_HE_L7')
        for index, shot in enumerate(descriptor.gun.shots):
            shot.shell.name = names[index]
        descriptor.gun.shots.append(types.SimpleNamespace(shell=types.SimpleNamespace(
            name=names[2], compactDescr=102, kind='HIGH_EXPLOSIVE',
            piercingPower=(105,105), damage=(480,480)), speed=1173))
        descriptor.gun.shots[0].shell.kind = 'ARMOR_PIERCING_CR'
        descriptor.gun.maxAmmo = 72
        profile = BattleState._sanitize_bot_profile(vehicle_profile(descriptor))
        state = _BotAmmoState(descriptor, profile)
        self.assertEqual({1: 'standard', 0: 'premium'}, state.categories)
        self.assertEqual([14, 58, 0], state.remaining)
        self.assertEqual(1, state.loaded)
        self.assertEqual(1, BotPlanner._shell_index(profile, {'armor': 0}, {'aggression': .5}, None, False))

    def test_t49_keeps_native_indices_but_excludes_silver_he(self):
        descriptor = self.descriptor()
        profile = vehicle_profile(descriptor)
        wire = BattleState._sanitize_bot_profile(profile)
        self.assertEqual({2: 'standard', 1: 'premium'}, policy.profile_roles(wire))
        for plans in (False, True):
            self.assertEqual(2, BotPlanner._shell_index(wire, {'armor': 0}, {'aggression': .5},
                                                      {'ammo_remaining': [0, 9, 14]}, plans))
        self.assertEqual(1, BotPlanner._shell_index(wire, {'armor': 0}, {'aggression': .5},
                                                  {'ammo_remaining': [0, 9, 0]}, False))

    def test_worker_initial_inventory_and_load_use_the_same_roles(self):
        from gui.mods.offline_lan_0922 import bot_runtime
        from gui.mods.offline_lan_0922.bot_runtime import _BotAmmoState
        from test_port_0922_bot_ammo import _native_weapon_state
        descriptor = self.descriptor()
        state = _BotAmmoState(descriptor, vehicle_profile(descriptor))
        self.assertEqual([0, 5, 18], state.remaining)
        self.assertEqual((2, 2), (state.loaded, state.next))
        # A request for the empty first role loads the third (native prepare
        # at a ready frame).
        # The fixture gun needs the dispersion the native gun state requires.
        descriptor.gun.shotDispersionAngle = 0.03
        unused_gun, ammo, weapons = _native_weapon_state(
            self, bot_runtime, descriptor, vehicle_profile(descriptor),
            prepare=lambda gun, ammo: setattr(gun, 'elapsed', 10.0))
        weapons.prepare(11, 0.0, 1.0, 0)
        self.assertEqual((2, 2), (ammo.loaded, ammo.next))

    def test_excluded_rounds_serialize_for_native_worker_without_restoring_inventory(self):
        from gui.mods.offline_lan_0922.bot_runtime import _BotAmmoState
        from gui.mods.offline_lan_0922.native_weapons import _ammo_row
        for vehicle, gun in policy.VEHICLE_GUNS.items():
            names = policy.GUN_AMMUNITION.get(vehicle.split(':')[0]+':'+gun, ())
            if not names:
                continue
            descriptor = self.descriptor(vehicle)
            # Keep a physical shot entry which the Bot policy excludes.
            descriptor.gun.shots.insert(0, types.SimpleNamespace(shell=types.SimpleNamespace(
                name='excluded_native_round', compactDescr=999, kind='HIGH_EXPLOSIVE',
                piercingPower=(1, 1), damage=(1, 1)), speed=100))
            state = _BotAmmoState(descriptor, vehicle_profile(descriptor))
            row = _ammo_row(state)
            self.assertEqual(state.shell_count, len(row[0]), vehicle)
            self.assertEqual(state.shell_count, len(row[1]), vehicle)
            self.assertEqual(0, row[1][0], vehicle)
            self.assertEqual(descriptor.gun.maxAmmo, sum(row[1]), vehicle)
            self.assertEqual('standard', state.categories[row[2]], vehicle)
            state.remaining[0] = 1
            with self.assertRaisesRegex(ValueError, 'excluded ammunition'):
                _ammo_row(state)

    def test_lower_penetration_gold_ap_remains_primary(self):
        descriptor = self.descriptor('ussr:R49_SU100Y')
        profile = BattleState._sanitize_bot_profile(vehicle_profile(descriptor))
        self.assertEqual({1: 'standard', 0: 'premium', 2: 'he'}, policy.profile_roles(profile))
        self.assertEqual(1, BotPlanner._shell_index(profile, {'armor': 0}, {'aggression': .5}, None, True))
        self.assertEqual(1, BotPlanner._shell_index(profile, {'armor': 0}, {'aggression': .5}, None, False))

    def test_all_role_counts_fill_capacity_without_excluded_rounds(self):
        for maximum in range(1, 150):
            for roles in ({2: 'standard'}, {2: 'standard', 0: 'premium'},
                          {2: 'standard', 0: 'premium', 1: 'he'}):
                with self.subTest(maximum=maximum, roles=roles):
                    values = policy.allocate(maximum, roles, 3)
                    self.assertEqual(maximum, sum(values))
                    self.assertTrue(all(values[i] == 0 for i in range(3) if i not in roles))
                    self.assertTrue(all(isinstance(v, int) for v in values))

    def test_server_preserves_complete_descriptor_keys(self):
        raw = dict(vehicle_name='germany:G83_Pz_IV_AusfA', gun_name='_75mm_KwK_37_L24', shells=[
            dict(name='_75mm_Sprg.18', index=2, kind='HIGH_EXPLOSIVE')])
        sanitized = BattleState._sanitize_bot_profile(raw)
        self.assertEqual(raw['vehicle_name'], sanitized['vehicle_name'])
        self.assertEqual(raw['shells'][0]['name'], sanitized['shells'][0]['name'])
        self.assertEqual('', BattleState._sanitize_bot_profile(dict(gun_name='x'*97))['gun_name'])

    def test_source_skill_mask_has_only_the_reviewed_25_active_ids(self):
        mask = default_crew.sandbox_skill_mask()
        self.assertEqual(set(default_crew.SKILL_IDS), {i for i in range(64) if mask & (1 << i)})
        self.assertEqual(25, len(default_crew.SKILL_IDS))


if __name__ == '__main__':
    unittest.main()
