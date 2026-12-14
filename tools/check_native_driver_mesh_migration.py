"""Current driver ranking and complete mesh consumers through the Python 2 C API.

Supported calls must enter native. Results are compared with
tools/native_vectors/driver_mesh_migration.json, recorded from the reviewed
native build. These contracts do not establish Windows game rendering.
"""
from __future__ import print_function
import copy
import gc
import imp
import math
import os
import random
import sys


def run(backend):
    from native_fixed_vectors import Vectors
    from gui.mods.offline_lan_0922 import native_math
    from gui.mods.offline_lan_0922 import internal_mesh as mesh
    from gui.mods.offline_lan_0922 import internal_hit_layouts as layouts
    from gui.mods.offline_lan_0922.ai import driver
    saved = native_math._backend, native_math._attempted
    native_math._backend, native_math._attempted = backend, True
    rng = random.Random(2026101109)
    vectors = Vectors('driver_mesh_migration')
    counts = dict(rank=0, probes=0, recovery=0, contains=0, intervals=0,
                  distance=0, cone_depth=0, consumer=0)

    def counter(method):
        return native_math.snapshot()[method]

    def rank_case(state, yaw, offsets=None):
        obj = driver.LocalDriver()
        if offsets is not None:
            obj._CANDIDATE_OFFSETS = offsets
        current = copy.deepcopy(state)
        # drive() prunes expired buckets at the same clock before ranking.
        obj._prune_failures(current)
        before = counter('driver_geometry')
        actual = obj._rank_yaw_candidates(current, yaw)
        assert counter('driver_geometry') == before + 1, ('rank rejected', state, yaw)
        vectors.check('rank', (actual, sorted(current['failed_yaws'].items())))
        counts['rank'] += 1

    def mesh_case(name, args, with_stats=False):
        stats = {'triangles': 7, 'keep': True}
        before = counter('projectile_math')
        actual = getattr(mesh, name)(*(args + (stats,) if with_stats else args))
        assert counter('projectile_math') == before + 1, ('consumer rejected', name, args)
        vectors.check(name, (actual, stats))
        counts[name] += 1
        return actual

    vertices = [(-1.,-1.,-1.), (1.,-1.,-1.), (1.,1.,-1.), (-1.,1.,-1.),
                (-1.,-1.,1.), (1.,-1.,1.), (1.,1.,1.), (-1.,1.,1.)]
    faces = [(0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,1,5),(0,5,4),
             (3,7,6),(3,6,2),(0,4,7),(0,7,3),(1,2,6),(1,6,5)]
    cube = mesh.prepare(vertices, faces)[0]
    plane = mesh.prepare([(-2.,0.,-2.),(2.,0.,-2.),(2.,0.,2.),(-2.,0.,2.)],
                         [(0,1,2),(0,2,3)])[0]
    torus_vertices, torus_faces = [], []
    major, minor = 12, 8
    for i in range(major):
        u = i * 2. * math.pi / major
        for j in range(minor):
            v = j * 2. * math.pi / minor
            torus_vertices.append(((2.+.5*math.cos(v))*math.cos(u),
                                   .5*math.sin(v), (2.+.5*math.cos(v))*math.sin(u)))
    for i in range(major):
        for j in range(minor):
            a, b = i*minor+j, ((i+1)%major)*minor+j
            c, d = ((i+1)%major)*minor+(j+1)%minor, i*minor+(j+1)%minor
            torus_faces.extend(((a,b,c),(a,c,d)))
    torus = mesh.prepare(torus_vertices, torus_faces)[0]
    shapes = (cube, plane, torus)
    try:
        assert mesh.contains((0.,0.,0.), cube)
        assert mesh.intervals((-3.,0.,0.), (3.,0.,0.), cube) == ((1./3.,2./3.),)
        assert not mesh.contains((0.,0.,0.), torus), 'torus hole must remain empty'
        for case in range(400):
            now = rng.uniform(0., 500.)
            state = {'clock': now, 'failed_yaws': dict(
                (key, rng.choice((None, now, now-rng.random(), now+rng.random()*5.)))
                for key in rng.sample(list(range(24)), rng.randrange(25))),
                'escape_side_until': now+rng.choice((-1.,0.,1.)),
                'escape_side': rng.choice((-1.,0.,1.)), 'keep': ['unchanged']}
            rank_case(state, rng.uniform(-50.*math.pi,50.*math.pi))
        for yaw in (0., -0., math.pi, -math.pi, math.pi/24., -math.pi/24.):
            for delta in (-1.e-12, 0., 1.e-12):
                rank_case({'clock':10., 'failed_yaws':dict((i,10.) for i in range(24))},
                          yaw+delta, (0.,0.,.42,-.42,.78,-.78,2.*math.pi,-2.*math.pi))
        for case in range(40):
            state = {'clock':10.,'failed_yaws':{12:9.,13:11.},
                     'escape_side_until':11.,'escape_side':1.,
                     'collision_body': {'probe_identity': case}}
            yaw, cutoff = rng.uniform(-math.pi,math.pi), rng.randrange(1,16)
            obj = driver.LocalDriver(); current = copy.deepcopy(state); trace=[]
            def pose(angle):
                trace.append(('pose',angle,sorted(current['failed_yaws'].items())))
                return len(trace)>=cutoff
            def clear(angle, *unused):
                trace.append(('clear',angle,sorted(current['failed_yaws'].items())))
                return True
            def static_hull_ahead(position, angle, peers, length, width, body=None):
                assert body is current['collision_body'], 'physical pose lost before hull precheck'
                return False
            obj._static_hull_ahead = static_hull_ahead
            obj._prune_failures(current)
            result = obj._choose_yaw(current,yaw,clear,position=(0.,0.,0.),
                                     neighbours=[],pose_clear=pose)
            vectors.check('probes', (result, sorted(current['failed_yaws'].items()), trace))
            counts['probes'] += 1
        for case in range(600):
            obj = driver.LocalDriver()
            position = (rng.uniform(-10.,10.),0.,rng.uniform(-10.,10.))
            yaw = rng.uniform(-math.pi,math.pi)
            peers = [dict(id=i+1, position=(rng.uniform(-20.,20.),
                         rng.uniform(-7.,7.),rng.uniform(-20.,20.)),
                         yaw=rng.uniform(-math.pi,math.pi),half_length=rng.uniform(1.,5.),
                         half_width=rng.uniform(.5,2.5)) for i in range(30)]
            state = obj._state(1,case%15,position)
            before = counter('driver_geometry')
            side = obj._select_recovery_side(state,position,yaw,peers,3.5,1.7)
            assert counter('driver_geometry') == before+1
            vectors.check('recovery', side)
            counts['recovery'] += 1
        for case in range(400):
            shape = shapes[case%len(shapes)]
            point = tuple(rng.uniform(-3.,3.) for unused in range(3))
            end = tuple(rng.uniform(-3.,3.) for unused in range(3))
            mesh_case('contains',(point,shape))
            mesh_case('intervals',(point,end,shape),True)
            mesh_case('distance',(point,shape),True)
        for point in ((0.,0.,0.), (1.,1.,1.), (-1.,0.,0.), (1.+1.e-9,0.,0.),
                      (0,0,0), [-0.,0.,0.]):
            mesh_case('contains',(point,cube))
            mesh_case('intervals',(point,point,cube),True)
            mesh_case('distance',(point,cube),True)
        interior = (0.,0.,0.)
        assert mesh.distance(interior,cube)[1] is interior, 'inside tuple identity'
        corner = mesh.distance((9.,9.,9.),cube)[1]
        assert any(corner is point for point in cube['vertices']), 'original nearest vertex identity'
        for case in range(250):
            shape = shapes[case%len(shapes)]
            apex = (-4.,rng.uniform(-2.,2.),rng.uniform(-2.,2.))
            axis, depth, tangent = (1.,0.,0.), rng.uniform(.2,8.), rng.uniform(.05,1.5)
            before=counter('projectile_math')
            raw=mesh.cone_entry_depth(shape,apex,axis,depth,tangent)
            assert counter('projectile_math')==before+1
            vectors.check('cone depth', raw)
            counts['cone_depth']+=1
            expected=raw[1] if raw[0] else None
            record=mesh.distance(apex,shape)
            before=counter('projectile_math')
            actual=layouts._primitive_cone_entry({},shape,apex,axis,depth,tangent,
                                                 distance_record=record)
            # The consumer returns the fused depth search unchanged.
            assert actual==expected,('entry consumer',expected,actual)
            assert counter('projectile_math')==before+(1 if record[0]>1.e-7 else 0)
            counts['consumer']+=1
        class Trap(object):
            def __float__(self):raise AssertionError('native conversion')
            def __iter__(self):raise AssertionError('native iteration')
        geometry=mesh._volume(cube)
        assert backend.projectile_math(5,geometry,(Trap(),1.e-8)) is None
        assert backend.projectile_math(6,geometry,((0.,0.,0.),Trap(),1.e-8)) is None
        assert backend.driver_geometry(9,(0.,10.,2.,0.,0.,math.pi,24),(Trap(),),()) is None
        node=[(-1.,-1.,-1.),(1.,1.,1.),None,None,()]
        node[2]=node;node[3]=node
        bad=list(geometry);bad[2]=node
        assert backend.projectile_math(5,tuple(bad),((0.,0.,0.),1.e-8)) is None
        # A rejected ranking yields no candidate and retires no bucket:
        # an integer escape side, an expired bucket, a bucket without expiry.
        for failed, side in (({12:11.}, 1), ({12:9.}, 1.), ({12:None}, 1.)):
            rejected={'clock':10.,'failed_yaws':dict(failed),'escape_side':side}
            assert driver.LocalDriver()._rank_yaw_candidates(rejected,0.)==[]
            assert rejected['failed_yaws']==failed
        # Preserve 06f4e1c's fix: deepcopy can share immutable vertex tuples.
        # Its legitimate references must exist before measuring native calls.
        frozen=copy.deepcopy(cube)
        gc.collect()
        refs=(sys.getrefcount(cube),sys.getrefcount(cube['vertices']))
        for unused in range(500):mesh.distance((2.,.5,0.),cube)
        gc.collect()
        after=(sys.getrefcount(cube),sys.getrefcount(cube['vertices']))
        assert refs==after,('retained native input reference',refs,after)
        assert cube==frozen
        print('Current driver/mesh fixed vectors:',vectors.finish(),'outputs;',counts)
        return counts
    finally:
        native_math._backend, native_math._attempted = saved


if __name__ == '__main__':
    if len(sys.argv)!=2:raise SystemExit('usage: check_native_driver_mesh_migration.py HOST_EXTENSION')
    sys.dont_write_bytecode=True
    sys.platform='linux'
    root=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:0]=[os.path.join(root,'tools'),os.path.join(root,'src/res/scripts/client')]
    import native_simulation_motion_fixture
    run(imp.load_dynamic('offline_math_batch_native',sys.argv[1]))
