"""The reviewed native extension, built for the test interpreter.

The client tests call the real native operations through a Python 3 host
build of the shipping sources (tools/build_native_test_extension.py). A test
installs it the way the game loads it: as the backend of native_math. The
test fake (native_fake) stays for the tests that script a rejection.

TerrainNavigator searches with the real native navigation, as in the game.
Its searches finish on native worker threads, so a test that needs a route
waits for them with settle_navigation. A test that needs a search to stay
pending holds its results with hold_navigation.

Bot sight is native as well: a test BotRuntime sees through the real
native sight frontier, whose pair preparation also runs on worker threads.
SightOwner stands in for the BattleRuntime that owns that frontier.
"""
import importlib.machinery
import importlib.util
import inspect
import itertools
import math
import os
import struct
import sysconfig
import time
import types
import unittest

import bot_descriptor_resolvers
import native_fake
from gui.mods.offline_lan_0922 import native_math


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_module = None


def path():
    """WOT_NATIVE_TEST_EXTENSION, or the build script's default output."""
    return os.environ.get('WOT_NATIVE_TEST_EXTENSION') or os.path.join(
        ROOT, 'build', 'native-test',
        native_math.MODULE_NAME + sysconfig.get_config_var('EXT_SUFFIX'))


def load():
    """Load the extension once per process."""
    global _module
    if _module is None:
        location = path()
        if not os.path.isfile(location):
            raise RuntimeError(
                'The native test extension is missing at %s; build it with '
                'tools/build_native_test_extension.py' % location)
        loader = importlib.machinery.ExtensionFileLoader(
            native_math.MODULE_NAME, location)
        spec = importlib.util.spec_from_file_location(
            native_math.MODULE_NAME, location, loader=loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        _module = module
    return _module


class Overrides(object):
    """The extension with the operations a test names replaced.

    ``script(method, function)`` replaces a whole method;
    ``script_op(method, opcode, function)`` replaces one opcode and passes the
    remaining arguments, as in native_fake. Every other call reaches the
    extension unchanged.
    """

    def __init__(self, backend):
        self._backend = backend
        self._methods = {}
        self._opcodes = {}

    def script(self, method, function):
        self._methods[method] = function

    def script_op(self, method, opcode, function):
        self._opcodes[(method, opcode)] = function

    def __getattr__(self, name):
        real = getattr(self._backend, name)

        def call(*args):
            if name in self._methods:
                return self._methods[name](*args)
            # An opcode is an int; other methods take a dict or a tuple first.
            if args and isinstance(args[0], int) and (
                    name, args[0]) in self._opcodes:
                return self._opcodes[(name, args[0])](*args[1:])
            return real(*args)
        call.__name__ = name
        return call


def backend():
    """The extension, with no operation scripted."""
    return Overrides(load())


def settle_navigation(navigator, now, timeout=30.0):
    """Drain the navigator's native searches until none is pending.

    The searches run on native worker threads. This polls their owner, which
    also answers their engine queries, until every search has finished, and
    fails after the timeout instead of waiting forever. It calls the owner's
    own advance, so it also delivers results that hold_navigation holds.
    """
    owner = navigator._native_navigation
    deadline = time.monotonic() + float(timeout)
    while navigator.searches:
        type(owner).advance(owner, now, navigator.search_frame_budget)
        for key, search in list(navigator.searches.items()):
            if search.done:
                navigator._finish_search(key, search, now)
        if navigator.searches and time.monotonic() > deadline:
            raise AssertionError('native navigation did not finish %r' %
                                 sorted(navigator.searches, key=repr))
        if navigator.searches:
            time.sleep(0.001)


_NATIVE_PATHS = itertools.count(1)


def native_path(navigator, start, goal, now=1.0, max_expansions=4096,
                prefer_clearance=False, **options):
    """Run one native search to completion and return its published path.

    The search goes through the navigator's own native owner, so it sees the
    grid's wrecks, timed edge failures and native-review cells. ``options``
    are the remaining NativeNavigation.submit arguments.
    """
    key = ('native_path', next(_NATIVE_PATHS))
    navigator.searches[key] = navigator._native_navigation.submit(
        start, goal, now, max_expansions, prefer_clearance, **options)
    navigator.search_times[key] = float(now)
    settle_navigation(navigator, now)
    return navigator.paths.get(key)


def hold_navigation(test_case, navigator):
    """Deliver no native search result until settle_navigation.

    The navigator's own frames stop answering its searches' engine queries
    and collecting their results, so a search stays pending through them
    whatever the speed of the worker threads. A test that settles after
    each simulated frame receives every route exactly one frame after it
    was requested.
    """
    owner = navigator._native_navigation
    owner.advance = lambda unused_now, unused_query_budget: None
    test_case.addCleanup(owner.__dict__.pop, 'advance', None)


def install(test_case, module=native_math):
    """Install the extension for one test; return its overrides."""
    result = backend()
    test_case.addCleanup(native_fake._swap(module, result))
    return result


def open_simulation(test_case, runtime, generation=1):
    """Open the round's native simulation for a BotRuntime built by hand.

    battle_start opens it in the game. A test that fills the runtime's states
    and gun, ammo and burst states itself opens it afterwards; the simulation
    installs those weapon states as the round start does.
    """
    from gui.mods.offline_lan_0922 import native_simulation
    if runtime.round_id is None:
        # The round a hand-built runtime plays; battle_start sets it.
        runtime.round_id = 1
    simulation = native_simulation.NativeSimulation.create(runtime, generation)
    runtime._native_generation = generation
    runtime._native_simulation = simulation
    test_case.addCleanup(simulation.close)
    return simulation


def native_weapons(test_case, actors):
    """A native weapon store holding Bot weapon states a test built.

    ``actors`` maps a Bot id to ``(state, gun, ammo, burst)`` built as the
    round start builds them (``_BotGunState``, ``_BotAmmoState``,
    ``BurstClock``). Return ``(runtime, weapons)``: the runtime's containers
    then hold the native facades the store keeps current.
    """
    import types
    from gui.mods.offline_lan_0922 import native_weapons as weapons_module
    backend = native_math._load()
    runtime = types.SimpleNamespace(
        states={}, _gun_states={}, _ammo_states={}, _burst_states={},
        _pending_launches=[], _descriptors={})
    for actor_id, (state, gun, ammo, burst) in actors.items():
        runtime.states[actor_id] = state
        runtime._gun_states[actor_id] = gun
        runtime._ammo_states[actor_id] = ammo
        runtime._burst_states[actor_id] = burst
    handle = backend.sim_open(1, 1)
    weapons = weapons_module.NativeWeapons(runtime, backend, handle)
    test_case.addCleanup(backend.sim_close, handle)
    test_case.addCleanup(weapons.detach)
    weapons.install_all()
    return runtime, weapons


def install_module(module=native_math):
    """Install the extension for every test of the calling module.

    The whole suite also runs in one process, so the previous backend is
    restored after the module's last test.
    """
    result = backend()
    unittest.addModuleCleanup(native_fake._swap(module, result))
    return result


def _float32(value):
    return struct.unpack('f', struct.pack('f', float(value)))[0]


class _Vector3(object):
    """The Math.Vector3 operations the native sight frontier calls."""

    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = _float32(x), _float32(y), _float32(z)

    def __sub__(self, other):
        return _Vector3(self.x - other.x, self.y - other.y, self.z - other.z)

    @property
    def length(self):
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)


