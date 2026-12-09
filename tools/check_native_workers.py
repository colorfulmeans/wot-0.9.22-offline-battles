"""CPython 2 host conformance for the in-process native worker pool.

Usage: python2.7 tools/check_native_workers.py EXTENSION [CLIENT_SCRIPTS]
This proves owned-data scheduling and fixed-vector parity, not BigWorld or
Windows frame pacing. All waits require acknowledgements and have deadlines.
"""
from __future__ import print_function
import copy
import gc
import imp
import math
import os
import sys
import threading
import time
import types

sys.dont_write_bytecode = True
client_scripts = (sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'src', 'res', 'scripts', 'client'))
sys.path.insert(0, client_scripts)
for name in ('gui', 'gui.mods'):
    package = types.ModuleType(name)
    package.__path__ = [os.path.join(client_scripts, *name.split('.'))]
    sys.modules[name] = package
from gui.mods.offline_lan_0922.ai import navigation
from gui.mods.offline_lan_0922 import foliage, spotting, native_navigation_query
backend = imp.load_dynamic('offline_math_batch_native', sys.argv[1])
owner = threading.current_thread().ident
checks = [0]


def equal(actual, expected):
    if isinstance(expected, (tuple, list)):
        assert isinstance(actual, (tuple, list)) and len(actual) == len(expected), (actual, expected)
        for first, second in zip(actual, expected):
            equal(first, second)
    else:
        assert abs(float(actual)-float(expected)) <= 1.e-7 * max(1., abs(float(expected))), (actual, expected)
    checks[0] += 1


def graph_for(width=19, height=13, blocked=(), shallow=(), slope=False):
    blocked = set(blocked)
    heights = [None if (x, z) in blocked else (x*200 if slope else 0)
               for z in range(height) for x in range(width)]
    links = []
    for z in range(height):
        for x in range(width):
            mask = 0
            if (x, z) not in blocked:
                for bit, (dx, dz, unused) in enumerate(navigation.TerrainGrid._NEIGHBOURS):
                    a, b = x+dx, z+dz
                    if 0 <= a < width and 0 <= b < height and (a, b) not in blocked:
                        mask |= 1 << bit
            links.append(mask)
    return dict(format=navigation.BAKED_FORMAT_NAME, version=navigation.BAKED_FORMAT_VERSION,
                origin=[0., 0.], cell_size=4., width=width, height=height,
                heights_mm=heights, links=links,
                hazards=[2 if (x, z) in blocked else 4 if (x, z) in shallow else 0
                         for z in range(height) for x in range(width)],
                bounds=[-2., -2., (width-1)*4.+2., (height-1)*4.+2.])


class SceneCorridor(object):
    """The worker's corridor oracle for these flat graphs: a fixed receipt
    from the scene's own blocker, clear where there is none."""
    last_receipt = {'reason': 'fixed_scene'}

    def __init__(self, blocked=None):
        self.blocked = blocked

    def run(self, start, end, *unused, **unused_keywords):
        if self.blocked is not None and self.blocked(start, end, 2.15):
            return (0, 0, 0)
        return (1, 0, 0)


def grid_for(graph):
    grid = navigation.TerrainGrid(lambda *unused: 0.,
                                  lambda *unused: False, baked_graph=graph)
    grid.native_query_oracle = SceneCorridor()
    return grid


def graph_values(graph, grid):
    return [graph['origin'][0], graph['origin'][1], graph['cell_size'],
            graph['width'], graph['height'], graph['heights_mm'], graph['links'],
            graph['hazards'], graph['bounds'], grid._baked_max_grade,
            grid.heuristic_weight]


def search_values(grid, job_id, start, goal, maximum=4096,
                  clearance=True, edges=(), hard=(), world=()):
    return [job_id, list(start), list(goal), maximum, clearance,
            list(edges), list(hard), list(world), sorted(grid._native_review_cells),
            grid.static_hull_revision]


def nav_wait(context, identities, grid, receipts=None, waves=None):
    done = {}
    deadline = time.time()+15.
    while len(done) < len(identities):
        complete, queries, stats = backend.nav_poll(context)
        assert stats[5] == 2
        for row in complete:
            assert row[0] in identities and row[0] not in done
            assert row[1] in ('done', 'cancelled') and row[5] >= 0.
            done[row[0]] = row
        answers = []
        if queries and waves is not None:
            waves.append(len(queries))
        for identity, job_id, start, end in queries:
            assert threading.current_thread().ident == owner
            assert job_id in identities
            if receipts is not None:
                assert identity not in receipts
                receipts.add(identity)
            answers.append((identity, grid._native_segment_clear(start, end)))
        if answers:
            assert backend.nav_answer(context, answers)
        assert time.time() < deadline, 'Navigation acknowledgement timed out'
        if len(done) < len(identities):
            time.sleep(.001)
    return done


