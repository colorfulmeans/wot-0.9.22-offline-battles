"""Real CPython 2.7 pose boundary and batched observation projection contracts.

Native outputs are compared with fixed vectors recorded from the reviewed
native build (tools/native_fixed_vectors.py).
"""
from __future__ import print_function
import gc, imp, os, random, sys, time
from check_native_simulation_control import load_sources
from native_fixed_vectors import Vectors

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
facade = load_sources(os.path.join(root,'src/res/scripts/client'))
from gui.mods.offline_lan_0922 import native_math
backend = imp.load_dynamic('offline_math_batch_native', sys.argv[1])
native_math._backend, native_math._attempted = backend, True
vectors = Vectors('control_projection')
rng = random.Random(2026101201)
poses = 0
for index in range(200):
    source = dict((name,rng.uniform(-10.,10.)) for name in facade._POSE_NAMES[:-1])
    if index % 2: source['position'] = (1.,-0.,3.)
    if index % 3: source['velocity'] = (1.,2.,3.)
    source['ignored_metadata'] = {'crew': [], 'extra': object()}
    wire = dict((name.decode('ascii'),value) for name,value in source.items())
    actual = facade._pose(wire)
    assert actual is not None
    vectors.check('unicode_pose.%d' % index, actual)
    # Only the projected byte-key fields reach the strict native reader.
    assert backend.control_pose(wire) is None
    assert 'ignored_metadata' in wire
    poses += 1

# Absent and None fields, list positions and list velocities.
fields = random.Random(2026120301)
for case in range(100):
    source = dict(x=fields.uniform(-300.,300.), y=fields.uniform(-20.,20.),
                  z=fields.uniform(-300.,300.), yaw=fields.uniform(-3.2,3.2),
                  speed=fields.uniform(-20.,50.))
    for name in facade._CONTACT_KEYS[:10]:
        if case % 3 == 0:
            source[name] = (None if case % 7 == 0 and name not in ('x','y','z')
                            else fields.random())
    if case % 4 == 0: source['position'] = [1.,2.,3.]
    if case % 5 == 0: source['velocity'] = [.3,.5,.7]
    actual = facade._pose(source, wire_fields=False)
    assert actual is not None and actual == backend.control_pose(source)
    vectors.check('pose.%d' % case, actual)
    poses += 1

class Converted(object):
    def __float__(self): return 4.25
class Trap(dict):
    def __getitem__(self, key):
        raise AssertionError('native guard invoked user code')
# The native reader never converts or calls user code; the client leaves a
# rejected pose out of its sample batch.
for source in ({u'x': Converted(), u'y': 0., u'z': 3.}, {'position': True},
               {'x': None}, Trap(x=1.)):
    assert backend.control_pose(source) is None
    assert facade._pose(source) is None

rows_checked = 0
for index in range(50):
    rows=[]
    for actor in range(index % 31):
        mask=rng.randrange(2048)
        values=tuple(rng.uniform(-10.,10.) for unused in range(13))
        position=(float(actor),-0.,3.)
        if index % 2: position=list(position)
        rows.append(((1,actor),(0,actor+30),float(index),12.,(position,values,mask)))
    if not rows:
        assert facade._observation_rows(()) == ()
        continue
    actual=backend.control_observation_rows(tuple(rows))
    assert actual is not None
    vectors.check('observation_rows.%d' % index, actual)
    assert facade._observation_rows(tuple(rows)) == actual
    for a,b in zip(actual,rows):
        assert a[0] is b[0] and a[1] is b[1]
        if type(b[4][0]) is tuple: assert a[4]['position'] is b[4][0]
    rows_checked += len(rows)

class TrapRows(list):
    def __iter__(self): raise AssertionError('native iteration')
assert backend.control_observation_rows(TrapRows()) is None
assert backend.control_observation_rows(((0,0,0,0,((),(),0)),)) is None
row=((1,1),(0,2),3.,12.,((1.,2.,3.),tuple(float(i) for i in range(13)),2047))
# A rejected batch applies no observation event.
for rejected in (TrapRows((row,)), iter((row,)), (row,(0,0,0,0,((),(),2047)))):
    assert facade._observation_rows(rejected) == ()
rows=(row,)*30
actual=backend.control_observation_rows(rows)
assert actual is not None and all(item == actual[0] for item in actual)
vectors.check('observation_rows.repeated', actual[0])
refs=sys.getrefcount(row)
for unused in range(1000):
    actual=backend.control_observation_rows(rows)
del actual
gc.collect()
assert sys.getrefcount(row)==refs
samples=[]
for index in range(7):
    start=time.clock()
    for unused in range(2000): facade._observation_rows(rows)
    samples.append((time.clock()-start)*1000./2000.)
compared=vectors.finish()
print('Control projection conformance:',poses,'poses,',rows_checked,
      'observation rows,',compared,'fixed vectors, ownership and rejection passed')
print('Complete 30-row preparation median ms native:',sorted(samples)[3])
