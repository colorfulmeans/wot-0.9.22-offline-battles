"""CPython 2.7 checks of the persistent destructible frontier.

Every sensor query runs through the shipping native extension, and its
answers are compared with tools/native_vectors/native_destructibles.json.
With the index disabled the sensor must identify nothing, so every query
answers None, catalog motion is clear and nothing is crushed or published;
only the native world collision keeps destructibles solid. The same
identity, publication and authority owners run in both states.
These host fixtures do not prove Windows native presentation or timing.
"""
from __future__ import print_function
import collections
import copy
import imp
import math
import os
import random
import struct
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLIENT = os.path.join(ROOT, 'src', 'res', 'scripts', 'client')
for name in ('gui', 'gui.mods', 'gui.mods.offline_lan_0922'):
    package = types.ModuleType(name)
    package.__path__ = [os.path.join(CLIENT, 'gui', 'mods', 'offline_lan_0922')] if name.endswith('0922') else []
    sys.modules[name] = package
sys.path.insert(0, os.path.join(ROOT, 'tools'))
from gui.mods.offline_lan_0922 import destructibles_sensor as sensor
from gui.mods.offline_lan_0922 import native_destructibles as geometry
from gui.mods.offline_lan_0922 import native_math
from native_fixed_vectors import Vectors

vectors = Vectors('native_destructibles')
# The owner checks below replace these sensor seams; the contract cases need
# the shipping ones back.
SHIPPING_OWNERS = dict((name, getattr(sensor, name)) for name in (
    '_get_destr_authority', 'validate_tree_identity_1513'))


class Vector(object):
    def __init__(self, x=0., y=0., z=0.):
        if not isinstance(x, (int, float)):
            x, y, z = x
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __getitem__(self, index):
        return (self.x, self.y, self.z)[index]


class Object(object):
    def __init__(self, **values):
        self.__dict__.update(values)


class CheckedBackend(object):
    def __init__(self, backend):
        self.backend, self.calls = backend, collections.Counter()

    def __getattr__(self, name):
        function = getattr(self.backend, name)
        if not name.startswith('destr_'):
            return function
        def checked(*args):
            result = function(*args)
            self.calls[(name, args[1] if len(args) > 1 else -1)] += 1
            assert result is not None, ('native rejection', name, args)
            return result
        return checked


checks = 0


def record(label, value):
    global checks
    checks += 1
    vectors.check(label, value)
    return value


def disabled(function, label):
    """A disabled index identifies nothing; enabled answers match the vector.

    An earlier empty-cell receipt is genuine evidence in either state, so the
    disabled query runs without one.
    """
    sensor.__dict__.pop('g_offh_destr_empty_contact_receipts', None)
    geometry._disabled = True
    assert function() is None, ('disabled index answered', label)
    geometry._disabled = False
    return record(label, function())


def box(x, y, z, hx=1., hy=1., hz=1., material=None):
    return ((x, y, z), ((hx, 0., 0.), (0., hy, 0.), (0., 0., hz)), material)


def index_registry(items):
    result = dict(bins={}, extended_bins={}, count=len(items), native_count=len(items),
                  max_radius=0., tree_health={})
    for item in items:
        if item[8]:
            for world_box in item[8]:
                for cell in sensor._bin_keys_for_bounds(*sensor._box_xz_bounds(world_box)):
                    result['extended_bins'].setdefault(cell, []).append(item)
        else:
            cell = sensor._destructible_bin_key(item[1], item[3])
            result['bins'].setdefault(cell, []).append(item)
        result['max_radius'] = max(result['max_radius'], item[9])
    return result


def base_environment():
    area = types.ModuleType('AreaDestructibles')
    area.DESTR_TYPE_TREE, area.DESTR_TYPE_FALLING_ATOM = 1, 2
    area.DESTR_TYPE_FRAGILE, area.DESTR_TYPE_STRUCTURE = 3, 4
    area.DESTRUCTIBLE_HIDING_DELAY = .2
    area.chunkIDFromPosition = lambda position: 22
    area.g_destructiblesManager = Object(
        getSpaceID=lambda: 1, _DestructiblesManager__loadedChunkIDs={22: 0})
    sys.modules['AreaDestructibles'] = area
    sys.modules['BigWorld'] = Object(time=lambda: 10.)
    sys.modules['Math'] = Object(Vector3=Vector)
    sys.modules['DestructiblesCache'] = Object(
        scaledDestructibleHealth=lambda scale, health: scale * health)
    sensor.LOG_DEBUG = lambda *args: None
    sensor._destructible_catalog = None
    sensor._clear_runtime_registry()
    return area


