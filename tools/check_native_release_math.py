"""Actual CPython 2.7 bridge conformance for current release math and projection.

Native outputs are compared with fixed vectors recorded from the reviewed
extension (tools/native_vectors/check_native_release_math.json).
"""
from __future__ import print_function
import imp, os, sys, types, random, math, timeit, gc, copy
sys.dont_write_bytecode = True
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
client = os.path.join(root, 'src', 'res', 'scripts', 'client')
sys.path.insert(0, os.path.join(root, 'tools'))
for name in ('gui', 'gui.mods', 'gui.mods.offline_lan_0922'):
    package = types.ModuleType(name)
    package.__path__ = [os.path.join(client, *name.split('.'))]
    sys.modules[name] = package
from gui.mods.offline_lan_0922 import native_math, vehicle_physics as physics
from gui.mods.offline_lan_0922.native_control_core import _CONTACT_KEYS
from native_fixed_vectors import Vectors
RESOLVERS = imp.load_source('bot_descriptor_resolvers', os.path.join(
    root, 'tests', 'bot_descriptor_resolvers.py'))
backend = imp.load_dynamic('offline_math_batch_native', sys.argv[1])
native_math._backend, native_math._attempted = backend, True
vectors = Vectors('check_native_release_math')
rng = random.Random(1000)
checks = 0
params = dict(mass=45000.,powerW=600000.,nativePowerRatio=1.,
    speedFwd=16.,speedBwd=7.,specificFriction=.6867,brakeDecel=8.,
    rotSpd=.7,terrainResist=(.8,1.,1.5))
for case in range(1000):
    p=dict(params,mass=rng.uniform(8000.,180000.),powerW=rng.uniform(1.e5,2.e6),
        nativePowerRatio=rng.uniform(.25,1.5),brakeDecel=rng.uniform(.1,15.))
    speed=rng.uniform(-40.,70.);pitch=rng.uniform(-1.3,1.3)
    throttle=rng.choice((-1.,-.5,0.,.2,1.));steering=rng.uniform(-1.,1.)
    dt=rng.choice((0.,.005,.0333333333333,.1,.2));terrain=rng.choice((-3,-1,0,1,2))
    air=case%11==0;hand=case%7==0;service=case%5==0
    row=(speed,throttle,steering,pitch,dt,air,terrain,hand,service)
    actual=physics._release_drive(0,p,row);assert actual is not None
    vectors.check('longitudinal%d'%case,actual)
    assert physics.longitudinal_step(p,*row)==actual
    row=(rng.uniform(-2.,2.),steering,speed,dt,terrain,throttle)
    actual=physics._release_drive(1,p,row);assert actual is not None
    vectors.check('traverse%d'%case,actual)
    assert physics.traverse_step(p,*row)==actual
    row=(1.8,speed,steering,dt,throttle,pitch)
    actual=physics._release_drive(3,p,row);assert actual is not None
    vectors.check('contact_traverse%d'%case,actual)
    assert physics.contact_traverse(p,*row)==actual
    checks+=3
    if case%10==0:
        row=(speed,pitch,bool(case%3),.1,1./30.)
        actual=physics._release_drive(2,p,row);assert actual is not None
        vectors.check('stopping%d'%case,actual)
        assert physics.native_stopping_distance(p,*row)==actual
        checks+=1

for case in range(100):
    source=dict(x=rng.uniform(-300.,300.),y=rng.uniform(-20.,20.),z=rng.uniform(-300.,300.),
        yaw=rng.uniform(-3.2,3.2),speed=rng.uniform(-20.,50.))
    for name in _CONTACT_KEYS[:10]:
        if case%3==0:source[name]=None if case%7==0 and name not in ('x','y','z') else rng.random()
    if case%4==0:source['position']=[1.,2.,3.]
    if case%5==0:source['velocity']=[.3,.5,.7]
    actual=backend.control_pose(source);assert actual is not None
    vectors.check('control_pose%d'%case,actual)
    checks += 1
assert backend.control_pose({'position':True}) is None
assert backend.control_pose({'x':None}) is None
for case in range(8):
    rows=[];templates=[]
    for actor in range(30):
        pose=((1.,2.,3.),tuple(rng.random() for unused in range(13)),rng.randrange(2048))
        if actor%13==0:pose=None
        rows.append(((1,actor),rng.randrange(8),0.,0.,pose))
        templates.append(dict(id=actor,team=1,vehicle='test',health=1000,nested={'owner':actor}))
    source=copy.deepcopy(templates);rows=tuple(rows);templates=tuple(templates)
    actual=backend.contact_materialize(rows,templates,_CONTACT_KEYS,(True,False))
    assert actual is not None
    contacts,lookup=list(actual[0]),dict(actual[1])
    vectors.check('materialize%d'%case,[contacts,sorted(lookup)])
    assert list(templates)==source
    for target in contacts:
        assert target is not templates[target['id']]
        assert target['nested'] is templates[target['id']]['nested']
        if target['visible']:assert lookup[target['id']] is target
    assert sorted(lookup)==sorted(target['id'] for target in contacts if target['visible'])
    checks += 30
