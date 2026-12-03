"""BotRuntime's required resolvers and vehicle selector for pure-Python fixtures.

BattleRuntime passes ``_resolve_bot_fitted_descriptor`` and
``_resolve_player_descriptor``.  Both build #1513 descriptors through the
native item cache, which a pure-Python harness does not have.  These
resolvers do the same job for the descriptors a fixture already supplies by
vehicle name:

* the Bot resolver takes the same ``(vehicle, tier, crew level, overrides)``
  input, validates it against the shipped fitting plan, and registers the
  same immutable fitting envelope on the fixture descriptor.  The fixture's
  own default-crew factors (``loadout.attribute_factors``) stand in for the
  native crew; a harness without that factor chain reads the shared
  ``effective_params_fixture`` default-crew set; a fixture descriptor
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


CLASS_VEHICLES = {
    'lightTank': 'ussr:R11_MS-1',
    'mediumTank': 'ussr:R04_T-34',
    'heavyTank': 'ussr:R01_IS',
    'AT-SPG': 'ussr:R02_SU-85',
    'SPG': 'ussr:R16_SU-18',
}


def _empty_descriptor(unused_vehicle):
    return {}


def _compact_descr(descriptor, vehicle):
    maker = getattr(descriptor, 'makeCompactDescr', None)
    raw = maker() if callable(maker) else vehicle
    if not isinstance(raw, bytes):
        raw = raw.encode('ascii')
    return base64.b64encode(raw).decode('ascii')


def _fixture_factors(descriptor, crew_level):
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.append(here)
    import effective_params_fixture
    return effective_params_fixture.bot_default_crew_factors(
        descriptor, crew_level=crew_level)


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


def bot(descriptor_for=None):
    """Return a fitted-Bot resolver over one fixture's descriptors."""
    descriptor_for = descriptor_for or _empty_descriptor

    def resolve(vehicle, tier, crew_level=None, overrides=None):
        from gui.mods.offline_lan_0922 import bot_fittings, loadout
        from gui.mods.offline_lan_0922 import siege_mechanics
        descriptor = descriptor_for(vehicle)
        envelope = wire(vehicle, tier, crew_level, overrides, descriptor)
        plan = bot_fittings.plan(vehicle, tier, overrides)
        factors = {}
        members = (descriptor,) + tuple(
            member for member in siege_mechanics.descriptor_pair(descriptor)
            if member is not None and member is not descriptor)
        for member in members:
            values = loadout.attribute_factors(
                member, crew=None, crew_level=envelope['crew_level'])
            if values is None:
                values = _fixture_factors(member, envelope['crew_level'])
            factors[(id(member), (), False)] = values
            factors[(id(member), (), True)] = values
        bot_fittings.register(descriptor, dict(
            wire=envelope, crew=(), directives=(), skills=(), crew_skills=(),
            camouflages={}, outfits={}, native_style=plan['style'],
            crew_roster=(), factors=factors))
        return descriptor

    return resolve


def fitted(descriptor, vehicle=CLASS_VEHICLES['mediumTank'], tier='veteran'):
    """Register one fixture descriptor as a fitted Bot and return it."""
    return bot(lambda unused_vehicle: descriptor)(vehicle, tier)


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
            vehicle=CLASS_VEHICLES['mediumTank'], tier='veteran'):
    """Give one presented Bot state the fitting its manifest carries.

    BattleRuntime resolves that fitting through its descriptor cache; the
    fixture descriptor is cached under the same key, so the production
    resolver returns it instead of building native items.
    """
    if descriptor is None:
        descriptor = device_pool_descriptor()
    fitted(descriptor, vehicle, tier)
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


def resolvers(descriptor_for=None):
    """Return BotRuntime's required fixture arguments as keywords."""
    return {
        'bot_descriptor_resolver': bot(descriptor_for),
        'player_descriptor_resolver': player(descriptor_for),
        'vehicle_selector': vehicles(),
    }


def install(runtime, descriptor_for):
    """Point an existing BotRuntime's two resolvers at other fixture data."""
    runtime.bot_descriptor_resolver = bot(descriptor_for)
    runtime.player_descriptor_resolver = player(descriptor_for)
