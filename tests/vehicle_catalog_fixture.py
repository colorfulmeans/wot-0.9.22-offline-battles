"""The eligible-vehicle catalogue a visible client publishes after welcome.

A battle start needs the host's catalogue. These rows give every Bot class
one fittable vehicle; tiers come from the pinned static table.
"""

HUMAN_VEHICLE = 'ussr:R11_MS-1'


def rows(vehicles=(HUMAN_VEHICLE,)):
    from gui.mods.offline_lan_0922.bot_fitting_data import CLASSES
    chosen = dict((tag, min(name for name in CLASSES if CLASSES[name] == tag))
                  for tag in set(CLASSES.values()))
    result = [dict(name=name, tags=[tag])
              for tag, name in sorted(chosen.items())]
    result.extend(dict(name=name, tags=['lightTank'])
                  for name in vehicles if name not in chosen.values())
    return result


def message(**options):
    return {'type': 'descriptor_catalog', 'vehicles': rows(**options)}


def publish(state, player_id, **options):
    if not state.store_vehicle_catalog(player_id, message(**options)):
        raise AssertionError('the host vehicle catalogue was refused')