# Without descriptor checkpoints the native frontier looks from one eye point
# this high above the observer's pose at one point this high on the target.
_EYE_HEIGHT = 2.0
_TARGET_HEIGHT = 1.5


class SightOwner(object):
    """The BattleRuntime part the native sight frontier reads.

    BattleRuntime installs itself as its BotRuntime's sight owner; this owner
    stands in for it around a test runtime. Its world has no foliage, no
    destructible and no vehicle descriptor, so the frontier casts one ray per
    pair, from an eye point above the observer to a point on the target.
    ``sees`` decides that ray: None is a world without obstacles; otherwise
    ``sees(source, target)`` receives the observer's state and the target's
    template, as the native control keeps them, and returns True for a clear
    line. ``rays`` records each cast ray as (source id, target id).
    """

    def __init__(self, runtime, sees=None):
        self._bots = runtime
        self._avatar = types.SimpleNamespace(spaceID=1)
        self._generation = 1
        self._foliage = None
        self._destructibles = None
        self._records = {}
        self._native_visibility = None
        self._native_visibility_owner = None
        self._runtime = types.SimpleNamespace(
            bigworld=types.SimpleNamespace(wg_collideSegment=self._collide),
            math=types.SimpleNamespace(Vector3=_Vector3))
        self.sees = sees
        self.rays = []
        self.errors = []

    def _optional_feature_enabled(self, unused_name):
        return False

    def _server_entity(self, unused_identity):
        return None

    def _sight_collision_filter(self):
        return None

    def _turret_server_time_ms(self):
        return 0

    def _nearest(self, rows, point, height):
        from gui.mods.offline_lan_0922.native_visibility import _pose

        def distance(row):
            x, y, z = (float(value) for value in _pose(row[1])[0])
            return ((x - point.x) ** 2 + (y + height - point.y) ** 2 +
                    (z - point.z) ** 2)
        ranked = sorted((distance(row), row[0]) for row in rows)
        if (self.sees is not None and len(ranked) > 1 and
                ranked[1][0] - ranked[0][0] < 1e-4):
            # sees() would decide this ray for the wrong pair.
            self.errors.append('two actors share the ray end at %r' % (
                (point.x, point.y, point.z),))
        return ranked[0][1]

    def _collide(self, unused_space, start, end, unused_flags, *unused_filter):
        control = self._bots._native_simulation.control
        source_key = self._nearest(control._sources.items(), start, _EYE_HEIGHT)
        target_key = self._nearest(control._templates.items(), end,
                                   _TARGET_HEIGHT)
        source = (self._bots.states[source_key[1]] if source_key[0] == 1
                  else control._sources[source_key])
        target = control._templates[target_key]
        self.rays.append((source_key[1], target_key[1]))
        if self.sees is None or self.sees(source, target):
            return None
        middle = _Vector3((start.x + end.x) * 0.5, (start.y + end.y) * 0.5,
                          (start.z + end.z) * 0.5)
        return middle, _Vector3(0.0, 1.0, 0.0)

    def close(self):
        service = self._native_visibility
        self._native_visibility = None
        if service is not None:
            service.close()


