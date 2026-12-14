"""CPython 2.7 regression for the persistent native perception and control store.

The client keeps no Python perception, radio or visibility law. Seeded scenes
drive only the native store through the production NativeControl facade, and
the store sees through the production sight frontier
(battle_visibility.bind_visibility), whose engine ray callback decides here
which lines of sight are clear. The frontier prepares a pair on a worker
thread and answers it in a later control frame; a pair asked again once its
job is 0.75 s old is prepared synchronously. The frame that answers a pair is
therefore not fixed, and no output that depends on it is recorded. After its
scenario a scene holds the world still and steps control frames until every
enemy pair, live team spot and live radio observation was sampled after the
held inputs stopped changing and the compared state repeats. That settled
state is compared in order with tools/native_vectors/simulation_control.json,
recorded from the reviewed native build (tools/native_fixed_vectors.py), as
are the radio links, radio actors and vision ranges of the human scenes,
which do not depend on sight and are recorded at every frame. A pose is
recorded as the age of the fed sample it carries (0 is that actor's latest
sample), floats to twelve significant digits; floats compare within
native_fixed_vectors.TOLERANCE.

The materialized contact bridge must settle to the tuple bridge's state,
radio summaries must agree with recipient contacts, the Python team leases
must mirror the native team spots, every carried pose must be a fed sample
and checkpoints must round trip; these, the configuration cache, ownership
and lifecycle checks need no recording. This does not establish BigWorld
behavior or Windows frame pacing.
"""
from __future__ import print_function
import argparse
import copy
import imp
import json
import os
import random
import sys
import types
import timeit
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
RESOLVERS = imp.load_source('bot_descriptor_resolvers', os.path.join(
    os.path.dirname(HERE), 'tests', 'bot_descriptor_resolvers.py'))
# The #1513 attribute-factor chain does not exist in this interpreter, so every
# fitted Bot receives this one fixed factor set.
BOT_FACTORS = {
    'turret/rotationSpeed': 1.0, 'gun/rotationSpeed': 1.0,
    'gun/reloadTime': 1.0, 'gun/aimingTime': 1.0,
    'shotDispersion': [1.0, 0.0], 'repairSpeed': 1.0,
    'vehicle/rotationSpeed': 1.0, 'engine/power': 1.0,
    'chassis/terrainResistance': [1.0, 1.0, 1.0], 'radio/distance': 1.0,
    'circularVisionRadius': 1.0, 'camouflage': 1.0,
}
# The perception scene is the former 30-actor, 48-probe scene reduced to fit
# a fixed-vector file: 12 actors with a 12-probe budget keep its visibility
# debt. Team 2 fire edges replace actors 17, 23 and 29 of the larger roster.
PERCEPTION_ACTORS = 12
PERCEPTION_FRAMES = 95
PERCEPTION_BUDGET = 12
FIRE_ACTORS = (1, 4, 8, 10, 12)
# Wall-clock deadline for a held scene to settle.
HOLD_SECONDS = 60.0


def load_sources(path):
    module_dir = os.path.join(path, 'gui', 'mods', 'offline_lan_0922')
    for name in ('gui', 'gui.mods', 'gui.mods.offline_lan_0922'):
        package = types.ModuleType(name)
        package.__path__ = [module_dir] if name.endswith('0922') else []
        sys.modules[name] = package
    from gui.mods.offline_lan_0922 import native_control_core
    return native_control_core


def _effective_params_snapshot(mass=25000.0, base_moving=0.171,
                               base_still=0.228, shot_factor=0.10,
                               ramming_bonus=0.0,
                               spall_coefficient=1.0):
    crew_members = [{
        'instance': 'commander', 'roles': ['commander'], 'skills': [],
    }]
    controlled_impact_level = max(
        0.0, float(ramming_bonus) / 0.0015)
    if controlled_impact_level > 0.0:
        crew_members.append({
            'instance': 'driver', 'roles': ['driver'],
            'skills': [{
                'name': 'driver_rammingmaster',
                'level': controlled_impact_level,
                'active': True, 'enabled': True,
            }],
        })
    crew_names = [member['instance'] for member in crew_members]
    return {
        'version': 1,
        'loadout': {
            'crew_multiplier': 1.0,
            'crew_factor': 1.0, 'gun_rotation_factor': 1.0,
            'reload_factor': 1.0, 'aim_time_factor': 1.0,
            'dispersion_factor': 1.0, 'repair_factor': 1.0,
            'vehicle_rotation_factor': 1.0, 'radio_factor': 1.0,
            'bloom_move_factor': 1.0, 'bloom_rotation_factor': 1.0,
            'bloom_turret_factor': 1.0,
            'terrain_resistance_factors': [1.0, 1.0, 1.0],
            'has_big_kit': False, 'from_client_factors': True,
            'has_rammer': False, 'has_aim_drives': False,
            'has_ventilation': False, 'has_stabiliser': False,
            'has_rations': False, 'has_brotherhood': False,
            'has_snap_shot': False, 'has_smooth_ride': False,
            'has_sixth_sense': False,
        },
        'physics': {
            'mass': float(mass), 'powerW': 500000.0,
            'speedFwd': 14.0, 'speedBwd': 7.0, 'rotSpd': 0.75,
            'terrainResist': [1.0, 1.0, 1.0],
            'specificFriction': 1.0, 'brakeDecel': 4.0,
            'trackCenter': 2.0, 'minPlaneNormalY': 0.2,
            'nativePowerRatio': 1.0, 'rotationIsAroundCenter': True,
        },
        'spotting': {
            'binocular_factor': 1.0, 'binocular_delay': 3.0,
            'camouflage_net_bonus': 0.0, 'camouflage_net_delay': 3.0,
            'has_binoculars': False, 'has_camouflage_net': False,
            'vision_factor': 1.0, 'camouflage_factor': 0.57,
            'invisibility_moving': [0.0, 1.0],
            'invisibility_still': [0.0, 1.0],
            'from_client_factors': True,
        },
        'ramming': {
            'spall_coefficient': float(spall_coefficient),
            'ramming_bonus': float(ramming_bonus),
        },
        'ammo': [[1, 20]],
        'camouflage': {
            'camouflage_id': None,
            'base_moving': float(base_moving),
            'base_still': float(base_still),
            'shot_factor': float(shot_factor),
        },
        'skills': {
            'sixth_sense': False, 'expert': False,
            'deadeye': False, 'intuition_chances': 0,
            'controlled_impact': controlled_impact_level >= 100.0,
            'designated_target': False, 'last_effort': False,
        },
        'crew': {
            'members': crew_members,
            'dynamic_spotting': {
                'crew': crew_names,
                'states': dict(
                    ('%d:%d' % (mask, fire), {
                        'vision': 1.0, 'signal': 1.0,
                        'camouflage': 1.0,
                        'base_moving': float(base_moving),
                        'base_still': float(base_still),
                        'invisibility_moving': [0.0, 1.0],
                        'invisibility_still': [0.0, 1.0],
                    })
                    for mask in range(1 << len(crew_members))
                    for fire in (0, 1)),
            },
        },
        'gun': {
            'clip_size': 1,
            'shots': [{
                'compact_descr': 1,
                'source_shot': {
                    'speed': 800.0, 'gravity': 9.81,
                    'maxDistance': 500.0,
                    'piercingPower': [100.0, 80.0],
                    'deadeye': False,
                    'shell': {
                        'kind': 'ARMOR_PIERCING', 'caliber': 37.0,
                        'damage': [40.0, 20.0],
                        'explosionRadius': 0.0,
                    },
                },
            }],
        },
        'factors': {
            'crewLevelIncrease': 0.0,
            'gun/reloadTime': 1.0,
            'engine/power': 1.0,
            'vehicle/rotationSpeed': 1.0,
            'chassis/terrainResistance': [1.0, 1.0, 1.0],
        },
    }