# Mutable tuning and descriptor changes must reach the native law immediately.
saved = physics.POWER_FACTOR
tuned = []
try:
    for factor in (.25, 1.5, .8):
        physics.POWER_FACTOR = factor
        params['powerW'] = 400000. * factor
        actual = physics._release_drive(0, params, (5.,1.,.4,.1,.033,False,0,False,False))
        assert actual is not None
        vectors.check('tuning%s'%factor, actual)
        tuned.append(actual)
finally:
    physics.POWER_FACTOR = saved
params['powerW'] = 600000.
assert len(set(tuned)) == len(tuned), tuned
checks += 3

class Trap(dict):
    def __getitem__(self, key):
        raise AssertionError('native guard invoked user code')
assert backend.control_pose(Trap(x=1.)) is None
assert backend.contact_materialize(rows, (Trap(templates[0]),)+templates[1:], _CONTACT_KEYS, (True,False)) is None
assert backend.contact_materialize(rows, templates[:-1], _CONTACT_KEYS, (True,False)) is None
assert physics._release_drive(0, dict(params,mass=0.), (1.,1.,0.,0.,.1,False,0,False,False)) is None
assert physics._release_drive(0, params, (float('nan'),1.,0.,0.,.1,False,0,False,False)) is None
assert physics._release_drive(0, params, (1.,1.,0.,0.,.1,False,3,False,False)) is None
# A rejected step holds this tick: zero speed, no couple, no finite stop.
failures = native_math.snapshot()['failures']
rejected = dict(params, mass=0.)
assert physics.longitudinal_step(rejected, 5., 1., 0., 0., .1) == 0.
assert physics.traverse_step(rejected, .3, 1, 5., .1) == 0.
assert physics.contact_traverse(rejected, 1.8, 5., 1, .1) == (0., 0.)
assert physics.native_stopping_distance(rejected, 5., 0., False, .1, 1./30.) == float('inf')
assert native_math.snapshot()['failures'] == failures + 4
checks += 4
# Allocation/copy ownership is synchronous, including rejection paths.
del actual, contacts, lookup, target
before = tuple(sys.getrefcount(item) for item in templates)
for unused in range(1000):
    projected = backend.contact_materialize(rows,templates,_CONTACT_KEYS,(True,False))
    assert projected is not None
    del projected
    assert backend.contact_materialize(rows,templates[:-1],_CONTACT_KEYS,(True,False)) is None
gc.collect()
assert before == tuple(sys.getrefcount(item) for item in templates)
checks += 1009

# Named contract cases moved from tests/test_port_0922_vehicle_physics.py
# (VehiclePhysicsPinnedClimbTests and VehiclePhysicsCoastTests): the same
# inputs and assertions, now evaluated against the native release drive.
def close(actual, expected, places=7):
    assert round(abs(actual - expected), places) == 0, (actual, expected, places)


step = physics.longitudinal_step
PINNED = (('Type 62', 21000.0, 430.0, 454.6309, 60.0, 0.5),
          ('T-34-85', 32000.0, 600.0, 634.3687, 54.0, 1.1),
          ('Maus', 188980.0, 1750.0, 1850.242, 20.0, 1.1),
          ('ISU-152', 49300.0, 700.0, 740.0968, 43.0, 1.1))


def pinned(row, native_ratio=True):
    unused_name, mass, power_hp, native_power, speed_kmh, resistance = row
    result = RESOLVERS.drive_params()
    result.update(mass=mass, powerW=power_hp * 735.5, speedFwd=speed_kmh / 3.6,
        terrainResist=(resistance, resistance, resistance),
        nativePowerRatio=(native_power / (power_hp * 735.5 * 0.00125)
                          if native_ratio else 1.0))
    return result


def climb(p, degrees, seconds=30):
    speed = 0.0
    for unused in range(60 * seconds):
        speed = step(p, speed, 1.0, False, -math.radians(degrees), 1.0 / 60.0)
    return speed * 3.6


# test_native_detailed_power_improves_every_representative_climb
for row in PINNED:
    copied, generic = climb(pinned(row), 15.0), climb(pinned(row, False), 15.0)
    vectors.check('climb15.' + row[0], [copied, generic])
    assert copied > generic * 1.10, row
