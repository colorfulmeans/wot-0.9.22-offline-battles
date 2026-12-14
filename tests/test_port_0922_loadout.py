from pathlib import Path
import sys
import types
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
CLIENT_SCRIPTS = (
    ROOT / 'src' / 'res' / 'scripts' / 'client')
sys.path.insert(0, str(CLIENT_SCRIPTS))

from gui.mods.offline_lan_0922 import gun_mechanics, loadout, spotting


def _device(name):
    return types.SimpleNamespace(name=name)


def _descriptor(devices=()):
    return types.SimpleNamespace(optionalDevices=list(devices))


# The installed {shell compactDescr: count} layout of the fixture guns.
_AMMO = {1: 24}

# Fixed #1513 factor answers for bundles whose crew contribution a test does
# not examine.
_NEUTRAL_FACTORS = {
    'turret/rotationSpeed': 1.0, 'gun/rotationSpeed': 1.0,
    'gun/reloadTime': 1.0, 'gun/aimingTime': 1.0,
    'shotDispersion': [1.0, 0.0], 'repairSpeed': 1.0,
    'vehicle/rotationSpeed': 1.0, 'radio/distance': 1.0,
}


def _crew(*skill_lists):
    return tuple(
        types.SimpleNamespace(
            skills=[types.SimpleNamespace(name=name) for name in skills])
        for skills in skill_lists)


class LoadoutLawTests(unittest.TestCase):

    def test_the_modifier_bundle_requires_the_1513_factors(self):
        for factors in (None, {}):
            with self.subTest(factors=factors):
                with self.assertRaisesRegex(ValueError, 'factors'):
                    loadout.modifiers(
                        _descriptor([_device('gunRammer')]), factors=factors)

    def test_ventilation_brotherhood_and_food_set_their_wire_flags(self):
        crew = _crew(['brotherhood'], ['brotherhood'])

        values = loadout.modifiers(
            _descriptor([_device('improvedVentilation_class1')]),
            equipments=[_device('chocolate')], crew_skills=
            loadout.crew_skill_names(crew), factors=_NEUTRAL_FACTORS)

        self.assertTrue(values['has_ventilation'])
        self.assertTrue(values['has_brotherhood'])
        self.assertTrue(values['has_rations'])
        self.assertEqual(1.0, values['crew_multiplier'])
        self.assertEqual(1.0, values['reload_factor'])

    def test_brotherhood_needs_every_crew_member(self):
        crew = _crew(['brotherhood'], ['repair'])

        values = loadout.modifiers(
            crew_skills=loadout.crew_skill_names(crew),
            factors=_NEUTRAL_FACTORS)

        self.assertFalse(values['has_brotherhood'])

    def test_a_device_name_without_a_descriptor_factor_changes_nothing(self):
        # #1513 folds a rammer or gun-laying drive into miscAttrs; the name of
        # a mounted device alone carries no factor.
        values = loadout.modifiers(
            _descriptor([_device('gunRammer'), _device('aimDrives'),
                         _device('stabilizer')]),
            factors=_NEUTRAL_FACTORS)

        self.assertTrue(values['has_rammer'])
        self.assertTrue(values['has_aim_drives'])
        self.assertEqual(1.0, values['reload_factor'])
        self.assertEqual(1.0, values['aim_time_factor'])
        self.assertEqual(1.0, values['bloom_move_factor'])

    def test_the_stabiliser_and_crew_bloom_entries_dampen_the_bloom(self):
        descriptor = _descriptor([_device('vertStabilizer')])
        descriptor.miscAttrs = {'additiveShotDispersionFactor': 0.8}
        factors = dict(_NEUTRAL_FACTORS)
        factors.update({'additiveShotDispersionFactor': 0.9,
                        'offline/moveBloom': 0.96,
                        'offline/turretBloom': 0.925})

        values = loadout.modifiers(descriptor, factors=factors)

        self.assertAlmostEqual(0.8 * 0.9 * 0.96, values['bloom_move_factor'])
        self.assertAlmostEqual(0.8 * 0.9, values['bloom_rotation_factor'])
        self.assertAlmostEqual(
            0.8 * 0.9 * 0.925, values['bloom_turret_factor'])

    def test_unknown_crew_never_claims_brothers_in_arms(self):
        self.assertFalse(loadout.modifiers(
            factors=_NEUTRAL_FACTORS)['has_brotherhood'])
        self.assertFalse(loadout.modifiers(
            crew_skills=(), factors=_NEUTRAL_FACTORS)['has_brotherhood'])

    def test_finished_skill_count_accepts_an_enabled_combined_role(self):
        loader_radioman = types.SimpleNamespace(skills=(
            types.SimpleNamespace(
                name='loader_intuition', level=100.0, isActive=True,
                isEnable=lambda: True),))

        self.assertEqual(
            1,
            loadout.finished_skill_count(
                ((3, loader_radioman),), 'loader_intuition'))
        self.assertEqual(
            1, loadout.intuition_chances(((3, loader_radioman),)))

    def test_finished_skill_count_rejects_inactive_disabled_or_partial(self):
        crew = tuple(types.SimpleNamespace(skills=(skill,)) for skill in (
            types.SimpleNamespace(
                name='loader_intuition', level=100.0, isActive=False,
                isEnable=True),
            types.SimpleNamespace(
                name='loader_intuition', level=100.0, isActive=True,
                isEnable=lambda: False),
            types.SimpleNamespace(
                name='loader_intuition', level=99.0, isActive=True,
                isEnable=True),
        ))

        self.assertEqual(
            0, loadout.finished_skill_count(crew, 'loader_intuition'))

    def test_discrete_skill_projection_requires_every_state_field(self):
        values = {
            'name': 'commander_expert',
            'level': 100.0,
            'isActive': True,
            'isEnable': True,
        }
        self.assertEqual({
            'name': 'commander_expert',
            'level': 100.0,
            'active': True,
            'enabled': True,
        }, loadout.project_skill_state(types.SimpleNamespace(**values)))
        for name in tuple(values):
            incomplete = dict(values)
            del incomplete[name]
            self.assertIsNone(loadout.project_skill_state(
                types.SimpleNamespace(**incomplete)), name)
        malformed = dict(values, isEnable=1)
        self.assertIsNone(loadout.project_skill_state(
            types.SimpleNamespace(**malformed)))
        malformed = dict(values, level=float('nan'))
        self.assertIsNone(loadout.project_skill_state(
            types.SimpleNamespace(**malformed)))

    def test_controlled_impact_requires_proved_activation_and_eligibility(self):
        def member(**values):
            state = {
                'name': 'driver_rammingmaster',
                'level': 100.0,
                'isActive': True,
                'isEnable': True,
            }
            state.update(values)
            return types.SimpleNamespace(
                skills=(types.SimpleNamespace(**state),))

        self.assertEqual(0.15, loadout.ramming_bonus((member(),)))
        self.assertEqual(
            0.0, loadout.ramming_bonus((member(isActive=False),)))
        self.assertEqual(
            0.0, loadout.ramming_bonus((member(isEnable=False),)))
        self.assertEqual(
            0.1485, loadout.ramming_bonus((member(level=99.0),)))
        self.assertEqual(
            0.0, loadout.ramming_bonus((types.SimpleNamespace(skills=(
                types.SimpleNamespace(
                    name='driver_rammingmaster', level=100.0,
                    isActive=True),)),)))