def geometry_cases():
    rng = random.Random(151307)
    for index in range(16):
        bbox = ((-rng.uniform(.1, 4.), -rng.uniform(.1, 2.), -rng.uniform(.1, 6.)),
                (rng.uniform(.1, 4.), rng.uniform(.1, 2.), rng.uniform(.1, 6.)), None)
        position = Vector(*(rng.uniform(-100., 100.) for unused in range(3)))
        yaw, pitch, roll = (rng.uniform(-math.pi, math.pi) for unused in range(3))
        travel = rng.uniform(-20., 20.) if index % 3 else 0.
        motion_yaw = None if index % 2 else rng.uniform(-math.pi, math.pi)
        current = disabled(lambda: sensor._vehicle_contact_box(
            position, yaw, bbox, travel, motion_yaw, pitch, roll), 'vehicle-%d' % index)
        end = Vector(position.x+rng.uniform(-25.,25.), position.y+rng.uniform(-2.,2.),
                     position.z+rng.uniform(-25.,25.))
        end_yaw = yaw + rng.uniform(-3.5, 3.5)
        pivot = rng.uniform(-2., 2.) if index % 4 == 0 else 0.
        sweeps = disabled(lambda: sensor._tree_pose_sweep_boxes_1513(
            position, yaw, end, end_yaw, bbox, pivot), 'sweep-%d' % index)
        worlds = [box(position.x+rng.uniform(-12.,12.), position.y+rng.uniform(-4.,4.),
                      position.z+rng.uniform(-12.,12.), rng.uniform(.1,3.),
                      rng.uniform(.1,3.), rng.uniform(.1,3.), 73) for unused in range(12)]
        worlds.extend(value + (None,) for value in sweeps[:3])
        disabled(lambda: sensor._catalog_intersections(worlds, current), 'intersections-%d' % index)
    # A held inner track turns the hull around a fixed pivot. Every slice of
    # that arc has no chord generator and must still enclose the arc point.
    small = ((-.2, -.2, -.2), (.2, .2, .2))
    start, angle, offset = (0., 0., 0.), 1.2, 1.5
    end = (start[0] + (math.cos(0.) - math.cos(angle)) * offset, 0.,
           start[2] + (math.sin(angle) - math.sin(0.)) * offset)
    arc = record('pivot-arc', sensor._tree_pose_sweep_boxes_1513(
        Vector(*start), 0., Vector(*end), angle, small, offset))
    assert len(arc) > 1 and all(tuple(slice_box[1][3]) == (0., 0., 0.) for slice_box in arc)
    for index, slice_box in enumerate(arc):
        at = angle*(index+.5)/len(arc)
        centre = ((math.cos(0.) - math.cos(at)) * offset, 0.,
                  (math.sin(at) - math.sin(0.)) * offset)
        assert sensor._catalog_intersections(
            [(centre, ((0., 0., 0.),) * 3, None)], slice_box), ('pivot arc', index)
    # The same bound rejects an unbounded sweep before admitting hits.
    owner = geometry._owner
    checked, owner.backend = owner.backend, owner.backend.backend
    try:
        assert sensor._tree_pose_sweep_boxes_1513(Vector(), 0., Vector(2000.,0.,0.), 0., bbox) is None
    finally:
        owner.backend = checked
    assert owner.backend.backend.destr_query(owner.handle, 5,
        ((0.,0.,0.),0.,(2000.,0.,0.),0.,bbox[0],bbox[1],0.)) is None


