# -*- coding: utf-8 -*-
"""Era-accurate (WoT 0.8.2) module/device damage + repair model.

Pure data + math: NO BigWorld imports, so it is desktop-testable (run this file
directly under Python 2 or 3 to execute the self-test at the bottom). All the
BigWorld/UI/sound side effects stay in offline_battle.py; this module only decides
*which* device is hit, *how much* HP it loses, and *how fast* it repairs.

Almost every constant here is EXACT, read from the running client's own data:
  * device HP pools live on the vehicle type descriptor
      engine        -> td.engine['maxHealth'] / ['maxRegenHealth']
      ammo rack     -> td.hull['ammoBayHealth'][...]
      fuel tank     -> td.fuelTank[...]
      radio         -> td.radio[...]
      tracks        -> td.chassis[...]        (one pool, either track)
      gun           -> td.gun[...]
      turret ring   -> td.turret['turretRotatorHealth'][...]
      optics        -> td.turret['surveyingDeviceHealth'][...]
  * per-material saving throw (chance the device is actually critted when the
    shell ray enters its hitbox) is on the MaterialInfo object the collision
    already returns: h_mat.chanceToHitByProjectile / .chanceToHitByExplosion
  * shell module-damage = shell['damage'][1] ("devices"), rolled +/-25%
  * equipment/crew health & repair-speed multipliers are pre-applied into
    td.miscAttrs (repairSpeedFactor, ammoBayHealthFactor, engineHealthFactor,
    fuelTankHealthFactor, chassisHealthFactor)

The ONLY reconstructed (server-only in 2012, never shipped in the client)
numbers are the ones flagged RECONSTRUCTED below: the base auto-repair rate
and the critical/orange threshold. Keep them here, documented, so they are the
single place to tune against era footage.
"""

import random

# --- EXACT (from res/scripts/item_defs/vehicles/common/vehicle.xml) ---------
DAMAGE_RANDOMIZATION = 0.25          # shell devices-damage +/-25% (shell descr)
MIN_FIRE_STARTING_DAMAGE = 21        # miscParams/minFireStartingDamage

# --- RECONSTRUCTED (server-only in 2012; tune against era gameplay) ----------
# Fraction of max HP at or below which a functional module shows as
# 'critical' (orange).  This is a damage-state threshold; maxRegenHealth is a
# separate auto-repair destination and must not decide the first yellow state.
CRITICAL_HP_FRACTION = 0.5
# Seconds to auto-repair a destroyed module back to functional with the default
# crew this port gives every vehicle: 100% major qualification, no Repair
# *secondary* skill, no toolbox, no large kit, i.e. the number a player reads on
# the damage panel of a stock crew.  Tracks are quicker.  The Repair skill,
# toolbox and large repair kit divide it (see repair_seconds).
#
# #1513 cannot prove these: `readDeviceHealthParams` reads `healthRegenPerSec`
# and `hysteresisHealth` only under `not IS_CLIENT and not IS_BOT`, so the
# shipped descriptors carry no repair rate at all, and Avatar only *receives*
# the remaining seconds with VEHICLE_MISC_STATUS.DESTROYED_DEVICE_IS_REPAIRING.
# Wargaming never published the base times either, so the track value is the
# offline reference this project settled on and the module value keeps
# this port's own 1.8x module/track ratio, no retail figure being retrievable.
#
# Retail derives time from per-device `healthRegenPerSec`. These are instead
# four-person work references; repair_workforce documents the authorized count
# calibration. They are not a recovered per-vehicle regeneration table.
#
# The crew part of the law is EXACT: repair_seconds divides by the client's own
# 'repairSpeed' factor (CREW_FACTOR_BASE + CREW_FACTOR_SLOPE * efficiency below)
# normalized to the untrained crew these constants describe.
BASE_TRACK_REPAIR_SECONDS = 12.0
BASE_MODULE_REPAIR_SECONDS = 21.6
# The fuel tank is the one device with no repair bar: it is not patched up over
# time, it simply stops being the thing that is burning. When the fire ends it
# comes back at its regen cap, i.e. red -> orange in one step.
NO_REPAIR_PROGRESS_DEVICES = frozenset(['fuelTankHealth'])