def _compact(value):
    """Twelve significant digits; the comparison tolerance is far wider."""
    if isinstance(value, float):
        if value != value or value in (float('inf'), -float('inf')):
            return value
        return float('%.12g' % value)
    if isinstance(value, (list, tuple)):
        return [_compact(item) for item in value]
    return value


def _signed(key):
    """A wire or native actor key as one number: Bots positive, humans negative."""
    kind = key[0]
    human = kind == 0 or kind == 'human'
    return -int(key[1]) if human else int(key[1])


def _contact_code(flags, age):
    """Contact flags (visible, direct, fresh) | (pose age + 1) << 3; no pose is 0."""
    return int(flags) | (0 if age is None else (int(age) + 1) << 3)


def _visible(contacts):
    """Each observer's visible targets from rows of an observer id, then
    target id and contact code pairs."""
    return [[row[0]] + [row[index] for index in range(1, len(row), 2)
                        if row[index + 1] & 1] for row in contacts]


def _input_delay(configs):
    """How long held detection inputs keep changing after the world stops.

    Binoculars and camouflage nets wait out their configured delays, and a
    shot's camouflage factor lasts spotting.SHOT_CAMOUFLAGE_SECONDS.
    """
    from gui.mods.offline_lan_0922 import spotting
    return max([spotting.SHOT_CAMOUFLAGE_SECONDS] + [
        values[index] for values in configs for index in (4, 12)])


def _settled(snapshot, actors, since):
    """Whether a store snapshot's sight state was all sampled since ``since``.

    ``actors`` maps every live actor key to its team. Every enemy pair needs
    a detection sample, and every live team spot and radio observation must
    have been sampled, at or after ``since``.
    """
    now = snapshot[7]
    sampled = dict(((tuple(row[0]), tuple(row[1])), row[2])
                   for row in snapshot[3])
    pairs = [(observer, target) for observer in actors for target in actors
             if actors[observer] != actors[target]]
    return (all(pair in sampled and sampled[pair] >= since for pair in pairs) and
            all(row[2] >= since for unused, targets in snapshot[1]
                for row in targets if row[1] > now) and
            all(row[3] >= since for row in snapshot[4] if row[2] > now))


def _bot_runtime(laws):
    """A BotRuntime with its required fixture arguments: an empty world."""
    built = []
    arguments = RESOLVERS.resolvers()
    arguments.update(RESOLVERS.probes())
    arguments.update(RESOLVERS.composed_probes(built))
    arguments['baked_graph'] = RESOLVERS.navigation_graph('01_karelia')
    runtime = laws.BotRuntime(1, **arguments)
    built.append(runtime)
    return runtime


class _Vector(object):
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, other):
        return _Vector(self.x - other.x, self.y - other.y, self.z - other.z)

    @property
    def length(self):
        return (self.x * self.x + self.y * self.y + self.z * self.z) ** .5


class SightOwner(object):
    """The BattleRuntime part battle_visibility.bind_visibility reads.

    Its world has no foliage, no destructible and no vehicle descriptor, so
    the native sight frontier casts one ray per answered pair, from
    spotting.OBSERVER_EYE_HEIGHT above the observer's position to
    spotting.TARGET_CHECK_HEIGHT above the target's. The frontier prepares
    that ray from the positions current when it admitted the pair, so a
    scene names every position it feeds (``fed``). ``sees(observer, target)``
    receives the actor keys a ray joins and returns True for a clear line;
    without it every line is clear. ``rays`` records each ray as (observer
    key, target key), ``requests`` counts the frontier's sight requests (each
    reads the engine clock once) and ``errors`` names every ray that joins no
    fed positions.
    """

    def __init__(self, runtime, sees=None):
        self._bots = runtime
        self._avatar = Object()
        self._avatar.spaceID = 1
        self._generation = 1
        self._foliage = None
        self._destructibles = None
        self._records = {}
        self._native_visibility = None
        self._native_visibility_owner = None
        self._runtime = Object()
        self._runtime.bigworld = Object()
        self._runtime.bigworld.wg_collideSegment = self._collide
        self._runtime.math = Object()
        self._runtime.math.Vector3 = _Vector
        self.sees = sees
        self.rays = []
        self.requests = 0
        self.errors = []
        self._ends = ({}, {})

    def fed(self, key, position):
        """Name the two ray end points of one position fed for ``key``."""
        from gui.mods.offline_lan_0922 import spotting
        key = tuple(key)
        x, y, z = [float(value) for value in position]
        for ends, height in zip(self._ends, (spotting.OBSERVER_EYE_HEIGHT,
                                             spotting.TARGET_CHECK_HEIGHT)):
            point = (x, y + height, z)
            owner = ends.setdefault(point, key)
            if owner != key:
                self.errors.append(('two actors share a ray end', point, owner, key))

    def _optional_feature_enabled(self, unused_name):
        return False

    def _server_entity(self, unused_identity):
        return None

    def _sight_collision_filter(self):
        return None

    def _turret_server_time_ms(self):
        self.requests += 1
        return 0

    def _collide(self, unused_space, start, end, unused_flags, *unused_filter):
        observer = self._ends[0].get((start.x, start.y, start.z))
        target = self._ends[1].get((end.x, end.y, end.z))
        if observer is None or target is None:
            # An exception here would only fail this pair inside the frontier.
            self.errors.append(('sight ray joins no fed positions',
                                (start.x, start.y, start.z), (end.x, end.y, end.z)))
            return None
        self.rays.append((observer, target))
        if self.sees is None or self.sees(observer, target):
            return None
        return (_Vector((start.x + end.x) * .5, (start.y + end.y) * .5,
                        (start.z + end.z) * .5), _Vector(0., 1., 0.))

    def close(self):
        if self._native_visibility is not None:
            self._native_visibility.close()
            self._native_visibility = None


