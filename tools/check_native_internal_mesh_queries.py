"""Current mesh containment, interval and closest-surface frontiers.

The regular entry point takes a CPython 2.7 host backend. Results, triangle
counters and vertex identities are compared with
tools/native_vectors/internal_mesh_queries.json, recorded from the reviewed
native build. No engine objects or invented client resource geometry are
used here.
"""
from __future__ import print_function
import copy
import gc
import math
import random
import sys


def fixtures(mesh):
    vertices = ((-1.,-1.,-1.),(1.,-1.,-1.),(1.,1.,-1.),(-1.,1.,-1.),
                (-1.,-1.,1.),(1.,-1.,1.),(1.,1.,1.),(-1.,1.,1.))
    faces = ((0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,1,5),(0,5,4),
             (3,7,6),(3,6,2),(0,4,7),(0,7,3),(1,2,6),(1,6,5))
    cube = mesh.prepare(vertices, faces)[0]
    tetra = mesh.prepare(((0.,0.,0.),(2.,0.,0.),(0.,2.,0.),(0.,0.,2.)),
                         ((0,2,1),(0,1,3),(0,3,2),(1,2,3)))[0]
    plane_vertices = []
    n = 12
    for y in range(n+1):
        for x in range(n+1):
            plane_vertices.append((x/3.-2., y/3.-2., .07*math.sin(x)*math.cos(y)))
    plane_faces = []
    for y in range(n):
        for x in range(n):
            i=y*(n+1)+x
            plane_faces.extend(((i,i+1,i+n+2),(i,i+n+2,i+n+1)))
    plane = mesh.prepare(plane_vertices, plane_faces)[0]
    open_cube = mesh.prepare(vertices, faces[:-2])[0]
    # Two disjoint closed solids, one combined diagnostic BVH: the space
    # between them must not become a fabricated occupied interval.
    joined_vertices = tuple((x+offset,y,z) for offset in (-2.,2.) for x,y,z in vertices)
    joined_faces = faces + tuple(tuple(i+8 for i in f) for f in faces)
    joined = dict(cube, vertices=joined_vertices, triangles=joined_faces,
                  orientations=cube['orientations']*2,
                  minimum=(-3.,-1.,-1.), maximum=(3.,1.,1.),
                  bvh=mesh._tree(joined_vertices, joined_faces, list(range(24))))
    return [cube, tetra, plane, open_cube, joined]