def navigation_checks():
    from native_fixed_vectors import Vectors
    vectors = Vectors('workers_navigation')
    cases = [graph_for(slope=True),
             graph_for(blocked=[(9, z) for z in range(13) if z not in (2, 3)]),
             graph_for(7, 1, shallow=[(3, 0)]),
             graph_for(blocked=[(9, z) for z in range(13)])]
    for index, graph in enumerate(cases):
        grid = grid_for(graph)
        start = grid.point_for((1, 0), grid._baked_cell_height((1, 0)))
        goal_cell = (graph['width']-2, graph['height']-1)
        goal = grid.point_for(goal_cell, grid._baked_cell_height(goal_cell))
        maximum = 8 if index == 0 else 4096
        data = graph_values(graph, grid)
        refs = [sys.getrefcount(value) for value in (data, data[5], data[6])]
        context = backend.nav_open(data)
        assert context is not None
        assert refs == [sys.getrefcount(value) for value in (data, data[5], data[6])]
        arguments = search_values(grid, 1, start, goal, maximum)
        before = copy.deepcopy(arguments)
        references = [sys.getrefcount(value) for value in (arguments[1], arguments[2])]
        assert backend.nav_submit(context, *arguments)
        assert before == arguments
        assert references == [sys.getrefcount(value) for value in (arguments[1], arguments[2])]
        # Mutating every borrowed source after admission must not alter work.
        arguments[1][:] = [800., 500., 800.]
        arguments[2][:] = [900., 500., 900.]
        data[5][:] = [None]*len(data[5])
        del data, arguments
        gc.collect()
        row = nav_wait(context, [1], grid)[1]
        assert row[1] == 'done'
        vectors.check('graph.%d' % index, row[2])
        checks[0] += 1
        assert backend.nav_close(context) and backend.nav_close(context)
        assert backend.nav_poll(context)[0:2] == ((), ())

    graph = graph_for()
    grid = grid_for(graph)
    grid._native_review_cells = set((x, z) for x in range(19) for z in range(13))
    start, goal = (4., 0., 4.), (60., 0., 40.)
    context = backend.nav_open(graph_values(graph, grid))
    assert backend.nav_submit(context, *search_values(grid, 11, start, goal))
    receipts = set()
    waves = []
    expected = nav_wait(context, [11], grid, receipts, waves)[11][2]
    vectors.check('review', expected)
    checks[0] += 1
    assert receipts, 'Review region must issue main-thread corridor queries'
    assert len(waves) == 1, 'A clear reviewed route must be proved in one batch'
    # Cancel while awaiting native proof, then submit the same actor job ID.
    assert backend.nav_submit(context, *search_values(grid, 12, start, goal))
    deadline = time.time()+10.
    old_queries = ()
    while not old_queries:
        completed, old_queries, unused = backend.nav_poll(context)
        assert not completed
        assert time.time() < deadline
        if not old_queries: time.sleep(.001)
    assert backend.nav_cancel(context, [12])
    assert backend.nav_answer(context, [(row[0], True) for row in old_queries])
    assert nav_wait(context, [12], grid)[12][1:3] == ('cancelled', ())
    assert backend.nav_submit(context, *search_values(grid, 12, start, goal))
    backend.nav_answer(context, [(row[0], False) for row in old_queries])
    equal(nav_wait(context, [12], grid)[12][2], expected)
    assert backend.nav_submit(context, *search_values(grid, 13, start, goal))
    assert backend.nav_close(context)
    assert backend.nav_answer(context, [(row[0], True) for row in old_queries])
    assert backend.nav_poll(context)[0:2] == ((), ())
    fresh = backend.nav_open(graph_values(graph, grid))
    assert fresh != context
    assert backend.nav_submit(fresh, *search_values(grid, 13, start, goal))
    equal(nav_wait(fresh, [13], grid)[13][2], expected)
    backend.nav_close(fresh)

    context = backend.nav_open(graph_values(graph, grid))
    assert backend.nav_submit(context, *search_values(grid, 15, start, goal))
    deadline = time.time()+10.
    selected_queries = ()
    while not selected_queries:
        completed, selected_queries, unused = backend.nav_poll(context)
        assert not completed
        assert time.time() < deadline
        if not selected_queries: time.sleep(.001)
    expected_edges = set((tuple(a), tuple(b)) for a, b in zip(expected, expected[1:])
                         if math.hypot(a[0]-b[0], a[2]-b[2]) >= .25 and grid._needs_native_review(a, b))
    assert set((tuple(row[2]), tuple(row[3])) for row in selected_queries) == expected_edges, (
        'Only the final selected route needs engine proof', selected_queries, expected)
    assert backend.nav_answer(context, [(row[0], True) for row in selected_queries[:-1]])
    completed, extra_queries, stats = backend.nav_poll(context)
    assert not completed and not extra_queries and stats[2] == 1, 'Unverified path prefix escaped'
    assert backend.nav_answer(context, [(selected_queries[-1][0], True)])
    equal(nav_wait(context, [15], grid)[15][2], expected)
    backend.nav_close(context)

    # Unknown streaming columns must remain pending in the same owned jobs,
    # rather than rejecting A* edges or publishing failed paths with cooldown.
    missing = [True]
    deep_water = [False]
    def streaming_ground(*unused):
        return None if missing[0] else 0.
    waiting_grid = navigation.TerrainGrid(streaming_ground, lambda *unused: False,
                                        baked_graph=graph)
    waiting_grid._native_review_cells = set(grid._native_review_cells)
    class Vector(object):
        def __init__(self, x, y, z): self.x, self.y, self.z = x, y, z
    class StreamingEngine(object):
        def wg_collideSegment(self, space, first, last, flags, keep):
            assert threading.current_thread().ident == owner
            if missing[0] or first.x != last.x or first.z != last.z: return None
            return Vector(first.x, 0., first.z), Vector(0., 1., 0.)
        def wg_collideWater(self, first, last, flags): return 19.09 if deep_water[0] else 20.
    oracle_owner = types.ModuleType('navigation_oracle_owner')
    oracle_owner._avatar = types.ModuleType('avatar')
    oracle_owner._avatar.spaceID = 7
    oracle_owner._runtime = types.ModuleType('runtime')
    oracle_owner._runtime.bigworld = StreamingEngine()
    oracle_owner._runtime.math = types.ModuleType('math_capability')
    oracle_owner._runtime.math.Vector3 = Vector
    oracle_owner._bots = None
    waiting_grid.native_query_oracle = native_navigation_query.Oracle(oracle_owner, backend)
    adapter = navigation.NativeNavigation(waiting_grid, backend)
    try:
        jobs = [adapter.submit(start, goal, 0., 4096, True) for unused in range(5)]
        deadline = time.time()+10.
        while not adapter.stats or adapter.stats[2] != len(jobs):
            adapter._poll(0.)
            assert time.time() < deadline
            if not adapter.stats or adapter.stats[2] != len(jobs): time.sleep(.001)
        for callback in range(40):
            waiting_grid._native_review_pending = set()
            adapter.advance((callback+1)*.25, 384)
            assert not any(job.done for job in jobs), 'Unknown published empty done'
            assert adapter.total_queries == 0, 'Unknown answered False to a worker'
            assert not waiting_grid._native_review_cache
        missing[0] = False
        deadline = time.time()+10.
        now = 10.
        while not all(job.done for job in jobs):
            now += .25
            waiting_grid._native_review_pending = set()
            adapter.advance(now, 384)
            assert time.time() < deadline
            if not all(job.done for job in jobs): time.sleep(.001)
        for job in jobs:
            equal(job.result, expected)
        deep_water[0] = True
        waiting_grid._native_review_cache.clear()
        waiting_grid._native_review_pending = set()
        assert waiting_grid.native_query_oracle.run(start, goal, 4., .48, .38)[0] == 0
        assert not waiting_grid._native_segment_clear(start, goal)
        assert not waiting_grid._native_review_pending, 'Deep water is proved hard, not streaming'
        blocked = adapter.submit(start, goal, now, 4096, True)
        deadline = time.time()+10.
        while not blocked.done:
            now += .25
            waiting_grid._native_review_pending = set()
            adapter.advance(now, 384)
            assert not waiting_grid._native_review_pending, 'Deep water incorrectly deferred'
            assert time.time() < deadline
            if not blocked.done: time.sleep(.001)
        assert not adapter.queries, 'Proved water kept a permanent waiting receipt'
    finally:
        adapter.close()

    # A rejected candidate edge must trigger a new owned search. A thin
    # blocker intersects the initial diagonal, and every final shortcut is
    # independently checked against it after all asynchronous proof waves.
    rejected = [0]
    def blocked(first, second, unused_radius):
        dx, dz = second[0]-first[0], second[2]-first[2]
        denominator = dx*dx+dz*dz
        fraction = ((32.-first[0])*dx+(24.-first[2])*dz)/denominator if denominator else 0.
        fraction = max(0., min(1., fraction))
        hit = (first[0]+fraction*dx-32.)**2+(first[2]+fraction*dz-24.)**2 < 36.
        if hit: rejected[0] += 1
        return hit
    grid.native_query_oracle = SceneCorridor(blocked)
    grid._native_review_cache.clear()
    context = backend.nav_open(graph_values(graph, grid))
    assert backend.nav_submit(context, *search_values(grid, 14, start, goal))
    waves = []
    result = nav_wait(context, [14], grid, waves=waves)[14]
    assert result[1] == 'done' and result[2] and rejected[0] > 0 and len(waves) > 1
    for first, second in zip(result[2], result[2][1:]):
        assert grid.segment_clear(first, second), 'Unproved or blocked path was published'
    backend.nav_close(context)
    vectors.finish()