def catalog_cases():
    sensor._clear_runtime_registry()
    sensor._destructible_catalog = {'baked_shot_bins': {(-1,0): {(22,9)}, (0,0): {(22,9),(23,4)}}}
    instances = {
        (22, 1): dict(kind='fragile', filename='f.model', item_scale=1.,
                     boxes=(box(0.,0.,0.), box(0.,0.,0.))),
        (22, 2): dict(kind='structure', filename='s.model', item_scale=1.,
                     boxes=(box(1.,0.,1.,material=74), box(1.,0.,1.,material=73),
                            box(1.,0.,1.,material=73), box(2.,0.,1.,material=73))),
        (4294967000, 8): dict(kind='fragile', filename='wide.model', item_scale=1.,
                     boxes=(box(0.,0.,0.),)),
        (23, 1): dict(kind='falling', filename='c.model', item_scale=.8,
                     boxes=(box(9.,0.,9.),)),
    }
    sensor.g_offh_destr_instances = instances
    sensor.g_offh_destr_contact_bins = bins = {}
    for key, instance in sorted(instances.items()):
        sensor._index_catalog_instance_1513(bins, key, instance)
    for index in range(45):
        sweep = sensor._vehicle_contact_box(Vector(index-20,0.,index*.2-3.), .15*index,
                  ((-2.,-1.,-4.),(2.,1.,4.)), travel=3.)
        disabled(lambda: sensor._catalog_contact_candidates(sweep), 'catalog-%d' % index)
        native = geometry.catalog(sensor, sweep, sweep)
        record('groups-%d' % index, sorted((key, value[0])
               for key, value in native[1].items()))
        record('baked-%d' % index, geometry.baked_candidates(sensor, sweep))
    # A falling transform replaces cached boxes at the same wire, then an exact
    # item removal and a streamed chunk retirement invalidate both indexes.
    query = box(0.,0.,0.,30.,4.,30.)
    instances[(23,1)]['boxes'] = (box(100.,0.,100.),)
    sensor._index_catalog_instance_1513(bins,(23,1),instances[(23,1)])
    disabled(lambda: sensor._catalog_contact_candidates(query), 'falling-refresh')
    sensor._drop_isolated_destructible_1513(22,1)
    disabled(lambda: sensor._catalog_contact_candidates(query), 'item-drop')
    state = {'chunks':{22:{},23:{}}}
    sensor._drop_streamed_chunk_registry_1513(state,22)
    disabled(lambda: sensor._catalog_contact_candidates(query), 'chunk-drop')
    sensor._destructible_catalog['baked_shot_bins'] = {(0,0): {(99,7)}}
    geometry.refresh_baked(sensor)
    assert geometry.baked_candidates(sensor,box(0.,0.,0.)) == [(99,7)]


def tree_cases(area):
    sensor._clear_runtime_registry()
    sensor._destructible_catalog = None
    rng = random.Random(707)
    items=[]
    for index in range(90):
        x,z = rng.uniform(-15.,15.),rng.uniform(-15.,15.)
        typ = 1 if index % 3 else 2
        boxes = (box(x,0.,z,2.,1.,2.),) if index % 5 == 0 else ()
        items.append((index,x,0.,z,typ,'tree.model' if index%7 else '',50.,100.,boxes,3. if boxes else 0.))
    registry=index_registry(items)
    def trees(chunk, value, sweeps, radius):
        result = sensor._tree_candidates_for_sweeps_1513(chunk, value, sweeps, 1, radius)
        return None if result is None else (sorted(result[0]), sorted(result[1]))
    for index in range(60):
        start,end=Vector(rng.uniform(-10.,10.),0.,rng.uniform(-10.,10.)),Vector(rng.uniform(-10.,10.),0.,rng.uniform(-10.,10.))
        sweeps=sensor._tree_pose_sweep_boxes_1513(start,.1*index,end,.15*index,((-2.,-1.,-4.),(2.,1.,4.)))
        for radius in (0., .5):
            disabled(lambda: trees(22,registry,sweeps,radius), 'trees-%d-%g' % (index, radius))
    # A new registry at the same chunk ID must replace the persistent numeric copy.
    replacement = index_registry([items[0]])
    disabled(lambda: trees(22,replacement,(box(0.,0.,0.,30.,3.,30.),),.5), 'chunk-reload')


# The exact #1513 chunk of the world origin, where the proximity body stands.
ORIGIN_CHUNK = ((0 + 127) << 8) | (0 + 127)


