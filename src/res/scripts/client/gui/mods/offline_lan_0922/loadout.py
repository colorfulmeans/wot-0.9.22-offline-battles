from __future__ import print_function

"""One dataset for every crew and artefact effect the battle law applies.

``attribute_factors`` runs the exact #1513 chain the garage panel runs -
``items.utils.updateAttrFactorsWithSplit`` over the mounted descriptor, the
crew compact descriptors and the mounted consumables - and returns the same
``factors`` dictionary ``VehicleParameters`` reads.  Every battle consumer
takes its crew and artefact contribution from that dictionary, so the panel
and the battle cannot drift apart.

When that chain is unavailable (``attribute_factors`` returns None) a
spotting profile uses the bare descriptor rule: the descriptor's own
``miscAttrs`` and mounted devices, with every crew and equipment factor at
1.0, so the view range is the descriptor's ``circularVisionRadius``.  The
modifier bundle has no such rule; every caller of it requires the chain.

Brothers in Arms still counts only when every crew member carries it.
"""


import copy
import math
import sys

from gui.mods.offline_lan_0922 import crew_battle
from gui.mods.offline_lan_0922.error_text import _error_text

try:
    _INTEGER_TYPES = (int, long)
except NameError:
    _INTEGER_TYPES = (int,)

try:
    _STRING_TYPES = (basestring,)
except NameError:
    _STRING_TYPES = (str,)

_MISSING = object()

# #1513 trains a tankman between 50 and MAX_SKILL_LEVEL; a generated default
# crew below that range is not a level the client can express.
MIN_DEFAULT_CREW_LEVEL = 50
_RATION_MARKERS = ('ration', 'chocolate', 'cola', 'coffee', 'pudding',
                   'stimulator', 'improvedcombatrations', 'extrarations',
                   'strongcoffee', 'buchty', 'onigiri', 'gulaschkanone')
_BROTHERHOOD_MARKERS = ('brotherhood',)
_SNAP_SHOT_MARKERS = ('smoothturret', 'snapshot')
_SMOOTH_RIDE_MARKERS = ('smoothdriving', 'smoothride')
_SIXTH_SENSE_MARKERS = ('sixthsense',)
_BIG_REPAIR_KIT_MARKERS = ('largerepairkit',)


def _client_modules():
    """Return the native #1513 factor machinery, or None off the client."""
    try:
        from constants import VEHICLE_TTC_ASPECTS
        from items import tankmen
        from items import utils
        from items import vehicles
        from items.qualifiers import QUALIFIER_TYPE
        from items.VehicleDescrCrew import VehicleDescrCrew
        from VehicleQualifiersApplier import VehicleQualifiersApplier
    except Exception:
        return None
    return (utils, tankmen, vehicles, VEHICLE_TTC_ASPECTS, QUALIFIER_TYPE,
            VehicleDescrCrew, VehicleQualifiersApplier)


def crew_compact_descrs(crew):
    """Compact descriptors for a garage crew, in ``crewRoles`` order.

    ``VehicleDescrCrew`` wants one compact descriptor per role, so an empty
    slot is dropped rather than filled: a partial crew makes the whole chain
    unusable and the caller falls back to the default crew.
    """
    members = list(crew or ())
    if members and all(isinstance(member, tuple) and len(member) == 2
                       for member in members):
        # items_parameters.functions.extractCrewDescrs sorts by slot index.
        members = [member[1] for member in
                   sorted(members, key=lambda entry: entry[0])]
    result = []
    for member in members:
        if member is None:
            return ()
        value = getattr(member, 'strCD', None)
        if value is None:
            descriptor = getattr(member, 'descriptor', None)
            maker = getattr(descriptor, 'makeCompactDescr', None)
            if maker is not None:
                try:
                    value = maker()
                except Exception:
                    value = None
        if value is None:
            return ()
        result.append(value)
    return tuple(result)