class SightVector(object):
    """The Math.Vector3 operations the native sight frontier calls."""

    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, other):
        return SightVector(self.x-other.x, self.y-other.y, self.z-other.z)

    @property
    def length(self):
        return math.sqrt(self.x*self.x+self.y*self.y+self.z*self.z)


class Namespace(object):
    def __init__(self, **values):
        self.__dict__.update(values)


class SightWorld(object):
    """The BattleRuntime part the native sight frontier reads.

    Both Bots carry ``descriptor`` and the world's foliage is ``foliage_map``.
    The engine ray callback names each ray by the expected ray (``rays``, in
    the Python law's order) whose end points it joins, records it in ``cast``
    as (index, start, end) and answers it clear when ``clear`` holds that
    index.
    """

    def __init__(self, descriptor, foliage_map):
        self._avatar = Namespace(spaceID=9)
        self._bots = Namespace(round_id=3)
        self._generation = 4
        self._foliage = foliage_map
        self._destructibles = None
        self._records = {'bot:1': {'engine_id': 11}, 'bot:2': {'engine_id': 12}}
        self._entities = {11: Namespace(typeDescriptor=descriptor),
                          12: Namespace(typeDescriptor=descriptor)}
        self._native_visibility = None
        self._native_visibility_owner = None
        self._runtime = Namespace(
            bigworld=Namespace(wg_collideSegment=self._collide),
            math=Namespace(Vector3=SightVector))
        self.rays, self.clear, self.cast, self.errors = (), (), [], []

    def _optional_feature_enabled(self, name):
        return name == 'foliage camouflage'

    def _server_entity(self, identity):
        return self._entities[identity]

    def _sight_collision_filter(self):
        return None

    def _turret_server_time_ms(self):
        # The observer looks from checkpoint floor(ms / 2000) % 2: phase 1.
        return 2000.

    def _collide(self, unused_space, start, end, unused_flags, *unused_filter):
        points = ((start.x, start.y, start.z), (end.x, end.y, end.z))
        for index, ray in enumerate(self.rays):
            if all(abs(value - wanted) <= 1.e-7 * max(1., abs(wanted))
                   for point, expected in zip(points, ray[:2])
                   for value, wanted in zip(point, expected)):
                break
        else:
            # An exception here would only fail this pair inside the frontier.
            self.errors.append(('sight ray joins no expected checkpoints', points))
            return None
        self.cast.append((index,) + points)
        if self.clear[index]:
            return None
        return (SightVector(*[(first+last)*.5 for first, last in zip(*points)]),
                SightVector(0., 1., 0.))