def proximity_run(area, enabled, registry, speed):
    sensor._clear_runtime_registry()
    geometry._disabled = not enabled
    sensor._destructible_catalog = None
    sensor.g_offh_destr_runtime_space = 1
    state = {'chunks': {ORIGIN_CHUNK: copy.deepcopy(registry)}, 'felled': set(),
             'spaceID': 1, 'canonical_published': set(), 'publish_pending': {}}
    state['native_committed'] = state['felled']
    sensor.g_offh_tree_state = state
    area.g_destructiblesManager._DestructiblesManager__loadedChunkIDs = {
        ORIGIN_CHUNK: registry['native_count']}
    events, calls, destroyed = [], [], set()
    def destroy(kind, *args):
        calls.append((kind, args[:-1], (args[-1].x,args[-1].y,args[-1].z)))
        destroyed.add((args[1],args[2],None))
        return True
    authority=Object(is_destroyed=lambda *key: key in destroyed,
        destroyed_keys=lambda chunk: set((item, None) for unused, item, unused_material
                                         in destroyed if unused == chunk),
        destroy_tree=lambda *args: destroy('tree',*args),
        destroy_column=lambda *args: destroy('column',*args))
    sensor._get_destr_authority=lambda: authority
    sensor.validate_tree_identity_1513=lambda *args: True
    sensor.set_event_sink(lambda event: events.append(copy.deepcopy(event)) or True)
    for unused in range(2):
        sensor._fell_trees_near(1,Vector(),.13,speed)
    expected = 2 if enabled and abs(speed) >= 1. else 0
    assert len(calls) == expected, (speed, enabled, calls)
    assert len(events) == len(calls), (speed, events)
    return calls, events, sorted(state['felled']), state['publish_pending']


def proximity_cases(area):
    items=[(0,0.,0.,1.,1,'tree.model',50.,100.,(),0.),
           (1,1.,0.,1.,2,'pole.model',50.,100.,(),0.),
           (2,0.,0.,2.,3,'fence.model',5.,100.,(box(0.,0.,2.),),2.),
           (3,0.,0.,20.,1,'tree.model',50.,100.,(),0.),
           (4,0.,0.,-1.,1,'',50.,100.,(),0.),
           (5,9.,0.,0.,2,'pole.model',50.,100.,(),0.)]
    registry=index_registry(items)
    for speed in (0.,.999,1.,-1.,12.):
        # A disabled index fells nothing and stores no receipt.
        proximity_run(area,False,registry,speed)
        record('body-owner-%g' % speed, proximity_run(area,True,registry,speed))


def catalog_owner_run(area, enabled):
    sensor._clear_runtime_registry()
    geometry._disabled = not enabled
    sensor._destructible_catalog = {'resources': {}}
    sensor.g_offh_destr_runtime_space = 1
    sensor.g_offh_destr_contact_bins = bins = {}
    sensor.g_offh_destr_instances = instances = {}
    for index,kind in enumerate(('fragile','structure','falling')):
        key=(22,index+37)
        material=73 if kind=='structure' else None
        instance=dict(kind=kind,filename=kind+'.model',item_scale=1.,
            boxes=(box(.2*index,0.,2.,.5,1.,.5,material),))
        if kind=='structure':
            instance['boxes'] += (box(.2*index,0.,2.,.5,1.,.5,74),)
        instances[key]=instance
        sensor._index_catalog_instance_1513(bins,key,instance)
    descriptor=Object(physics={'weight':40000.},hull=Object(hitTester=Object(
        bbox=((-1.6,-1.,-3.6),(1.6,1.,3.6),None))))
    descriptions={'fragile.model': {'type':3,'health':5,'kineticDamageCorrection':1.},
        'structure.model': {'type':4,'modules': {73:{'health':5},74:{'health':100000}}},
        'falling.model': {'type':2,'health':50,'mass':100.,'kineticDamageCorrection':1.}}
    area.g_cache=Object(unitVehicleMass=10000.,getDescByFilename=lambda name: descriptions[name])
    calls,events,destroyed=[],[],set()
    def destroy(kind,*args):
        item=args[1:3];material=args[3] if kind=='module' else None
        calls.append((kind,item,material));destroyed.add(item+(material,));return True
    authority=Object(is_destroyed=lambda *key: key in destroyed,
        destroy_fragile=lambda *args: destroy('fragile',*args),
        destroy_module=lambda *args: destroy('module',*args),
        destroy_column=lambda *args: destroy('column',*args))
    sensor._get_destr_authority=lambda: authority
    sensor.set_event_sink(lambda event: events.append(copy.deepcopy(event)) or True)
    output=[]
    for time,speed in ((10.,.5),(11.,20.),(12.,1.),(13.,20.)):
        output.append(sensor._catalog_motion_blocked(1,Vector(),0.,speed,descriptor,time,
            kinetic_speed=speed,kinetic_commit=True))
    if not enabled:
        # Nothing is identified: every sweep is clear for the catalog, so the
        # native world collision alone decides, and nothing is destroyed or
        # published.
        assert all(value['status'] == 'clear' and value['kinds'] == '-' and
                   value['token'] is None for value in output), output
        assert not calls and not events, (calls, events)
        return output
    assert ('fragile',(22,37),None) in calls and ('module',(22,38),73) in calls, calls
    assert not any(value[2] == 74 for value in calls), calls
    assert len(events) == len(calls), (events,calls)
    return output,calls,events