def _artefact(value, vehicles_module):
    """Resolve one mounted item to the ``items.artefacts`` object #1513 uses."""
    if value is None:
        return None
    if isinstance(value, _INTEGER_TYPES):
        # #1513 FittingItem.__eq__ reads other.intCD unguarded, so comparing a
        # mounted gui item against 0 raises instead of answering.
        if not value:
            return None
        try:
            return vehicles_module.getItemByCompactDescr(int(value))
        except Exception:
            return None
    if hasattr(value, 'updateVehicleAttrFactors'):
        return value
    descriptor = getattr(value, 'descriptor', None)
    if hasattr(descriptor, 'updateVehicleAttrFactors'):
        return descriptor
    compact_descr = getattr(value, 'intCD', None)
    if compact_descr and vehicles_module is not None:
        try:
            return vehicles_module.getItemByCompactDescr(int(compact_descr))
        except Exception:
            return None
    return None


def _collect_battle_crew_factors(descriptor_crew):
    """Collect effects omitted by the garage's VehicleDescrCrew processors.

    Keep the native crew eligibility, level bonuses and directive processing;
    the cell-side consumers are supplied by the offline adapter.
    """
    result = {'offline/moveBloom': 1.0, 'offline/turretBloom': 1.0,
              'offline/ammoBayHealth': 1.0}
    result.update(('offline/' + name, value)
                  for name, value in crew_battle.DEFAULTS.items())
    processors = getattr(descriptor_crew, '_skillProcessors', None)
    if not isinstance(processors, dict):
        return {}
    descriptor_crew._skillProcessors = dict(processors)
    native_recon = processors.get('commander_eagleEye')

    def recon(self, index, level, increase, active, fire, config):
        if native_recon is not None:
            native_recon(self, index, level, increase, active, fire, config)
        if active and not fire:
            trained = level + increase
            result['offline/damaged_optics_recon_ratio'] = (
                (1.0 + trained * config.distanceFactorPerLevelWhenDeviceDestroyed) /
                (1.0 + trained * config.distanceFactorPerLevelWhenDeviceWorking))

    def smooth_driving(unused_self, unused_index, level, increase,
                       active, fire, config):
        if active and not fire:
            result['offline/moveBloom'] = (
                1.0 - (level + increase) * config.shotDispersionFactorPerLevel)

    def smooth_turret(unused_self, unused_index, level, increase,
                      active, fire, config):
        if active and not fire:
            result['offline/turretBloom'] = (
                1.0 - (level + increase) * config.shotDispersionFactorPerLevel)

    def pedant(unused_self, unused_index, level, unused_increase,
               active, unused_fire, config):
        if active and level >= 100.0:
            result['offline/ammoBayHealth'] = config.ammoBayHealthFactor

    def desperado(unused_self, unused_index, level, unused_increase,
                  active, unused_fire, config):
        if active and level >= 100.0:
            result['offline/adrenaline_health_fraction'] = config.vehicleHealthFraction
            result['offline/adrenaline_reload_factor'] = config.gunReloadTimeFactor

    def tidy_person(unused_self, unused_index, level, unused_increase,
                    active, unused_fire, config):
        if active and level >= 100.0:
            result['offline/engine_fire_factor'] = config.fireStartingChanceFactor

    def gunsmith(unused_self, unused_index, level, increase,
                 active, fire, config):
        if active and not fire:
            result['offline/damaged_gun_factor'] = max(
                0.01, 1.0 - (level + increase) * config.shotDispersionFactorPerLevel)

    descriptor_crew._skillProcessors.update({
        'commander_eagleEye': recon,
        'driver_smoothDriving': smooth_driving,
        'gunner_smoothTurret': smooth_turret,
        'loader_pedant': pedant,
        'loader_desperado': desperado,
        'driver_tidyPerson': tidy_person,
        'gunner_gunsmith': gunsmith,
    })
    return result