# Bot 2's (moving, still) camouflage; it also has additive .01, multiplier
# 1.1 and shot factor .5, moves and has just fired.
SIGHT_BASE = (.10, .20)


def horizontal_distance(first, second):
    """The control store's horizontal distance between two positions."""
    dx = first['position'][0]-second['position'][0]
    dz = first['position'][2]-second['position'][2]
    return math.sqrt(dx*dx+dz*dz)


def sight_law(descriptor, source, target, foliage_map, view, clear):
    """The visible client's Python spotting laws for Bot 1's sight of Bot 2.

    Return the ordered (start, end, foliage cover) rays, the indices of the
    rays a detection-only sight query casts (it skips a ray whose cover
    makes detection impossible and stops at the first clear eligible ray)
    and the detection.
    """
    distance = horizontal_distance(source, target)
    rays = []
    for start in spotting.vehicle_check_points(descriptor, source, True, 1):
        for end in spotting.vehicle_check_points(descriptor, target):
            rays.append((start, end, foliage_map.camouflage_bonus(
                source['position'], target['position'], True, start=start, end=end)))
    cast, detected = [], distance <= spotting.PROXIMITY_SPOT_DISTANCE
    for index, ray in enumerate(rays):
        camouflage = spotting.effective_camouflage(SIGHT_BASE, True, .01, 1.1, .5, True, ray[2])
        if not spotting.is_detected(distance, view, camouflage, True):
            continue
        cast.append(index)
        if clear[index]:
            detected = True
            break
    return rays, cast, detected


