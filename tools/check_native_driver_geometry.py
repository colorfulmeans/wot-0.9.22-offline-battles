"""Local-driver hull sweeps through the actual CPython 2.7 frontier.

Native results are compared with outputs recorded from the reviewed native
build (tools/native_vectors/driver_geometry.json); then the imported driver,
traffic, projectile and mesh conformance checks run.
"""
from __future__ import print_function
import os,sys,imp,random,math,gc,json
sys.platform='linux';sys.dont_write_bytecode=True
root=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0]=[os.path.join(root,'tools'),os.path.join(root,'src/res/scripts/client')]
import native_simulation_motion_fixture
from native_fixed_vectors import Vectors
from gui.mods.offline_lan_0922 import native_math
from gui.mods.offline_lan_0922.ai.driver import LocalDriver, RECOVERY_YAW_OFFSET
backend=imp.load_dynamic('offline_math_batch_native',sys.argv[1])
native_math._backend=backend;native_math._attempted=True
rng=random.Random(134232);driver=LocalDriver();checks=0
vectors=Vectors('driver_geometry')
def admitted():return native_math.snapshot()['driver_geometry']
# Captured T95 side contact: centres approach, but overlap does not deepen.
with open(os.path.join(root,'tests','fixtures','caucasus_043353_contact_exits.json')) as stream:
 # Runtime driver rosters have byte-string keys on CPython 2.7. JSON
 # otherwise creates unicode keys, outside the native plain-dict contract.
 captured=json.load(stream,object_hook=lambda row:dict((str(k),v) for k,v in row.items()))['t95']
for rotation in (0.,.4,-1.2,math.pi):
 c=captured;sn,cs=math.sin(rotation),math.cos(rotation)
 def rotate(p):return (p[0]*cs+p[2]*sn,p[1],p[2]*cs-p[0]*sn)
 position=rotate(c['position']);yaw=c['yaw']+rotation
 peers=[dict(p,position=rotate(p['position']),yaw=p['yaw']+rotation) for p in c['peers']]
 for distance in (.05,.1,.5,1.,2.):
  before=admitted()
  actual=driver._reverse_blocked_by_vehicle(position,yaw,peers,c['half_length'],c['half_width'],distance)
  assert actual is None,(rotation,distance,actual)
  assert admitted()==before+1
  checks+=1
 # A second hull still vetoes the full rear corridor.
 rear=dict(id=99,position=(position[0]-math.sin(yaw)*8.,position[1],position[2]-math.cos(yaw)*8.),
           yaw=yaw,half_length=3.,half_width=2.)
 assert driver._reverse_blocked_by_vehicle(position,yaw,peers+[rear],c['half_length'],c['half_width'],2.)==99
 checks+=1
for case in range(1500):
 position=(rng.uniform(-10.,10.),rng.uniform(-2.,2.),rng.uniform(-10.,10.))
 yaw=rng.uniform(-math.pi,math.pi);length=rng.uniform(2.,5.);width=rng.uniform(1.,2.5)
 peers=[]
 for actor in range(30):
  p=dict(id=actor+1,position=(rng.uniform(-20.,20.),rng.uniform(-7.,7.),rng.uniform(-20.,20.)),
         yaw=rng.uniform(-math.pi,math.pi),half_length=rng.uniform(2.,5.),half_width=rng.uniform(1.,2.5),
         alive=bool(actor%3),velocity=(rng.choice((0.,.65,.6500001,1.)),0.,0.))
  peers.append(p)
 if case%10==0:peers[0].update(position=(position[0],position[1]+5.,position[2]),half_length=0.,half_width=None)
 distance=None if case%2 else rng.uniform(0.,15.)
 for revision in range(2):
  before=admitted()
  actual=(driver._reverse_blocked_by_vehicle(position,yaw,peers,length,width,distance),
          driver._static_hull_ahead(position,yaw,peers,length,width),
          driver._native_geometry(10,position,yaw,peers,length,width,RECOVERY_YAW_OFFSET))
  assert admitted()==before+3,'operation rejected a supported input'
  vectors.check('sweeps %d/%d'%(case,revision),actual)
  checks+=3
  peers[0]['position']=(position[0]-math.sin(yaw)*3.,position[1],position[2]-math.cos(yaw)*3.)
class Trap(dict):
 def get(self,*args):raise AssertionError('native invoked mapping code')
assert backend.driver_geometry(0,(0.,0.,0.,0.,3.5,1.5,5.6),[Trap()],(.25,.5,.75,1.)) is None
# A rejected sweep is occupied by an unnamed hull; a rejected pair keeps the
# stable slot-parity side (the R1 rule of the native-op deletion).
assert driver._reverse_blocked_by_vehicle((0.,0.,0.),0.,[Trap()],3.5,1.5) is True
assert driver._last_reverse_receipt['result']=='native_rejected'
assert driver._static_hull_ahead((0.,0.,0.),0.,[Trap()],3.5,1.5) is True
state=driver._state(1,3,(0.,0.,0.))
assert driver._select_recovery_side(state,(0.,0.,0.),0.,[Trap()],3.5,1.5)==driver._fallback_recovery_side(state)
refs=sys.getrefcount(peers[0])
for unused in range(100):driver._native_geometry(10,position,yaw,peers,length,width,RECOVERY_YAW_OFFSET)
gc.collect();assert sys.getrefcount(peers[0])==refs
print('Driver geometry fixed vectors:',vectors.finish(),'outputs;',checks,'native results; rejection rule and ownership passed')

from native_driver_scenarios import run as run_driver_scenarios
run_driver_scenarios(backend)

from check_native_traffic_geometry import run as check_traffic_geometry
check_traffic_geometry(backend)

from check_native_traffic_crossing import run as check_crossing
check_crossing(backend)

from check_native_projectile_math import run as check_projectile_math
check_projectile_math(backend)

from check_native_projectile_spatial import run as check_projectile_spatial
check_projectile_spatial(backend)

from check_native_internal_mesh_cone import run as check_internal_mesh_cone
check_internal_mesh_cone(backend)

from check_native_projectile_cursor import run as check_projectile_cursor
check_projectile_cursor(backend)

from check_native_internal_mesh_queries import run as check_internal_mesh_queries
check_internal_mesh_queries(backend)

from check_native_driver_mesh_migration import run as check_driver_mesh_migration
check_driver_mesh_migration(backend)