def main():
    backend=CheckedBackend(imp.load_dynamic('offline_math_batch_native',sys.argv[1]))
    native_math._backend=backend
    native_math._attempted=True
    area=base_environment()
    geometry_cases()
    catalog_cases()
    tree_cases(area)
    proximity_cases(area)
    catalog_owner_run(area,False)
    record('catalog-owner', catalog_owner_run(area,True))
    geometry.reset()
    # Close is idempotent; stale handles and malformed finite geometry reject.
    raw=backend.backend
    handle=raw.destr_open()
    # Independent producer law, including Vector3 float32 rounding immediately
    # on either side of negative and positive 100 m boundaries.
    rng=random.Random(15130245)
    f32=lambda x: struct.unpack('f',struct.pack('f',x))[0]
    def chunk(x,z):
        return ((int(math.floor(f32(x)*.01))+127)<<8) | (int(math.floor(f32(z)*.01))+127)
    for index in range(1000):
        x=rng.randrange(-20,21)*100.+rng.choice((-.00001,0.,.00001,rng.uniform(-100.,100.)))
        z=rng.randrange(-20,21)*100.+rng.choice((-.00001,0.,.00001,rng.uniform(-100.,100.)))
        x,z=f32(x),f32(z)
        yaw=rng.uniform(-math.pi,math.pi);sy,cy=math.sin(yaw),math.cos(yaw)
        speed=rng.choice((-12.,0.,12.));travel=6. if speed>=0. else -6.
        neighbours=bool(index%2)
        expected=(chunk(x,z),chunk(x+sy*travel,z+cy*travel),tuple(
            (chunk(x+dx,z+dz),dx*sy+dz*cy,-abs(dx*cy-dz*sy))
            for dx in (-100.,0.,100.) for dz in (-100.,0.,100.)) if neighbours else ())
        actual=backend.destr_query(handle,7,((x,0.,z),sy,cy,speed,int(neighbours)))
        assert actual == expected, ('neighbourhood', index, actual, expected)
    assert raw.destr_query(handle,4,((0.,0.,0.),float('nan'),0.,0.,0.,None,(-1.,-1.,-1.),(1.,1.,1.))) is None
    assert raw.destr_update(handle,2,(22.,((0,(0.,0.,0.),1,1,0,0.),),(((0,0),(1,)),),())) is None
    assert raw.destr_close(handle)==1 and raw.destr_close(handle)==1
    assert raw.destr_query(handle,3,box(0.,0.,0.)) is None
    queried = set(op for (name,op) in backend.calls if name=='destr_query')
    assert queried >= set(range(9)), sorted(queried)
    # Retain independent coverage of the original typed update opcode.
    legacy = backend.destr_open()
    assert backend.destr_update(legacy,2,(22.,((0,(0.,0.,0.),1,1,0,0.),),(((0,0),(0,)),),())) == 1
    assert backend.destr_close(legacy) == 1
    assert set(op for (name,op) in backend.calls if name=='destr_update') == set(range(5))
    from check_native_destructible_prepare import run as check_prepare
    check_prepare(raw)
    recorded = vectors.finish()
    print('Native destructible frontier passed: %d recorded answers; %d accepted calls; disabled index identifies nothing; geometry, ordered candidates, full body/catalog owners, stream replacement and lifecycle.' % (recorded,sum(backend.calls.values())))


if __name__=='__main__':
    main()

if __name__ == '__main__':
    from check_native_destructible_chunks import run as check_chunks
    check_chunks(native_math._backend.backend)

if __name__ == '__main__':
    # Sensor contracts whose index and geometry answers now come only from
    # the extension, with their original arrangement and outcomes.
    os.environ['WOT_OFFLINE_DIAGNOSTICS'] = '1'
    native_math._backend = native_math._backend.backend
    for name, value in SHIPPING_OWNERS.items():
        setattr(sensor, name, value)
    sensor.set_event_sink(None)
    geometry.reset()
    import native_destructible_contracts
    from native_contract_compat import run as run_contracts
    print('Destructible sensor contracts passed: %d cases' %
          run_contracts(native_destructible_contracts.DestructibleContractCases))