class GunStateLoadoutTests(unittest.TestCase):

    def _gun_descriptor(self):
        return types.SimpleNamespace(
            gun={'shots': [{'shell': {'damage': (100.0,), 'compactDescr': 1}}],
                 'shotDispersionAngle': 0.1,
                 'shotDispersionFactors': {'afterShot': 1.5,
                                           'turretRotation': 1.0},
                 'aimingTime': 2.0, 'reloadTime': 10.0,
                 'clip': (1, 2.0), 'maxAmmo': 40},
            chassis={'shotDispersionFactors': (0.1, 0.1)},
            turret={'maxAmmo': 40}, maxAmmo=40, activeGunShotIndex=0,
            optionalDevices=[])

    def _state(self, descriptor):
        return gun_mechanics.GunState(
            descriptor, loadout.modifiers(
                descriptor, factors=_NEUTRAL_FACTORS), ammo_layout=_AMMO)

    def test_the_gun_state_requires_the_loadout_bundle(self):
        with self.assertRaisesRegex(ValueError, 'loadout'):
            gun_mechanics.GunState(self._gun_descriptor(), ammo_layout=_AMMO)

    def test_a_rammer_shortens_the_reload_on_top_of_the_crew_law(self):
        descriptor = self._gun_descriptor()
        plain = self._state(descriptor)

        descriptor.optionalDevices = [_device('gunRammer')]
        descriptor.miscAttrs = {'gunReloadTimeFactor': 0.9}
        rammed = self._state(descriptor)

        self.assertAlmostEqual(plain.reload * 0.9, rammed.reload)
        self.assertAlmostEqual(plain.aim_time, rammed.aim_time)

    def test_a_gun_laying_drive_shortens_only_the_aiming_time(self):
        descriptor = self._gun_descriptor()
        plain = self._state(descriptor)

        descriptor.optionalDevices = [_device('aimDrives')]
        descriptor.miscAttrs = {'gunAimingTimeFactor': 0.9}
        aided = self._state(descriptor)

        self.assertAlmostEqual(plain.aim_time * 0.9, aided.aim_time)
        self.assertAlmostEqual(plain.reload, aided.reload)

    def test_a_stabiliser_damps_the_movement_bloom(self):
        descriptor = self._gun_descriptor()
        plain = self._state(descriptor)
        plain.tick(0.0, False, 10.0, 0.0, 0.0, descriptor)

        descriptor.optionalDevices = [_device('vertStabilizer')]
        descriptor.miscAttrs = {'additiveShotDispersionFactor': 0.8}
        steady = self._state(descriptor)
        steady.tick(0.0, False, 10.0, 0.0, 0.0, descriptor)

        self.assertLess(steady.dispersion, plain.dispersion)