def _update_native_attribute_factors(
        descriptor, compact_descrs, equipments, factors, aspect,
        activity_flags, is_fire, qualifier_type, crew_class,
        qualifiers_class):
    """Run #1513 ``VehicleDescrCrew`` with the actual battle crew state."""
    factors['crewLevelIncrease'] = sum(filter(
        None, [getattr(item, 'crewLevelIncrease', None)
               for item in equipments]))
    for equipment in equipments:
        if equipment is not None:
            equipment.updateVehicleAttrFactors(descriptor, factors, aspect)
    for device in descriptor.optionalDevices:
        if device is not None:
            device.updateVehicleAttrFactors(descriptor, factors, aspect)
    main_skill_bonuses = qualifiers_class(
        {}, descriptor)[qualifier_type.MAIN_SKILL]
    descriptor_crew = crew_class(
        descriptor, compact_descrs, main_skill_bonuses,
        activityFlags=activity_flags, isFire=is_fire)
    battle_factors = _collect_battle_crew_factors(descriptor_crew)
    for equipment in equipments:
        if (equipment is not None and
                'crewSkillBattleBooster' in equipment.tags):
            descriptor_crew.boostSkillBy(equipment)
    descriptor_crew.onCollectFactors(factors)
    factors.update(battle_factors)
    factors['camouflage'] = descriptor_crew.camouflageFactor
    shot_dispersion = [1.0, 0.0]
    descriptor_crew.onCollectShotDispersionFactors(shot_dispersion)
    factors['shotDispersion'] = shot_dispersion


def _update_native_attribute_factors_with_split(
        descriptor, compact_descrs, equipments, factors, activity_flags,
        is_fire, aspects, qualifier_type, crew_class, qualifiers_class):
    """Apply the stateful crew call in both #1513 attribute aspects."""
    _update_native_attribute_factors(
        descriptor, compact_descrs, equipments, factors, aspects.DEFAULT,
        activity_flags, is_fire, qualifier_type, crew_class,
        qualifiers_class)
    still_factors = copy.deepcopy(factors)
    _update_native_attribute_factors(
        descriptor, compact_descrs, equipments, still_factors,
        aspects.WHEN_STILL, activity_flags, is_fire, qualifier_type,
        crew_class, qualifiers_class)
    factors['invisibility'] = {
        aspects.DEFAULT: factors['invisibility'],
        aspects.WHEN_STILL: still_factors['invisibility'],
    }


def _is_wrong_tankman_nation(error):
    """Whether #1513 rejected an otherwise complete garage crew."""
    return _error_text(error).startswith('wrong tankman nation:')


def _native_attribute_factors(
        utils, descriptor, compact_descrs, equipments, activity_flags,
        is_fire, aspects, qualifier_type, crew_class, qualifiers_class):
    """Build one fresh factor dictionary for a native crew attempt."""
    factors = utils.makeDefaultVehicleAttributeFactors()
    _update_native_attribute_factors_with_split(
        descriptor, list(compact_descrs), equipments, factors,
        activity_flags, bool(is_fire), aspects, qualifier_type, crew_class,
        qualifiers_class)
    return factors


def default_crew_level(tankmen_module, crew_level=None):
    """Clamp a requested default-crew level into the #1513 trained range.

    ``None`` keeps the pinned maximum, which is the level every consumer used
    before Bot skill tiers existed.
    """
    maximum = int(tankmen_module.MAX_SKILL_LEVEL)
    if crew_level is None:
        return maximum
    try:
        requested = int(crew_level)
    except (TypeError, ValueError, OverflowError):
        return maximum
    return max(MIN_DEFAULT_CREW_LEVEL, min(maximum, requested))