def frontier_answer(world, states, view, clear):
    """Bot 1's sight of Bot 2 answered by the production sight frontier.

    Frame one admits the pair, whose job the frontier prepares on a worker.
    In frame two Bot 2 has fired: the changed fire sequence makes the
    frontier prepare the pair again in the asking call and answer it there,
    so the answer does not depend on worker timing. Return the detection
    and the cast rays as (index, start, end).
    """
    from gui.mods.offline_lan_0922 import battle_visibility, native_control_core
    runtime = Namespace(states=states, sight_owner=world, _radio_network=None,
                        _probe_totals=[0, 0])
    control = native_control_core.NativeControl(runtime, backend, backend.sim_open(5, 6))
    keys = ((1, 1), (1, 2))
    control.configure(keys[0], (1, 0, view, view, -1., .2, .1, 0., 0., 1., 1., 1.,
                                -1., 0., 0., 0.))
    control.configure(keys[1], (2, 0, 360., 360., -1., SIGHT_BASE[1], SIGHT_BASE[0], .01,
                                0., 1.1, 1.1, .5, -1., 0., 0., 0.))
    world.clear, world.cast = clear, []
    for fire, now in ((0, 1.), (1, 1.1)):
        states[2]['fire_seq'] = fire
        control.update_samples(tuple((key, native_control_core._pose(states[key[1]]),
                                      states[key[1]]['fire_seq'], 9, None) for key in keys))
        # NativeControl.begin installs the frontier's sources and templates;
        # this scene drives the store below begin.
        control._sources = dict((key, states[key[1]]) for key in keys)
        control._templates = dict(control._sources)
        control.begin_samples(keys, now, 1, False)
        control._sight_binding = battle_visibility.bind_visibility(control)
        rows = control.contacts(keys[0], control._sight_binding)
        control.finish()
    assert runtime._probe_totals[0] == 2 and not world.errors, (
        'one admitted and one answered sight request', runtime._probe_totals, world.errors)
    control.detach()
    backend.sim_close(control.handle)
    return bool(rows[0][1] & 2), world.cast


