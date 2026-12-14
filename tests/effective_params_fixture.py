def effective_params():
    """One complete canonical effective_params_v1 test fixture."""
    return {
        'version': 1,
        'loadout': {
            'crew_multiplier': 0.96,
            'crew_factor': 1.04,
            'gun_rotation_factor': 1.04,
            'reload_factor': 0.96,
            'aim_time_factor': 0.96,
            'dispersion_factor': 0.96,
            'repair_factor': 0.57,
            'vehicle_rotation_factor': 1.0,
            'terrain_resistance_factors': [1.0, 1.0, 1.0],
            'radio_factor': 1.0,
            'has_big_kit': False,
            'from_client_factors': True,
            'bloom_move_factor': 1.0,
            'bloom_rotation_factor': 1.0,
            'bloom_turret_factor': 1.0,
            'has_rammer': False,
            'has_aim_drives': False,
            'has_ventilation': False,
            'has_stabiliser': False,
            'has_rations': False,
            'has_brotherhood': False,
            'has_snap_shot': False,
            'has_smooth_ride': False,
            'has_sixth_sense': False,
        },
        'physics': {
            'mass': 5730.0,
            'powerW': 33097.0,
            'speedFwd': 8.9,
            'speedBwd': 3.3,
            'rotSpd': 0.66,
            'terrainResist': [1.1, 1.4, 2.6],
            'specificFriction': 0.6867,
            'brakeDecel': 15.9,
            'trackCenter': 1.5,
            'minPlaneNormalY': 0.906,
            'nativePowerRatio': 1.0, 'rotationIsAroundCenter': True,
        },
        'spotting': {
            'binocular_factor': 1.0,
            'binocular_delay': 3.0,
            'camouflage_net_bonus': 0.0,
            'camouflage_net_delay': 3.0,
            'has_binoculars': False,
            'has_camouflage_net': False,
            'vision_factor': 1.0,
            'camouflage_factor': 0.57,
            'invisibility_moving': [0.0, 1.0],
            'invisibility_still': [0.0, 1.0],
            'from_client_factors': True,
        },
        'ramming': {
            'spall_coefficient': 1.0,
            'ramming_bonus': 0.0,
        },
        'ammo': [[1, 20], [2, 10]],
        'camouflage': {
            'camouflage_id': None,
            'base_moving': 0.12,
            'base_still': 0.16,
            'shot_factor': 0.25,
        },
        'skills': {
            'sixth_sense': False,
            'expert': False,
            'deadeye': False,
            'intuition_chances': 0,
            'controlled_impact': False,
            'designated_target': False,
            'last_effort': False,
        },
        'crew': {
            'members': [{
                'instance': 'commander',
                'roles': ['commander'],
                'skills': [],
            }],
            'dynamic_spotting': {
                'crew': ['commander'],
                'states': dict(
                    ('%d:%d' % (mask, fire), {
                        'vision': 1.0,
                        'signal': 1.0,
                        'camouflage': 1.0,
                        'base_moving': 0.12,
                        'base_still': 0.16,
                        'invisibility_moving': [0.0, 1.0],
                        'invisibility_still': [0.0, 1.0],
                    })
                    for mask in (0, 1) for fire in (0, 1)),
            },
        },
        'gun': {
            'clip_size': 1,
            'shots': [{
                'compact_descr': 1,
                'source_shot': {
                    'speed': 800.0,
                    'gravity': 9.81,
                    'maxDistance': 720.0,
                    'piercingPower': [100.0, 80.0],
                    'deadeye': False,
                    'shell': {
                        'kind': 'ARMOR_PIERCING',
                        'caliber': 37.0,
                        'damage': [40.0, 20.0],
                        'explosionRadius': 0.0,
                    },
                },
            }, {
                'compact_descr': 2,
                'source_shot': {
                    'speed': 900.0,
                    'gravity': 9.81,
                    'maxDistance': 720.0,
                    'piercingPower': [120.0, 95.0],
                    'deadeye': False,
                    'shell': {
                        'kind': 'ARMOR_PIERCING_CR',
                        'caliber': 37.0,
                        'damage': [40.0, 20.0],
                        'explosionRadius': 0.0,
                    },
                },
            }],
        },
        'factors': {
            'crewLevelIncrease': 0.0,
            'gun/reloadTime': 0.96,
            'engine/power': 1.0,
            'vehicle/rotationSpeed': 1.0,
            'chassis/terrainResistance': [1.0, 1.0, 1.0],
        },
        'equipment': [],
        'critical': {
            'devices': [{
                'name': 'engineHealth',
                'max_hp': 100.0,
                'regen_hp': 50.0,
            }],
            'activation_targets': [],
            'crew_roster': ['commander'],
        },
    }


