"""Conformance for remaining projectile numeric helpers, not the game ABI.

Usage: python tools/check_native_projectile_cursor.py HOST_EXTENSION
The driver conformance runner calls run(backend) on the actual Python 2.7 host.
Results are compared with tools/native_vectors/projectile_cursor.json,
recorded from the reviewed native build. Optional isolated-harness controls
exercise allocation and diagnostic cleanup.
"""
from __future__ import print_function
import gc
import itertools
import json
import os
import random
import sys


def load(name, path):
    if sys.version_info[0] < 3:
        import imp
        return imp.load_dynamic(name, path) if path.endswith(('.so', '.pyd')) else imp.load_source(name, path)
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(backend):
    from native_fixed_vectors import Vectors
    from gui.mods.offline_lan_0922 import native_math as adapter
    from gui.mods.offline_lan_0922 import projectile_runtime as module
    saved_backend = adapter._backend, adapter._attempted
    adapter._backend, adapter._attempted = backend, True
    rng = random.Random(15133235)
    vectors = Vectors('projectile_cursor')
    counts = dict(numeric=0, chords=0, intervals=0, boundaries=0,
                  rejected=0, allocations=0)

    def admitted():
        return adapter.snapshot()['projectile_math']

    def outcome(function, args, generator=False):
        try:
            value = function(*args)
            return ('ok', list(value) if generator else value)
        except adapter.NativeOperationError:
            # A rejected input raises; the projectile owner settles the shot.
            return ('rejected',)

    def boundaries_summary(rows):
        # Long generators are summarized: count, both ends and the sums.
        return (len(rows), rows[:3], rows[-3:], sum(row[0] for row in rows),
                sum(row[1] for row in rows))

    def check(name, args, generator=False, supported=True):
        before = admitted()
        actual = outcome(getattr(module, name), args, generator)
        if supported:
            assert actual[0] == 'ok', (name, args, actual)
            calls = (len(actual[1]) + 63) // 64 if generator else 1
            assert admitted() == before + calls, ('native rejected', name)
        else:
            assert actual == ('rejected',), (name, args, actual)
        if generator:
            counts['intervals'] += 1
            counts['boundaries'] += len(actual[1]) if actual[0] == 'ok' else 0
            if actual[0] == 'ok':
                actual = ('ok', boundaries_summary(actual[1]))
        else:
            counts['numeric' if supported else 'rejected'] += 1
        vectors.check(name, actual)

    try:
        for case in range(700):
            a,b,c,d = [tuple(rng.uniform(-2500.,2500.) for unused in range(3)) for j in range(4)]
            t,u = rng.uniform(-1.,10.),rng.uniform(-1.,2.)
            check('projectile_range_distance', ({'start':a, 'payload':{'range_origin':b}},c))
            check('trajectory_position', (a,b,c,t))
            check('lerp3', (a,b,u))
            if case < 60:
                check('substep_boundaries', (u,t,rng.choice((.001,.013,.05,.2))), True)
            chord = (a,b,c,0.,max(0.,u),max(0.,u)+.05,100.,rng.uniform(0.,110.))
            before=admitted(); actual=module.prepare_chord(*chord)
            assert admitted()==before+1
            vectors.check('chord', actual)
            counts['chords']+=1

        zero,unit=(0.,0.,0.),(0.,1.,0.)
        for value in (-0.,0.,1.e-320,-1.e-320,1.e-12,-1.e-12,None,False,True):
            check('trajectory_position',(zero,unit,zero,value))
            check('lerp3',(zero,unit,value))
        for point in ((-0.,0.,-0.),(1.e-320,0.,0.),(1.e-12,-1.e-12,0.)):
            check('projectile_range_distance',({'start':zero},point))
        for end in (0.,1.e-9,1.e-9+1.e-20,.01,.05,3.2,3.25,10.,50.):
            check('substep_boundaries',(0.,end,.05),True)
        for step in (None,False,-1.,0.,.0001,.001,.05,.2):
            check('substep_boundaries',(-1.,4.,step),True)
        for value in (None,(),(1.,),(1.,2.),'xyz',(0.,float('nan'),1.),(0.,float('inf'),1.)):
            check('trajectory_position',(value,unit,zero,.2),supported=False)
            check('lerp3',(value,unit,.2),supported=False)
        for elapsed in ('not a number',float('nan'),float('inf')):
            check('trajectory_position',(zero,unit,zero,elapsed),supported=False)
        check('projectile_range_distance',({'payload':{'range_origin':None}},unit),supported=False)
        class Trap(object):
            def __float__(self): raise AssertionError('native invoked conversion')
            def __iter__(self): raise AssertionError('native invoked iteration')
        class SequenceTrap(list):
            def __len__(self): raise AssertionError('native invoked length')
            def __getitem__(self,key): raise AssertionError('native invoked indexing')
        assert backend.projectile_math(32,(Trap(),unit),()) is None
        assert backend.projectile_math(33,(zero,unit,zero),(Trap(),)) is None
        assert backend.projectile_math(34,(SequenceTrap(unit),zero),(.2,)) is None
        assert backend.projectile_math(35,(),(1.e20,1.e20+1.e10,.05)) is None
        for op in (-1,31,36,1.e100,Trap()):
            assert backend.projectile_math(op,(),()) is None
        conversions=[]
        class Number(object):
            def __float__(self): conversions.append(1); return 2.
        class State(dict):
            def get(self,key,*rest): conversions.append(key); return dict.get(self,key,*rest)
        # The frozen range origin is read once; native never converts it.
        try:
            module.projectile_range_distance(State(start=(Number(),0.,0.)),zero)
        except adapter.NativeOperationError:
            pass
        else:
            raise AssertionError('custom numeric origin was admitted')
        assert conversions==['payload']
        conversions[:]=[]
        gen=module.substep_boundaries(Number(),6.,0.)
        assert not conversions and next(gen)==(2.,2.05)
        module.PROJECTILE_MAX_SUBSTEP_SECONDS=.001
        try:
            tail=list(gen)
        finally:
            module.PROJECTILE_MAX_SUBSTEP_SECONDS=.05
        # The step was frozen at the first boundary; later batches keep it.
        assert conversions==[1]
        vectors.check('frozen generator', boundaries_summary(tail))
        gen=module.substep_boundaries(0.,100.,.001);next(gen);before=admitted();gen.close()
        assert admitted()==before
        a,b=[2.,3.,4.],[10.,12.,14.];first=module.lerp3(a,b,.5);a[0]=6.
        assert module.lerp3(a,b,.5)!=first
        saved=tuple(a),tuple(b),sys.getrefcount(a),sys.getrefcount(b)
        for unused in range(10000): module.lerp3(a,b,.5)
        gc.collect();assert saved==(tuple(a),tuple(b),sys.getrefcount(a),sys.getrefcount(b))
        if hasattr(backend,'test_allocation_budget'):
            for op,vectors_in,scalars,n in ((32,(zero,unit),(),1),(33,(zero,unit,zero),(.1,),4),
                                            (34,(zero,unit),(.1,),4),(35,(),(0.,.05,.05),4),
                                            (35,(),(0.,3.2,.05),193)):
                for budget in range(n):
                    backend.test_allocation_budget(budget)
                    try: backend.projectile_math(op,vectors_in,scalars)
                    except MemoryError: counts['allocations']+=1
                    else: raise AssertionError(('allocation failure missing',op,budget))
                    finally: backend.test_allocation_budget(-1)
            backend.test_diag_begin()
            backend.projectile_math(33,(zero,unit,zero),(.1,))
            backend.projectile_math(35,(),(0.,1.,.05))
            rows=backend.test_diag_end()
            assert set(row[0] for row in rows)=={33,35}
            assert all(row[1:3]==(1,0) and all(x>=0. for x in row[3:]) for row in rows)
        print('Projectile cursor fixed vectors:',vectors.finish(),'outputs;',json.dumps(counts,sort_keys=True))
        return counts
    finally:
        adapter._backend, adapter._attempted = saved_backend


if __name__=='__main__':
    sys.dont_write_bytecode=True
    sys.platform='linux'
    if len(sys.argv)!=2:
        raise SystemExit('usage: check_native_projectile_cursor.py HOST_EXTENSION')
    root=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:0]=[os.path.join(root,'tools'),os.path.join(root,'src/res/scripts/client')]
    import native_simulation_motion_fixture
    run(load('offline_math_batch_native',sys.argv[1]))