def attribute_factors(
        descriptor, crew=None, equipments=(), activity_flags=None,
        is_fire=False, crew_level=None):
    """Return the exact #1513 ``factors`` dictionary for one loadout.

    This is the same chain ``VehicleParameters`` runs for the garage panel:
    the mounted descriptor supplies the optional devices, the crew supplies
    every role and common skill, and the mounted consumables supply their own
    factors and crew-level increase. ``activity_flags`` and ``is_fire`` are
    passed to the pinned native ``VehicleDescrCrew`` implementation. ``None``
    means the client machinery is unavailable or rejected the supplied state.

    ``crew_level`` trains the generated default crew to something other than
    the pinned maximum.  It is ignored when ``crew`` is a complete real crew,
    which owns its own trained levels.
    """
    modules = _client_modules()
    if modules is None or descriptor is None:
        return None
    (utils, tankmen, vehicles_module, aspects, qualifier_type, crew_class,
     qualifiers_class) = modules
    from gui.mods.offline_lan_0922 import bot_fittings
    fitting = bot_fittings.context(descriptor) if crew is None else None
    compact_descrs = fitting['crew'] if fitting is not None else crew_compact_descrs(crew)
    if fitting is not None:
        equipments = tuple(equipments or ()) + fitting['directives']
    level = default_crew_level(tankmen, crew_level)
    try:
        roles = descriptor.type.crewRoles
        has_complete_crew = len(compact_descrs) == len(roles)
        uses_existing_crew = bool(compact_descrs) and has_complete_crew
        if not has_complete_crew:
            compact_descrs = utils.generateDefaultCrew(
                descriptor.type, level)
        flags = ([True] * len(compact_descrs) if activity_flags is None else
                 list(activity_flags))
        if (len(flags) != len(compact_descrs) or
                any(type(flag) is not bool for flag in flags)):
            raise ValueError(
                'activity_flags must contain one bool per crew member')
        mounted = []
        for equipment in (equipments or ()):
            artefact = _artefact(equipment, vehicles_module)
            if artefact is not None:
                mounted.append(artefact)
        try:
            factors = _native_attribute_factors(
                utils, descriptor, compact_descrs, mounted, flags, is_fire,
                aspects, qualifier_type, crew_class, qualifiers_class)
        except Exception as error:
            if (fitting is not None or not uses_existing_crew or
                    not _is_wrong_tankman_nation(error)):
                raise
            default_crew = utils.generateDefaultCrew(
                descriptor.type, level)
            factors = _native_attribute_factors(
                utils, descriptor, default_crew, mounted, flags, is_fire,
                aspects, qualifier_type, crew_class, qualifiers_class)
    except Exception as error:
        sys.stdout.write(
            '[Offline LAN 0.9.22] vehicle attribute factors unavailable: '
            '%s\n' % (_error_text(error),))
        return None
    factors['_aspects'] = (aspects.DEFAULT, aspects.WHEN_STILL)
    return factors


def _required_number(factors, name):
    try:
        value = float(factors[name])
    except (KeyError, TypeError, ValueError):
        raise ValueError('missing or invalid factor: %s' % (name,))
    if math.isnan(value) or math.isinf(value):
        raise ValueError('non-finite factor: %s' % (name,))
    return value


def _ratio(numerator, denominator, name):
    if denominator == 0.0:
        raise ValueError('zero healthy factor: %s' % (name,))
    return numerator / denominator


def dynamic_spotting_ratios(healthy_factors, dynamic_factors):
    """Return exact native vision/signal/camouflage state multipliers."""
    result = {}
    for result_name, factor_name in (
            ('vision', 'circularVisionRadius'),
            ('signal', 'radio/distance'),
            ('camouflage', 'camouflage')):
        result[result_name] = _ratio(
            _required_number(dynamic_factors, factor_name),
            _required_number(healthy_factors, factor_name), factor_name)
    return result


def _factor(factors, name, default=1.0):
    try:
        return float(factors[name])
    except (KeyError, TypeError, ValueError):
        return float(default)


def invisibility_pair(factors, still):
    """Return the additive and multiplicative invisibility factors.

    #1513 keeps the camouflage net in the ``WHEN_STILL`` aspect only, so the
    caller picks the aspect its own stationary gate has already decided.
    """
    default = (0.0, 1.0)
    if not factors:
        return default
    try:
        aspect = factors['_aspects'][1 if still else 0]
        values = factors['invisibility'][aspect]
        return float(values[0]), float(values[1])
    except (KeyError, IndexError, TypeError, ValueError):
        return default