class Poses(object):
    """Name every pose sample a scene fed to the native store.

    Native pose rows and projected pose dictionaries are exact copies of fed
    samples, so an output records which fed sample it carries as that
    actor's sample age (0 is its latest sample) instead of thirteen floats.
    A fed position also names the sight rays that join it (SightOwner.fed).
    """

    def __init__(self, facade, sight=None):
        self.facade = facade
        self.sight = sight
        self.serials = {}
        self.latest = {}

    def _identity(self, pose):
        names = self.facade._POSE_NAMES + ('position',)
        return tuple(sorted(
            (name, tuple(value) if isinstance(value, (list, tuple)) else value)
            for name, value in pose.items() if name in names))

    def fed(self, key, row):
        key = tuple(key)
        if self.sight is not None:
            self.sight.fed(key, row[0])
        identity = self._identity(self.facade._pose_dict(row))
        current = self.latest.get(key)
        if current is not None and current[1] == identity:
            return
        serial = 0 if current is None else current[0] + 1
        self.latest[key] = (serial, identity)
        self.serials[key, identity] = serial

    def age(self, key, pose):
        """Age of the fed sample carried by a native row or pose dict."""
        if pose is None:
            return None
        if not isinstance(pose, dict):
            pose = self.facade._pose_dict(pose)
        key = tuple(key)
        serial = self.serials.get((key, self._identity(pose)))
        assert serial is not None, ('native pose is not a fed sample', key, pose)
        return self.latest[key][0] - serial


class Object(object):
    pass


