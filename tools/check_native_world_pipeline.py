"""Current Python physical owner over the fused C++ world-query frontiers.

The source-derived drive block runs with the shipping native extension. The
reused ray scope must reproduce the uncached run exactly: full states,
reports, committed effects and the order of every engine query. The uncached
run is compared with tools/native_vectors/native_world_pipeline.json through
its physical signature: every actor's final pose, the scenario actor's pose
in each frame, reports, effects, the engine-query count and the first and
last 16 queries. Analytic fixtures do not establish embedded-game performance.
"""
from __future__ import print_function
import os,sys,imp,copy,time,json,math,re,textwrap
sys.platform='linux'
tools=os.path.dirname(os.path.abspath(__file__));sys.path.insert(0,tools)
scene_module=imp.load_source('simulation_motion_scene',tools+'/native_simulation_motion_fixture.py')
from gui.mods.offline_lan_0922 import native_math,bot_runtime as bot
from gui.mods.offline_lan_0922.native_engine_query import EngineQuery
from native_fixed_vectors import Vectors


def near(a, b, label):
    if isinstance(b, dict):
        assert set(a) == set(b), (label, a, b)
        for key in b:
            near(a[key], b[key], label + '/' + str(key))
    elif isinstance(b, (tuple, list)):
        assert len(a) == len(b), (label, a, b)
        for i, pair in enumerate(zip(a, b)):
            near(pair[0], pair[1], label + '[%d]' % i)
    elif isinstance(b, bool):
        assert a == b, (label, a, b)
    elif b is None or isinstance(b, (str, bytes, type(u''))):
        assert a == b, (label, a, b)
    else:
        assert abs(float(a) - float(b)) <= 2.e-7 * max(1., abs(float(b))), (label, a, b)


def reference_drive(module):
    # Use the maintained mature drive block verbatim. This is not another
    # hand-written acceleration or collision oracle.
    source = open(module.__file__.replace('.pyc', '.py')).read()
    match = re.search(r"(?m)^([ \t]+)params = self\._physics_params_for\(state\['id'\]\)\n\1# Direction probes", source)
    if match is None:
        raise RuntimeError('Maintained physical reference block is missing')
    start = match.start()
    tail = re.search(r"(?m)^[ \t]+if diagnostic is not None:\n[ \t]+diagnostic.phase\('bot.aim_fire'\)", source[start:])
    if tail is None:
        raise RuntimeError('Physical reference boundary is missing')
    end = start + tail.start()
    body = textwrap.dedent(source[start:end])
    prefix = '''def drive(self,state,step,now,command,motion_probe,throttle,turn,path_clear,pose_frozen,travel_sign,neighbours,descriptor,siege_motion_locked,maximum_probe_distance=None,rotation_roster=None):
    if rotation_roster is None:
        rotation_roster = tuple(self.states.items())
    position = _position(state)
    travel_yaw = state['yaw'] + (math.pi if travel_sign < 0. else 0.)
    steer_dir = 1 if turn > .01 else -1 if turn < -.01 else 0
    state['movement_dir'] = 1 if throttle > .01 else -1 if throttle < -.01 else 0
    state['rotation_dir'] = steer_dir
    state.pop('_contact_motor_turn', None)
    baked_shallow_escape = False
    controlled_shallow = self.navigator.controlled_shallow_step
    controlled_shallow_commit = self.navigator.controlled_shallow_committed
    exact_motion_owns_collision = callable(self.motion_resolver)
    passive_forwards = {}
    attempted_yaws = {}
    navigation_grid = getattr(self.navigator,'grid',None)
'''
    namespace = dict(module.__dict__)
    code = prefix + ''.join('    ' + line + '\n' for line in body.splitlines())
    code += '    return passive_forwards,attempted_yaws\n'
    exec(compile(code, '<maintained physical drive>', 'exec'), namespace)
    return namespace['drive']


