"""Fused Vector3 boundary retains float32 engine queries and failure laws.

Statuses, ordered float32 engine rays, traces and the capability counters of
every scene are compared with tools/native_vectors/native_world_segments.json.
"""
from __future__ import print_function
import os, sys, imp, time, gc, math, struct
sys.dont_write_bytecode = True
here = os.path.dirname(os.path.abspath(__file__))
base = imp.load_source('world_segment_base', os.path.join(here, 'check_native_world.py'))
from gui.mods.offline_lan_0922 import native_engine_query
from native_fixed_vectors import Vectors


def _xyz(value):
    return (value.x, value.y, value.z)


def _fp32(value):
    return struct.unpack('<f', struct.pack('<f', float(value)))[0]


class FloatVector(object):
    """Explicit float32 arithmetic seam, shared by both comparison arms."""
    def __init__(self, x=0., y=0., z=0.):
        if hasattr(x, 'x'):
            x, y, z = x.x, x.y, x.z
        elif isinstance(x, (tuple, list)):
            x, y, z = x
        self.x, self.y, self.z = _fp32(x), _fp32(y), _fp32(z)
    def __iter__(self):
        return iter(_xyz(self))
    def __getitem__(self, index):
        return _xyz(self)[index]
    def __add__(self, other):
        return type(self)(self.x+other.x, self.y+other.y, self.z+other.z)
    def __sub__(self, other):
        return type(self)(self.x-other.x, self.y-other.y, self.z-other.z)
    def scale(self, factor):
        factor = _fp32(factor)
        return type(self)(self.x*factor, self.y*factor, self.z*factor)
    @property
    def length(self):
        return _fp32(math.sqrt(_fp32(_fp32(self.x*self.x)+
            _fp32(self.y*self.y))+_fp32(self.z*self.z)))
    def normalise(self):
        length = self.length
        if length:
            self.x, self.y, self.z = tuple(self.scale(1./length))


original = native_engine_query.EngineQuery

class CountedQuery(original):
    def __init__(self, *args):
        self.counts = dict(vector=0, xyz=0, segment=0)
        original.__init__(self, *args)
    def _invoke(self, function, *args):
        name = ('vector' if function is self._vector else
                'xyz' if function is self._xyz else
                'segment' if getattr(function, '__name__', '') == '_segment' else None)
        if name:
            self.counts[name] += 1
        return original._invoke(self, function, *args)

