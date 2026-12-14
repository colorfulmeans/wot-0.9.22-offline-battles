"""Complete CPython2 navigation-oracle conformance against fixed vectors.

Uses real TerrainGrid/BattleRuntime callers with analytic engine capabilities.
Each case's result, ordered engine queries, cache and pending set are compared
with vectors recorded from the reviewed native build (native_fixed_vectors).
No claim about Windows engine, timing, rendering or translated x86 performance.
"""
from __future__ import print_function
import argparse
import gc
import imp
import json
import math
import os
import random
import struct
import sys
import threading
import time
import types

sys.dont_write_bytecode = True
parser = argparse.ArgumentParser()
parser.add_argument('extension')
parser.add_argument('--output')
options = parser.parse_args()
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(root, 'tools'))
from native_fixed_vectors import Vectors
client = os.path.join(root, 'src/res/scripts/client')
sys.path.insert(0, client)
for name in ('gui', 'gui.mods'):
    package = types.ModuleType(name)
    package.__path__ = [os.path.join(client, *name.split('.'))]
    sys.modules[name] = package
from gui.mods.offline_lan_0922.battle_runtime import BattleRuntime
from gui.mods.offline_lan_0922.ai.navigation import (
    BAKED_FORMAT_NAME, BAKED_FORMAT_VERSION, NAVIGABLE_WATER_DEPTH, TerrainGrid)
from gui.mods.offline_lan_0922 import native_navigation_query as query, worker_diagnostics as diagnostic
backend = imp.load_dynamic('offline_math_batch_native', options.extension)


def obj(**values):
    result = type('OwnerComponent', (object,), {})()
    result.__dict__.update(values)
    return result


def fp32(value):
    return struct.unpack('<f', struct.pack('<f', float(value)))[0]


class Vector(object):
    __slots__ = ('x', 'y', 'z')
    def __init__(self, x, y, z):
        self.x, self.y, self.z = fp32(x), fp32(y), fp32(z)


def xyz(value):
    return value.x, value.y, value.z


class Engine(object):
    def __init__(self, scenario, record=True):
        self.scenario = scenario
        self.record = record
        self.calls = []
        self.rays = 0
        self.waters = 0
        self.owner_thread = threading.current_thread().ident

    def wg_collideSegment(self, space, start, end, flags, keep):
        assert threading.current_thread().ident == self.owner_thread
        self.rays += 1
        surface_checks = []
        hit = None
        s = self.scenario
        if s.get('ray_failure') == self.rays:
            if self.record:
                self.calls.append(('ray_error', space, xyz(start), xyz(end), flags))
            raise RuntimeError('fixture engine query failed')
        vertical = start.x == end.x and start.z == end.z
        if vertical and not s.get('missing'):
            plane = s.get('gx', 0.) * start.x + s.get('gz', 0.) * start.z
            layers = list(s.get('layers', ())) + [(plane, 1.)]
            candidates = [(height, ny) for height, ny in layers if end.y <= height <= start.y]
            candidates.sort(reverse=True)
            for height, ny in candidates:
                surface = (0, 0, 0, 1)
                accepted = bool(keep(*surface))
                surface_checks.append((surface, accepted))
                if accepted:
                    hit = (Vector(start.x, height, start.z), Vector(0., ny, 0.), 0)
                    break
        elif not vertical and s.get('surfaces'):
            for surface in s['surfaces']:
                accepted = bool(keep(*surface))
                surface_checks.append((surface, accepted))
                if accepted:
                    hit = (Vector((start.x + end.x) * .5, (start.y + end.y) * .5,
                                  (start.z + end.z) * .5), Vector(0., 0., 1.), surface[0])
                    break
        if s.get('short_hit') and vertical:
            hit = (Vector(start.x, 0., start.z),)
        if self.record:
            values = None if hit is None else tuple(xyz(value) if isinstance(value, Vector) else value for value in hit)
            self.calls.append(('ray', space, xyz(start), xyz(end), flags, surface_checks, values))
        return hit

    def wg_collideWater(self, start, end, flag):
        assert threading.current_thread().ident == self.owner_thread
        self.waters += 1
        s = self.scenario
        if self.record:
            self.calls.append(('water', xyz(start), xyz(end), flag))
        if s.get('water_failure'):
            raise RuntimeError('fixture water failed')
        if s.get('water_none'):
            return None
        return 20.0 - s.get('water', 0.)