class SpottingProfileTests(unittest.TestCase):
    """The device magnitudes come from the client's own descriptors."""

    def _descriptor(self, devices=(), optics=1.0, net_bonus=0.1):
        return types.SimpleNamespace(
            optionalDevices=list(devices),
            miscAttrs={'circularVisionRadiusFactor': optics},
            type=types.SimpleNamespace(
                invisibilityDeltas={'camouflageNetBonus': net_bonus}))

    def _binoculars(self, factor=1.25, delay=3.0):
        return types.SimpleNamespace(
            name='stereoscope', circularVisionRadiusFactor=factor,
            activateWhenStillSec=delay)

    def _camouflage_net(self, delay=3.0):
        return types.SimpleNamespace(
            name='camouflageNet', activateWhenStillSec=delay)

    def test_a_bare_vehicle_carries_no_situational_device(self):
        profile = loadout.spotting_profile(self._descriptor())

        self.assertFalse(profile['has_binoculars'])
        self.assertFalse(profile['has_camouflage_net'])
        self.assertEqual(1.0, profile['binocular_factor'])
        self.assertEqual(0.0, profile['camouflage_net_bonus'])

    def test_binoculars_replace_coated_optics_instead_of_stacking(self):
        # #1513's Stereoscope divides the descriptor's optics factor out.
        profile = loadout.spotting_profile(
            self._descriptor([self._binoculars()], optics=1.1))

        self.assertTrue(profile['has_binoculars'])
        self.assertAlmostEqual(1.25 / 1.1, profile['binocular_factor'])
        base = 400.0 * 1.1
        self.assertAlmostEqual(
            400.0 * 1.25,
            spotting.effective_view_range(
                400.0, misc_factor=1.1,
                binocular_factor=profile['binocular_factor'],
                binocular_active=True))
        self.assertAlmostEqual(
            base,
            spotting.effective_view_range(400.0, misc_factor=1.1))

    def test_the_camouflage_net_bonus_comes_from_the_vehicle_type(self):
        profile = loadout.spotting_profile(
            self._descriptor([self._camouflage_net()], net_bonus=0.13))

        self.assertTrue(profile['has_camouflage_net'])
        self.assertAlmostEqual(0.13, profile['camouflage_net_bonus'])

    def test_a_still_device_waits_for_its_activation_delay(self):
        self.assertFalse(loadout.still_device_active(2.9, 3.0))
        self.assertTrue(loadout.still_device_active(3.0, 3.0))
        self.assertTrue(loadout.still_device_active(9.0, 3.0))

    def test_without_factors_the_bare_rule_keeps_every_crew_factor_at_one(self):
        profile = loadout.spotting_profile(self._descriptor(optics=1.1))

        self.assertFalse(profile['from_client_factors'])
        self.assertEqual(1.0, profile['vision_factor'])
        self.assertEqual(1.0, profile['camouflage_factor'])
        self.assertEqual((0.0, 1.0), profile['invisibility_moving'])
        self.assertEqual((0.0, 1.0), profile['invisibility_still'])
        # The view range is the descriptor's circularVisionRadius and optics.
        self.assertAlmostEqual(
            400.0 * 1.1, spotting.effective_view_range(
                400.0, misc_factor=1.1,
                crew_factor=profile['vision_factor']))

    def test_the_bare_rule_is_logged_once_per_vehicle(self):
        descriptor = types.SimpleNamespace(
            type=types.SimpleNamespace(name='germany:G04_PzVI_Tiger_I'))
        notices = set()

        with mock.patch.object(loadout, '_BARE_FACTOR_NOTICES', notices), \
                mock.patch.object(loadout.sys.stdout, 'write') as write:
            self.assertTrue(loadout.note_bare_factors(descriptor))
            self.assertFalse(loadout.note_bare_factors(descriptor))

        self.assertEqual(1, write.call_count)
        self.assertEqual(
            '[Offline LAN 0.9.22] remote vehicle germany:G04_PzVI_Tiger_I '
            'has no #1513 attribute factors; using its bare descriptor '
            'factors (crew and equipment 1.0)\n',
            write.call_args_list[0][0][0])