checks, rays = 0, 0
math_module = base.object_for(Vector3=FloatVector)
vectors = Vectors('native_world_segments')
try:
    native_engine_query.EngineQuery = CountedQuery
    for index, (config, arguments, speed) in enumerate(base.cases):
        scene, queries = base.scene_for(**config)
        owner = base.object_for(_avatar=base.object_for(spaceID=1),
            _runtime=base.object_for(bigworld=scene, math=math_module),
            _generation=0, _bots=None, _native_world_query=None)
        args = dict(arguments, query_owner=owner)
        probe_yaw = args.pop('yaw', 0.)
        trace = {}
        status = base.world.check_horizontal_collision(scene, math_module,
            1, FloatVector(), probe_yaw, speed, base.descriptor,
            return_status=True, trace=trace, **args)
        counts = owner._native_world_query.counts
        # Each fused segment replaces two Vector3 and two xyz boundaries.
        vectors.check('scene-%d' % index, (status, queries, trace, counts))
        rays += counts['segment']
        checks += 1
    # A failed Vector3 constructor still rejects this operation without replay.
    calls = []
    def failed_vector(*unused):
        calls.append(1)
        raise RuntimeError('segment vector failed')
    scene, queries = base.scene_for()
    owner = base.object_for(_avatar=base.object_for(spaceID=1),
        _runtime=base.object_for(bigworld=scene, math=base.object_for(Vector3=failed_vector)),
        _generation=0, _bots=None, _native_world_query=None)
    trace = {}
    assert base.world.check_horizontal_collision(scene, owner._runtime.math,
        1, FloatVector(), 0., 5., base.descriptor, dt=.05,
        return_status=True, trace=trace, query_owner=owner) == 'hard'
    assert trace['reason'] == 'native_world_error' and not queries
    # No capabilities survive teardown or a synchronous sweep.
    native_engine_query.EngineQuery = CountedQuery
    scene, queries = base.scene_for()
    owner = base.object_for(_avatar=base.object_for(spaceID=1),
        _runtime=base.object_for(bigworld=scene, math=math_module),
        _generation=0, _bots=None, _native_world_query=None)
    base.world.check_horizontal_collision(scene, math_module, 1, FloatVector(),
        0., 5., base.descriptor, dt=.05, return_status=True, query_owner=owner)
    query = owner._native_world_query
    gc.collect()
    refs = sys.getrefcount(query.capabilities)
    for unused in range(100):
        base.world.check_horizontal_collision(scene, math_module, 1, FloatVector(),
            0., 5., base.descriptor, dt=.05, return_status=True, query_owner=owner)
    gc.collect()
    assert refs == sys.getrefcount(query.capabilities)
    native_engine_query.EngineQuery = CountedQuery
    owner = base.object_for(_avatar=base.object_for(spaceID=1),
        _runtime=base.object_for(bigworld=scene, math=math_module),
        _generation=0, _bots=None, _native_world_query=None)
    start = time.clock()
    for unused in range(1000):
        base.world.check_horizontal_collision(scene, math_module, 1, FloatVector(),
            0., 5., base.descriptor, dt=.05, return_status=True, query_owner=owner)
        del queries[:]
    timing = (time.clock()-start)*1000./1000.
    # The skin prefilter: the native frontier skips a skin callback proved to
    # be a no-op. Each scene's status, ordered engine rays, trace and number
    # of skin callbacks are compared with the fixed vectors.
    from gui.mods.offline_lan_0922 import destructibles_sensor as sensor
    saved_catalog, saved_trees = sensor._destructible_catalog, getattr(sensor, 'g_offh_tree_state', None)
    class SkinCounted(original):
        def __init__(self, *args, **kwargs):
            original.__init__(self, *args, **kwargs)
            self.skin_calls = 0
            caps = list(self.capabilities)
            skin = caps[8]
            def counted_skin(*arguments):
                self.skin_calls += 1
                return skin(*arguments)
            caps[8] = counted_skin
            self.capabilities = tuple(caps)
    sensor._destructible_catalog = {}
    sensor.g_offh_tree_state = {'native_committed': set(((22, 1),))}
    skin_scenes, skin_calls = 0, 0
    try:
        native_engine_query.EngineQuery = SkinCounted
        for surface in (None, (0, 0, 3, 22), (87, 128, 3, 22),
                        (71, 0, 3, 22), (71, 128, 3, 22)):
            for index, (config, arguments, speed) in enumerate(base.cases):
                scene, queries = base.scene_for(**config)
                collide = scene.wg_collideSegment
                def filtered_ray(space, start, end, mask, *filters):
                    if surface is not None and filters:
                        assert filters[0](*surface)
                    return collide(space, start, end, mask, *filters)
                scene.wg_collideSegment = filtered_ray
                owner = base.object_for(_avatar=base.object_for(spaceID=1),
                    _runtime=base.object_for(bigworld=scene, math=math_module),
                    _generation=0, _bots=None, _native_world_query=None)
                args = dict(arguments, query_owner=owner)
                probe_yaw = args.pop('yaw', 0.)
                trace = {}
                result = base.world.check_horizontal_collision(scene, math_module,
                    1, FloatVector(), probe_yaw, speed, base.descriptor,
                    return_status=True, trace=trace, **args)
                calls = owner._native_world_query.skin_calls
                vectors.check('skin-%s-%d' % (
                    'none' if surface is None else '%d.%d' % surface[:2], index),
                    (result, queries, trace, calls))
                skin_scenes += 1
                skin_calls += calls
    finally:
        sensor._destructible_catalog, sensor.g_offh_tree_state = saved_catalog, saved_trees
    recorded = vectors.finish()
    print('Fused segments:', checks, 'float32 scenes;', rays, 'segments;',
          recorded, 'fixed vectors; guards and owned refs')
    print('World sweep fused host ms per call:', timing)
    print('Skin prefilter:', skin_scenes, 'scenes;', skin_calls,
          'skin callbacks; statuses, rays, traces and callback counts fixed')
finally:
    native_engine_query.EngineQuery = original
