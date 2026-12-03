"""CPython 2.7 conformance for persistent native perception and control laws.

This checks the actual Python reference laws, state histories and synchronous
query order. It does not establish BigWorld behavior or Windows frame pacing.
"""
from __future__ import print_function
import argparse
import copy
import imp
import json
import os
import random
import sys
import types
import timeit
sys.dont_write_bytecode = True
RESOLVERS = imp.load_source('bot_descriptor_resolvers', os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'tests', 'bot_descriptor_resolvers.py'))


def load_sources(path):
    module_dir = os.path.join(path, 'gui', 'mods', 'offline_lan_0922')
    for name in ('gui', 'gui.mods', 'gui.mods.offline_lan_0922'):
        package = types.ModuleType(name)
        package.__path__ = [module_dir] if name.endswith('0922') else []
        sys.modules[name] = package
    from gui.mods.offline_lan_0922 import native_control_core
    return native_control_core


def _effective_params_snapshot(mass=25000.0, base_moving=0.171,
                               base_still=0.228, shot_factor=0.10,
                               ramming_bonus=0.0,
                               spall_coefficient=1.0):
    crew_members = [{
        'instance': 'commander', 'roles': ['commander'], 'skills': [],
    }]
    controlled_impact_level = max(
        0.0, float(ramming_bonus) / 0.0015)
    if controlled_impact_level > 0.0:
        crew_members.append({
            'instance': 'driver', 'roles': ['driver'],
            'skills': [{
                'name': 'driver_rammingmaster',
                'level': controlled_impact_level,
                'active': True, 'enabled': True,
            }],
        })
    crew_names = [member['instance'] for member in crew_members]
    return {
        'version': 1,
        'loadout': {
            'crew_level': 100.0, 'commander_level': 100.0,
            'effective_crew_level': 100.0, 'crew_multiplier': 1.0,
            'crew_factor': 1.0, 'gun_rotation_factor': 1.0,
            'reload_factor': 1.0, 'aim_time_factor': 1.0,
            'dispersion_factor': 1.0, 'repair_factor': 1.0,
            'vehicle_rotation_factor': 1.0, 'radio_factor': 1.0,
            'bloom_move_factor': 1.0, 'bloom_rotation_factor': 1.0,
            'bloom_turret_factor': 1.0,
            'terrain_resistance_factors': [1.0, 1.0, 1.0],
            'has_big_kit': False, 'from_client_factors': True,
            'has_rammer': False, 'has_aim_drives': False,
            'has_ventilation': False, 'has_stabiliser': False,
            'has_rations': False, 'has_brotherhood': False,
            'has_snap_shot': False, 'has_smooth_ride': False,
            'has_sixth_sense': False,
        },
        'physics': {
            'mass': float(mass), 'powerW': 500000.0,
            'speedFwd': 14.0, 'speedBwd': 7.0, 'rotSpd': 0.75,
            'terrainResist': [1.0, 1.0, 1.0],
            'specificFriction': 1.0, 'brakeDecel': 4.0,
            'trackCenter': 2.0, 'minPlaneNormalY': 0.2,
            'nativePowerRatio': 1.0, 'rotationIsAroundCenter': True,
        },
        'spotting': {
            'commander_level': 100.0, 'recon_level': 0.0,
            'situational_level': 0.0, 'camouflage_level': 0.0,
            'binocular_factor': 1.0, 'binocular_delay': 3.0,
            'camouflage_net_bonus': 0.0, 'camouflage_net_delay': 3.0,
            'has_binoculars': False, 'has_camouflage_net': False,
            'vision_factor': 1.0, 'camouflage_factor': 0.57,
            'invisibility_moving': [0.0, 1.0],
            'invisibility_still': [0.0, 1.0],
            'from_client_factors': True,
        },
        'ramming': {
            'spall_coefficient': float(spall_coefficient),
            'ramming_bonus': float(ramming_bonus),
        },
        'ammo': [[1, 20]],
        'camouflage': {
            'camouflage_id': None,
            'base_moving': float(base_moving),
            'base_still': float(base_still),
            'shot_factor': float(shot_factor),
        },
        'skills': {
            'sixth_sense': False, 'expert': False,
            'deadeye': False, 'intuition_chances': 0,
            'controlled_impact': controlled_impact_level >= 100.0,
            'designated_target': False, 'last_effort': False,
        },
        'crew': {
            'members': crew_members,
            'dynamic_spotting': {
                'crew': crew_names,
                'states': dict(
                    ('%d:%d' % (mask, fire), {
                        'vision': 1.0, 'signal': 1.0,
                        'camouflage': 1.0,
                        'base_moving': float(base_moving),
                        'base_still': float(base_still),
                        'invisibility_moving': [0.0, 1.0],
                        'invisibility_still': [0.0, 1.0],
                    })
                    for mask in range(1 << len(crew_members))
                    for fire in (0, 1)),
            },
        },
        'gun': {
            'clip_size': 1,
            'shots': [{
                'compact_descr': 1,
                'source_shot': {
                    'speed': 800.0, 'gravity': 9.81,
                    'maxDistance': 500.0,
                    'piercingPower': [100.0, 80.0],
                    'deadeye': False,
                    'shell': {
                        'kind': 'ARMOR_PIERCING', 'caliber': 37.0,
                        'damage': [40.0, 20.0],
                        'explosionRadius': 0.0,
                    },
                },
            }],
        },
    }