# Device extra-name -> (descriptor attr, sub-key or None, miscAttrs health-factor key or None)
_DEVICE_HP_SPEC = {
    'engineHealth':          ('engine', None, 'engineHealthFactor'),
    'ammoBayHealth':         ('hull', 'ammoBayHealth', 'ammoBayHealthFactor'),
    'fuelTankHealth':        ('fuelTank', None, 'fuelTankHealthFactor'),
    'radioHealth':           ('radio', None, None),
    'leftTrackHealth':       ('chassis', None, 'chassisHealthFactor'),
    'rightTrackHealth':      ('chassis', None, 'chassisHealthFactor'),
    'gunHealth':             ('gun', None, None),
    'turretRotatorHealth':   ('turret', 'turretRotatorHealth', None),
    'surveyingDeviceHealth': ('turret', 'surveyingDeviceHealth', None),
}

# --- Crew injuries -----------------------------------------------------------
# Crew "device" materials (vehicle.xml): crit-only, one successful saving throw
# knocks the crewman out (binary; med kit revives). The saving throw is the
# live material's chanceToHitByProjectile / chanceToHitByExplosion.
CREW_HEALTH_NAMES = frozenset([
    'commanderHealth', 'driverHealth', 'gunner1Health', 'gunner2Health',
    'loader1Health', 'loader2Health', 'radioman1Health', 'radioman2Health',
])


def crew_role_base(ui_name):
    """'gunner1' -> 'gunner'; 'commander' -> 'commander'. Strips a trailing index."""
    return ui_name.rstrip('0123456789')


def crew_impaired_roles(ko_names):
    """Set of base roles that have a knocked-out member (from role-instance names
    like 'gunner1', 'commander')."""
    roles = set()
    for n in ko_names:
        roles.add(crew_role_base(str(n)))
    return roles


# #1513 VehicleDescrCrew._processSkills: factor = 0.57 + 0.43 * efficiency, and
# efficiency is the role's average level over its slots divided by 100.  A dead
# crewman contributes nothing to the sum but still counts as a slot.
CREW_FACTOR_BASE = 0.57
CREW_FACTOR_SLOPE = 0.43
# _calcLeverIncreaseForNonCommander adds commanderLevel/COMMANDER_ADDITION_RATIO
# to every other role, so a live 100% commander lifts them to 110.
COMMANDER_ADDITION_RATIO = 10.0


def crew_role_factor(level_share, commander_alive=True):
    """#1513's role factor for a share of a role's slots still crewed.

    ``level_share`` is the surviving fraction of the role's slots.  A 100% crew
    is the reference, so each surviving slot carries level 100 plus the live
    commander's own 100/10 contribution, and a dead slot carries nothing.
    """
    per_slot = 100.0
    if commander_alive:
        per_slot += 100.0 / COMMANDER_ADDITION_RATIO
    level = per_slot * max(0.0, min(1.0, float(level_share)))
    return CREW_FACTOR_BASE + CREW_FACTOR_SLOPE * (level / 100.0)


# A fit 100% crew, and one whose single-man role is out, on the same curve.
CREW_FACTOR_FIT = crew_role_factor(1.0, True)
CREW_FACTOR_ROLE_OUT = crew_role_factor(0.0, True)
CREW_FACTOR_COMMANDER_OUT = crew_role_factor(1.0, False)
# A slower time divides by the factor; a speed multiplies by it.
CREW_KO_TIME_FACTOR = CREW_FACTOR_FIT / CREW_FACTOR_ROLE_OUT
CREW_KO_SPEED_FACTOR = CREW_FACTOR_ROLE_OUT / CREW_FACTOR_FIT
CREW_KO_COMMANDER_TIME_MALUS = CREW_FACTOR_FIT / CREW_FACTOR_COMMANDER_OUT
CREW_KO_COMMANDER_SPEED_MALUS = CREW_FACTOR_COMMANDER_OUT / CREW_FACTOR_FIT
# The driver's #1513 factor multiplies terrain resistance; this port applies it
# to the throttle instead, which is the mobility knob the battle owns.
CREW_KO_MOBILITY_FACTOR = CREW_KO_SPEED_FACTOR
CREW_KO_VISION_FACTOR = CREW_KO_SPEED_FACTOR