def _name_of(value):
    name = getattr(value, 'name', None)
    if not name:
        descriptor = getattr(value, 'descriptor', None)
        name = getattr(descriptor, 'name', None)
    if not name:
        name = value
    try:
        return str(name).lower()
    except Exception:
        return ''


def _matches(name, markers):
    return any(marker in name for marker in markers)


def device_names(descriptor):
    """Lowercased names of every optional device mounted on a descriptor."""
    result = []
    for device in (getattr(descriptor, 'optionalDevices', None) or ()):
        if device is None:
            continue
        name = _name_of(device)
        if name:
            result.append(name)
    return tuple(result)


def equipment_names(equipments):
    """Lowercased names of mounted consumables, skipping empty slots."""
    result = []
    for equipment in (equipments or ()):
        if not equipment:
            continue
        name = _name_of(equipment)
        if name:
            result.append(name)
    return tuple(result)


def crew_skill_names(crew):
    """One lowercased skill-name tuple per crew member.

    A member that cannot be read contributes an empty tuple, which clears
    Brothers in Arms exactly as the 0.8.2 law does for a missing crewman.
    """
    result = []
    for member in (crew or ()):
        if isinstance(member, tuple) and len(member) == 2:
            member = member[1]
        if member is None:
            result.append(())
            continue
        skills = getattr(member, 'skills', None)
        if skills is None:
            descriptor = getattr(member, 'descriptor', None)
            skills = getattr(descriptor, 'skills', None)
        names = []
        for skill in (skills or ()):
            name = _name_of(skill)
            if name:
                names.append(name)
        result.append(tuple(names))
    return tuple(result)


def _misc_factor(misc, name):
    """Read one descriptor factor; a missing or invalid entry is 1.0.

    ``VehicleDescriptor.__updateAttributes`` starts each of these factors at
    1.0 before the mounted devices fold themselves in, so 1.0 is #1513's own
    value for a descriptor that carries no such device.
    """
    try:
        value = float(misc.get(name, 1.0))
    except (AttributeError, TypeError, ValueError):
        return 1.0
    return value if value > 0.0 else 1.0


def _name_flags(descriptor, equipments=(), crew_skills=None):
    """Name-matched loadout flags carried by the effective-params wire row.

    ``crew_skills`` is the per-member skill-name sequence from
    ``crew_skill_names``; ``None`` means the crew is unknown, which never
    claims Brothers in Arms.  A fitted Bot supplies its own crew skills.
    """
    from gui.mods.offline_lan_0922 import bot_fittings
    fitting = bot_fittings.context(descriptor)
    if crew_skills is None and fitting is not None:
        crew_skills = fitting['crew_skills']
    devices = device_names(descriptor) if descriptor is not None else ()
    consumables = equipment_names(equipments)
    flags = {
        'has_rammer': any('rammer' in name for name in devices),
        'has_aim_drives': any('aimdrives' in name for name in devices),
        'has_ventilation': any('ventilation' in name for name in devices),
        'has_stabiliser': any('stabilizer' in name for name in devices),
        'has_rations': any(
            _matches(name, _RATION_MARKERS) for name in consumables),
        'has_big_kit': any(
            _matches(name, _BIG_REPAIR_KIT_MARKERS) for name in consumables),
        'has_brotherhood': bool(crew_skills),
        'has_snap_shot': False,
        'has_smooth_ride': False,
        'has_sixth_sense': False,
    }
    for names in (crew_skills or ()):
        if not any(_matches(name, _BROTHERHOOD_MARKERS) for name in names):
            flags['has_brotherhood'] = False
        if any(_matches(name, _SNAP_SHOT_MARKERS) for name in names):
            flags['has_snap_shot'] = True
        if any(_matches(name, _SMOOTH_RIDE_MARKERS) for name in names):
            flags['has_smooth_ride'] = True
        if any(_matches(name, _SIXTH_SENSE_MARKERS) for name in names):
            flags['has_sixth_sense'] = True
    return flags