def visibility_checks():
    """Native sight parity with the visible client's Python spotting laws.

    The control store asks the production sight frontier
    (battle_visibility.bind_visibility), which prepares the descriptor
    checkpoint rays and their foliage cover on a worker and casts them
    through the engine ray callback. The ray end points and the detection
    are compared with spotting.vehicle_check_points, FoliageMap
    camouflage_bonus, effective_camouflage and is_detected. The frontier
    reports no foliage cover, so the cover of each ray is compared through
    the rays it casts.
    """
    from gui.mods.offline_lan_0922 import native_math, native_visibility
    descriptor = dict(chassis=dict(hullPosition=(0., .4, 0.)),
                      hull=dict(turretPositions=[(0., 1., .2)],
                                hitTester=dict(bbox=((-1., 0., -2.), (1., 1.5, 2.)))),
                      turret=dict(gunPosition=(0., .2, 1.5),
                                  hitTester=dict(bbox=((-.5, 0., -.5), (.5, 1., .5)))),
                      gun=dict(staticTurretYaw=None))
    descriptor['visibilityCheckPoints'] = spotting.descriptor_check_points(descriptor)
    source = dict(position=(0., 0., 0.), yaw=.2, pitch=.1, roll=-.1, turret_yaw=.3)
    target = dict(position=(100., 0., 0.), yaw=-.4, pitch=.05, roll=.2, turret_yaw=-.2)
    row = [50., -4., 0., 8., .1, 0., 0., .1, .25, 14.]
    fm = foliage.FoliageMap(dict(instances=[row], cells={'1,0': [0], '1,-1': [0]}, cell_size=32.))
    # Explicit cell memberships match the fixture, including both sides of z=0.
    fm.cells = {(1, 0): [0], (1, -1): [0]}
    snapshot = [True, 32., [(0, list(row))], [(1, 0, [0]), (1, -1, [0])], []]
    refs = [sys.getrefcount(v) for v in (snapshot, snapshot[2], snapshot[3])]
    context = backend.vis_open(snapshot)
    assert context is not None
    assert refs == [sys.getrefcount(v) for v in (snapshot, snapshot[2], snapshot[3])]
    # The map owns its foliage: the frontier below sees the fixture after the
    # borrowed lists are emptied and dropped.
    snapshot[2][:] = []
    del snapshot
    gc.collect()
    previous = native_math._backend, native_math._attempted
    native_math._backend, native_math._attempted = backend, True
    try:
        world = SightWorld(descriptor, fm)
        # BattleRuntime's sight map, holding the context opened above.
        service = native_visibility.NativeVisibility(backend, fm, True)
        assert backend.vis_close(service.context)
        service.context = context
        world._native_visibility = service
        world._native_visibility_owner = (4, 3, 9)
        states = {1: dict(source, id=1, speed=0., fire_seq=0),
                  2: dict(target, id=2, speed=2., fire_seq=0)}

        def compare(view, clear, cast):
            rays, expected, detected = sight_law(descriptor, source, target, fm, view, clear)
            assert expected == list(cast), ('scene premise', view, expected, list(cast))
            world.rays = rays
            actual = frontier_answer(world, states, view, clear)
            assert [ray[0] for ray in actual[1]] == expected and actual[0] == detected, (
                'native sight differs from the Python laws', view, actual, expected, detected)
            equal([ray[1:] for ray in actual[1]], [rays[index][:2] for index in expected])
            return rays

        # All six rays cross the fixture's foliage, so they all carry its
        # cover; with a 360 m view range every ray is eligible, and the first
        # clear one ends the ordered query.
        rays = compare(360., (False, True, False, True, False, True), [0, 1])
        covers = set(ray[2] for ray in rays)
        assert len(covers) == 1 and min(covers) > 0., covers
        # At the view range that just detects Bot 2 through that cover, a view
        # range 1e-4 m shorter must cast no ray and one 1e-4 m longer every
        # ray: the native cover of each ray equals the Python cover within
        # about 1e-6.
        camouflage = spotting.effective_camouflage(SIGHT_BASE, True, .01, 1.1, .5, True, min(covers))
        threshold = ((horizontal_distance(source, target) -
                      spotting.PROXIMITY_SPOT_DISTANCE*camouflage) / (1.-camouflage))
        compare(threshold-1.e-4, (False,)*6, [])
        compare(threshold+1.e-4, (False,)*6, range(6))
        # A foliage update reaches the next answer: without the volume's cover
        # every ray is eligible at the view range that rejected them all.
        assert backend.vis_update(context, [], [], [0])
        fm.inactive_instances = set([0])
        compare(threshold-1.e-4, (False, False, True, False, False, False), [0, 1, 2])
        # Row replacement and cell removal publish together; invalid updates do
        # not replace the previous immutable snapshot.
        assert backend.vis_update(context, [(0, (0, row))], [(1, -1, []), (1, 0, [])], [])
        assert backend.vis_update(context, [(4, (0, row))], [], []) == 0
        fm.inactive_instances, fm.cells = set(), {}
        compare(threshold-1.e-4, (False, False, True, False, False, False), [0, 1, 2])
        # A clear zero-cover ray completes the ordered native-query prefix.
        compare(360., (True,)+(False,)*5, [0])
        service.close()
        assert backend.vis_close(context)
        assert not backend.vis_frontier_frame(context, (), 0, 1.)
        assert not backend.vis_update(context, [], [], [])
        assert tuple(backend.vis_frontier_snapshot(context)) == (0, 0, 0, 0, 0., 0., (0,)*7, 0)
    finally:
        native_math._backend, native_math._attempted = previous


def background_checks():
    graph = graph_for(160, 160, blocked=[(80, z) for z in range(160)])
    grid = grid_for(graph)
    context = backend.nav_open(graph_values(graph, grid))
    for job_id in range(20, 24):
        assert backend.nav_submit(context, *search_values(
            grid, job_id, (4., 0., 4.), (600., 0., 600.), 25600, False))
    # While Python retains its GIL, actual running C++ jobs must make progress.
    # Observing RunState::Running after submit proves work was not completed
    # synchronously in admission. Completion is the acknowledgement, not sleep.
    old_interval = sys.getcheckinterval()
    sys.setcheckinterval(100000000)
    saw_running = False
    complete = {}
    deadline = time.time()+15.
    try:
        while len(complete) < 4:
            rows, queries, stats = backend.nav_poll(context)
            assert not queries and stats[5] == 2
            saw_running = saw_running or stats[1] > 0
            for row in rows:
                assert row[1] == 'done' and row[5] > 0.
                complete[row[0]] = row
            assert time.time() < deadline, 'Workers failed to progress while Python held its GIL'
    finally:
        sys.setcheckinterval(old_interval)
        backend.nav_close(context)
    assert saw_running, 'Expected observable concurrent native work'
    checks[0] += 1