def run_reference(scene, module, commands, step, now, drive):
    runtime = scene.runtime
    players = [scene.human]
    runtime._contact_players, runtime._contact_now = players, now
    runtime._consume_human_contact_pushes(players, now)
    ticks, safe, attempted, passive, locked, integrated = {}, {}, {}, {}, {}, set()
    rotation_roster = tuple(runtime.states.items())
    for state in runtime.states.values():
        if not state.get('alive'):
            continue
        runtime._advance_bot_drowning(state, step)
        runtime._advance_bot_overturn(state, step)
        if not state.get('alive'):
            continue
        siege_locked = runtime._advance_bot_siege(state, step)
        actor = state['id']
        if getattr(scene, 'new_siege', False) and scene.frame_index == 0 and actor == 16:
            runtime._set_bot_siege_state(state, 1, 2., 2.)
            siege_locked = True
        ticks[actor] = module._position(state)
        safe[actor] = module.prebaked_navigation.pose_is_safe(
            runtime.baked_graph, ticks[actor], shoulder_cells=0,
            hazard_mask=module.prebaked_navigation.MOTION_FATAL_HAZARDS)
        if siege_locked:
            locked[actor] = (state['x'], state['z'], state['yaw'])
        throttle, turn, slope = commands[actor]
        if siege_locked:
            throttle = turn = 0.
            state['speed'] = state['push_x'] = state['push_z'] = 0.
            state['movement_dir'] = state['rotation_dir'] = 0
            runtime._turn_speeds[actor] = 0.
        probe = {'clear': True, 'collision': False, 'slope': slope}
        state['speed'] = state.get('speed', 0.0)
        f, a = drive(runtime, state, step, now,
            {'move_position': (state['x'], state['y'], state['z']+30.)}, probe,
            throttle, turn, True, False, 1., (), runtime._descriptors[actor], siege_locked,
            rotation_roster=rotation_roster)
        passive.update(f)
        attempted.update(a)
        integrated.add(actor)
    for actor, pose in locked.items():
        state = runtime.states[actor]
        state['x'], state['z'], state['yaw'] = pose
        state['speed'] = state['push_x'] = state['push_z'] = 0.
        state['movement_dir'] = state['rotation_dir'] = 0
        runtime._turn_speeds[actor] = 0.
    ordered = runtime._ordered_states()
    settled, ballistic, blocked = {}, {}, {}
    for state in ordered:
        actor = state['id']
        if state.get('alive') and actor in integrated:
            previous_air = bool(state.get('airborne'))
            driven = module._position(state)
            blocked[actor] = runtime._update_vertical_motion(state, step, ticks[actor], attempted[actor])
            ballistic[actor] = previous_air or bool(state.get('airborne'))
            if not blocked[actor] and not ballistic[actor]:
                runtime._guard_realised_pose(state, ticks[actor], safe[actor], attempted[actor], navigation_pose=driven)
            settled[actor] = module._position(state)
    runtime._guard_tank_translations(players, ticks)
    for actor, forced in passive.items():
        state = runtime.states[actor]
        if state.get('alive') and actor not in locked:
            yaw = state['yaw']
            runtime._apply_tank_contact_response(state,
                {'delta_velocity': (math.sin(yaw)*forced, math.cos(yaw)*forced), 'correction': (0.,0.)},
                step, advance_push=False, advance_forward=True)
    reports = runtime._resolve_tank_contacts(players, now, step)
    for actor, pose in locked.items():
        state = runtime.states[actor]
        state['x'], state['z'], state['yaw'] = pose
        state['speed'] = state['push_x'] = state['push_z'] = 0.
        state['movement_dir'] = state['rotation_dir'] = 0
        runtime._turn_speeds[actor] = 0.
    for state in ordered:
        actor = state['id']
        if actor not in settled:
            continue
        after_contacts = module._position(state)
        if abs(state['x']-settled[actor][0]) > 1.e-6 or abs(state['z']-settled[actor][2]) > 1.e-6:
            rollback = (state['x'], settled[actor][1], state['z'])
            blocked[actor] = blocked[actor] or runtime._update_vertical_motion(state, 0., rollback, attempted[actor])
        if not blocked[actor] and not ballistic[actor] and not state.get('airborne'):
            runtime._guard_realised_pose(state, settled[actor], False, attempted[actor], navigation_hazards=False)
        trace = state.get('_motion_stall_pending')
        if trace is not None:
            trace['after_contacts'] = after_contacts
    return reports


def setup(scene, case, bot):
    state = scene.runtime.states[16]
    if case == 'motion_trace':
        state['_motion_stall_pending'] = {}
    elif case == 'new_siege':
        scene.new_siege = True
        normal = scene.runtime._descriptors[16]
        scene.runtime._descriptor_pairs[16] = (normal, normal)
        state.update(speed=4., push_x=.3, push_z=.5)
    elif case == 'wall':
        state.update(x=0., z=-11., yaw=0., speed=14.)
    elif case == 'wreck':
        state.update(x=48., z=8., alive=False, health=0., speed=0.,
                     push_x=2., push_z=6., push_yaw=.35,
                     _contact_dynamics=True)
    elif case == 'landing':
        state.update(x=40., z=-40., y=2., airborne=True,
                     vertical_speed=-18., health=1000.)
    elif case == 'fatal_landing':
        state.update(x=40., z=-40., y=1., airborne=True,
                     vertical_speed=-35., health=1.)
    elif case == 'airborne_wall':
        state.update(x=0., z=-10., y=1., yaw=0., speed=40.,
                     airborne=True, vertical_speed=-2., health=1.)
    elif case == 'drowning':
        scene.runtime._water_depth_probe = lambda point: 5.
        state.update(_drown_time=bot.BOT_DROWNING_SECONDS,
                     _drown_check=bot.BOT_DROWNING_PROBE_SECONDS,
                     push_x=.25, push_z=.5)
    elif case == 'overturn':
        state.update(pitch=math.pi/2., roll=math.pi/2.,
                     _overturn_check=bot.BOT_OVERTURN_IGNORE_SECONDS,
                     _overturn_level=2,
                     _overturn_time=bot.BOT_OVERTURN_DEATH_SECONDS,
                     push_x=.25, push_z=.5)