def modifiers(descriptor=None, equipments=(), crew_skills=None, factors=None):
    """Return the passive modifier bundle for one vehicle loadout.

    ``factors`` is the dictionary ``attribute_factors`` built and is
    required: every crew and artefact contribution below comes from it,
    including the level a Bot skill tier trained the generated default crew
    to.  ``crew_skills`` only feeds the name-matched wire flags.
    """
    if not factors:
        raise ValueError('#1513 attribute factors are required')
    flags = _name_flags(descriptor, equipments, crew_skills)

    # #1513 folds the mounted devices into the descriptor, and the delux
    # variants differ from the plain ones (0.875 and 0.89), so read the value
    # rather than inferring one from the device name.
    # ``reload_factor``, ``aim_time_factor`` and ``dispersion_factor`` are the
    # COMPLETE multipliers on the gun's own descriptor values, crew included,
    # exactly like items.utils.getReloadTime and getGunAimingTime.
    misc = getattr(descriptor, 'miscAttrs', None) or {}
    crew_factor = _factor(factors, 'turret/rotationSpeed')
    crew_multiplier = 1.0 / max(crew_factor, 1e-6)
    gun_rotation_factor = _factor(factors, 'gun/rotationSpeed')
    reload_factor = (_misc_factor(misc, 'gunReloadTimeFactor') *
                     _factor(factors, 'gun/reloadTime'))
    aim_time_factor = (_misc_factor(misc, 'gunAimingTimeFactor') *
                       _factor(factors, 'gun/aimingTime'))
    try:
        dispersion_factor = float(factors['shotDispersion'][0])
    except (KeyError, IndexError, TypeError, ValueError):
        dispersion_factor = crew_multiplier
    repair_factor = _factor(factors, 'repairSpeed')
    vehicle_rotation_factor = _factor(factors, 'vehicle/rotationSpeed')
    radio_factor = _factor(factors, 'radio/distance')
    try:
        resistances = factors['chassis/terrainResistance']
        terrain_resistance_factors = (
            float(resistances[0]), float(resistances[1]),
            float(resistances[2]))
    except (KeyError, IndexError, TypeError, ValueError):
        terrain_resistance_factors = (1.0, 1.0, 1.0)
    move_factor = 1.0
    rotation_factor = 1.0
    turret_factor = 1.0
    if flags['has_stabiliser']:
        stabiliser = _misc_factor(misc, 'additiveShotDispersionFactor')
        move_factor *= stabiliser
        rotation_factor *= stabiliser
        turret_factor *= stabiliser
    directive_bloom = _factor(factors, 'additiveShotDispersionFactor')
    move_factor *= directive_bloom
    rotation_factor *= directive_bloom
    turret_factor *= directive_bloom
    turret_factor *= factors.get('offline/turretBloom', 1.0)
    move_factor *= factors.get('offline/moveBloom', 1.0)

    result = {
        'crew_multiplier': crew_multiplier,
        'crew_factor': crew_factor,
        'gun_rotation_factor': gun_rotation_factor,
        'reload_factor': reload_factor,
        'aim_time_factor': aim_time_factor,
        'dispersion_factor': dispersion_factor,
        'repair_factor': repair_factor,
        'vehicle_rotation_factor': vehicle_rotation_factor,
        'terrain_resistance_factors': terrain_resistance_factors,
        'radio_factor': radio_factor,
        'from_client_factors': True,
        'bloom_move_factor': move_factor,
        'bloom_rotation_factor': rotation_factor,
        'bloom_turret_factor': turret_factor,
    }
    result.update(flags)
    return result


# The two situational devices are absent from ``miscAttrs``: #1513 gives
# ``Stereoscope`` and ``CamouflageNet`` only ``updateVehicleAttrFactors``, which
# writes a caller-owned factors dict this port never builds.  Coated optics uses
# ``updateVehicleDescrAttrs`` instead, so it IS already folded into
# ``miscAttrs['circularVisionRadiusFactor']`` and must not be applied twice.
_BINOCULAR_MARKERS = ('stereoscope',)
_CAMOUFLAGE_NET_MARKERS = ('camouflagenet',)
_INTUITION_SKILL = 'loader_intuition'
# tankmen.xml loader_intuition: one independent chance per finished perk.
INTUITION_CHANCE = 0.17