class Object(object):
    pass


class Checker(object):
    def __init__(self, backend, facade):
        self.backend, self.facade = backend, facade
        self.comparisons = 0
        self.contacts = self.visibility_queries = self.lifecycle_checks = 0
        self.contact_bridge_cost = [[], []]
        self.maximum_difference = 0.0
        self.human_frames = 0
        self.radio_summaries = 0

    def equal(self, actual, expected, path):
        if isinstance(expected, dict):
            assert isinstance(actual, dict) and set(actual) == set(expected), (path, actual, expected)
            for key in expected:
                self.equal(actual[key], expected[key], path + '.' + str(key))
        elif isinstance(expected, (tuple, list)):
            assert isinstance(actual, (tuple, list)) and len(actual) == len(expected), (path, actual, expected)
            for index, pair in enumerate(zip(actual, expected)):
                self.equal(pair[0], pair[1], path + '[%d]' % index)
        elif isinstance(expected, float):
            error = abs(float(actual) - expected)
            self.maximum_difference = max(self.maximum_difference, error)
            assert error <= 1e-11 * max(1.0, abs(expected)), (path, actual, expected)
        else:
            assert actual == expected, (path, actual, expected)
        self.comparisons += 1

    def owner(self):
        runtime = Object()
        from gui.mods.offline_lan_0922.radio import RadioNetwork
        runtime._radio_network = RadioNetwork()
        handle = self.backend.sim_open(13, 17)
        owner = self.facade.NativeControl(runtime, self.backend, handle)
        return owner, runtime

    def perception_cases(self, materialized=False):
        from gui.mods.offline_lan_0922 import bot_runtime as laws
        from gui.mods.offline_lan_0922 import spotting
        for asynchronous in (False, True):
            owner, unused_runtime = self.owner()
            reference = laws.BotRuntime(1, **RESOLVERS.resolvers())
            config, profiles = {}, {}
            rng = random.Random(8531)
            for actor in range(1, 31):
                team = 1 if actor <= 15 else 2
                position = (rng.uniform(-170., 170.), (actor % 3)*8.,
                            (-90. if team == 1 else 90.) + rng.uniform(-40.,40.))
                reference.states[actor] = dict(id=actor, kind='bot', network_id=actor,
                    team=team, slot=(actor-1)%15, alive=True, health=600, max_health=600,
                    x=position[0], y=position[1], z=position[2], yaw=.03*actor,
                    pitch=.01, roll=-.01, speed=0., fire_seq=0,
                    velocity=(0.,0.,0.), profile={'class_tag':'mediumTank'}, armor=80.)
                moving, still = .04+actor*.001, .15+actor*.001
                profile = dict(invisibility_moving=(.01,1.05),
                    invisibility_still=(.06,1.08), has_camouflage_net=actor%4==0,
                    camouflage_net_delay=1.0)
                profiles[actor] = ((moving, still), .4, profile)
                view = 270. + actor*2.
                delay = .8 if actor%3==0 else None
                reference._vision_ranges[actor] = (view, view*1.2 if delay is not None else view, delay)
                radio = 0. if actor%11==0 else 80. + actor*3.
                config[actor] = (team,(actor-1)%15,3.5,1.7,view,
                    view*1.2 if delay is not None else view,
                    -1. if delay is None else delay,still,moving,.01,.05,1.05,1.08,.4,
                    1. if profile['has_camouflage_net'] else -1.,radio,0.,0.)
                owner.configure((1,actor),config[actor])
            reference._spotting_profile = lambda target, tick=None: profiles[target['id']]
            reference._source_radio_range = lambda source, tick=None: config[source['id']][15]
            traces = [[], []]
            pending = [{}, {}]
            frame = [0]
            def response(index, source, target, fired, now, detection=None):
                pair = (source,target)
                traces[index].append((source,target,fired))
                clear = (source*7+target*11+frame[0]//5)%9 not in (0,1)
                foliage = .2 if (source+target)%5==0 else 0.
                if asynchronous:
                    if pair not in pending[index]:
                        camo = spotting.effective_camouflage(detection[2],
                            moving=detection[3], fired_recently=detection[4],
                            additive=detection[5], multiplier=detection[6],
                            shot_factor=detection[7], foliage_bonus=foliage)
                        pending[index][pair] = dict(line_of_sight=clear,
                            foliage_bonus=foliage, sampled_at=now,
                            detected=spotting.is_detected(detection[0],detection[1],camo,clear))
                        return None
                    return pending[index].pop(pair)
                return dict(line_of_sight=clear,foliage_bonus=foliage)
            if asynchronous:
                reference.visibility_async_probe = lambda source,target,fired,now,fire,detection: response(0,source['id'],target['id'],fired,now,detection)
            else:
                reference.visibility_probe = lambda source,target,fired=False: response(0,source['id'],target['id'],fired,frame[0]*.1)
            def native_probe(source,target,now,fire,detection,unused):
                d=(detection[0],detection[1],tuple(detection[2:4]),bool(detection[4]),
                   bool(detection[5]),detection[6],detection[7],detection[8])
                value=response(1,source[1],target[1],bool(detection[5]),now,d)
                if value is None:
                    return 2,0,0,0.,now
                return (0 if value['line_of_sight'] else 1,
                    int('detected' in value),int(value.get('detected',False)),
                    value['foliage_bonus'],value.get('sampled_at',now))
            for index in range(95):
                frame[0]=index
                now=index*.1
                if index in (18,45,64):
                    for actor in (1,4,17,23,29):
                        reference.states[actor]['fire_seq'] += 1
                for actor,state in reference.states.items():
                    state['alive'] = not (25<=index<38 and actor%5==0)
                    state['speed'] = 2. if (index+actor)%13<4 else 0.
                if index == 65:
                    for actor,state in reference.states.items():
                        state['z'] += 500. if actor > 15 else 0.
                if index == 80:
                    for actor,state in reference.states.items():
                        state['z'] -= 500. if actor > 15 else 0.
                order=[(1,actor) for actor in reference.states]
                samples=[(key,self.facade._pose(reference.states[key[1]]),
                    reference.states[key[1]]['fire_seq'],
                    8|int(reference.states[key[1]]['alive']),None) for key in order]
                owner.update_samples(samples)
                owner.begin_samples(order,now,48,asynchronous,False)
                if index == 0 or index % 4 != 1:
                    reference._begin_visibility_frame()
                reference._prepare_visibility_frame([],now,False)
                reference._configure_radio([],now,{})
                tick={}
                processed=set()
                traces[0][:]=[];traces[1][:]=[]
                for source in reference._ordered_states():
                    if not source['alive']:
                        continue
                    actor=source['id']
                    reference._note_source_stillness(source,now)
                    expected,unused_lookup=reference._contacts_for(source,[],now,{},tick,processed)
                    templates=dict(((1,k),dict(id=k,nested=reference.states[k])) for k in reference.states)
                    began=timeit.default_timer()
                    if materialized:
                        provider=lambda:tuple(templates.items())
                        if index==0 and actor==1:
                            # Replacement metadata is created after sight callbacks.
                            provider=lambda:tuple((key,dict(value,query_count=len(traces[1])))
                                for key,value in templates.items())
                        projected=owner._call('sim_control_contacts_materialized',
                            (1,actor),native_probe,provider,self.facade._CONTACT_KEYS,(True,False))
                        self.contact_bridge_cost[1].append(timeit.default_timer()-began)
                        actual=[]
                        for target in projected[0]:
                            if index==0 and actor==1:
                                self.equal(target['query_count'],len(traces[1]),'fused.live_metadata')
                            self.equal(target['nested'] is reference.states[target['id']],True,'fused.shallow')
                            flags=int(target['visible']) | (int(target['direct_visible'])<<1) | (int(target['fresh_visible'])<<2)
                            pose=self.facade._pose(target) if 'position' in target else None
                            actual.append(((1,target['id']),flags,0.,0.,pose))
                        for identifier,target in projected[1]:
                            assert target is projected[0][next(i for i,t in enumerate(projected[0]) if t['id']==identifier)]
                    else:
                        actual=owner.contacts((1,actor),native_probe)
                        projected=self.backend.contact_materialize(actual,tuple(templates[row[0]] for row in actual),self.facade._CONTACT_KEYS,(True,False))
                        assert projected is not None
                        self.contact_bridge_cost[0].append(timeit.default_timer()-began)
                    self.equal([row[0][1] for row in actual],
                               [row['id'] for row in expected],'perception.order')
                    for row,expected_target in zip(actual,expected):
                        key,flags,remaining,sampled,pose=row
                        self.equal((bool(flags&1),bool(flags&2),bool(flags&4)),
                            (expected_target['visible'],expected_target['direct_visible'],
                             expected_target['fresh_visible']),'perception.flags.%d.%d.%d'%(index,actor,key[1]))
                        expected_pose=dict((name,expected_target[name])
                            for name in ('position',)+self.facade._POSE_NAMES if name in expected_target)
                        actual_pose=self.facade._pose_dict(pose) if pose is not None else dict(
                            position=(0.,0.,0.),x=0.,y=0.,z=0.,yaw=0.,speed=0.)
                        self.equal(actual_pose,expected_pose,'perception.pose.%d.%d.%d'%(index,actor,key[1]))
                        self.contacts += 1
                    # Preserve the old per-actor pre/post motion observation order.
                    source['z'] += .015*actor
                    source['yaw'] += .0001
                    owner.update_samples((((1,actor),self.facade._pose(source),
                        source['fire_seq'],8|int(source['alive']),None),))
                    processed.add(actor)
                self.equal(traces[1],traces[0],'perception.query_order.%d'%index)
                self.visibility_queries += len(traces[1])
                actual_team=dict(((row[0],'bot',row[1][1]),(row[2],self.facade._pose_dict(row[3])))
                    for row in owner.team_contacts())
                expected_team=dict((key,(min(14.,deadline-now),reference._visible_target_poses[key]))
                    for key,deadline in reference._spot_until.items() if deadline>now)
                self.equal(actual_team,expected_team,'perception.team')
                if index != 94 and index % 4 == 0:
                    continue
                reference._finish_visibility_frame()
                owner.finish()
                # Snapshot includes empty observer dictionaries and dict tombstones.
                snap=owner._call('sim_control_snapshot',None)
                native_radio=dict((self.facade._wire_key(observer),dict(
                    (self.facade._wire_key(row[0]),(row[1],row[2],self.facade._pose_dict(row[3]),bool(row[4])))
                    for row in targets)) for observer,targets in snap[1])
                self.equal(native_radio,reference._radio_network.observations,'perception.radio')
                native_order=[self.facade._wire_key(row[1]) for row in snap[2] if row[0]==1]
                self.equal(native_order,list(reference._radio_network.observations),'perception.observer_order')
                native_wait=[self.facade._wire_key(row[0])+self.facade._wire_key(row[1]) for row in snap[5]]
                self.equal(native_wait,reference._visibility_waiting,'perception.waiting')
                if index==49:
                    owner._call('sim_control_snapshot',snap)
                    self.equal(owner._call('sim_control_snapshot',None),snap,'perception.roundtrip')
                    # Restoring an authority deliberately requeues old async preparations.
                    if asynchronous:
                        reference._visibility_inflight.clear()
            owner.detach()
            self.backend.sim_close(owner.handle)

    def projection_cache_cases(self):
        from gui.mods.offline_lan_0922 import bot_runtime as laws
        runtime = laws.BotRuntime(1, **RESOLVERS.resolvers())
        state = dict(id=1, kind='bot', team=1, slot=0, alive=True,
                     x=0., y=0., z=0., yaw=0., speed=0., fire_seq=0,
                     health=600, max_health=600, view_range=350.)
        runtime.states = {1: state}
        runtime._descriptors[1] = RESOLVERS.fitted(dict(radio=dict(distance=180.)))
        runtime._vision_ranges[1] = (350., 450., .5)
        # The tier defaults may already resolve to 75. Pin the initial crew
        # so the later 100 -> 75 invalidation is a real input change.
        runtime._bot_behavior[1] = {'crew_level': 100}
        assert runtime.bot_crew_level(1) == 100
        profile = ((.1, .15), .4, dict(invisibility_moving=(0., 1.),
            invisibility_still=(.05, 1.), has_camouflage_net=True,
            camouflage_net_delay=.4))
        runtime._spotting_profiles[('bot', 1)] = profile
        runtime._spotting_profile = lambda source, tick=None: (
            runtime._spotting_profiles[('bot', source['id'])])
        runtime._source_radio_range = lambda source, tick=None: (
            runtime._descriptors[source['id']]['radio']['distance'] *
            laws._critical_factor(source, runtime._descriptors[source['id']],
                                  'signal'))
        owner = self.facade.NativeControl(
            runtime, self.backend, self.backend.sim_open(1, 81))
        project = owner._project_actor_config
        calls = []
        def counted(source, tick):
            calls.append(1)
            return project(source, tick)
        owner._project_actor_config = counted
        def check(expected_builds):
            actual = owner._actor_config(state, {})
            self.equal(actual, project(state, {}), 'projection.cached_mechanics')
            assert len(calls) == expected_builds, (len(calls), expected_builds)
        check(1)
        # Moving, firing, damage to hull HP and terminal pose do not change
        # the immutable view/radio mechanics; pose samples still update.
        state.update(x=50., speed=7., fire_seq=3, health=400, alive=False)
        check(1)
        state['critical'] = {'crew_ko': ['commander', 'radioman']}
        check(2)
        # A reference-only cache would incorrectly reuse the damaged factor.
        state['critical']['crew_ko'][:] = []
        check(3)
        state['critical'] = copy.deepcopy(state['critical'])
        check(3)
        state['critical']['devices'] = [dict(
            name='radioHealth', hp=1., state='critical')]
        check(4)
        state['critical']['devices'][0]['state'] = 'normal'
        state['critical']['devices'][0]['hp'] = 100.
        check(5)
        runtime._vision_ranges[1] = (370., 470., .7)
        check(6)
        runtime._descriptors[1] = RESOLVERS.fitted(dict(radio=dict(distance=240.)))
        check(7)
        runtime._spotting_profiles[('bot', 1)] = (
            (.2, .3), .5, dict(profile[2]))
        check(8)
        runtime._bot_behavior[1] = {'crew_level': 75}
        assert runtime.bot_crew_level(1) == 75
        check(9)
        state['team'], state['slot'] = 2, 5
        check(10)
        state['view_range'] = 390.
        check(11)
        owner.detach()
        assert not owner._config_projections
        self.backend.sim_close(owner.handle)
        self.lifecycle_checks += 1

    def projection_cases(self):
        from gui.mods.offline_lan_0922 import bot_runtime as laws
        runtime = laws.BotRuntime(1, **RESOLVERS.resolvers())
        runtime.states = dict((actor,dict(id=actor,team=actor,slot=actor-1,
            alive=True,x=0.,y=0.,z=actor*60.,yaw=0.,speed=0.,fire_seq=0,
            health=600,max_health=600,view_range=350.)) for actor in (1,2))
        runtime._descriptors = dict((actor,RESOLVERS.fitted(dict(radio=dict(distance=180.))))
                                    for actor in (1,2))
        runtime._vision_ranges = {1:(350.,450.,.5),2:(350.,450.,.5)}
        runtime._spotting_profile = lambda source,tick=None: (
            (.1,.15),.4,dict(invisibility_moving=(0.,1.),
            invisibility_still=(.05,1.),has_camouflage_net=True,
            camouflage_net_delay=.4))
        runtime._source_radio_range = lambda source,tick=None: (
            runtime._descriptors[source['id']]['radio']['distance'] *
            laws._critical_factor(source,runtime._descriptors[source['id']],'signal'))
        schedule_calls, selected_calls = [],[]
        def due(source,now):
            schedule_calls.append(source['id'])
            return source.get('test_due',True)
        def selected(source):
            selected_calls.append(source['id'])
            return source.get('test_selected')
        runtime._visibility_decision_due = due
        runtime._selected_visibility_target = selected
        owner = self.facade.NativeControl(runtime,self.backend,self.backend.sim_open(1,80))
        owner.begin([],1.,False,{})
        source = runtime.states[1]
        first_template = owner._templates[(1,1)]
        first_projection = owner._pose_free[(1,1)]
        before_config = owner._config[(1,1)]
        # The fixture fitting has no native crew roster, so destroyed optics
        # carry the critical change into the projected view range.
        source.update(x=7.,health=550,fire_seq=1,test_due=False,
                      test_selected=('bot',2),critical={'crew_ko':['commander','radioman'],
                                                        'destroyed':['surveyingDeviceHealth']})
        owner.update_actor(source,processed=False)
        assert schedule_calls == selected_calls == [1,2]
        assert owner._templates[(1,1)] is first_template
        assert owner._pose_free[(1,1)] is first_projection
        assert owner._config[(1,1)] != before_config
        factor = laws.device_damage.clamp_vision_factor(
            laws._critical_factor(source,runtime._descriptors[1],'vision'))
        self.equal(owner._config[(1,1)][4],350.*factor,'projection.critical_view')
        # A descriptor/siege change remains visible within this same slice.
        runtime._descriptors[1] = RESOLVERS.fitted(dict(radio=dict(distance=240.)))
        runtime._vision_ranges[1] = (370.,470.,.7)
        owner.update_actor(source,processed=True)
        assert owner._templates[(1,1)] is not first_template
        assert owner._pose_free[(1,1)] is not first_projection
        assert owner._pose_free[(1,1)]['health'] == 550
        self.equal(owner._config[(1,1)][4],370.*factor,'projection.changed_descriptor_view')
        self.equal(owner._config[(1,1)][15],runtime._source_radio_range(source),
                   'projection.changed_descriptor_radio')
        rows = owner.contacts((1,2),lambda *unused:(0,1,1,0.,1.))
        assert rows[0][0] == (1,1) and rows[0][4][0] == (7.,0.,60.)
        owner.finish()
        owner.begin([],1.1,False,{})
        assert schedule_calls == selected_calls == [1,2,1,2]
        assert owner._scheduling[(1,1)] == (False,(1,2))
        source['alive'] = False
        owner.update_actor(source)
        assert (1,1) not in owner._templates and (1,1) not in owner._pose_free
        assert owner.contacts((1,2),lambda *unused:(0,1,1,0.,1.1)) == ()
        owner.detach()
        self.backend.sim_close(owner.handle)
        self.lifecycle_checks += 1

    def human_cases(self, effort_duration=2.0):
        from gui.mods.offline_lan_0922 import bot_runtime as laws
        params = _effective_params_snapshot()
        params['crew']['members'] = [
            dict(instance='gunner', roles=['gunner'], skills=[dict(
                name='gunner_rancorous', level=100., active=True, enabled=True)]),
            dict(instance='radioman', roles=['radioman'], skills=[dict(
                name=name, level=100., active=True, enabled=True) for name in
                ('radioman_lasteffort', 'radioman_retransmitter')])]
        params['skills'].update(designated_target=True, last_effort=bool(effort_duration))
        if not effort_duration:
            params['crew']['members'][1]['skills'] = [skill for skill in
                params['crew']['members'][1]['skills'] if skill['name'] != 'radioman_lasteffort']
        params['battle_booster'] = dict(compact_descr=11003,
            skill_overrides=dict(designated_target_duration=4.0))
        if effort_duration > 2.0:
            params['battle_booster']['skill_overrides']['last_effort_duration'] = effort_duration
        dynamic = params['crew']['dynamic_spotting']
        row = dynamic['states']['0:0']
        dynamic['crew'] = ['gunner', 'radioman']
        dynamic['states'] = dict(('%d:%d' % (mask, fire), dict(row,
            vision=.5 if mask & 1 else 1., signal=.5 if mask & 2 else 1.))
            for mask in range(4) for fire in (0, 1))
        params['spotting'].update(has_binoculars=True, binocular_factor=1.25,
            binocular_delay=.3, has_camouflage_net=True, camouflage_net_delay=.4)
        descriptor = dict(turret=dict(circularVisionRadius=400.),
                          radio=dict(distance=180.), miscAttrs={})
        scenes, traces = [], [[], []]
        for side in (0, 1):
            runtime = laws.BotRuntime(1, **RESOLVERS.resolvers())
            runtime._player_vehicle_profile = lambda raw, tick=None: dict(
                descriptor=descriptor, class_tag='mediumTank', armor=80.)
            original_profile = runtime._spotting_profile
            original_radio = runtime._source_radio_range
            def profile(source, tick=None, original=original_profile):
                if source.get('kind') != 'bot':
                    return original(source, tick)
                return ((.10, .15), .4, dict(invisibility_moving=(0., 1.),
                    invisibility_still=(.05, 1.), has_camouflage_net=True,
                    camouflage_net_delay=.4))
            def radio(source, tick=None, original=original_radio):
                return (180. if source.get('kind') != 'human' else original(source, tick))
            def probe(source, target, fired=False, side=side):
                traces[side].append((self.facade._key(source), self.facade._key(target),
                                     fired, tuple(sorted(source))))
                return dict(line_of_sight=True, foliage_bonus=.1)
            runtime._spotting_profile = profile
            runtime._source_radio_range = radio
            runtime.visibility_probe = probe
            runtime.states = dict((actor, dict(id=actor,
                team=1 if actor < 13 else 2, slot=actor-11, alive=True,
                x=0., y=0., z=80.+(actor-11)*25., yaw=0., speed=0., fire_seq=0,
                health=600, max_health=600, view_range=350.,
                profile={'class_tag':'mediumTank'}, armor=80.)) for actor in range(11,15))
            scenes.append(runtime)
        owner = self.facade.NativeControl(scenes[1], self.backend, self.backend.sim_open(1, 40))
        death_end = 75 if effort_duration > 2.0 else 35
        effort_end = int((1.0+effort_duration)*10)
        for frame in range(death_end+30):
            now = frame * .1
            results = []
            for side, runtime in enumerate(scenes):
                traces[side][:] = []
                players = [dict(id=actor, team=1 if actor < 3 else 2,
                    alive=not (actor == 1 and 10 <= frame < death_end),
                    vehicle='test:projected', x=0. if actor == 1 else actor*70.,
                    y=0., z=(900. if actor == 3 and 15 <= frame < 33 else 0.),
                    yaw=0., aim_yaw=0. if frame < 5 else .10,
                    speed=2. if 42 <= frame < 46 else 0., fire_seq=int(frame >= 14),
                    health=600, max_health=600,
                    critical={'crew_ko': ['radioman'] if actor == 1 and 10 <= frame < death_end else
                        (['gunner'] if actor == 2 and 40 <= frame < 44 else [])},
                    effective_params=copy.deepcopy(params)) for actor in (1,2,3)
                    if not (actor == 2 and 20 <= frame < 30)]
                tick, aggregate, team, processed = {}, {}, {}, set()
                if side == 0:
                    runtime._begin_visibility_frame()
                    runtime._track_human_observer_lifecycle(players, now, tick)
                    runtime._configure_radio(players, now, tick)
                    runtime._prepare_visibility_frame(players, now, True)
                    runtime._append_human_observations(players, now, aggregate, team, tick)
                else:
                    owner.begin_frame()
                    owner.begin(players, now, True, tick)
                    owner.append_human_observations(players, now, aggregate, team, tick)
                contacts = []
                for source in runtime._ordered_states():
                    runtime._note_source_stillness(source, now)
                    if side:
                        owner.note_source_stillness(source, now)
                    rows, lookup = (runtime._contacts_for(source, players, now, team, tick, processed)
                        if side == 0 else owner.contacts_for(source, players, now, team, tick, processed))
                    contacts.append(rows)
                    source['z'] += .01*source['id']
                    if side:
                        owner.update_actor(source)
                    processed.add(source['id'])
                actors = runtime._radio_network.actors
                radio = dict((actor, dict((('bot', target), runtime._radio_network.contact(
                    actor, ('bot', target), now)) for target in runtime.states)) for actor in actors)
                if side:
                    pairs = tuple((actor,target) for actor in sorted(actors)
                        for target in ([('bot',i) for i in runtime.states] +
                                       [('human',1),('human',2),('human',3)]))
                    pairs += (pairs[-1],pairs[0],(('bot',99),('human',98)))
                    expected = tuple(runtime._radio_network.contact(a,b,now)[:2]
                                     for a,b in pairs)
                    expected_sources = tuple(row + (scenes[0]._radio_network.sources(a,b,now),)
                                             for row,(a,b) in zip(expected,pairs))
                    def pose_unread(unused):
                        raise AssertionError('radio summary crossed an unread pose')
                    project_pose = self.facade._pose_dict
                    self.facade._pose_dict = pose_unread
                    try:
                        actual = runtime._radio_network.summaries(pairs,now)
                        assert runtime._radio_network.summaries((),now) == ()
                        actual_sources = runtime._radio_network.summaries(pairs,now,include_sources=True)
                    finally:
                        self.facade._pose_dict = project_pose
                    self.equal(actual,expected,'humans.radio_summary.%d'%frame)
                    self.equal(actual_sources,expected_sources,'humans.radio_sources.%d'%frame)
                    self.radio_summaries += len(pairs)
                links = dict((actor, tuple(other for other in sorted(actors)
                    if runtime._radio_network.connected(actor, other))) for actor in actors)
                results.append(dict(contacts=contacts, aggregate=aggregate, team=team,
                    radio=radio, links=links, actors=actors, queries=list(traces[side]),
                    vision=tick.get('player_vision_ranges'),
                    leases=dict(runtime._spot_until), poses=copy.deepcopy(runtime._visible_target_poses)))
                if side:
                    owner.finish()
                else:
                    runtime._finish_visibility_frame()
            self.equal(results[1], results[0], 'humans.frame.%d' % frame)
            if frame == 0:
                assert scenes[0]._spot_until[(1, 'bot', 13)] == 14.
            if 10 <= frame < effort_end:
                assert scenes[0]._human_vengeance_until[1] == 1.0+effort_duration
                assert 1 in results[0]['aggregate'][(1, 'bot', 13)][3]
            if 10 <= frame < death_end:
                assert not any(row[0] == (0,1) for row in traces[0])
            if frame == effort_end:
                assert 1 not in results[0]['aggregate'][(1, 'bot', 13)][3]
            # Restore inside the active Last Effort lease, then restore alive state.
            if frame in (19,39):
                owner.detach()
                self.backend.sim_close(owner.handle)
                owner = self.facade.NativeControl(scenes[1], self.backend,
                                                   self.backend.sim_open(1,41+frame))
            self.human_frames += 1
        owner.detach()
        self.backend.sim_close(owner.handle)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extension', required=True)
    parser.add_argument('--client-scripts', default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        'src', 'res', 'scripts', 'client'))
    args = parser.parse_args()
    assert sys.version_info[:2] == (2, 7), 'Run with the pinned CPython 2.7 interpreter'
    facade = load_sources(args.client_scripts)
    backend = imp.load_dynamic('offline_math_batch_native', args.extension)
    checker = Checker(backend, facade)
    checker.perception_cases()
    checker.perception_cases(materialized=True)
    print('Contact query/projection mean ms old/fused:',*(sum(v)*1000./len(v) for v in checker.contact_bridge_cost))
    checker.projection_cases()
    checker.projection_cache_cases()
    checker.human_cases()
    checker.human_cases(5.0)
    checker.human_cases(0.0)
    print(json.dumps(dict(ok=True, comparisons=checker.comparisons,
        contacts=checker.contacts, visibility_queries=checker.visibility_queries,
        human_frames=checker.human_frames,
        radio_summaries=checker.radio_summaries,
        lifecycle_checks=checker.lifecycle_checks,
        maximum_difference=checker.maximum_difference), sort_keys=True))


if __name__ == '__main__':
    main()