def fixture(scenario, record=True, cell=18.):
    engine = Engine(scenario, record)
    owner = BattleRuntime.__new__(BattleRuntime)
    owner._avatar = obj(spaceID=7)
    owner._config = None
    owner._bots = None
    def construct(x, y, z):
        if scenario.get('water_vector_failure') and y > 15.:
            raise RuntimeError('fixture water vector failed')
        return Vector(x, y, z)
    owner._runtime = obj(bigworld=engine, math=obj(Vector3=construct if scenario.get('water_vector_failure') else Vector))
    from gui.mods.offline_lan_0922 import destructibles_sensor
    owner._destructibles = destructibles_sensor
    # The segment proof reads only the cell size from the baked graph.
    graph = dict(format=BAKED_FORMAT_NAME, version=BAKED_FORMAT_VERSION,
                 origin=(0., 0.), cell_size=cell, width=1, height=1,
                 heights_mm=(0,), links=(0,))
    grid = TerrainGrid(owner._navigation_ground, owner._navigation_obstacle,
                       baked_graph=graph)
    grid.native_query_oracle = query.Oracle(owner, backend)
    return owner, grid, engine


CASES = [({}, (0., 0., 0.), (0., 0., 12.))]
for degrees in (22.5, 24.99, 25.01, 26.0, 27.5):
    for sign in (-1., 1.):
        CASES.append(({'gz': sign * math.tan(math.radians(degrees)),
                       'expected_clear': degrees < 25.0},
                      (0., 0., 0.), (0., 0., 12.)))
for key, value in (
        ('missing', True), ('ray_failure', 1), ('ray_failure', 2), ('short_hit', True),
        ('gx', .37), ('gz', .39), ('gz', -.41), ('water', .90), ('water', .91),
        ('water', NAVIGABLE_WATER_DEPTH), ('water', NAVIGABLE_WATER_DEPTH + .01),
        ('water_failure', True), ('water_none', True), ('water_vector_failure', True),
        ('layers', [(6., 1.), (5., 1.)]),
        ('layers', [(6., 1.), (5., 1.), (4., 0.)]),
        ('layers', [(2., 0.)])):
    CASES.append(({key: value}, (0., 0., 0.), (0., 0., 12.)))
for material in (70, 71, 85, 86, 87, 100):
    CASES.append(({'surfaces': [(material, 0, 17, 2)]}, (0., 0., 0.), (3., 0., 12.)))
CASES.extend([
    ({'surfaces': [(long(71), 0, 17, 2), (long(86), long(0), long(18), long(2))]}, (0., 0., 0.), (3., 0., 12.)),
    ({'surfaces': [(71, True, 17, 2)]}, (0., 0., 0.), (3., 0., 12.)),
    ({'surfaces': [(71., 0, 17, 2)]}, (0., 0., 0.), (3., 0., 12.)),
    ({}, (0., 0., 0.), (0., 0., 0.)),
    ({}, (0., 0., 0.), (0., 0., 300.))])
rng = random.Random(9221513)
for unused in range(250):
    start = (rng.uniform(-300., 300.), rng.uniform(-2., 2.), rng.uniform(-300., 300.))
    end = (start[0] + rng.uniform(-28., 28.), start[1], start[2] + rng.uniform(-28., 28.))
    CASES.append(({'gx': rng.uniform(-.15, .15), 'gz': rng.uniform(-.15, .15)}, start, end))