class Checker(object):
    def __init__(self, backend, facade, vectors=None):
        self.backend, self.facade, self.vectors = backend, facade, vectors
        # The client's pose projection reads this extension through native_math.
        from gui.mods.offline_lan_0922 import native_math
        native_math._backend, native_math._attempted = backend, True
        self.comparisons = 0
        self.contacts = self.visibility_queries = self.lifecycle_checks = 0
        self.contact_bridge_cost = [[], []]
        self.maximum_difference = 0.0
        self.human_frames = 0
        self.radio_summaries = 0
        self.settle_frames = []
        self.changes = {}

    def check(self, label, value):
        self.vectors.check(label, _compact(value))

    def check_changes(self, name, label, value):
        """Record a slowly changing table only when it changes ('=' if not)."""
        value = _compact(value)
        unchanged = name in self.changes and self.changes[name] == value
        self.changes[name] = value
        self.check(label, '=' if unchanged else value)

    def equal(self, actual, expected, path):
        if isinstance(expected, dict):
            assert isinstance(actual, dict) and set(actual) == set(expected), (path, actual, expected)
            for key in expected:
                self.equal(actual[key], expected[key], path + '.' + str(key))
        elif isinstance(expected, (tuple, list)):
            assert isinstance(actual, (tuple, list)) and len(actual) == len(expected), (path, actual, expected)
            for index, pair in enumerate(zip(actual, expected)):
                self.equal(pair[0], pair[1], path + '[%d]' % index)
        elif isinstance(expected, float):
            error = abs(float(actual) - expected)
            self.maximum_difference = max(self.maximum_difference, error)
            assert error <= 1e-11 * max(1.0, abs(expected)), (path, actual, expected)
        else:
            assert actual == expected, (path, actual, expected)
        self.comparisons += 1

    def owner(self):
        runtime = Object()
        runtime._radio_network = None
        handle = self.backend.sim_open(13, 17)
        owner = self.facade.NativeControl(runtime, self.backend, handle)
        return owner, runtime

    def hold(self, step, actors, now, since):
        """Step control frames of a held world until its sight has settled.

        ``step(now)`` runs one finished frame and returns the store snapshot
        and the compared record. The world has settled once every enemy pair
        of ``actors`` (key: team), every live team spot and every live radio
        observation was sampled at or after ``since``, when the held inputs
        stopped changing, and the record repeats the previous frame's. The
        frames keep the scenes' 0.1 s interval. Return the record and the
        time of the last frame.
        """
        deadline = timeit.default_timer() + HOLD_SECONDS
        previous, frames = None, 0
        while True:
            snapshot, record = step(now)
            frames += 1
            if record == previous and _settled(snapshot, actors, since):
                self.settle_frames.append(frames)
                return record, now
            assert timeit.default_timer() < deadline, (
                'the sight frontier did not settle in the held world', frames)
            previous = record
            now += .1

    def perception(self, materialized=False, expected=None):
        """One seeded perception scene through the native store and sight frontier.

        Return its settled state. The tuple bridge's settled state is compared
        with the fixed vectors; the materialized bridge must settle to it.
        """
        from gui.mods.offline_lan_0922 import battle_visibility
        from gui.mods.offline_lan_0922 import bot_runtime as laws
        facade = self.facade
        owner, runtime = self.owner()
        scene = _bot_runtime(laws)
        phase = [0]

        def sees(observer, target):
            # The scripted line of sight changes every fifth scenario frame.
            return (observer[1]*7 + target[1]*11 + phase[0]//5) % 9 not in (0, 1)
        sight = SightOwner(scene, sees)
        runtime.states = scene.states
        runtime.sight_owner = sight
        runtime._probe_totals = [0, 0]
        poses = Poses(facade, sight)
        half = PERCEPTION_ACTORS // 2
        rng = random.Random(8531)
        for actor in range(1, PERCEPTION_ACTORS + 1):
            team = 1 if actor <= half else 2
            position = (rng.uniform(-170., 170.), (actor % 3)*8.,
                        (-90. if team == 1 else 90.) + rng.uniform(-40., 40.))
            scene.states[actor] = dict(id=actor, kind='bot', network_id=actor,
                team=team, slot=(actor-1) % half, alive=True, health=600, max_health=600,
                x=position[0], y=position[1], z=position[2], yaw=.03*actor,
                pitch=.01, roll=-.01, speed=0., fire_seq=0,
                velocity=(0., 0., 0.), profile={'class_tag': 'mediumTank'}, armor=80.)
            moving, still = .04+actor*.001, .15+actor*.001
            view = 270. + actor*2.
            delay = .8 if actor % 3 == 0 else None
            radio = 0. if actor % 11 == 0 else 80. + actor*3.
            owner.configure((1, actor), (team, (actor-1) % half, view,
                view*1.2 if delay is not None else view,
                -1. if delay is None else delay, still, moving, .01, .05, 1.05, 1.08, .4,
                1. if actor % 4 == 0 else -1., radio, 0., 0.))

        def frame(index, now):
            """One control frame of the scenario, or of the held world (None)."""
            if index is not None:
                phase[0] = index
                if index in (18, 45, 64):
                    for actor in FIRE_ACTORS:
                        scene.states[actor]['fire_seq'] += 1
                for actor, state in scene.states.items():
                    state['alive'] = not (25 <= index < 38 and actor % 5 == 0)
                    state['speed'] = 2. if (index + actor) % 13 < 4 else 0.
                if index in (65, 80):
                    for state in scene.states.values():
                        if state['team'] == 2:
                            state['z'] += 500. if index == 65 else -500.
            order = [(1, actor) for actor in scene.states]
            samples = []
            for key in order:
                state = scene.states[key[1]]
                pose = facade._pose(state)
                poses.fed(key, pose)
                samples.append((key, pose, state['fire_seq'], 8 | int(state['alive']), None))
            owner.update_samples(samples)
            # NativeControl.begin installs the frontier's sources and
            # templates; this scene drives the store below begin.
            owner._sources = dict((key, scene.states[key[1]]) for key in order)
            owner._templates = dict((key, scene.states[key[1]]) for key in order
                                    if scene.states[key[1]]['alive'])
            owner.begin_samples(order, now, PERCEPTION_BUDGET, False)
            binding = owner._sight_binding = battle_visibility.bind_visibility(owner)
            contacts = []
            for source in scene._ordered_states():
                if not source['alive']:
                    continue
                actor = source['id']
                key = (1, actor)
                templates = dict(((1, k), dict(id=k, nested=scene.states[k]))
                                 for k in scene.states)
                began = timeit.default_timer()
                if materialized:
                    provider = lambda: tuple(templates.items())
                    if index == 0 and actor == 1:
                        # Replacement metadata is created after sight callbacks.
                        provider = lambda: tuple((name, dict(value, query_count=sight.requests))
                                                 for name, value in templates.items())
                    projected = owner._call('sim_control_contacts_materialized',
                        key, binding, provider, facade._CONTACT_KEYS, (True, False))
                    self.contact_bridge_cost[1].append(timeit.default_timer() - began)
                    rows = [actor]
                    for target in projected[0]:
                        if index == 0 and actor == 1:
                            assert target['query_count'] == sight.requests, 'fused.live_metadata'
                        assert target['nested'] is scene.states[target['id']], 'fused.shallow'
                        flags = (int(target['visible']) | (int(target['direct_visible']) << 1) |
                                 (int(target['fresh_visible']) << 2))
                        rows += [target['id'], _contact_code(flags, poses.age(
                            (1, target['id']), target if 'position' in target else None))]
                    visible = [target for target in projected[0] if target['visible']]
                    assert len(projected[1]) == len(visible) and all(
                        pair[0] == target['id'] and pair[1] is target
                        for pair, target in zip(projected[1], visible)), 'fused.visible_lookup'
                else:
                    actual = owner.contacts(key, binding)
                    projected = self.backend.contact_materialize(
                        actual, tuple(templates[row[0]] for row in actual),
                        facade._CONTACT_KEYS, (True, False))
                    assert projected is not None
                    self.contact_bridge_cost[0].append(timeit.default_timer() - began)
                    assert all(row[0][0] == 1 for row in actual), 'perception.bot_targets'
                    rows = [actor]
                    for row in actual:
                        rows += [row[0][1], _contact_code(row[1], poses.age(row[0], row[4]))]
                # A direct contact is fresh, a fresh one visible, and exactly
                # the visible contacts carry a pose.
                assert all((not code & 2 or code & 4) and (not code & 4 or code & 1) and
                           bool(code & 1) == bool(code >> 3) for code in rows[2::2]), (
                    'perception.contact_flags', rows)
                # One list per observer: its id, then target id and code pairs.
                contacts.append(rows)
                self.contacts += len(rows) // 2
                if index is not None:
                    # Preserve the per-actor pre/post motion observation order.
                    source['z'] += .015 * actor
                    source['yaw'] += .0001
                    pose = facade._pose(source)
                    poses.fed(key, pose)
                    owner.update_samples(((key, pose, source['fire_seq'],
                                           8 | int(source['alive']), None),))
                    battle_visibility.update_visibility(owner, key)
            assert not sight.errors, sight.errors
            # A frame left open is continued by the next one, as a banked
            # physics slice continues one render callback.
            if index is not None and index != PERCEPTION_FRAMES - 1 and not index % 4:
                return contacts, None
            owner.finish()
            snapshot = owner._call('sim_control_snapshot', None)
            # Team spots and radio observations carry fed samples.
            for row in snapshot[4]:
                poses.age(row[1], row[4])
            for unused, targets in snapshot[1]:
                for row in targets:
                    poses.age(row[0], row[3])
            if index == 49:
                owner._call('sim_control_snapshot', snapshot)
                assert owner._call('sim_control_snapshot', None) == snapshot, 'perception.roundtrip'
                self.lifecycle_checks += 1
            return contacts, snapshot

        for index in range(PERCEPTION_FRAMES):
            frame(index, index * .1)
        # Hold the world still: every actor stays alive and in place, fires
        # no shot and has no speed, and the line of sight no longer changes.
        for state in scene.states.values():
            state['speed'] = 0.
        actors = dict(((1, actor), state['team']) for actor, state in scene.states.items())

        def held(now):
            contacts, snapshot = frame(None, now)
            # Each observer's visible targets, every enemy pair's detection
            # and fire sequence, the live team spots and each observer's live
            # radio observations.
            return snapshot, [
                _visible(contacts),
                sorted([row[0][1], row[1][1], int(row[3]), row[4]] for row in snapshot[3]),
                sorted([row[0], row[1][1]] for row in snapshot[4] if row[2] > now),
                sorted([observer[1], sorted(row[0][1] for row in targets if row[1] > now)]
                       for observer, targets in snapshot[1]
                       if any(row[1] > now for row in targets))]
        start = PERCEPTION_FRAMES * .1
        settled = self.hold(held, actors, start,
                            start + _input_delay(owner._config.values()))[0]
        self.visibility_queries += sight.requests
        owner.detach()
        self.backend.sim_close(owner.handle)
        sight.close()
        if expected is not None:
            assert settled == expected, 'the materialized bridge settled differently'
        else:
            for part, value in zip(('contacts', 'detections', 'team', 'memory'), settled):
                self.check('perception.settled.' + part, value)
        return settled

    def projection_cache_cases(self):
        from gui.mods.offline_lan_0922 import bot_runtime as laws
        runtime = _bot_runtime(laws)
        state = dict(id=1, kind='bot', team=1, slot=0, alive=True,
                     x=0., y=0., z=0., yaw=0., speed=0., fire_seq=0,
                     health=600, max_health=600, view_range=350.)
        runtime.states = {1: state}
        runtime._descriptors[1] = RESOLVERS.fitted(dict(radio=dict(distance=180.)))
        runtime._vision_ranges[1] = (350., 450., .5)
        # The tier defaults may already resolve to 75. Pin the initial crew
        # so the later 100 -> 75 invalidation is a real input change.
        runtime._bot_behavior[1] = {'crew_level': 100}
        assert runtime.bot_crew_level(1) == 100
        profile = ((.1, .15), .4, dict(invisibility_moving=(0., 1.),
            invisibility_still=(.05, 1.), has_camouflage_net=True,
            camouflage_net_delay=.4))
        runtime._spotting_profiles[('bot', 1)] = profile
        runtime._spotting_profile = lambda source, tick=None: (
            runtime._spotting_profiles[('bot', source['id'])])
        runtime._source_radio_range = lambda source, tick=None: (
            runtime._descriptors[source['id']]['radio']['distance'] *
            laws._critical_factor(source, runtime._descriptors[source['id']],
                                  'signal'))
        owner = self.facade.NativeControl(
            runtime, self.backend, self.backend.sim_open(1, 81))
        project = owner._project_actor_config
        calls = []
        def counted(source, tick):
            calls.append(1)
            return project(source, tick)
        owner._project_actor_config = counted
        def check(expected_builds):
            actual = owner._actor_config(state, {})
            self.equal(actual, project(state, {}), 'projection.cached_mechanics')
            assert len(calls) == expected_builds, (len(calls), expected_builds)
        check(1)
        # Moving, firing, damage to hull HP and terminal pose do not change
        # the immutable view/radio mechanics; pose samples still update.
        state.update(x=50., speed=7., fire_seq=3, health=400, alive=False)
        check(1)
        state['critical'] = {'crew_ko': ['commander', 'radioman']}
        check(2)
        # A reference-only cache would incorrectly reuse the damaged factor.
        state['critical']['crew_ko'][:] = []
        check(3)
        state['critical'] = copy.deepcopy(state['critical'])
        check(3)
        state['critical']['devices'] = [dict(
            name='radioHealth', hp=1., state='critical')]
        check(4)
        state['critical']['devices'][0]['state'] = 'normal'
        state['critical']['devices'][0]['hp'] = 100.
        check(5)
        runtime._vision_ranges[1] = (370., 470., .7)
        check(6)
        runtime._descriptors[1] = RESOLVERS.fitted(dict(radio=dict(distance=240.)))
        check(7)
        runtime._spotting_profiles[('bot', 1)] = (
            (.2, .3), .5, dict(profile[2]))
        check(8)
        runtime._bot_behavior[1] = {'crew_level': 75}
        assert runtime.bot_crew_level(1) == 75
        check(9)
        state['team'], state['slot'] = 2, 5
        check(10)
        state['view_range'] = 390.
        check(11)
        owner.detach()
        assert not owner._config_projections
        self.backend.sim_close(owner.handle)
        self.lifecycle_checks += 1

    def projection_cases(self):
        from gui.mods.offline_lan_0922 import bot_runtime as laws
        runtime = _bot_runtime(laws)
        runtime.states = dict((actor,dict(id=actor,team=actor,slot=actor-1,
            alive=True,x=0.,y=0.,z=actor*60.,yaw=0.,speed=0.,fire_seq=0,
            health=600,max_health=600,view_range=350.)) for actor in (1,2))
        runtime._descriptors = dict((actor,RESOLVERS.fitted(dict(radio=dict(distance=180.))))
                                    for actor in (1,2))
        runtime._vision_ranges = {1:(350.,450.,.5),2:(350.,450.,.5)}
        runtime._spotting_profile = lambda source,tick=None: (
            (.1,.15),.4,dict(invisibility_moving=(0.,1.),
            invisibility_still=(.05,1.),has_camouflage_net=True,
            camouflage_net_delay=.4))
        runtime._source_radio_range = lambda source,tick=None: (
            runtime._descriptors[source['id']]['radio']['distance'] *
            laws._critical_factor(source,runtime._descriptors[source['id']],'signal'))
        schedule_calls, selected_calls = [],[]
        def due(source,now):
            schedule_calls.append(source['id'])
            return source.get('test_due',True)
        def selected(source):
            selected_calls.append(source['id'])
            return source.get('test_selected')
        runtime._visibility_decision_due = due
        runtime._selected_visibility_target = selected
        sight = runtime.sight_owner = SightOwner(runtime)
        for key,position in (((1,1),(0.,0.,60.)),((1,1),(7.,0.,60.)),((1,2),(0.,0.,120.))):
            sight.fed(key,position)
        owner = self.facade.NativeControl(runtime,self.backend,self.backend.sim_open(1,80))
        # The sight frontier answers a pair in a later control frame, and a
        # pair asked again once its job is 0.75 s old is prepared in the
        # asking call. Admit (1, 2)'s sight of (1, 1) at 0.25 s so that the
        # 1 s slice below answers it in that slice.
        owner.begin([],.25,False,{})
        assert owner.contacts((1,2),owner._sight_binding)[0][1] == 0, 'projection.admitted_sight'
        owner.finish()
        del schedule_calls[:], selected_calls[:]
        owner.begin([],1.,False,{})
        source = runtime.states[1]
        first_template = owner._templates[(1,1)]
        first_projection = owner._pose_free[(1,1)]
        before_config = owner._config[(1,1)]
        # The fixture fitting has no native crew roster, so destroyed optics
        # carry the critical change into the projected view range.
        source.update(x=7.,health=550,fire_seq=1,test_due=False,
                      test_selected=('bot',2),critical={'crew_ko':['commander','radioman'],
                                                        'destroyed':['surveyingDeviceHealth']})
        owner.update_actor(source,processed=False)
        assert schedule_calls == selected_calls == [1,2]
        assert owner._templates[(1,1)] is first_template
        assert owner._pose_free[(1,1)] is first_projection
        assert owner._config[(1,1)] != before_config
        factor = laws.device_damage.clamp_vision_factor(
            laws._critical_factor(source,runtime._descriptors[1],'vision'))
        self.equal(owner._config[(1,1)][2],350.*factor,'projection.critical_view')
        # A descriptor/siege change remains visible within this same slice.
        runtime._descriptors[1] = RESOLVERS.fitted(dict(radio=dict(distance=240.)))
        runtime._vision_ranges[1] = (370.,470.,.7)
        owner.update_actor(source,processed=True)
        assert owner._templates[(1,1)] is not first_template
        assert owner._pose_free[(1,1)] is not first_projection
        assert owner._pose_free[(1,1)]['health'] == 550
        self.equal(owner._config[(1,1)][2],370.*factor,'projection.changed_descriptor_view')
        self.equal(owner._config[(1,1)][13],runtime._source_radio_range(source),
                   'projection.changed_descriptor_radio')
        rows = owner.contacts((1,2),owner._sight_binding)
        assert rows[0][0] == (1,1) and rows[0][4][0] == (7.,0.,60.)
        assert sight.rays == [((1,2),(1,1))] and not sight.errors, (sight.rays, sight.errors)
        owner.finish()
        owner.begin([],1.1,False,{})
        assert schedule_calls == selected_calls == [1,2,1,2]
        assert owner._scheduling[(1,1)] == (False,(1,2))
        source['alive'] = False
        owner.update_actor(source)
        assert (1,1) not in owner._templates and (1,1) not in owner._pose_free
        assert owner.contacts((1,2),owner._sight_binding) == ()
        owner.detach()
        self.backend.sim_close(owner.handle)
        runtime.sight_owner.close()
        self.lifecycle_checks += 1

    def human_cases(self, effort_duration=2.0):
        from gui.mods.offline_lan_0922 import bot_runtime as laws
        from gui.mods.offline_lan_0922 import spotting
        facade = self.facade
        params = _effective_params_snapshot()
        params['crew']['members'] = [
            dict(instance='gunner', roles=['gunner'], skills=[dict(
                name='gunner_rancorous', level=100., active=True, enabled=True)]),
            dict(instance='radioman', roles=['radioman'], skills=[dict(
                name=name, level=100., active=True, enabled=True) for name in
                ('radioman_lasteffort', 'radioman_retransmitter')])]
        params['skills'].update(designated_target=True, last_effort=bool(effort_duration))
        if not effort_duration:
            params['crew']['members'][1]['skills'] = [skill for skill in
                params['crew']['members'][1]['skills'] if skill['name'] != 'radioman_lasteffort']
        params['battle_booster'] = dict(compact_descr=11003,
            skill_overrides=dict(designated_target_duration=4.0))
        if effort_duration > 2.0:
            params['battle_booster']['skill_overrides']['last_effort_duration'] = effort_duration
        dynamic = params['crew']['dynamic_spotting']
        row = dynamic['states']['0:0']
        dynamic['crew'] = ['gunner', 'radioman']
        dynamic['states'] = dict(('%d:%d' % (mask, fire), dict(row,
            vision=.5 if mask & 1 else 1., signal=.5 if mask & 2 else 1.))
            for mask in range(4) for fire in (0, 1))
        params['spotting'].update(has_binoculars=True, binocular_factor=1.25,
            binocular_delay=.3, has_camouflage_net=True, camouflage_net_delay=.4)
        descriptor = dict(turret=dict(circularVisionRadius=400.),
                          radio=dict(distance=180.), miscAttrs={})
        name = 'humans.%g' % effort_duration
        runtime = _bot_runtime(laws)
        runtime._player_vehicle_profile = lambda raw, tick=None: dict(
            descriptor=descriptor, class_tag='mediumTank', armor=80.)
        original_profile = runtime._spotting_profile
        original_radio = runtime._source_radio_range
        def profile(source, tick=None, original=original_profile):
            if source.get('kind') != 'bot':
                return original(source, tick)
            return ((.10, .15), .4, dict(invisibility_moving=(0., 1.),
                invisibility_still=(.05, 1.), has_camouflage_net=True,
                camouflage_net_delay=.4))
        def radio(source, tick=None, original=original_radio):
            return (180. if source.get('kind') != 'human' else original(source, tick))
        runtime._spotting_profile = profile
        runtime._source_radio_range = radio
        # A world without obstacles: every line of sight is clear.
        sight = runtime.sight_owner = SightOwner(runtime)
        poses = Poses(facade, sight)
        runtime.states = dict((actor, dict(id=actor,
            team=1 if actor < 13 else 2, slot=actor-11, alive=True,
            x=0., y=0., z=80.+(actor-11)*25., yaw=0., speed=0., fire_seq=0,
            health=600, max_health=600, view_range=350.,
            profile={'class_tag':'mediumTank'}, armor=80.)) for actor in range(11,15))
        owners = []
        # Every consumed observation event as [frame, observer, target,
        # sampled at, duration, pose].
        events = []
        clock = [0]
        # Actors the store has held and actors it has forgotten since.
        known, forgotten = set(), set()
        def control(context):
            owner = facade.NativeControl(runtime, self.backend, context)
            observations = owner.observations
            def recorded():
                rows = observations()
                events.extend([clock[0]] + list(row) for row in rows)
                return rows
            owner.observations = recorded
            owners.append(owner)
        control(self.backend.sim_open(1, 40))
        death_end = 75 if effort_duration > 2.0 else 35
        effort_end = int((1.0+effort_duration)*10)
        project_pose = facade._pose
        def fed_pose(source, wire_fields=True):
            pose = project_pose(source, wire_fields)
            if pose is not None:
                poses.fed(facade._key(source), pose)
            return pose
        def players_at(frame, dead=False):
            return [dict(id=actor, team=1 if actor < 3 else 2,
                alive=not (actor == 1 and (dead or 10 <= frame < death_end)),
                vehicle='test:projected', x=0. if actor == 1 else actor*70.,
                y=0., z=(900. if actor == 3 and 15 <= frame < 33 else 0.),
                yaw=0., aim_yaw=0. if frame < 5 else .10,
                speed=2. if 42 <= frame < 46 else 0., fire_seq=int(frame >= 14),
                health=600, max_health=600,
                critical={'crew_ko': ['radioman'] if actor == 1 and (dead or 10 <= frame < death_end) else
                    (['gunner'] if actor == 2 and 40 <= frame < 44 else [])},
                effective_params=copy.deepcopy(params)) for actor in (1,2,3)
                if not (actor == 2 and 20 <= frame < 30)]
        def reported(aggregate):
            """The targets human 1 reports in this frame's observations."""
            return set((0 if key[1] == 'human' else 1, key[2])
                       for key, entry in aggregate.items() if 1 in entry[3])
        def step(frame, now, players, recorded):
            """One finished control frame; an unrecorded frame moves no Bot."""
            clock[0] = frame
            owner = owners[-1]
            rays = len(sight.rays)
            tick, aggregate, team, processed = {}, {}, {}, set()
            owner.begin_frame()
            owner.begin(players, now, True, tick)
            forgotten.update(known - set(owner._present))
            known.update(owner._present)
            owner.append_human_observations(players, now, aggregate, team, tick)
            contacts = []
            for source in runtime._ordered_states():
                owner.note_source_stillness(source, now)
                rows, lookup = owner.contacts_for(source, players, now, team, tick, processed)
                visible = [target for target in rows if target['visible']]
                assert len(lookup) == len(visible) and all(
                    lookup[target['id']] is target for target in visible), 'humans.visible_lookup'
                entries = [source['id']]
                for target in rows:
                    # A contact is a shallow copy of its pose-free template.
                    static = owner._pose_free[facade._key(target)]
                    metadata = set(static) - set(facade._CONTACT_KEYS)
                    assert metadata == set(target) - set(facade._CONTACT_KEYS) and all(
                        target[field] is static[field] for field in metadata), 'humans.contact_metadata'
                    flags = (int(target['visible']) | (int(target['direct_visible']) << 1) |
                             (int(target['fresh_visible']) << 2))
                    entries += [_signed(facade._key(target)), _contact_code(flags, poses.age(
                        facade._key(target), target if target['visible'] else None))]
                contacts.append(entries)
                self.contacts += len(rows)
                if recorded:
                    source['z'] += .01*source['id']
                owner.update_actor(source)
                processed.add(source['id'])
            network = runtime._radio_network
            assert network is owner.radio, 'humans.native_radio'
            actors = network.actors
            radio = []
            for actor in sorted(actors):
                entries = [_signed(actor)]
                for target in sorted(runtime.states):
                    # A remembered radio pose is a fed sample.
                    unused_remaining, unused_fresh, pose = network.contact(actor, ('bot', target), now)
                    if poses.age((1, target), pose) is not None:
                        entries.append(target)
                radio.append(entries)
            pairs = tuple((actor, target) for actor in sorted(actors)
                for target in ([('bot', i) for i in runtime.states] +
                               [('human', 1), ('human', 2), ('human', 3)]))
            pairs += (pairs[-1], pairs[0], (('bot', 99), ('human', 98)))
            expected = tuple(network.contact(a, b, now)[:2] for a, b in pairs)
            def pose_unread(unused):
                raise AssertionError('radio summary crossed an unread pose')
            project = facade._pose_dict
            facade._pose_dict = pose_unread
            try:
                actual = network.summaries(pairs, now)
                assert network.summaries((), now) == ()
                sources = network.summaries(pairs, now, include_sources=True)
            finally:
                facade._pose_dict = project
            self.equal(actual, expected, 'humans.radio_summary.%d' % frame)
            self.equal(tuple(row[:2] for row in sources), expected,
                       'humans.radio_sources_summary.%d' % frame)
            self.radio_summaries += len(pairs)
            if recorded:
                prefix = '%s.%%s.%d' % (name, frame)
                self.check_changes(name + '.links', prefix % 'links', [
                    [_signed(actor)] + [_signed(other) for other in sorted(actors)
                                        if network.connected(actor, other)]
                    for actor in sorted(actors)])
                # Radio positions are copies of the sampled poses: unrecorded.
                self.check_changes(name + '.actors', prefix % 'actors', [
                    [_signed(actor), value[0], value[2], value[3] if len(value) > 3 else None]
                    for actor, value in sorted(actors.items())])
                vision = tick.get('player_vision_ranges')
                self.check_changes(name + '.vision', prefix % 'vision', None if vision is None else
                                   [[row['id'], row['radius']] for row in vision])
            owner.finish()
            assert not sight.errors, sight.errors
            snapshot = owner._call('sim_control_snapshot', None)
            # The Python team leases and remembered poses mirror the native
            # team spots. The store drops the spots of a target it forgets,
            # so only such a target can keep a Python lease without one.
            spots = dict(((row[0],) + facade._wire_key(row[1]), row) for row in snapshot[4])
            for key in set(runtime._spot_until) | set(spots):
                target = (0 if key[1] == 'human' else 1, key[2])
                if key not in spots:
                    assert target in forgotten, ('humans.team_lease', key)
                    continue
                assert runtime._spot_until.get(key) == spots[key][2] and poses.age(
                    target, runtime._visible_target_poses[key]) == poses.age(
                    target, spots[key][4]), ('humans.team_lease', key)
            memory = dict((tuple(row[0]), row) for row in snapshot[0])
            observer = (0, 1)
            retained = set(tuple(key) for key in memory[observer][4])
            if not players[0]['alive']:
                assert not any(ray[0] == observer for ray in sight.rays[rays:]), (
                    'humans.dead_observer_rays', frame)
                if now < memory[observer][2][2]:
                    # A dead human within its Last Effort reports exactly the
                    # targets it saw directly in its last live frame.
                    assert reported(aggregate) == retained, ('humans.last_effort_targets', frame)
                else:
                    assert not reported(aggregate) and not retained, (
                        'humans.last_effort_expired', frame)
            return snapshot, aggregate, contacts, radio, memory

        facade._pose = fed_pose
        try:
            for frame in range(death_end+30):
                now = frame * .1
                unused_snapshot, aggregate, unused_contacts, unused_radio, memory = step(
                    frame, now, players_at(frame), True)
                if 10 <= frame < effort_end:
                    assert memory[(0, 1)][2][2] == 1.0+effort_duration, 'humans.last_effort_until'
                if frame == effort_end:
                    assert 1 not in aggregate[(1, 'bot', 13)][3]
                # Restore inside the active Last Effort lease, then restore alive state.
                if frame in (19,39):
                    owners[-1].detach()
                    self.backend.sim_close(owners[-1].handle)
                    control(self.backend.sim_open(1,41+frame))
                    self.lifecycle_checks += 1
                self.human_frames += 1
            # Human 1's gun points straight at Bots 13 and 14 before frame 5
            # and 0.1 rad beside them afterwards, so its observations of them
            # last its Designated Target duration exactly before frame 5. A
            # Bot's observation lasts spotting.SPOT_MEMORY_SECONDS. The
            # binocular and camouflage-net changes at 0.3 s and 0.4 s answer
            # a pending pair in its asking call, so both Designated Target
            # leases occur before frame 5.
            designated = owners[-1]._config[(0, 1)][15]
            for row in events:
                if tuple(row[1]) == (0, 1) and tuple(row[2]) in ((1, 13), (1, 14)):
                    assert row[4] == (designated if row[0] < 5 else spotting.SPOT_MEMORY_SECONDS), (
                        'humans.designated_duration', row[:5])
                elif row[1][0] == 1:
                    assert row[4] == spotting.SPOT_MEMORY_SECONDS, ('humans.bot_duration', row[:5])
            for target in ((1, 13), (1, 14)):
                assert any(row[0] < 5 and tuple(row[1]) == (0, 1) and tuple(row[2]) == target
                           for row in events), ('humans.designated_target', target)
            # Hold the world of the last frame still: no Bot moves.
            last = death_end + 29
            live = dict(((1, actor), state['team']) for actor, state in runtime.states.items())
            live.update(((0, player['id']), player['team']) for player in players_at(last))

            def held(now):
                snapshot, unused_aggregate, contacts, radio, unused_memory = step(
                    last, now, players_at(last), False)
                # Each Bot's visible targets, every enemy pair's detection and
                # fire sequence, the live team spots, the Bots each radio
                # actor remembers and each observer's live radio observations.
                return snapshot, [
                    _visible(contacts),
                    sorted([_signed(row[0]), _signed(row[1]), int(row[3]), row[4]]
                           for row in snapshot[3]),
                    sorted([row[0], _signed(row[1])] for row in snapshot[4] if row[2] > now),
                    radio,
                    sorted([_signed(observer), sorted(_signed(row[0]) for row in targets
                                                      if row[1] > now)]
                           for observer, targets in snapshot[1]
                           if any(row[1] > now for row in targets))]
            start = (last + 1) * .1
            settled, now = self.hold(held, live, start,
                                     start + _input_delay(owners[-1]._config.values()))
            for part, value in zip(('contacts', 'detections', 'team', 'radio', 'memory'), settled):
                self.check('%s.settled.%s' % (name, part), value)
            # Last Effort in the settled world: step until human 1 sees Bot 13
            # directly, end its life as the scenario does, and require its
            # report of exactly those targets until the lease ends.
            deadline = timeit.default_timer() + HOLD_SECONDS
            while True:
                now += .1
                memory = step(last, now, players_at(last), False)[4]
                retained = set(tuple(key) for key in memory[(0, 1)][4])
                if (1, 13) in retained:
                    break
                assert timeit.default_timer() < deadline, 'human 1 never saw Bot 13 directly'
            death = now + .1
            for count in range(int(effort_duration * 10) + 3):
                now = death + count * .1
                unused_snapshot, aggregate, unused_contacts, unused_radio, memory = step(
                    last, now, players_at(last, dead=True), False)
                if effort_duration:
                    assert memory[(0, 1)][2][2] == death + effort_duration, 'humans.last_effort_until'
                if now < death + effort_duration:
                    assert reported(aggregate) == retained, ('humans.last_effort_retained', count)
                else:
                    assert not reported(aggregate), ('humans.last_effort_ended', count)
        finally:
            facade._pose = project_pose
        self.visibility_queries += sight.requests
        owners[-1].detach()
        self.backend.sim_close(owners[-1].handle)
        runtime.sight_owner.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extension', required=True)
    parser.add_argument('--client-scripts', default=os.path.join(
        os.path.dirname(HERE), 'src', 'res', 'scripts', 'client'))
    args = parser.parse_args()
    assert sys.version_info[:2] == (2, 7), 'Run with the pinned CPython 2.7 interpreter'
    facade = load_sources(args.client_scripts)
    from gui.mods.offline_lan_0922 import loadout
    loadout.attribute_factors = (
        lambda *unused_args, **unused_kwargs: copy.deepcopy(BOT_FACTORS))
    backend = imp.load_dynamic('offline_math_batch_native', args.extension)
    sys.path.insert(0, HERE)
    from native_fixed_vectors import Vectors
    checker = Checker(backend, facade, Vectors('simulation_control'))
    recorded = checker.perception()
    checker.perception(materialized=True, expected=recorded)
    print('Contact query/projection mean ms tuple/fused:',
          *(sum(v)*1000./len(v) for v in checker.contact_bridge_cost))
    checker.projection_cases()
    checker.projection_cache_cases()
    checker.human_cases()
    checker.human_cases(5.0)
    checker.human_cases(0.0)
    fixed_vectors = checker.vectors.finish()
    print(json.dumps(dict(ok=True, fixed_vectors=fixed_vectors,
        comparisons=checker.comparisons, settle_frames=checker.settle_frames,
        perception_actors=PERCEPTION_ACTORS, perception_frames=PERCEPTION_FRAMES,
        contacts=checker.contacts, visibility_queries=checker.visibility_queries,
        human_frames=checker.human_frames,
        radio_summaries=checker.radio_summaries,
        lifecycle_checks=checker.lifecycle_checks,
        maximum_difference=checker.maximum_difference), sort_keys=True))


if __name__ == '__main__':
    main()
