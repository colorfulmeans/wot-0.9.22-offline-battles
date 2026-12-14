"""BotRuntime's required resolvers, vehicle selector and probes for fixtures.

BattleRuntime passes ``_resolve_bot_fitted_descriptor`` and
``_resolve_player_descriptor``.  Both build #1513 descriptors through the
native item cache, which a pure-Python harness does not have.  These
resolvers do the same job for the descriptors a fixture already supplies by
vehicle name:

* the Bot resolver takes the same ``(vehicle, tier, crew level, overrides)``
  input, validates it against the shipped fitting plan, and registers the
  same immutable fitting envelope on the fixture descriptor.  The default-crew
  factors stand in for the native crew: a fixture scripts them either as a
  fixed ``factors`` set or by replacing ``loadout.attribute_factors``.  An
  unscripted chain answers None, so the fitting carries no factors and
  production rejects it when it first needs them; a fixture descriptor
  without a compact descriptor carries its vehicle name in that field;
* the player resolver returns the fixture descriptor for the row's vehicle.

BattleRuntime also passes ``_select_bot_vehicle``, which reads its own Bot
line-up: the server roster rows carry only id, team, slot and name.  The
fixture selector instead reads a ``vehicle`` a fixture roster row names.

Like BattleRuntime, BotRuntime fits only vehicles the shipped fitting data
lists, so a fixture Bot names a real #1513 vehicle.  ``CLASS_VEHICLES`` gives
one per tactical class for fixtures that only need that class.

The client modules are imported at call time, so a fixture that reloads the
client package between tests registers into the package BotRuntime uses.
This module stays Python 2.7 compatible for the native conformance tools.
"""

import base64
import math


CLASS_VEHICLES = {
    'lightTank': 'ussr:R11_MS-1',
    'mediumTank': 'ussr:R04_T-34',
    'heavyTank': 'ussr:R01_IS',
    'AT-SPG': 'ussr:R02_SU-85',
    'SPG': 'ussr:R16_SU-18',
}

# One real tier-8 vehicle per tactical class, for roster fixtures whose
# worker path reads every tier from the pinned #1513 table.
TIER8_VEHICLES = {
    'lightTank': 'ussr:R107_LTB',
    'mediumTank': 'ussr:R60_Object416',
    'heavyTank': 'ussr:R19_IS-3',
    'AT-SPG': 'ussr:R58_SU-101',
    'SPG': 'ussr:R27_SU-14',
}


def real_vehicles(class_tag, tier):
    """The pinned #1513 vehicles of one tactical class and tier, sorted."""
    from gui.mods.offline_lan_0922 import bot_fitting_data, credit_coefficients
    return sorted(
        name for name, tag in bot_fitting_data.CLASSES.items()
        if tag == class_tag and
        credit_coefficients.VEHICLE_TIERS.get(name) == tier)


def _empty_descriptor(unused_vehicle):
    return {}


def _compact_descr(descriptor, vehicle):
    maker = getattr(descriptor, 'makeCompactDescr', None)
    raw = maker() if callable(maker) else vehicle
    if not isinstance(raw, bytes):
        raw = raw.encode('ascii')
    return base64.b64encode(raw).decode('ascii')


def wire(vehicle, tier='veteran', crew_level=None, overrides=None,
         descriptor=None):
    """Return the canonical fitting envelope a worker manifest carries."""
    from gui.mods.offline_lan_0922 import bot_fittings
    overrides = overrides or {}
    plan = bot_fittings.plan(vehicle, tier, overrides)
    level = (bot_fittings.crew_level(tier) if crew_level is None
             else crew_level)
    raw_wire = dict(
        schema=1, vehicle=vehicle, tier=tier, crew_level=level,
        descriptor=_compact_descr(descriptor, vehicle),
        devices=plan['devices'], directive=plan['directive'],
        style=plan['style'])
    if overrides:
        raw_wire['overrides'] = overrides
    return bot_fittings.canonical(raw_wire)


