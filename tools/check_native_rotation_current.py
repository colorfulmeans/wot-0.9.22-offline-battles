"""Actual CPython 2.7 conformance for fused current-release rotation geometry.

Native rotation_current outputs are compared with fixed vectors recorded from
the reviewed extension (tools/native_vectors/check_native_rotation_current.json)
and with the native rotation_fraction sweep over the same explicit peers.
"""
from __future__ import print_function
import sys,os,imp,random,math,time,gc
sys.platform='linux';sys.dont_write_bytecode=True
root=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0]=[os.path.join(root,'tools'),os.path.join(root,'src/res/scripts/client')]
import native_simulation_motion_fixture
from gui.mods.offline_lan_0922 import native_math,tank_collision,bot_runtime
from native_fixed_vectors import Vectors
backend=imp.load_dynamic('offline_math_batch_native',sys.argv[1]);native_math._backend,native_math._attempted=backend,True
vectors=Vectors('check_native_rotation_current')
rng=random.Random(1022);checks=0
runtime=bot_runtime.BotRuntime.__new__(bot_runtime.BotRuntime)
def peers_of(source,supplied,states):
 # Explicit rotation peers of the current sequential poses.
 return list(supplied)+[dict(position=(raw['x'],raw['y'],raw['z']),
  shape=raw.get('collision_shape'),yaw=raw.get('yaw',0.))
  for actor,raw in states.items() if actor!=source['id']]
for case in range(500):
 states={}
 for actor in range(1,31):
  span=12. if case%3==0 else 150.
  states[actor]=dict(id=actor,x=rng.uniform(-span,span),y=rng.uniform(-2.,2.),z=rng.uniform(-span,span),
                   yaw=rng.uniform(-math.pi,math.pi),team=1 if actor<16 else 2,
                   alive=actor%7!=0,collision_shape=(rng.uniform(1.,2.5),rng.uniform(2.,5.),-.8,2.))
 runtime.states=states;source=states[1];position=(source['x'],source['y'],source['z']);yaw=source['yaw'];target=yaw+rng.uniform(-.4,.4)
 supplied=[dict(position=(30.,0.,10.),shape=(1.5,3.5,-.8,2.),yaw=.5)]
 for revision in range(2):
  actual=backend.rotation_current(position,yaw,target,source['collision_shape'],tuple(supplied),tuple(states.items()),1)
  assert actual is not None,'native projection rejected a current producer'
  vectors.check('current%d.%d'%(case,revision),actual)
  swept=tank_collision.rotation_fraction(position,yaw,target,source['collision_shape'],peers_of(source,supplied,states))
  assert abs(actual-swept)<=1.e-10,(case,actual,swept)
  assert actual==runtime._rotation_fraction_for(source,position,yaw,target,supplied)
  checks+=1
  for push in (False,True):
   admitted=lambda peer:((not peer.get('alive',True) and not push) or
                         (peer.get('alive',True) and peer.get('team')==source.get('team')))
   actual=runtime._planning_rotation_fraction_for(source,position,yaw,target,supplied,push)
   vectors.check('planning%d.%d.%s'%(case,revision,push),actual)
   expected=backend.rotation_current(position,yaw,target,source['collision_shape'],
    tuple(peer for peer in supplied if admitted(peer)),
    tuple((actor,raw) for actor,raw in states.items() if actor!=1 and admitted(raw)),1)
   assert actual==expected,(case,push,actual,expected)
   checks+=1
  states[2]['x']+=2.;states[2]['yaw']+=.2
class Trap(dict):
 def get(self,*args):raise AssertionError('native invoked arbitrary mapping code')
assert backend.rotation_current(position,yaw,target,source['collision_shape'],(),((2,Trap()),),1) is None
# A rejected projection is not proved: both wrappers block the turn.
failures=native_math.snapshot()['failures']
shape=states[2]['collision_shape'];states[2]['collision_shape']=(1.,2.,3.)
assert runtime._rotation_fraction_for(source,position,yaw,target,supplied)==0.
assert runtime._planning_rotation_fraction_for(source,position,yaw,target,supplied)==0.
assert native_math.snapshot()['failures']==failures+2
states[2]['collision_shape']=shape;checks+=2
refs=sys.getrefcount(source);pairs=tuple(states.items())
for unused in range(100):
 assert backend.rotation_current(position,yaw,target,source['collision_shape'],tuple(supplied),pairs,1) is not None
gc.collect();assert sys.getrefcount(source)==refs+1
start=time.clock()
for unused in range(1000):runtime._rotation_fraction_for(source,position,yaw,target,supplied)
native=(time.clock()-start)*1000/1000
print('Current rotation conformance:',checks,'fresh rosters; native ms per call:',native)
start=time.clock()
for unused in range(3000):runtime._planning_rotation_fraction_for(source,position,yaw,target,supplied)
native=(time.clock()-start)*1000/3000
recorded=vectors.finish()
print('Planning projection native ms per call:',native,'-',recorded,'fixed vectors')