class ClientFactorTests(unittest.TestCase):
    """With the client's own factors every consumer reads one dictionary."""

    FACTORS = {
        'turret/rotationSpeed': 1.05, 'gun/rotationSpeed': 1.05,
        'gun/reloadTime': 0.8, 'gun/aimingTime': 0.9,
        'shotDispersion': [0.85, 0.0], 'repairSpeed': 0.95,
        'vehicle/rotationSpeed': 1.04, 'radio/distance': 1.02,
        'chassis/terrainResistance': [0.9, 0.8, 0.7],
        'circularVisionRadius': 1.21, 'camouflage': 0.72,
        'invisibility': {0: [0.0, 1.0], 1: [0.11, 1.0]},
        '_aspects': (0, 1),
    }

    def test_native_modules_follow_the_pinned_1513_package_layout(self):
        constants = types.ModuleType('constants')
        constants.VEHICLE_TTC_ASPECTS = object()
        items = types.ModuleType('items')
        items.__path__ = []
        tankmen = types.ModuleType('items.tankmen')
        utils = types.ModuleType('items.utils')
        vehicles = types.ModuleType('items.vehicles')
        qualifiers = types.ModuleType('items.qualifiers')
        qualifiers.QUALIFIER_TYPE = object()
        descriptor_crew = types.ModuleType('items.VehicleDescrCrew')
        descriptor_crew.VehicleDescrCrew = object()
        qualifiers_applier = types.ModuleType('VehicleQualifiersApplier')
        qualifiers_applier.VehicleQualifiersApplier = object()
        items.tankmen = tankmen
        items.utils = utils
        items.vehicles = vehicles

        modules = {
            'constants': constants,
            'items': items,
            'items.tankmen': tankmen,
            'items.utils': utils,
            'items.vehicles': vehicles,
            'items.qualifiers': qualifiers,
            'items.VehicleDescrCrew': descriptor_crew,
            'VehicleQualifiersApplier': qualifiers_applier,
        }
        missing = object()
        old_top_level = sys.modules.pop('VehicleDescrCrew', missing)
        try:
            with mock.patch.dict(sys.modules, modules):
                result = loadout._client_modules()
        finally:
            if old_top_level is not missing:
                sys.modules['VehicleDescrCrew'] = old_top_level

        self.assertIsNotNone(result)
        self.assertIs(result[5], descriptor_crew.VehicleDescrCrew)
        self.assertIs(
            result[6], qualifiers_applier.VehicleQualifiersApplier)

    def _gun_descriptor(self):
        descriptor = _descriptor([])
        descriptor.miscAttrs = {'gunReloadTimeFactor': 0.875,
                                'gunAimingTimeFactor': 0.89}
        return descriptor

    def _native_factor_modules(self):
        utils = types.SimpleNamespace(
            generateDefaultCrew=mock.Mock(return_value=('default',)),
            makeDefaultVehicleAttributeFactors=mock.Mock(
                side_effect=lambda: {}))
        modules = (
            utils, types.SimpleNamespace(MAX_SKILL_LEVEL=100), object(),
            types.SimpleNamespace(DEFAULT=0, WHEN_STILL=1), object(),
            object(), object())
        return utils, modules

    def test_wrong_nation_crew_retries_once_with_the_default_crew(self):
        calls = []

        def update(unused_descriptor, compact_descrs, unused_equipments,
                   unused_factors, unused_flags, unused_is_fire,
                   unused_aspects, unused_qualifier_type,
                   unused_crew_class, unused_qualifiers_class):
            calls.append(tuple(compact_descrs))
            if compact_descrs == ['foreign']:
                raise Exception('wrong tankman nation: foreign, vehicle')

        utils, modules = self._native_factor_modules()
        descriptor = types.SimpleNamespace(
            type=types.SimpleNamespace(crewRoles=(('commander',),)),
            optionalDevices=[])
        crew = (types.SimpleNamespace(strCD='foreign'),)

        with mock.patch.object(loadout, '_client_modules',
                               return_value=modules), \
                mock.patch.object(
                    loadout, '_update_native_attribute_factors_with_split',
                    side_effect=update):
            factors = loadout.attribute_factors(descriptor, crew=crew)

        self.assertEqual([('foreign',), ('default',)], calls)
        utils.generateDefaultCrew.assert_called_once_with(
            descriptor.type, 100)
        self.assertEqual(2, utils.makeDefaultVehicleAttributeFactors.call_count)
        self.assertEqual((0, 1), factors['_aspects'])

    def test_non_crew_native_error_does_not_use_the_default_crew(self):
        def update(*unused_args):
            raise Exception('missing vehicle structure')

        utils, modules = self._native_factor_modules()
        descriptor = types.SimpleNamespace(
            type=types.SimpleNamespace(crewRoles=(('commander',),)),
            optionalDevices=[])
        crew = (types.SimpleNamespace(strCD='valid'),)

        with mock.patch.object(loadout, '_client_modules',
                               return_value=modules), \
                mock.patch.object(
                    loadout, '_update_native_attribute_factors_with_split',
                    side_effect=update), \
                mock.patch.object(loadout.sys.stdout, 'write'):
            factors = loadout.attribute_factors(descriptor, crew=crew)

        self.assertIsNone(factors)
        utils.generateDefaultCrew.assert_not_called()

    def test_every_gun_multiplier_comes_from_the_factor_dictionary(self):
        values = loadout.modifiers(
            self._gun_descriptor(), factors=self.FACTORS)

        self.assertTrue(values['from_client_factors'])
        self.assertAlmostEqual(0.875 * 0.8, values['reload_factor'])
        self.assertAlmostEqual(0.89 * 0.9, values['aim_time_factor'])
        self.assertAlmostEqual(0.85, values['dispersion_factor'])
        self.assertAlmostEqual(1.05, values['crew_factor'])
        self.assertAlmostEqual(0.95, values['repair_factor'])
        self.assertAlmostEqual(1.04, values['vehicle_rotation_factor'])
        self.assertAlmostEqual(1.02, values['radio_factor'])
        self.assertEqual((0.9, 0.8, 0.7), values['terrain_resistance_factors'])

    def test_the_stereoscope_is_divided_out_of_the_vision_factor(self):
        descriptor = types.SimpleNamespace(
            optionalDevices=[types.SimpleNamespace(
                name='stereoscope', circularVisionRadiusFactor=1.25,
                activateWhenStillSec=3.0)],
            miscAttrs={'circularVisionRadiusFactor': 1.0},
            type=types.SimpleNamespace(invisibilityDeltas={}))

        profile = loadout.spotting_profile(descriptor, factors=self.FACTORS)

        self.assertAlmostEqual(1.25, profile['binocular_factor'])
        self.assertAlmostEqual(1.21 / 1.25, profile['vision_factor'])
        self.assertAlmostEqual(0.72, profile['camouflage_factor'])

    def test_the_camouflage_net_lives_in_the_stationary_aspect_only(self):
        profile = loadout.spotting_profile(
            _descriptor([]), factors=self.FACTORS)

        self.assertEqual((0.0, 1.0), profile['invisibility_moving'])
        self.assertEqual((0.11, 1.0), profile['invisibility_still'])