def crew_stat_factor(ko_names, stat):
    """Multiplier for one stat given the knocked-out crew.

    ``stat`` is one of 'reload', 'aim_time', 'dispersion', 'turret_speed',
    'mobility', 'vision', 'signal'.  A value above 1.0 lengthens a time; a
    value below 1.0 slows a speed or shrinks a range.
    """
    roles = crew_impaired_roles(ko_names)
    commander_out = 'commander' in roles
    f = 1.0
    if stat == 'reload':
        if 'loader' in roles:
            f *= CREW_KO_TIME_FACTOR
        if commander_out:
            f *= CREW_KO_COMMANDER_TIME_MALUS
    elif stat in ('dispersion', 'aim_time'):
        if 'gunner' in roles:
            f *= CREW_KO_TIME_FACTOR
        if commander_out:
            f *= CREW_KO_COMMANDER_TIME_MALUS
    elif stat == 'turret_speed':
        if 'gunner' in roles:
            f *= CREW_KO_SPEED_FACTOR
        if commander_out:
            f *= CREW_KO_COMMANDER_SPEED_MALUS
    elif stat == 'mobility':
        if 'driver' in roles:
            f *= CREW_KO_MOBILITY_FACTOR
        if commander_out:
            f *= CREW_KO_COMMANDER_SPEED_MALUS
    elif stat == 'vision':
        if commander_out:
            f *= CREW_KO_VISION_FACTOR
        if 'radioman' in roles:
            f *= CREW_KO_VISION_FACTOR
    elif stat == 'signal':
        if 'radioman' in roles:
            f *= CREW_KO_SPEED_FACTOR
        if commander_out:
            f *= CREW_KO_COMMANDER_SPEED_MALUS
    return f


# --- Damaged-module penalties -------------------------------------------------
# RECONSTRUCTED. The client never computed these: avatar.py only gates input on
# __cantMoveCriticals (engine/leftTrack/rightTrack/vehicle/crew destroyed) and
# __cantShootCriticals (gun/vehicle/crew destroyed); every degradation was
# server side.  Yellow tracks are intentionally absent below: #1513 only hard
# gates a destroyed track, while the documented damaged-module penalties cover
# engine/ammo/turret/radio/crew rather than reducing track traverse.
DAMAGED_MODULE_EFFICIENCY = 0.5
# For the two modules whose destruction is not already a hard gate (optics and
# radio keep working, just badly), destruction is worse than damage but not zero.
DESTROYED_MODULE_EFFICIENCY = 0.25

# stat -> (device names, damaged factor, destroyed factor)
# A destroyed factor of None means destruction is hard-gated at the call site
# (cannot fire / cannot move), so no multiplier applies.
_MODULE_STAT_SPEC = {
    'reload': (('ammoBayHealth',), 1.0 / DAMAGED_MODULE_EFFICIENCY, None),
    'dispersion': (('gunHealth',), 1.0 / DAMAGED_MODULE_EFFICIENCY, None),
    'aim_time': (('gunHealth',), 1.0 / DAMAGED_MODULE_EFFICIENCY, None),
    'turret_speed': (('turretRotatorHealth',), DAMAGED_MODULE_EFFICIENCY, 0.0),
    'mobility': (('engineHealth',), DAMAGED_MODULE_EFFICIENCY, 0.0),
    'vision': (('surveyingDeviceHealth',), DAMAGED_MODULE_EFFICIENCY, DESTROYED_MODULE_EFFICIENCY),
    'signal': (('radioHealth',), DAMAGED_MODULE_EFFICIENCY, DESTROYED_MODULE_EFFICIENCY),
}


# Floor for the combined view-range malus. Crew and module maluses multiply, so
# a knocked-out commander and radioman on top of a shot-out optic used to reach
# 0.75*0.75*0.25 = 0.14 - a 400 m tank left seeing 56 m, which reads as "enemies
# are invisible again" rather than as a module effect. Retail never blinds you:
# the observation device costs view range, it does not switch vision off.
MIN_VISION_FACTOR = 0.5