def release_navigation_receipt_checks():
    """Report 172113: real C++ jobs cross the release's public pending path.

    Engine proofs deliberately await streamed ground columns. A native
    candidate cannot complete before its queries are acknowledged, so this
    exercises the actual pending NativeSearch receipt without a timing race.
    """
    from gui.mods.offline_lan_0922 import native_math, native_navigation
    previous = native_math._backend, native_math._attempted
    native_math._backend, native_math._attempted = backend, True
    navigator = None
    try:
        graph = graph_for()
        missing = [True]
        navigator = navigation.TerrainNavigator(
            lambda *unused: None if missing[0] else 0.,
            lambda *unused: False, baked_graph=graph)
        grid = navigator.grid
        class Vector(object):
            def __init__(self,x,y,z): self.x,self.y,self.z=x,y,z
        class StreamingEngine(object):
            def wg_collideSegment(self,space,first,last,flags,keep):
                assert threading.current_thread().ident==owner
                if missing[0] or first.x!=last.x or first.z!=last.z: return None
                return Vector(first.x,0.,first.z),Vector(0.,1.,0.)
        oracle_owner=types.ModuleType('receipt_oracle')
        oracle_owner._avatar=types.ModuleType('receipt_avatar')
        oracle_owner._avatar.spaceID=1
        oracle_owner._runtime=types.ModuleType('receipt_runtime')
        oracle_owner._runtime.bigworld=StreamingEngine()
        oracle_owner._runtime.math=types.ModuleType('receipt_math')
        oracle_owner._runtime.math.Vector3=Vector
        oracle_owner._bots=None
        grid.native_query_oracle=native_navigation_query.Oracle(oracle_owner,backend)
        grid._native_review_cells = set((x,z)
            for x in range(graph['width']) for z in range(graph['height']))
        start, goal = (4.,0.,4.), (60.,0.,40.)
        request = ('route_join', 11, 'report-20261009-172113')
        navigator.begin_frame(0.)
        try:
            navigator.next_target(11,start,goal,request,0.)
        finally:
            navigator.end_frame()
        key = navigator._cache_key(request,goal)
        job = navigator.searches[key]
        assert isinstance(job,native_navigation.NativeSearch)
        assert not job.done and job.proved_prefix(grid)==()
        assert job.progress['start']==start and job.progress['goal']==goal
        deadline = time.time()+10.
        while not navigator._native_navigation.stats or not navigator._native_navigation.stats[2]:
            navigator._native_navigation.advance(0.,0)
            assert not job.done
            assert time.time()<deadline, 'Expected a native proof acknowledgement frontier'
        for frame in range(10):
            navigator.begin_frame(0.)
            try:
                navigator.next_target(11,start,goal,request,(frame+1)*.01)
                assert not job.done and job.proved_prefix(grid)==()
            finally:
                navigator.end_frame()
        now=.1
        missing[0]=False
        while key not in navigator.paths:
            now+=.05
            navigator.begin_frame(.05)
            try:
                target=navigator.next_target(11,start,goal,request,now)
            finally:
                navigator.end_frame()
            assert time.time()<deadline, 'Release navigator failed to publish completed native route'
        assert job.done and job.status=='done' and job.steps>0
        assert job.proved_prefix(grid)==()
        assert job.result and navigator.paths[key]==job.result
        assert key not in navigator.searches
        assert target!=start
        checks[0]+=1
    finally:
        if navigator is not None:
            navigator.close()
        native_math._backend,native_math._attempted=previous


def _parking_fingerprint(distances):
    """Reachable set exactly; distances by total, maximum and every 97th."""
    indices = sorted(distances)
    ranges = []
    for index in indices:
        if ranges and ranges[-1][1] == index:
            ranges[-1][1] = index + 1
        else:
            ranges.append([index, index + 1])
    values = [distances[index] for index in indices]
    return [len(indices), ranges, sum(values), max(values), values[::97]]