class MountedArtefactTests(unittest.TestCase):
    """#1513 ``FittingItem.__eq__`` reads ``other.intCD`` without a guard."""

    class _GuiItem(object):

        def __init__(self):
            self.descriptor = types.SimpleNamespace(
                updateVehicleAttrFactors=lambda *args: None)

        def __eq__(self, other):
            return self.descriptor is other.intCD

        def __ne__(self, other):
            return not self.__eq__(other)

    def test_a_mounted_item_is_never_compared_against_zero(self):
        item = self._GuiItem()

        self.assertIs(item.descriptor, loadout._artefact(item, None))

    def test_an_empty_slot_still_resolves_to_nothing(self):
        self.assertIsNone(loadout._artefact(0, None))
        self.assertIsNone(loadout._artefact(None, None))

    def test_an_intcd_only_gui_item_resolves_through_the_client_cache(self):
        descriptor = types.SimpleNamespace(name='smallRepairkit')
        vehicles = types.SimpleNamespace(
            getItemByCompactDescr=mock.Mock(return_value=descriptor))

        self.assertIs(
            descriptor,
            loadout._artefact(types.SimpleNamespace(intCD=441), vehicles))
        vehicles.getItemByCompactDescr.assert_called_once_with(441)


if __name__ == '__main__':
    unittest.main()