# The #1513 attribute factors of a generated default crew (commander, gunner,
# driver, radioman and loader, one role each) trained to each level a Bot
# skill tier uses. Recorded by running the client's own items.utils and
# items.VehicleDescrCrew bytecode from scripts.pkg on CPython 2.7.18, through
# loadout.attribute_factors with no Bot fitting, no equipment and every crew
# member active. A role the commander also holds, or a second member of a
# role, gives other values; these fixtures use the five-role crew.
DEFAULT_CREW_FACTORS_BY_LEVEL = {
    50: {
        'turret/rotationSpeed': 0.8065,
        'gun/rotationSpeed': 0.8065,
        'gun/reloadTime': 1.2399256044637321,
        'gun/aimingTime': 1.2399256044637321,
        'shotDispersion': (1.2399256044637321,),
        'repairSpeed': 0.57,
        'vehicle/rotationSpeed': 1.0,
        'engine/power': 1.0,
        'chassis/terrainResistance': (
            1.2399256044637321, 1.2399256044637321, 1.2399256044637321),
        'radio/distance': 0.8065,
        'circularVisionRadius': 0.7849999999999999,
        'camouflage': 0.57,
    },
    75: {
        'turret/rotationSpeed': 0.92475,
        'gun/rotationSpeed': 0.92475,
        'gun/reloadTime': 1.0813733441470668,
        'gun/aimingTime': 1.0813733441470668,
        'shotDispersion': (1.0813733441470668,),
        'repairSpeed': 0.57,
        'vehicle/rotationSpeed': 1.0,
        'engine/power': 1.0,
        'chassis/terrainResistance': (
            1.0813733441470668, 1.0813733441470668, 1.0813733441470668),
        'radio/distance': 0.92475,
        'circularVisionRadius': 0.8925,
        'camouflage': 0.57,
    },
    100: {
        'turret/rotationSpeed': 1.043,
        'gun/rotationSpeed': 1.043,
        'gun/reloadTime': 0.9587727708533078,
        'gun/aimingTime': 0.9587727708533078,
        'shotDispersion': (0.9587727708533078,),
        'repairSpeed': 0.57,
        'vehicle/rotationSpeed': 1.0,
        'engine/power': 1.0,
        'chassis/terrainResistance': (
            0.9587727708533078, 0.9587727708533078, 0.9587727708533078),
        'radio/distance': 1.043,
        'circularVisionRadius': 1.0,
        'camouflage': 0.57,
    },
}

# The pinned maximum level, which a fixture scripts explicitly.
DEFAULT_CREW_FACTORS = dict(DEFAULT_CREW_FACTORS_BY_LEVEL[100])


def bot_default_crew_factors(unused_descriptor, crew=None, crew_level=None):
    """The recorded #1513 factor set of a Bot's generated default crew.

    ``crew_level`` is the level the Bot skill tier trains the crew to (50, 75
    or 100); ``None`` is the pinned maximum. Another level has no recorded
    answer.
    """
    if crew is not None:
        raise AssertionError('Bot fixtures require the plain default crew')
    level = 100 if crew_level is None else int(crew_level)
    return dict(DEFAULT_CREW_FACTORS_BY_LEVEL[level])


def equipment_ledger():
    """One complete empty canonical equipment ledger fixture."""
    return {
        'equipment_states': [],
        'equipment_revision': 0,
        'equipment_intent_seq': 0,
        'equipment_intent_result': {
            'intent_seq': 0,
            'accepted': False,
            'reason': '',
        },
    }


def wire_player(player_id, **values):
    """One complete player row accepted by modern roster wires."""
    result = {
        'id': player_id,
        'outfits': {},
        'effective_params': effective_params(),
        'critical_revision': 0,
        'critical_base_revision': 0,
        'critical_ack_seq': 0,
    }
    result.update(equipment_ledger())
    result.update(values)
    return result