def clamp_vision_factor(factor):
    """Combined crew x module vision malus, floored so it can degrade sight but
    never take it away."""
    try:
        value = float(factor)
    except (TypeError, ValueError):
        return 1.0
    if value < MIN_VISION_FACTOR:
        return MIN_VISION_FACTOR
    if value > 1.0:
        return 1.0
    return value


def module_stat_factor(devices_hp, destroyed, td, stat, critical=None,
                       damaged_optics_recon_ratio=1.0):
    """Multiplier for a stat from MODULE state, the counterpart of
    crew_stat_factor. >1 worsens time-like stats (reload, dispersion, aim_time);
    <1 worsens capability-like stats (mobility, turret_speed, vision, signal).
    1.0 when the relevant module is untouched."""
    spec = _MODULE_STAT_SPEC.get(stat)
    if spec is None:
        return 1.0
    names, dmg_f, dead_f = spec
    dead = destroyed or ()
    yellow = critical or ()
    hp_map = devices_hp or {}
    f = 1.0
    for n in names:
        if n in dead:
            if dead_f is not None:
                f *= dead_f
                if stat == 'vision' and n == 'surveyingDeviceHealth':
                    f *= float(damaged_optics_recon_ratio)
            continue
        hp = hp_map.get(n)
        if hp is None:
            continue
        if (n in yellow or
                device_state(hp, device_max_hp(td, n)) == 'critical'):
            f *= dmg_f
    return f


def _descriptor_value(value, name, default=None):
    """Read a copied 0.8.2 mapping or a native #1513 descriptor object.

    #1513 item components inherit a legacy ``get`` method which deliberately
    raises ``AssertionError('Operation is not allowed')``.  Type-dispatch here
    is therefore part of the version adapter; duck-typing ``get`` is invalid.
    """
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _misc_factor(td, key):
    if not key:
        return 1.0
    attrs = getattr(td, 'miscAttrs', None)
    if attrs is None:
        return 1.0
    factor = float(_descriptor_value(attrs, key, 1.0))
    if key == 'ammoBayHealthFactor':
        from gui.mods.offline_lan_0922 import bot_fittings
        if bot_fittings.context(td) is not None:
            factor *= bot_fittings.native_factors(td).get('offline/ammoBayHealth', 1.0)
    return factor


def _raw_hp(td, name):
    """Return (maxHealth, maxRegenHealth, factor_key) straight from the descriptor,
    or (None, None, None) if this device has no HP pool on this tank."""
    spec = _DEVICE_HP_SPEC.get(name)
    if spec is None or td is None:
        return (None, None, None)
    attr, sub, factor_key = spec
    comp = getattr(td, attr, None)
    if comp is None:
        return (None, None, None)
    if sub is not None:
        comp = _descriptor_value(comp, sub)
        if comp is None:
            return (None, None, None)
    mh = _descriptor_value(comp, 'maxHealth')
    mrh = _descriptor_value(comp, 'maxRegenHealth', 0)
    return (mh, mrh, factor_key)


def device_max_hp(td, name):
    """Real per-tank max HP for a device, scaled by any installed optional-device
    health factor (wet ammo rack 1.5, cyclone filter 1.5, ...). None if N/A."""
    pools = getattr(td, '_offline_critical_device_pools', None)
    if pools is not None:
        row = pools.get(name)
        return None if row is None else row[0]
    mh, _mrh, fk = _raw_hp(td, name)
    if mh is None:
        return None
    return int(round(mh * _misc_factor(td, fk)))


def device_regen_hp(td, name):
    """The HP level crew auto-repair restores a destroyed module to (~50%)."""
    pools = getattr(td, '_offline_critical_device_pools', None)
    if pools is not None:
        row = pools.get(name)
        return None if row is None else row[1]
    mh, mrh, fk = _raw_hp(td, name)
    if mh is None:
        return None
    if not mrh:
        mrh = int(mh * CRITICAL_HP_FRACTION)
    return int(round(mrh * _misc_factor(td, fk)))