# test_pinned_maus_can_launch_below_its_25_degree_chassis_limit
copied, generic = climb(pinned(PINNED[2]), 24.0), climb(pinned(PINNED[2], False), 24.0)
vectors.check('climb24.Maus', [copied, generic])
assert copied > 3.0 and generic < 1.0
# test_exact_1513_full_grip_region_does_not_cut_drive_early
for row, minimum in ((PINNED[0], 10.0), (PINNED[1], 8.0), (PINNED[3], 6.0)):
    full, steep = climb(pinned(row), 27.5), climb(pinned(row), 32.0)
    vectors.check('climb27.5_32.' + row[0], [full, steep])
    assert full > minimum and steep < 0.0, row
checks += 12

coast_params = RESOLVERS.drive_params()
coast_params.update(mass=21000.0, speedFwd=60.0 / 3.6,
                    terrainResist=(0.5, 0.6, 1.3), specificFriction=0.6867)


def coast(speed, slope_degrees, dt, p=coast_params):
    return step(p, speed, 0.0, False, math.radians(slope_degrees), dt)


# test_release_restores_partial_braking_without_locking_the_tracks
for direction in (-1.0, 1.0):
    initial = min(8.0, coast_params['speedFwd' if direction > 0.0 else 'speedBwd'])
    speed = direction * initial
    released = abs(coast(speed, 0.0, 0.1))
    rolling = initial - (physics.rolling_resist_force(coast_params) /
                         coast_params['mass']) * 0.1
    locked = abs(step(coast_params, speed, 0.0, False, 0.0, 0.1, handbrake=True))
    assert locked < released < rolling, (locked, released, rolling)
    speeds = []
    for fps in (24, 60):
        speed = direction * initial
        for unused in range(fps // 2):
            speed = coast(speed, 0.0, 1.0 / fps)
        speeds.append(speed)
    vectors.check('coast.release%s' % direction, [released, locked] + speeds)
    assert speeds[0] * direction >= 0.0
    close(speeds[0], speeds[1], 10)
# test_direction_change_brakes_before_accelerating_with_tuned_speed
fast = dict(coast_params, speedFwd=100. / 3.6, speedBwd=100. / 3.6)
for sign in (-1., 1.):
    for neutral in (False, True):
        speed, previous, active = sign * 100. / 3.6, sign, False
        if neutral:
            active = physics.direction_brake(previous, active, 0, speed)
            previous = 0
        command = -sign
        for tick in range(600):
            active = physics.direction_brake(previous, active, command, speed)
            assert active
            released = step(fast, speed, 0, False, 0., .01)
            speed = step(fast, speed, command, False, 0., .01, service_brake=active)
            assert abs(speed) <= abs(released) and (not speed or abs(speed) < abs(released))
            assert speed * sign >= 0.
            previous = command
            if speed == 0.:
                break
        assert speed == 0.
        active = physics.direction_brake(previous, active, command, speed)
        assert not active
        following = step(fast, speed, command, False, 0., .01, service_brake=active)
        vectors.check('coast.direction_change%s.%s' % (sign, neutral), [tick, following])
        assert following * command > 0.
# test_held_input_pushed_back_does_not_latch_service_brakes (drive part)
for command in (-1., 1.):
    assert step(coast_params, -command * 4., command, False, 0., .1,
                airborne=True, service_brake=True) == -command * 4.
# test_service_brake_uses_installed_force_not_engine_power
for mass in (20000., 100000.):
    for power in (200000., 1000000.):
        p = dict(coast_params, mass=mass, powerW=power, speedFwd=30., speedBwd=30.,
                 brakeDecel=3.)
        for sign in (-1., 1.):
            close(sign * 9.7, step(p, sign * 10., -sign, False, 0., .1, service_brake=True))
# test_release_is_half_service_brake_including_rolling_resistance
for mass in (21000., 100575.):
    for brake in (3., physics.COHESION * physics.GRAVITY):
        p = dict(coast_params, mass=mass, brakeDecel=brake,
                 speedFwd=100. / 3.6, speedBwd=100. / 3.6)
        for sign in (-1., 1.):
            for terrain in range(3):
                for dt in (.01, .1):
                    initial = sign * 100. / 3.6
                    released = step(p, initial, 0., False, 0., dt, terrainIdx=terrain)
                    active = step(p, initial, -sign, False, 0., dt, terrainIdx=terrain,
                                  service_brake=True)
                    vectors.check('coast.half_brake.%s.%s.%s.%d.%s' % (
                        mass, brake, sign, terrain, dt), [released, active])
                    close(abs(initial - active) / 2., abs(initial - released))
# test_coasting_retains_terrain_drag_after_steep_descent_brake_relief
for direction in (-1.0, 1.0):
    speeds = [abs(step(coast_params, direction * 2.5, 0.0, False,
                       direction * math.radians(28.), 0.1, terrainIdx=terrain))
              for terrain in range(3)]
    vectors.check('coast.terrain_drag%s' % direction, speeds)
    assert speeds[0] > speeds[1] > speeds[2] > 0.0
# test_release_never_cancels_physical_rolling_drag
low_brake = dict(coast_params, brakeDecel=.5)
for sign in (-1., 1.):
    for terrain in range(3):
        rolling = physics.rolling_resist_force(low_brake, terrain)
        released = step(low_brake, sign * 2.5, 0., False, 0., .1, terrainIdx=terrain)
        close(rolling / low_brake['mass'], abs(sign * 2.5 - released) / .1)
# test_release_brakes_ordinary_slopes_and_relaxes_on_steep_descents
forward_down, forward_up = coast(2.5, 15.0, 0.1), coast(2.5, -15.0, 0.1)
vectors.check('coast.slopes', [forward_down, forward_up, coast(2.5, 28.0, 0.1),
                               coast(-2.5, -28.0, 0.1)])
assert forward_down < 2.5 and forward_up < coast(2.5, 0.0, 0.1)
close(-forward_down, coast(-2.5, -15.0, 0.1))
close(-forward_up, coast(-2.5, 15.0, 0.1))
assert coast(2.5, 28.0, 0.1) > 2.5 and coast(-2.5, -28.0, 0.1) < -2.5
# test_rolling_to_rest_does_not_reverse_or_creep
for direction in (-1.0, 1.0):
    speed = direction * 0.05
    for unused in range(10):
        speed = coast(speed, 0.0, 0.1)
        assert speed * direction >= 0.0
    assert speed == 0.0
# test_explicit_braking_and_opposite_input_still_stop_the_vehicle
for direction in (-1.0, 1.0):
    for kind in ('handbrake', 'opposite'):
        speed = direction * 5.0
        for tick in range(600):
            speed = step(coast_params, speed, -direction if kind == 'opposite' else 0.0,
                         False, 0.0, 1.0 / 60.0, handbrake=kind == 'handbrake')
            if speed * direction <= 0.0:
                break
        vectors.check('coast.stop.%s.%s' % (direction, kind), [tick, speed])
        assert speed * direction <= 0.0
# test_static_hold_and_handbrake_are_unchanged (drive part)
assert coast(0.0, 25.0, 0.1) == 0.0 and coast(0.0, 30.0, 0.1) > 0.0
assert step(coast_params, 0.0, 0.0, False, math.radians(30.0), 0.1, handbrake=True) == 0.0
# test_downhill_neutral_coast_is_frame_rate_invariant
results = []
for frame_rate in (24, 30, 60, 120):
    speed = 5.0
    for unused in range(frame_rate):
        speed = coast(speed, 28.0, 1.0 / frame_rate)
    results.append(speed)
vectors.check('coast.downhill_invariant', results)
assert results[0] > 7.0 and max(results) - min(results) < 1e-9
# test_releasing_throttle_does_not_add_a_speed_limit_brake
limit = coast_params['speedFwd']
low_next, high_next = coast(limit - 0.2, 0.0, 0.1), coast(limit + 0.2, 0.0, 0.1)
close((limit - 0.2) - low_next, (limit + 0.2) - high_next)
assert coast(limit + 0.2, 4.0, 0.1) < limit + 0.2 < coast(limit + 0.2, 28.0, 0.1)
# test_a_45_kmh_vehicle_has_a_49_5_kmh_downhill_cap_at_every_frame_rate
capped = dict(coast_params, speedFwd=45.0 / 3.6)
speeds = []
for fps in (24, 30, 60, 120):
    speed = capped['speedFwd']
    for unused in range(fps * 2):
        speed = step(capped, speed, 1.0, False, math.radians(20.0), 1.0 / fps)
    speeds.append(speed)
vectors.check('coast.cap45', speeds)
assert min(speeds) * 3.6 > 45.0 and max(speeds) - min(speeds) < 1e-9
close(49.5, speeds[0] * 3.6)
# test_approximate_descent_cap_bounds_forward_reverse_and_neutral
for direction in (-1.0, 1.0):
    limit = coast_params['speedFwd' if direction > 0.0 else 'speedBwd']
    for throttle in (0.0, direction):
        for fps in (24, 60):
            speed = direction * limit
            for unused in range(fps * 5):
                speed = step(coast_params, speed, throttle, False,
                             direction * math.radians(28.0), 1.0 / fps)
                assert abs(speed) <= limit * 1.10
            close(limit * 1.10, abs(speed))
# test_gravity_overcoming_locked_tracks_still_obeys_downhill_cap
for direction in (-1.0, 1.0):
    limit = coast_params['speedFwd' if direction > 0.0 else 'speedBwd']
    speed = 0.0
    for unused in range(60 * 5):
        speed = step(coast_params, speed, 0.0, False, direction * math.radians(65.0),
                     1.0 / 60.0, handbrake=True)
        assert abs(speed) <= limit * 1.10
    close(abs(speed), limit * 1.10)
# test_gravity_overspeed_does_not_depend_on_engine_power
initial = coast_params['speedFwd'] * 1.02
base = step(coast_params, initial, 1.0, False, math.radians(20.0), 0.1)
powerful = step(dict(coast_params, powerW=coast_params['powerW'] * 10.0),
                initial, 1.0, False, math.radians(20.0), 0.1)
vectors.check('coast.overspeed_power', [base, powerful])
assert base > initial
close(base, powerful)
# test_powered_limits_hold_on_flat_ground_in_both_directions
for limit_kmh in (20.0, 45.0, 60.0):
    p = dict(coast_params, speedFwd=limit_kmh / 3.6, speedBwd=limit_kmh / 7.2,
             powerW=600.0 * 735.5)
    for direction in (-1.0, 1.0):
        limit = p['speedFwd' if direction > 0.0 else 'speedBwd']
        speed = direction * (limit - 0.01)
        for unused in range(30):
            speed = step(p, speed, direction, False, 0.0, 1.0 / 30.0)
            assert abs(speed) <= limit
        close(abs(speed), limit)
# test_overspeed_momentum_survives_leaving_a_slope_and_can_be_braked
for direction in (-1.0, 1.0):
    limit = coast_params['speedFwd' if direction > 0.0 else 'speedBwd']
    initial = direction * limit * 1.25
    for speed in (coast(initial, 0.0, 0.01),
                  step(coast_params, initial, direction, False, 0.0, 0.01)):
        assert limit < abs(speed) < abs(initial)
    for handbrake, throttle in ((True, 0.0), (False, -direction)):
        braked = step(coast_params, initial, throttle, False,
                      math.radians(20.0) * direction, 0.1, handbrake=handbrake)
        assert abs(braked) < abs(initial)
# test_reverse_descent_keeps_its_own_powered_limit_and_gravity
symmetric = dict(coast_params, speedFwd=12.0, speedBwd=12.0)
forward, reverse = 12.0, -12.0
for unused in range(60):
    forward = step(symmetric, forward, 1.0, False, math.radians(20.0), 1.0 / 30.0)
    reverse = step(symmetric, reverse, -1.0, False, -math.radians(20.0), 1.0 / 30.0)
vectors.check('coast.reverse_descent', [forward, reverse])
close(13.2, forward)
close(forward, -reverse)
checks += 21
# test_vehicle_force_law_uses_drive_intent_for_reverse_steering, moved from
# tests/test_port_0922.py: the steering sign follows the drive command.
steer = RESOLVERS.drive_params(speedFwd=20.0, rotSpd=1.0, terrainResist=(1.0, 1.0, 1.0))
forward = physics.traverse_step(steer, 0.0, 1, 5.0, 0.1)
reverse = physics.traverse_step(steer, 0.0, 1, 5.0, 0.1, drive_intent=-1.0)
backward_slide = physics.traverse_step(steer, 0.0, 1, -5.0, 0.1, drive_intent=1.0)
vectors.check('traverse.drive_intent', [forward, reverse, backward_slide])
assert forward > 0.0 and reverse < 0.0 and backward_slide > 0.0
checks += 1

def timing(call,count=2000):
    began=timeit.default_timer()
    for unused in range(count):call()
    return (timeit.default_timer()-began)*1000/count
print('Native longitudinal ms/call:',timing(lambda:physics.longitudinal_step(params,12.,1.,.5,.15,.033)))
print('Native coast integral ms/call:',timing(lambda:physics.native_stopping_distance(params,12.,.05,False,.1,1./30.),200))
print('Native 30-contact batch ms/call:',timing(lambda:backend.contact_materialize(rows,templates,_CONTACT_KEYS,(True,False)),500))
recorded = vectors.finish()
print('Release math and contact projection conformance passed:',checks,'checks,',recorded,'fixed vectors')