POSE_FIELDS = ('x', 'y', 'z', 'yaw', 'pitch', 'roll', 'speed', 'vertical_speed',
               'push_x', 'push_z', 'airborne', 'alive', 'health', 'siege_state')


def physical_signature(states, reports, queries, effects):
    """A compact fixed-vector view of one run; 16 is the scenario actor."""
    pose = lambda state: [state.get(name) for name in POSE_FIELDS]
    return (dict((actor, pose(state)) for actor, state in states[-1].items()),
            [pose(frame[16]) for frame in states], reports, effects,
            len(queries), queries[:16], queries[-16:])


def engine_queries(scene):
    # Keep exact ordered native frontiers. Ignore trace-only simulation labels.
    return [(row['name'], row['args']) for row in scene.frontier_log
            if row['edge'] == 'start']


extension=sys.argv[1]
backend=imp.load_dynamic('offline_math_batch_native',extension)
drive=reference_drive(bot)
original_ray=EngineQuery._ray
def uncached_ray(self,*args):
 # Compare every requested engine frontier before testing the production
 # reuse policy.
 scopes=self._ray_scopes
 self._ray_scopes=[]
 try:return original_ray(self,*args)
 finally:self._ray_scopes=scopes

def check_reused_queries(actual,expected,label):
 # Reuse may omit only an earlier identical, unfiltered ray. Retain the
 # complete relative order of every actual frontier, including effects.
 index=0;seen=[];omitted=0
 for row in expected:
  if index<len(actual) and row==actual[index]:
   index+=1
  else:
   assert row[0]=='wg_collideSegment' and len(row[1])==5 and not row[1][4], (label,'unexpected omission',row)
   assert row in seen, (label,'new geometry omitted',row)
   omitted+=1
  seen.append(row)
 assert index==len(actual), (label,'reordered or additional queries',index,len(actual))
 return omitted

vectors=Vectors('native_world_pipeline')
results=[]
for case in ['movement','wall','wreck','landing','fatal_landing','airborne_wall','drowning','overturn','new_siege','motion_trace']:
 arms=[]
 for reuse in (False,True):
  EngineQuery._ray=original_ray if reuse else uncached_ray
  scene=scene_module.HostScene(case,native_library=extension);setup(scene,case,bot)
  native_math._backend,native_math._attempted=backend,True
  commands=dict((a,(1.,(a%3-1)*.15,0.)) for a in scene.runtime.states)
  scene.frontier_log[:]=[];start=time.clock();states=[];reports=[]
  for frame in range(4):
   scene.now=.2*(frame+1);scene.frame_index=frame
   reports.append(run_reference(scene,bot,commands,.2,scene.now,drive))
   states.append(copy.deepcopy(scene.runtime.states))
  elapsed=(time.clock()-start)*1000
  assert native_math.snapshot()['world_failures']==0
  assert native_math.snapshot()['world_run_native']>0
  arms.append((states,reports,engine_queries(scene),scene.effect_log,elapsed))
 EngineQuery._ray=original_ray
 try:
  vectors.check(case,physical_signature(*arms[0][:4]),tolerance=2.e-7)
  for i in (0,1,3):near(arms[1][i],arms[0][i],case+'/reuse/'+str(i))
  omitted=check_reused_queries(arms[1][2],arms[0][2],case+'/reuse/queries')
 except AssertionError as e:
  print('DIFFERENCE',case,str(e)[:1500]);raise
 print('PASS',case,'native/reused ms/4frames',round(arms[0][4],3),round(arms[1][4],3))
 results.append(dict(case=case,native_ms=arms[0][4],
                     reused_ms=arms[1][4],reused_rays=omitted))
recorded=vectors.finish()
print(json.dumps(dict(ok=True,cases=len(results),states_per_case=116,
                      fixed_vectors=recorded,results=results),sort_keys=True))