def shell_damage_base(shell, index=1):
    """Un-rolled shell damage for one channel of the exact ``(armor, devices)``
    tuple: index 0 is armour damage, index 1 is devices damage. Tolerates a flat
    legacy 'deviceDamage' on the devices channel. None if unknown.

    A live material's ``damageKind`` selects the channel, so this helper must
    stay index-driven; it must not assume every module reads devices damage."""
    damage = _descriptor_value(shell, 'damage')
    dmg = None
    if damage is not None:
        try:
            dmg = damage[index]
        except (TypeError, IndexError, KeyError):
            dmg = None
    if dmg is None and index == 1:
        legacy = _descriptor_value(shell, 'deviceDamage')
        if isinstance(legacy, (tuple, list)):
            dmg = legacy[0] if legacy else None
        elif legacy is not None:
            dmg = legacy
    return dmg


def module_damage_roll(shell, index=1):
    """One channel of a shell's damage, rolled +/-25%. None if unknown."""
    dmg = shell_damage_base(shell, index)
    if dmg is None:
        return None
    if index == 0:
        # Track materials may explicitly select the armour-damage channel.
        # Keep its distribution identical to vehicle HP damage. Public RNG
        # descriptions do not establish the separate devices-channel law.
        from gui.mods.offline_lan_0922 import combat_rules
        return combat_rules.sample_shell_value(dmg)
    lo = dmg * (1.0 - DAMAGE_RANDOMIZATION)
    hi = dmg * (1.0 + DAMAGE_RANDOMIZATION)
    return random.uniform(lo, hi)


def saving_throw(h_mat, by_explosion=False):
    """Chance the device is actually critted when the shell enters its hitbox.

    The value is the live material's chanceToHitByExplosion for HE splash and
    chanceToHitByProjectile otherwise. None means the material carries no
    usable chance; the caller then makes no critical roll for that device."""
    attr = 'chanceToHitByExplosion' if by_explosion else 'chanceToHitByProjectile'
    val = getattr(h_mat, attr, None) if h_mat is not None else None
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def crew_repair_speed(repair_skill_pct):
    """#1513's factors['repairSpeed'] for an average Repair *secondary* skill.

    VehicleDescrCrew._processSkills builds it as 0.57 + 0.43 * efficiency, so a
    crew that has not trained Repair is 0.57 and a fully trained one is 1.0.
    """
    s = repair_skill_pct
    if s < 0.0:
        s = 0.0
    elif s > 100.0:
        s = 100.0
    return CREW_FACTOR_BASE + CREW_FACTOR_SLOPE * (s / 100.0)


def crew_repair_factor(repair_skill_pct):
    """Repair-speed multiplier from the crew's average Repair *secondary* skill.
    0% Repair -> 1.0 (base time); 100% Repair -> 1/0.57 (~1.75x)."""
    return crew_repair_speed(repair_skill_pct) / CREW_FACTOR_BASE


def repair_workforce(td, crew_ko=()):
    """Explicit offline person-work calibration; native skills stay separate.

    Four conscious physical members reproduce the previous 12/21.6 s bases.
    Combined qualifications never create extra workers. The native repair
    factor already averages skill percentages over the full physical crew.
    """
    from gui.mods.offline_lan_0922.crew_injuries import physical_roster
    roles = getattr(getattr(td, 'type', None), 'crewRoles', None)
    if not roles:
        return 4, 4
    roster = physical_roster(roles)
    return len(roster), sum(name not in crew_ko for name in roster)