def bot(descriptor_for=None, factors=None):
    """Return a fitted-Bot resolver over one fixture's descriptors.

    ``factors`` is the fixed default-crew factor set a fixture scripts for
    every fitted descriptor.  Without it the resolver asks
    ``loadout.attribute_factors``, which the fixture may have scripted.
    """
    descriptor_for = descriptor_for or _empty_descriptor

    def resolve(vehicle, tier, crew_level=None, overrides=None):
        from gui.mods.offline_lan_0922 import bot_fittings, loadout
        from gui.mods.offline_lan_0922 import siege_mechanics
        descriptor = descriptor_for(vehicle)
        envelope = wire(vehicle, tier, crew_level, overrides, descriptor)
        plan = bot_fittings.plan(vehicle, tier, overrides)
        registered = {}
        members = (descriptor,) + tuple(
            member for member in siege_mechanics.descriptor_pair(descriptor)
            if member is not None and member is not descriptor)
        for member in members:
            if factors is not None:
                values = dict(factors)
            else:
                values = loadout.attribute_factors(
                    member, crew=None, crew_level=envelope['crew_level'])
            if values is not None:
                registered[(id(member), (), False)] = values
                registered[(id(member), (), True)] = values
        bot_fittings.register(descriptor, dict(
            wire=envelope, crew=(), directives=(), skills=(), crew_skills=(),
            camouflages={}, outfits={}, native_style=plan['style'],
            crew_roster=(), factors=registered))
        return descriptor

    return resolve


def fitted(descriptor, vehicle=CLASS_VEHICLES['mediumTank'], tier='veteran',
           factors=None):
    """Register one fixture descriptor as a fitted Bot and return it."""
    return bot(lambda unused_vehicle: descriptor, factors)(vehicle, tier)


def device_pool_descriptor():
    """A fixture descriptor with #1513-shaped critical device pools."""
    import types
    health = {'maxHealth': 100, 'maxRegenHealth': 50}
    return types.SimpleNamespace(
        chassis={'maxHealth': 250, 'maxRegenHealth': 190,
                 'bulkHealthFactor': 3.0},
        engine=dict(health), hull={'ammoBayHealth': dict(health)},
        fuelTank=dict(health), radio=dict(health), gun=dict(health),
        turret={'turretRotatorHealth': dict(health),
                'surveyingDeviceHealth': dict(health)},
        miscAttrs={},
        type=types.SimpleNamespace(crewRoles=(('commander',), ('driver',))))


def present(battle, state, descriptor=None,
            vehicle=CLASS_VEHICLES['mediumTank'], tier='veteran',
            factors=None):
    """Give one presented Bot state the fitting its manifest carries.

    BattleRuntime resolves that fitting through its descriptor cache; the
    fixture descriptor is cached under the same key, so the production
    resolver returns it instead of building native items.
    """
    if descriptor is None:
        descriptor = device_pool_descriptor()
    fitted(descriptor, vehicle, tier, factors)
    envelope = wire(vehicle, tier, descriptor=descriptor)
    battle._descriptor_cache[(
        'bot_fitting', vehicle, tier, envelope['crew_level'], ())] = descriptor
    state.update(vehicle=vehicle, fitting=envelope)
    return envelope


def player(descriptor_for=None):
    """Return a mounted-player resolver over one fixture's descriptors."""
    descriptor_for = descriptor_for or _empty_descriptor

    def resolve(state):
        return descriptor_for(state.get('vehicle'))

    return resolve


def vehicles(default=CLASS_VEHICLES['lightTank']):
    """Return a Bot vehicle selector over fixture roster rows."""

    def select(raw):
        return raw.get('vehicle') or default

    return select


def _launch_origin(source, unused_descriptor, unused_shell_index,
                   unused_fire_seq, unused_yaw, unused_pitch,
                   unused_flight_time):
    def number(name):
        try:
            return float(source.get(name))
        except (TypeError, ValueError):
            return 0.0
    return number('x'), number('y') + 1.5, number('z')


def _aim_point(unused_state, target):
    """Aim 1 m above the target's pose; this world has no target model."""
    position = target.get('position')
    if isinstance(position, dict):
        point = [position.get(name, 0.0) for name in ('x', 'y', 'z')]
    elif position is not None:
        point = list(position[:3])
    else:
        point = [target.get(name, 0.0) for name in ('x', 'y', 'z')]
    return {'aim_position': (point[0], point[1] + 1.0, point[2]),
            'aim_token': None}


def layered_ground(ground, x, z, hint, maximum):
    """BattleRuntime's layered support column over ``ground``.

    A surface above ``maximum`` is not support.
    """
    height = ground(x, z, hint)
    if height is not None and maximum is not None and float(height) > maximum:
        height = None
    return {'height': height, 'x': x, 'z': z, 'hint_y': hint,
            'maximum_y': maximum, 'layers': []}