def until_seen(owner, step, pairs, settled=None, seconds=5.0):
    """Call ``step(attempt)`` until the sight frontier has answered ``pairs``.

    The native frontier prepares a pair on a worker thread and answers it in
    a later control frame. ``pairs`` are (source id, target id) rays the
    answer casts; a pair within 50 m or beyond detection casts none. Return
    the result of the first step, from the one that answered the last pair
    on, for which ``settled(result)`` also holds.
    """
    deadline = time.monotonic() + seconds
    start = len(owner.rays)
    attempt = 0
    while True:
        result = step(attempt)
        if set(pairs) <= set(owner.rays[start:]) and (
                settled is None or settled(result)):
            return result
        attempt += 1
        if time.monotonic() > deadline:
            raise AssertionError('the sight frontier did not answer %r' % (
                sorted(set(pairs) - set(owner.rays[start:])),))


def sight(test_case, runtime, sees=None):
    """Install a SightOwner as ``runtime``'s sight owner; return it."""
    owner = SightOwner(runtime, sees)
    previous = runtime.sight_owner
    if previous is not None:
        previous.close()
    runtime.sight_owner = owner
    test_case.addCleanup(owner.close)
    test_case.addCleanup(lambda: test_case.assertEqual([], owner.errors))
    return owner


# BotRuntime calls each injected probe with exactly this many arguments.
_PROBE_ARGUMENTS = {
    'direction_probe': 8,
    'world_receipt_probe': 5,
    'firing_lane_probe': 2,
    'friendly_lane_probe': 5,
    'artillery_friendly_lane_probe': 5,
    'direct_launch_origin_probe': 7,
}


def bot_runtime(test_case, factory, *args, sees=None, **kwargs):
    """Build a BotRuntime as BattleRuntime builds and installs it.

    ``factory`` is the BotRuntime class of the client package the test
    loaded. Every required probe the test does not pass answers as a world
    without obstacles (bot_descriptor_resolvers.probes), and a SightOwner
    whose rays ``sees`` decides becomes its sight owner. BotRuntime reads
    some probe errors as a blocked answer, so a probe that cannot take the
    production arguments fails here instead.
    """
    for name, probe in bot_descriptor_resolvers.probes().items():
        kwargs.setdefault(name, probe)
    built = []
    for name, probe in bot_descriptor_resolvers.composed_probes(built).items():
        kwargs.setdefault(name, probe)
    # The fixtures' battle map; a test on another map passes its graph.
    if 'baked_graph' not in kwargs:
        kwargs['baked_graph'] = bot_descriptor_resolvers.navigation_graph(
            '01_karelia')
    for name, count in _PROBE_ARGUMENTS.items():
        probe = kwargs.get(name)
        if probe is None:
            continue
        try:
            signature = inspect.signature(probe)
        except (TypeError, ValueError):
            continue
        try:
            signature.bind(*(None,) * count)
        except TypeError as error:
            raise TypeError('%s must take %d arguments: %s' % (
                name, count, error))
    runtime = factory(*args, **kwargs)
    built.append(runtime)
    sight(test_case, runtime, sees)
    return runtime