vectors = Vectors('check_native_navigation_query')
checks = []
ray_count = water_count = 0
for index, (scenario, start, end) in enumerate(CASES):
    owner, grid, engine = fixture(scenario)
    grid._native_review_pending = set()
    result = grid._native_segment_clear(start, end)
    # A second call performs exactly the existing cache/pending law.
    again = grid._native_segment_clear(start, end)
    row = (result, again, engine.calls,
           sorted(grid._native_review_cache.items()),
           sorted(grid._native_review_pending))
    if 'expected_clear' in scenario:
        assert result == scenario['expected_clear'], (
            'navigation_25_degree_boundary', scenario, row)
    if scenario.get('water', 0.) > NAVIGABLE_WATER_DEPTH:
        # A measured forbidden water depth is a known blocker: cached False,
        # never pending, and the oracle answers status 0.
        assert not row[4] and [value for unused, value in row[3]] == [False]
        owner, grid, engine = fixture(scenario)
        assert grid.native_query_oracle.run(start, end, grid.cell_size,
                                           grid.max_grade_up, grid.max_grade_down)[0] == 0
    vectors.check('case %d %r' % (index, scenario), row)
    checks.append({'index': index, 'result': result, 'queries': len(engine.calls)})
    ray_count += sum(call[0] == 'ray' for call in row[2])
    water_count += sum(call[0] == 'water' for call in row[2])
vector_count = vectors.finish()

# Detailed native scopes remain balanced, including a raw engine exception.
for failure in (False, True):
    owner, grid, engine = fixture({'ray_failure': 1} if failure else {})
    d = diagnostic.WorkerCombatDiagnostics(time.clock)
    d.begin_frame(1, 1., 'fixture')
    def run():
        d.begin_slice(.1, True, True)
        d.actor(5)
        result = grid._native_segment_clear((0., 0., 0.), (0., 0., 12.))
        d.actor(None)
        return result
    result = diagnostic.call(d, 'fixture.caller', run)
    frame = d.finish_frame()
    assert frame is not None and d.enabled and not d._stack
    assert frame['stages']['native.navigation.ray']['calls'] == engine.rays
    assert frame['counts']['native.navigation.ray_queries'] == engine.rays
    assert frame['actors'][0]['bot'] == 5
    assert result == (not failure)

# The current owner/space/round must still own this exact oracle.
owner, grid, engine = fixture({})
oracle = grid.native_query_oracle
owner._avatar = obj(spaceID=7)
assert oracle.run((0., 0., 0.), (0., 0., 8.), 18., .48, .38) == (-1, 0, 0)
assert not engine.calls
owner, grid, engine = fixture({})
owner._avatar.spaceID = 8
assert grid.native_query_oracle.run((0., 0., 0.), (0., 0., 8.), 18., .48, .38) == (-1, 0, 0)
assert not engine.calls
owner, grid, engine = fixture({})
owner._bots = object()
assert grid.native_query_oracle.run((0., 0., 0.), (0., 0., 8.), 18., .48, .38) == (-1, 0, 0)
assert not engine.calls

# Repeated borrowed capability reads must not retain input/engine objects.
owner, grid, engine = fixture({}, record=False)
oracle = grid.native_query_oracle
args = ((0., 0., 0.), (0., 0., 8.), 18., .48, .38)
gc.collect()
refs = tuple(sys.getrefcount(v) for v in oracle._capabilities)
for unused in range(500):
    assert oracle.run(*args)[0] == 1
gc.collect()
assert refs == tuple(sys.getrefcount(v) for v in oracle._capabilities)
first_cpu = backend.thread_cpu_seconds()
for unused in range(10000):
    math.sqrt(3.)
last_cpu = backend.thread_cpu_seconds()
assert isinstance(first_cpu, float) and last_cpu >= first_cpu

result = {'python': sys.version, 'extension': os.path.abspath(options.extension), 'cases': len(CASES),
          'fixed_vector_rows': vector_count,
          'known_deepwater_status_zero_cached_false_not_pending': True,
          'ray_calls': ray_count, 'water_calls': water_count,
          'diagnostic_balanced_success_and_failure': True,
          'borrowed_refs_unchanged': True, 'stale_avatar_space_and_round_no_queries': True,
          'thread_cpu_seconds': [first_cpu, last_cpu],
          'limitations': ['Actual Python callers; engine is analytic fake, not BigWorld timing.',
                         'No native Windows or FPS claim.']}
if options.output:
    with open(options.output, 'w') as output:
        json.dump(result, output, indent=2)
print(json.dumps(result, indent=2))