def _number(value, default=0.0):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return float(default)
    return value


def _skill_flag(skill, name):
    """Read one required GUI skill flag, or ``None`` when unproved."""
    value = getattr(skill, name, _MISSING)
    if value is _MISSING:
        return None
    if callable(value):
        try:
            value = value()
        except Exception:
            return None
    if not isinstance(value, bool):
        return None
    return value


def project_skill_state(skill):
    """Project one mounted skill without inventing activation defaults.

    ``TankmanSkill.isActive`` owns proficiency/perk activation and
    ``TankmanSkill.isEnable`` owns eligibility for the member's current
    physical role.  A missing or malformed property cannot prove that the
    skill works in battle, so callers must treat ``None`` as fail-closed.
    """
    name = getattr(skill, 'name', _MISSING)
    level = getattr(skill, 'level', _MISSING)
    active = _skill_flag(skill, 'isActive')
    enabled = _skill_flag(skill, 'isEnable')
    if (name is _MISSING or level is _MISSING or active is None or
            enabled is None or not isinstance(name, _STRING_TYPES)):
        return None
    try:
        level = float(level)
    except (TypeError, ValueError, OverflowError):
        return None
    if math.isnan(level) or math.isinf(level) or not 0.0 <= level <= 100.0:
        return None
    name = str(name).lower()
    if not name:
        return None
    return {
        'name': name,
        'level': level,
        'active': active,
        'enabled': enabled,
    }


def finished_skill_count(crew, wanted):
    """Count mounted crewmen with one strictly proved completed perk."""
    wanted = str(wanted).lower()
    count = 0
    for member in (crew or ()):
        if isinstance(member, tuple) and len(member) == 2:
            member = member[1]
        if member is None:
            continue
        skills = getattr(member, 'skills', None)
        if skills is None:
            skills = getattr(
                getattr(member, 'descriptor', None), 'skills', None)
        for skill in (skills or ()):
            state = project_skill_state(skill)
            if (state is not None and state['name'] == wanted and
                    state['active'] and state['enabled'] and
                    state['level'] >= 100.0):
                count += 1
                break
    return count


def ramming_bonus(crew):
    """Return #1513 Controlled Impact's active 0.0--0.15 bonus.

    The pinned ``tankmen.xml`` stores 0.0015 per trained percentage point;
    the contemporaneous Wargaming Crew page documents the same progressive
    15 percent maximum.  Only the driver can own this named skill, so the
    highest mounted value is the vehicle value.
    """
    level = 0.0
    for member in (crew or ()):
        if isinstance(member, tuple) and len(member) == 2:
            member = member[1]
        if member is None:
            continue
        skills = getattr(member, 'skills', None)
        if skills is None:
            skills = getattr(
                getattr(member, 'descriptor', None), 'skills', None)
        for skill in (skills or ()):
            state = project_skill_state(skill)
            if (state is not None and
                    state['name'] == 'driver_rammingmaster' and
                    state['active'] and state['enabled']):
                level = max(level, state['level'])
    return min(100.0, level) * 0.0015


def intuition_chances(crew):
    """How many crewmen carry a finished ``loader_intuition`` perk.

    #1513 makes it a perk, so it only counts at full proficiency, and the skill
    text says two loaders stack.
    """
    return finished_skill_count(crew, _INTUITION_SKILL)