def suspension_ground(ground, x, z, minimum_y, maximum_y):
    """The ground ``ground`` gives inside one spring's legal travel, or None."""
    height = ground(x, z, maximum_y)
    if height is None or not minimum_y <= float(height) <= maximum_y:
        return None
    return float(height)


def local_sweep(runtime, bot_id, position, body_yaw, travel_yaw, distance,
                descriptor, step, now):
    """BattleRuntime's local sweep, composed of ``runtime``'s own resolvers.

    As BattleRuntime._probe_bot_local_motion does, a rotation proves its
    requested arc with the rotation resolver in chunks of at most 60
    degrees, and an aligned straight action proves its distance with the
    motion resolver at the Bot's signed drive speed; neither commits. This
    world has no arena boundary.
    """
    receipt = {'at': now, 'origin': tuple(position), 'body_yaw': body_yaw,
               'requested_yaw': travel_yaw, 'distance': distance,
               'commit_enabled': False, 'source': 'authoritative_body_sweep'}
    delta = (travel_yaw - body_yaw + math.pi) % (2.0 * math.pi) - math.pi
    if distance is not None and min(abs(delta), abs(abs(delta) - math.pi)) > .02:
        receipt.update(clear=None, proved=False, reason='local_sweep_not_aligned')
        return receipt
    params = runtime._physics_params_for(bot_id)
    dt = max(.001, float(step))
    if distance is None:
        cap = max(float(params['rotSpd']),
                  abs(runtime._turn_speeds.get(bot_id, 0.0)))
        chunks = max(1, int(math.ceil(abs(delta) / (math.pi / 3.0))))
        clear = True
        for index in range(chunks):
            first = body_yaw + delta * index / chunks
            last = body_yaw + delta * (index + 1) / chunks
            clear = runtime.rotation_resolver(
                bot_id, position, first, last, descriptor,
                max(dt, abs(last - first) / max(.001, cap)), now, cap,
                0.0, (0.0, 0.0), False)
            if clear is not True:
                break
        status = 'commit_required' if clear is None else 'clear' if clear else 'hard'
    else:
        sign = 1.0 if math.cos(delta) >= 0.0 else -1.0
        speed = sign * float(params['speedFwd' if sign > 0 else 'speedBwd'])
        dt = max(.001, float(distance) / max(.001, abs(speed)))
        status = runtime.motion_resolver(
            bot_id, position, body_yaw, speed, descriptor, dt, now, False)
        clear = (None if status == 'commit_required' else
                 status in ('clear', 'crushed', 'approach', 'soft'))
    receipt.update(status=status, clear=True if clear is None else bool(clear),
                   proved=clear is not None,
                   reason=('local_sweep_commit_required' if clear is None else
                           'local_sweep_clear' if clear else 'local_sweep_blocked'))
    return receipt


def navigation_graph(map_name):
    """The validated graph BattleRuntime installs for ``map_name``."""
    from gui.mods.offline_lan_0922 import prebaked_navigation
    return prebaked_navigation.load_graph(map_name)


def composed_probes(built):
    """The probes BattleRuntime composes from a runtime's own seams.

    ``built`` receives the BotRuntime once it exists. The layered and
    spring-travel ground are its physics ground and the local sweep uses its
    rotation and motion resolvers, including ones a test installs after
    construction.
    """
    return {
        'physics_ground_limit_probe': lambda x, z, hint, maximum: layered_ground(
            built[0]._physics_ground_probe, x, z, hint, maximum),
        'wreck_ground_probe': lambda x, z, minimum, maximum, *unused: (
            suspension_ground(built[0]._physics_ground_probe,
                              x, z, minimum, maximum)),
        'local_sweep_probe': lambda *args: local_sweep(built[0], *args),
    }


def _no_spawn(team, slot):
    raise ValueError(
        'this fixture world has no spawn for team %s slot %s' % (team, slot))