def repair_seconds(name, td, repair_skill_pct=0.0, repair_factor=None, crew_ko=()):
    """Seconds to auto-repair the named device from destroyed to functional,
    combining the reconstructed base (at 0% Repair skill) with the multipliers:
      crew Repair skill  (factors['repairSpeed'] = 0.57 + 0.43*efficiency)
      toolbox            (td.miscAttrs['repairSpeedFactor'], 1.25 when mounted)
    A ``repair_factor`` from the client's own factor dictionary replaces the
    percentage.  Both forms are normalized by CREW_FACTOR_BASE, so the base
    above is exactly the time a crew without the Repair skill takes and a fully
    trained one divides it by 1/0.57.

    An unused large repair kit belongs in ``repair_factor``: #1513 gives
    Repairkit no updateVehicleAttrFactors hook, so its bonusValue never reaches
    a mounted factor and the caller folds it in from the live consumable
    ledger, which is also what makes the bonus stop once the kit is spent."""
    base = BASE_TRACK_REPAIR_SECONDS if 'track' in name.lower() else BASE_MODULE_REPAIR_SECONDS
    unused_total, active = repair_workforce(td, crew_ko)
    if active == 0:
        return float('inf')
    base *= 4.0 / active
    if repair_factor is None:
        factor = crew_repair_factor(repair_skill_pct)
    else:
        factor = max(0.0, float(repair_factor)) / CREW_FACTOR_BASE
    factor *= _misc_factor(td, 'repairSpeedFactor')
    if factor <= 0.0:
        factor = 1.0
    return base / factor


def damaged_hp(current_hp, hp_loss, destroyed=False):
    """Apply a successful module hit, restarting an unfinished repair.

    While red, the accumulated HP represents repair progress, not a restored
    functional device. A new positive module hit discards that progress. A
    failed saving throw, hull-only hit or zero loss cannot restart anything.
    """
    hp_loss = max(0.0, float(hp_loss))
    if destroyed and hp_loss > 0.0:
        return 0.0
    return max(0.0, float(current_hp) - hp_loss)


def repair_step_hp(current_hp, name, td, dt, repair_skill_pct=0.0,
                   repair_factor=None, crew_ko=()):
    """Advance a device's HP one tick toward its regen cap (~50%). Returns the new
    HP (unchanged if already at/above the cap). Repair kits set HP directly and
    should not go through here."""
    cap = device_regen_hp(td, name)
    if cap is None or current_hp >= cap:
        return current_hp
    secs = repair_seconds(name, td, repair_skill_pct, repair_factor, crew_ko)
    rate = cap / max(0.1, secs)          # HP per second
    new_hp = current_hp + rate * dt
    if new_hp > cap:
        new_hp = cap
    return new_hp


def report_repair_step(owner, name, td, previous_hp, current_hp, dt,
                       repair_factor, crew_ko=()):
    """Record real consumer start/completion boundaries, not an installed item."""
    from .native_input_diagnostics import detailed_enabled, validation_event
    if not detailed_enabled() or current_hp <= previous_hp:
        return
    cap = device_regen_hp(td, name)
    if cap is None or previous_hp > 0.0 and current_hp < cap:
        return
    total, active = repair_workforce(td, crew_ko)
    validation_event('repair_consumer', actor=getattr(owner, 'actor_kind', 'player'),
        actor_id=getattr(owner, 'player_id', getattr(owner, 'id', None)),
        module=name, phase='complete' if current_hp >= cap else 'start',
        previous_hp=previous_hp, current_hp=current_hp, regen_hp=cap,
        dt=dt, total_crew=total, active_crew=active,
        native_repair_factor=repair_factor,
        calculated_seconds=repair_seconds(name, td, repair_factor=repair_factor, crew_ko=crew_ko),
        calibration='offline_four_person_work_reference',
        reference_seconds=BASE_TRACK_REPAIR_SECONDS if 'track' in name.lower() else BASE_MODULE_REPAIR_SECONDS,
        unresolved='per_module_native_regeneration_rate_and_hysteresis')


def device_state(current_hp, max_hp):
    """UI/gameplay state from HP: 'destroyed' (0), 'critical' (orange, functional),
    or 'normal' (undamaged).

    A successful module hit above 50% remaining HP is hidden damage: it still
    consumes module HP, but does not turn the icon yellow or apply a damaged
    module penalty.  Auto-repair is the exceptional transition and is tracked
    explicitly by critical_damage, because some #1513 maxRegenHealth values are
    above this threshold.
    """
    if current_hp <= 0:
        return 'destroyed'
    if (max_hp and float(current_hp) <=
            float(max_hp) * CRITICAL_HP_FRACTION):
        return 'critical'
    return 'normal'