def parking_distance_checks():
    import json
    import random
    import timeit
    from native_fixed_vectors import Vectors
    from gui.mods.offline_lan_0922 import spg_positions, native_math, prebaked_navigation
    vectors = Vectors('workers_parking')
    previous = native_math._backend, native_math._attempted
    native_math._backend, native_math._attempted = backend, True
    try:
        rng = random.Random(49)
        directions = ((1, 0), (1, 1), (0, 1), (-1, 1),
                      (-1, 0), (-1, -1), (0, -1), (1, -1))
        for sample in range(30):
            width, height = 11, 9
            graph = dict(game_version=spg_positions.CATALOG['game_version'],
                         width=width, height=height, cell_size=2.5,
                         origin=(0., 0.), bounds=(0., 0., 25., 20.),
                         directions=directions,
                         heights_mm=[None if rng.random() < .08 else 250 for unused in range(99)],
                         links=[rng.randrange(256) for unused in range(99)],
                         hazards=[rng.choice((0, 0, 0, 1, 2, 4, 8, 16)) for unused in range(99)])
            graph['heights_mm'][0] = 250; graph['hazards'][0] = 0
            if sample % 3 == 0: graph['bounds'] = (0., 0., 17.5, 12.5)
            grid = spg_positions._Graph(graph, graph['bounds'])
            actual = grid.distances((0., .25, 0.))
            assert actual.get(0) == 0.0, sample
            vectors.check('random.%d' % sample, sorted(actual.items()))
            checks[0] += 1
        assert backend.parking_distances(1, 1, 2., (0., 0.), (0., 0., 1., 1.),
            directions, (None,), (255,), (0,), 0) is None
        # Resolve from the repository, not the interpreter's working directory.
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'navgraphs', '100_thepit.json')
        graph = prebaked_navigation.load_graph(
            '100_thepit', base_dir=os.path.dirname(os.path.dirname(path)))
        assert isinstance(graph['links'], bytearray)
        assert isinstance(graph['hazards'], bytearray)
        grid = spg_positions._Graph(graph, graph['bounds'])
        for position in ((213.2, -6.04, 172.49), (216.4, -6.74, 213.22), (208.2, -3.12, -187.47)):
            began = timeit.default_timer(); actual = grid.distances(position)
            native_ms = (timeit.default_timer() - began) * 1000.
            assert actual, 'packed runtime graph was rejected'
            vectors.check('thepit.%r' % (position,), _parking_fingerprint(actual))
            checks[0] += 1
            print('Parking: %d reachable nodes; native bridge %.3f ms' %
                  (len(actual), native_ms))
        position = (213.2, -6.04, 172.49)
        start = grid.closest(position)
        original_distances = grid.distances(position)
        old_links = graph['links'][start]
        graph['links'][start] = 0
        assert grid.distances(position) == {start: 0.0}
        graph['links'][start] = old_links
        # Water rebaking can legitimately add reachable nodes. Prove cache
        # restoration against the complete original map rather than pinning
        # the obsolete 0.9 m graph's node count.
        restored = grid.distances(position)
        assert restored == original_distances
        checks[0] += 2
        with open(os.path.join(os.path.dirname(path), '08_ruinberg.json')) as stream:
            graph = json.load(stream)
        graph = prebaked_navigation._pack_cell_arrays(graph)
        states = []
        for team in (1, 2):
            for slot in range(3):
                x, y, z, yaw = graph['spawn_formations'][str(team)][slot]
                states.append(dict(id=team*10+slot, team=team, slot=slot,
                    vehicle='test:SPG', profile={'class_tag': 'SPG'},
                    collision_shape=(1.8, 4., -.8, 2.), x=x, y=y, z=z,
                    yaw=yaw, speed=0., alive=True))
        for kwargs in ({}, {'actor_ids': (10,)}, {'allocation_seed': 49}):
            actual = spg_positions.assign_initial_positions('08_ruinberg', graph, states, **kwargs)
            assert actual[0], 'selection must exercise real plans'
            vectors.check('ruinberg.%r' % (sorted(kwargs.items()),), actual)
            checks[0] += 1
        # A rejected distance query makes no parking place reachable.
        native_math._backend = None
        plans, outcomes = spg_positions.assign_initial_positions('08_ruinberg', graph, states)
        assert plans == {} and set(outcomes.values()) == set(
            ['no_reachable_unreserved_sourced_cell']), outcomes
        checks[0] += 1
    finally:
        native_math._backend, native_math._attempted = previous
    vectors.finish()


parking_distance_checks()
navigation_checks()
visibility_checks()
background_checks()
release_navigation_receipt_checks()
print('Native worker conformance passed: %d comparisons; navigation, receipts, cancellation, '
      'foliage snapshots, borrowed-input ownership, and progress under the GIL' % checks[0])