def spotting_profile(descriptor=None, factors=None):
    """Return the vision and concealment inputs our spotting law needs.

    With ``factors`` the vision and camouflage multipliers are the client's
    own ``circularVisionRadius`` and ``camouflage`` entries, so a mounted
    ventilation, a trained commander and a coated optic all arrive together.
    The still-only stereoscope is divided back out because the battle gates it
    on three stationary seconds while the garage panel shows it always.

    Without ``factors`` the bare descriptor rule applies: the crew vision and
    camouflage factors stay 1.0, so the view range is the descriptor's own
    ``circularVisionRadius`` and optics factor, and only the descriptor's
    camouflage-net bonus settles in the stationary aspect.
    """
    profile = {
        'binocular_factor': 1.0,
        'binocular_delay': 3.0,
        'camouflage_net_bonus': 0.0,
        'camouflage_net_delay': 3.0,
        'has_binoculars': False,
        'has_camouflage_net': False,
        'vision_factor': 1.0,
        'camouflage_factor': 1.0,
        'invisibility_moving': (0.0, 1.0),
        'invisibility_still': (0.0, 1.0),
        'from_client_factors': bool(factors),
    }
    if descriptor is not None:
        misc = getattr(descriptor, 'miscAttrs', None) or {}
        try:
            optics_factor = float(
                misc.get('circularVisionRadiusFactor', 1.0) or 1.0)
        except (AttributeError, TypeError, ValueError):
            optics_factor = 1.0
        for device in (getattr(descriptor, 'optionalDevices', None) or ()):
            if device is None:
                continue
            name = _name_of(device)
            if _matches(name, _BINOCULAR_MARKERS):
                factor = _number(
                    getattr(device, 'circularVisionRadiusFactor', 0.0))
                if factor > 0.0:
                    # #1513 divides the descriptor's optics factor out, so the
                    # binocular value replaces it instead of stacking.
                    profile['binocular_factor'] = max(
                        profile['binocular_factor'],
                        factor / max(optics_factor, 1e-6))
                profile['has_binoculars'] = True
                profile['binocular_delay'] = _number(
                    getattr(device, 'activateWhenStillSec', 3.0), 3.0)
            elif _matches(name, _CAMOUFLAGE_NET_MARKERS):
                profile['has_camouflage_net'] = True
                profile['camouflage_net_delay'] = _number(
                    getattr(device, 'activateWhenStillSec', 3.0), 3.0)
        if profile['has_camouflage_net']:
            deltas = getattr(
                getattr(descriptor, 'type', None), 'invisibilityDeltas',
                None) or {}
            try:
                profile['camouflage_net_bonus'] = max(
                    0.0, float(deltas.get('camouflageNetBonus', 0.0) or 0.0))
            except (AttributeError, TypeError, ValueError):
                profile['camouflage_net_bonus'] = 0.0

    if factors:
        binocular = profile['binocular_factor'] if profile[
            'has_binoculars'] else 1.0
        profile['vision_factor'] = (
            _factor(factors, 'circularVisionRadius') /
            max(binocular, 1e-6))
        profile['camouflage_factor'] = _factor(factors, 'camouflage')
        profile['invisibility_moving'] = invisibility_pair(factors, False)
        profile['invisibility_still'] = invisibility_pair(factors, True)
    else:
        profile['invisibility_still'] = (
            profile['camouflage_net_bonus'] if profile['has_camouflage_net']
            else 0.0, 1.0)
    return profile


_BARE_FACTOR_NOTICES = set()


def note_bare_factors(descriptor):
    """Say once per remote vehicle that the bare descriptor rule is in force.

    ``attribute_factors`` has already logged the failure itself.
    """
    vehicle_type = getattr(descriptor, 'type', None)
    name = str(getattr(vehicle_type, 'name', None) or
               getattr(descriptor, 'name', None) or '?')
    if name in _BARE_FACTOR_NOTICES:
        return False
    _BARE_FACTOR_NOTICES.add(name)
    sys.stdout.write(
        '[Offline LAN 0.9.22] remote vehicle %s has no #1513 attribute '
        'factors; using its bare descriptor factors (crew and equipment '
        '1.0)\n' % name)
    return True


def still_device_active(still_seconds, delay_seconds):
    """Whether a stationary-only device has finished its activation delay."""
    return _number(still_seconds, 0.0) >= max(0.0, _number(delay_seconds, 3.0))