def probes():
    """Return BotRuntime's required probes as a world without obstacles.

    BattleRuntime passes the exact #1513 engine probes: the chassis
    direction, the static firing lane, allied hulls on a direct or an SPG
    shell path, the gun-pivot launch origin, the aim point, SPG aim samples,
    solutions and launches, the formation spawn, navigation and physics
    ground, height columns and surfaces, cover, world receipts, motion,
    rotation, turret and wreck sweeps, landing module contacts, water depth,
    ram armour, Bot equipment, turret hulls and the moving-hull destructible
    scan. This world has no obstacle, no allied hull, no water, no cover and
    no spawn: a shell leaves 1.5 m above the hull pose and aims 1 m above the
    target's pose, an SPG finds no sample, solution or launch, the ground is
    at y = 0 with no surveyed column, no exact receipt is available, every
    motion, rotation, turret and wreck sweep is clear, a landing strikes no
    module, a ram finds no armour plate and a Bot carries no equipment;
    composed_probes adds the probes BattleRuntime composes from these.
    Control runs at the 30 Hz these fixtures were written for, on a clock
    that never passes the callback deadline; the hidden worker controls at
    10 Hz. A test that needs another answer passes its own probe.
    """
    return {
        'direction_probe': lambda *unused: True,
        'firing_lane_probe': lambda *unused: True,
        'friendly_lane_probe': lambda *unused: True,
        'direct_launch_origin_probe': _launch_origin,
        'artillery_friendly_lane_probe': lambda *unused: True,
        'direct_aim_point_probe': _aim_point,
        'artillery_aim_samples_probe': lambda *unused: (),
        'ballistic_solution_probe': lambda *unused: None,
        'artillery_launch_cancel': lambda unused_source: None,
        'artillery_status_probe': lambda *unused: {},
        'spawn_resolver': _no_spawn,
        'ground_probe': lambda *unused: 0.0,
        'water_depth_probe': lambda unused_position: -1.0,
        'ram_contact_probe': lambda *unused: None,
        'bot_equipment_resolver': lambda unused_skill: (),
        'turret_hulls_provider': lambda: (),
        'artillery_launch_probe': lambda *unused: None,
        'cover_probe': lambda *unused: (),
        'world_receipt_probe': lambda *unused: None,
        'rotation_resolver': lambda *unused: True,
        'navigation_height_columns': lambda *unused: {'status': 'unavailable'},
        'navigation_surface_probe': lambda *unused: {'status': 'unavailable'},
        'destructible_body_scan': lambda *unused: None,
        'control_seconds': 1.0 / 30.0,
        'physics_ground_probe': lambda *unused: 0.0,
        'motion_resolver': lambda *unused, **unused_keywords: 'clear',
        'turret_motion_probe': lambda *unused: True,
        'wreck_rotation_probe': lambda *unused, **unused_keywords: True,
        'impact_contacts_resolver': lambda *unused: [],
        'control_clock': lambda: 0.0,
    }


# A fixture hull body (half width, half length, lower y, upper y), the size
# the former production default gave every vehicle without a descriptor.
SHAPE = (1.5, 3.5, -0.8, 2.0)


def physics(**values):
    """Return a #1513 VehicleDescriptor.physics row for a fixture descriptor.

    The exact client fills these keys for every vehicle
    (VehicleDescriptor.__updateAttributes). The values are the ones the
    former production defaults supplied; a fixture overrides what its test
    is about.
    """
    row = {
        'weight': 5730.0,
        'enginePower': 45.0 * 735.49875,
        'specificFriction': 0.6867,
        'minPlaneNormalY': math.cos(math.radians(25.0)),
        'trackCenterOffset': 1.5,
        'rotationIsAroundCenter': True,
        'speedLimits': (32.0 / 3.6, 12.0 / 3.6),
        'brakeForce': 0.0,
        'terrainResistance': (1.1, 1.4, 2.6),
        'rollingFrictionFactors': [1.0, 1.0, 1.0],
    }
    row.update(values)
    return row


class _Component(object):
    def __init__(self, **values):
        self.__dict__.update(values)


def drive_params(**values):
    """Return the drive parameters production derives for a fixture vehicle.

    The vehicle's descriptor carries physics() and a chassis turning at
    38 degrees per second about its centre; ``values`` replaces derived
    fields.
    """
    from gui.mods.offline_lan_0922 import vehicle_physics
    params = vehicle_physics.derive_params(_Component(
        physics=physics(), chassis=_Component(
            rotationSpeed=math.radians(38.0), rotationIsAroundCenter=True)))
    params.update(values)
    return params


def resolvers(descriptor_for=None, factors=None):
    """Return BotRuntime's required fixture arguments as keywords."""
    return {
        'bot_descriptor_resolver': bot(descriptor_for, factors),
        'player_descriptor_resolver': player(descriptor_for),
        'vehicle_selector': vehicles(),
    }


def install(runtime, descriptor_for):
    """Point an existing BotRuntime's two resolvers at other fixture data."""
    runtime.bot_descriptor_resolver = bot(descriptor_for)
    runtime.player_descriptor_resolver = player(descriptor_for)