def run(backend):
    from native_fixed_vectors import Vectors
    from gui.mods.offline_lan_0922 import internal_mesh as module
    from gui.mods.offline_lan_0922 import native_math as native
    saved = native._backend, native._attempted
    native._backend, native._attempted = backend, True
    rng = random.Random(1513101134)
    vectors = Vectors('internal_mesh_queries')
    counts = dict(distance=0, intervals=0, contains=0, intersects_cone=0, special=0)

    def admitted():
        return native.snapshot()['projectile_math']

    def compare(name, args, stats=False):
        counter = {'triangles': 5} if stats else None
        before = admitted()
        try:
            value = getattr(module, name)(*args, **({'stats': counter} if stats else {}))
            outcome = ['ok', value]
        except native.NativeOperationError:
            # A rejected query raises; the shot owner settles that hit.
            outcome = ['rejected']
        if name == 'distance' and outcome[0] == 'ok':
            # A vertex region returns the piece's own vertex object.
            outcome.append(any(value[1] is vertex for vertex in args[1]['vertices']))
        vectors.check(name, (outcome, counter))
        counts[name] += 1
        return outcome, admitted() - before

    def supported(name, args, stats=False, calls=1):
        outcome, used = compare(name, args, stats)
        assert outcome[0] == 'ok' and used == calls, (name, args, outcome, used)
        return outcome[1]

    try:
        meshes = fixtures(module)
        for case in range(600):
            mesh = meshes[case % len(meshes)]
            start = tuple(rng.uniform(-4.,4.) for unused in range(3))
            end = tuple(rng.uniform(-4.,4.) for unused in range(3))
            # Force some inside samples as well as outside closest-surface walks.
            p = start if case % 3 else tuple(v*.2 for v in start)
            supported('distance', (p,mesh), stats=True)
            supported('intervals', (start,end,mesh), stats=True)
            supported('contains', (p,mesh))
            if case < 100:
                # Containment first, then the surface query unless inside.
                compare('intersects_cone', (mesh,p,(1.,0.,0.),2.,.6), stats=True)

        # Vertex/edge/coplanar/zero-ray and +/-epsilon seams.
        for mesh in meshes:
            for vertex in mesh['vertices'][:8]:
                for epsilon in (-1.e-8, -1.e-12, -0., 0., 1.e-12, 1.e-8):
                    p = (vertex[0]+epsilon, vertex[1], vertex[2])
                    supported('distance', (p,mesh), stats=True)
                    supported('intervals', (p,p,mesh), stats=True)
        cube = meshes[0]
        joined = meshes[-1]
        assert supported('intervals', ((-5.,0.,0.),(5.,0.,0.),joined)) == ((.2,.4),(.6,.8))
        moved = copy.deepcopy(cube)
        moved['closed'] = False
        moved['vertices'] = [list(v) for v in moved['vertices']]
        for unused in range(120):
            # Change the same live mesh's lists and rebuild only the test BVH.
            shift = rng.uniform(-1.,1.)
            for v in moved['vertices']:
                v[0] += shift
            moved['bvh'] = module._tree(moved['vertices'],moved['triangles'],list(range(12)))
            supported('distance', ((3.,3.,3.),moved), stats=True)
            supported('intervals', ((-4.,0.,0.),(4.,0.,0.),moved), stats=True)

        # Equidistant leaves must keep heap serial tie order and vertex objects.
        v = ((-1.,0.,0.),(-1.,1.,0.),(-1.,0.,1.),(1.,0.,0.),(1.,1.,0.),(1.,0.,1.))
        f = ((0,1,2),(3,4,5))
        l = ((-1.,0.,0.),(-1.,1.,1.),None,None,(0,))
        r = ((1.,0.,0.),(1.,1.,1.),None,None,(1,))
        equal = dict(cube, vertices=v, triangles=f, closed=False, orientations=None,
                     bvh=((-1.,0.,0.),(1.,1.,1.),l,r,()))
        assert supported('distance', ((0.,-1.,-1.),equal), stats=True)[1] is v[0]
        equal['bvh'] = ((-1.,0.,0.),(1.,1.,1.),r,l,())
        assert supported('distance', ((0.,-1.,-1.),equal), stats=True)[1] is v[3]
        counts['special'] += 2

        # Malformed geometry is rejected without partial counter writes.
        for bad_faces in (((99999,0,1),), ((0,1),), ((-1,0,1),)):
            bad = dict(cube, closed=False, triangles=bad_faces,
                       bvh=((-2.,-2.,-2.),(2.,2.,2.),None,None,(0,)))
            for name, args in (('intervals', ((-4.,0.,0.),(4.,0.,0.),bad)),
                               ('distance', ((3.,3.,3.),bad))):
                outcome, unused = compare(name, args, stats=True)
                assert outcome == ['rejected'], (name, bad_faces, outcome)
            counts['special'] += 2
        for orientations in ((), (0,)*12, None):
            compare('intervals', ((-4.,.2,.1),(4.,.2,.1),dict(cube, orientations=orientations)),
                    stats=True)
            counts['special'] += 1
        empty = dict(cube, closed=False, triangles=(), vertices=(),
                     bvh=((0.,0.,0.),(0.,0.,0.),None,None,()))
        assert supported('distance', ((3.,3.,3.),empty), stats=True) == (float('inf'),None)
        counts['special'] += 1
        for epsilon in (0.,1.e-7,-1.e-10):
            saved_eps = module._EPS
            module._EPS = epsilon
            try:
                compare('intervals', ((-4.,.2,.1),(4.,.2,.1),cube), stats=True)
            finally:
                module._EPS = saved_eps
            counts['special'] += 1

        class Trap(list):
            def __len__(self):
                raise AssertionError('native invoked custom sequence')
            def __getitem__(self,key):
                raise AssertionError('native invoked custom sequence')
        geometry = module._volume(cube)
        assert backend.projectile_math(7,(Trap(),)+geometry[1:],((3.,3.,3.),1.e-8)) is None
        assert backend.projectile_math(6,geometry,(Trap(),(1.,0.,0.),1.e-8)) is None
        cycle = [(-2.,-2.,-2.),(2.,2.,2.),None,None,()]
        cycle[2] = cycle[3] = cycle
        cyclic = list(geometry); cyclic[2] = cycle
        assert backend.projectile_math(7,tuple(cyclic),((3.,3.,3.),1.e-8)) is None
        assert backend.projectile_math(6,tuple(cyclic),((-4.,0.,0.),(4.,0.,0.),1.e-8)) is None
        counts['special'] += 4

        class Stats(dict):
            def __init__(self):
                dict.__init__(self); self.writes=[]
            def __setitem__(self,key,value):
                self.writes.append((key,value)); dict.__setitem__(self,key,value)
        for name, args in (('intervals',((-4.,.2,.1),(4.,.2,.1),cube)),
                           ('distance',((3.,3.,3.),cube))):
            stats = Stats()
            getattr(module,name)(*args,**{'stats':stats})
            vectors.check('counter writes', stats.writes)
            counts['special'] += 1

        held=(cube['vertices'],cube['triangles'],cube['bvh'],cube['vertices'][0])
        before=copy.deepcopy(cube)
        gc.collect()
        refs=tuple(sys.getrefcount(x) for x in held)
        for unused in range(1000):
            module.intervals((-4.,.2,.1),(4.,.2,.1),cube)
            module.distance((3.,3.,3.),cube)
        gc.collect()
        assert refs==tuple(sys.getrefcount(x) for x in held), (refs, tuple(sys.getrefcount(x) for x in held))
        assert before==cube
        print('Mesh query fixed vectors:', vectors.finish(), 'outputs;', counts,
              'results, counters and vertex identity passed')
        return counts
    finally:
        native._backend, native._attempted = saved


if __name__ == '__main__':
    import os
    import imp
    if len(sys.argv) != 2:
        raise SystemExit('usage: check_native_internal_mesh_queries.py HOST_EXTENSION')
    root=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:0]=[os.path.join(root,'tools'),os.path.join(root,'src/res/scripts/client')]
    sys.dont_write_bytecode=True
    sys.platform='linux'
    import native_simulation_motion_fixture
    run(imp.load_dynamic('offline_math_batch_native',sys.argv[1]))
