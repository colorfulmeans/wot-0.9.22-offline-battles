"""CPython 2.7 conformance for the release suspension solver.

Native outputs are compared with fixed vectors recorded from the reviewed
extension (tools/native_vectors/check_native_release_suspension.json).
Pure copied samples only: this is not embedded physics or frame acceptance.
"""
from __future__ import print_function
import copy, gc, imp, math, os, random, sys, time
sys.platform = 'linux'
sys.dont_write_bytecode = True
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(root, 'tools'), os.path.join(root, 'src/res/scripts/client')]
import native_simulation_motion_fixture  # Install the CPython 2.7 package seam.
from gui.mods.offline_lan_0922 import native_math, vehicle_physics as physics
from native_fixed_vectors import Vectors
backend = imp.load_dynamic('offline_math_batch_native', sys.argv[1])
native_math._backend, native_math._attempted = backend, True
vectors = Vectors('check_native_release_suspension')
rng = random.Random(213722)
count = [0]


def check(label, solved):
    assert solved is not None, label
    assert set(solved) == set(physics._SUSPENSION_RESULT_KEYS), label
    for key in physics._SUSPENSION_RESULT_KEYS[8:12]:
        assert type(solved[key]) is bool, (label, key)
    vectors.check(label, [solved[key] for key in physics._SUSPENSION_RESULT_KEYS])
    count[0] += 1


def parameters(mass=21000., spacing=1.):
    springs = []
    for side, x in (('left', -1.2), ('right', 1.2)):
        for z in (-2., -1., 0., 1., 2.):
            springs.append(dict(x=x*spacing, y=0., z=z*spacing,
                side=side, stiffness=mass*physics.GRAVITY, damping=mass*.2,
                static_compression=.1, max_compression=.4,
                max_force=mass*physics.GRAVITY*2.))
    pseudo = [dict(x=x*spacing, y=-.5, z=z*spacing, side=side,
                   kind='rigid' if z < 0 else 'body', penetration=.01)
              for side, x in (('left', -1.4), ('right', 1.4))
              for z in (-2.4, 2.4)]
    return dict(mass=mass, pitch_inertia=mass*2., roll_inertia=mass*1.2,
                fixed_step=1./120., constraint_iterations=8,
                springs=tuple(springs), pseudo_contacts=tuple(pseudo))


saved = None
for case in range(300):
    p = parameters(rng.uniform(500., 190000.), rng.uniform(.4, 2.))
    p['constraint_iterations'] = rng.choice((0, 1, 4, 8, 12))
    if case % 7 == 0:
        p['pseudo_contacts'] = ()
    for point in p['springs']:
        point['y'] = rng.uniform(-.3, .3)
        point['stiffness'] *= rng.uniform(.5, 1.5)
        point['max_compression'] = rng.uniform(.2, .6)
    gradient = rng.uniform(-.5, .5), rng.uniform(-.5, .5)
    heights = tuple(None if rng.random() < .25 else
                    point['x']*gradient[0] + point['z']*gradient[1]
                    for point in p['springs'])
    pseudo = tuple(None if rng.random() < .4 else
                   point['x']*gradient[0] + point['z']*gradient[1]
                   for point in p['pseudo_contacts'])
    if case % 8 == 0:
        heights, pseudo = (None,)*len(heights), (None,)*len(pseudo)
    state = dict(height=rng.uniform(-.4, 2.), vertical_velocity=rng.uniform(-8., 4.),
        pitch=rng.uniform(-3.2, 3.2), roll=rng.uniform(-3.2, 3.2),
        pitch_velocity=rng.uniform(-2., 2.), roll_velocity=rng.uniform(-2., 2.))
    dt, support = rng.choice((0., .008, .016, .05, .15, .2, .3)), rng.uniform(-3., 3.)
    original = copy.deepcopy((p, state, heights, pseudo))
    check('random%d' % case,
          physics._native_suspension_step(p, state, heights, dt, pseudo, support))
    assert (p, state, heights, pseudo) == original
    if case == 1:
        saved = p, state, heights, dt, pseudo, support

# Patch hits must reach the numeric solver at their actual application
# points. Keeping only the height would fabricate a stable outboard lever.
p = parameters()
ground = tuple(physics.FootprintSupport(0., .1, -.1) if i < 5 else 0.
               for i in range(10))
state = dict(height=.1, vertical_velocity=0., pitch=0., pitch_velocity=0.,
             roll=0., roll_velocity=0.)
pseudo = (None,)*4
patched = physics.damper_suspension_step(p, state, ground, .05, pseudo)
check('patch', patched)
assert patched == physics._native_suspension_step(
    physics.suspension_contact_params(p, ground), state, ground, .05, pseudo, 0.)
assert p['springs'][0]['x'] == -1.2

# Multi-step state transitions include exact contact/airborne flags, not just
# individual forces. Runtime tuning is read fresh on every bridge call.
for case in range(4):
    p = parameters()
    state = dict(height=.1, vertical_velocity=-1., pitch=.1, roll=-.1,
                 pitch_velocity=.2, roll_velocity=-.2)
    for tick in range(50):
        ground = tuple(None if tick < 10 or (case%2 and point['x']>0.) else 0.
                       for point in p['springs'])
        pseudo = (None,)*len(p['pseudo_contacts'])
        state = physics._native_suspension_step(p, state, ground, .016, pseudo, 0.)
        check('sequence%d.%d' % (case, tick), state)
        if tick == 25:
            p['springs'][0]['stiffness'] *= 1.1
            p['mass'] *= 1.01

unchanged = physics._native_suspension_step(*saved)
for changed in ('GRAVITY', 'FREEZE_ACCEL_EPSILON', 'CONTACT_PENETRATION', 'SERVER_PHYSICS_MAX_SUBSTEPS'):
    previous = getattr(physics, changed)
    setattr(physics, changed, 5 if changed == 'SERVER_PHYSICS_MAX_SUBSTEPS' else previous*1.1)
    try:
        check('tuning.' + changed, physics._native_suspension_step(*saved))
    finally:
        setattr(physics, changed, previous)
assert physics._native_suspension_step(*saved) == unchanged

assert backend.release_suspension_step((), (), (), (), (), (), ()) is None
# Typed rejection must neither coerce custom values nor admit a float loop
# count that the current Python range() contract rejects.
wire = []
original_call = native_math.call
def capture(method, *args):
    wire.append(args)
    return original_call(method, *args)
native_math.call = capture
try:
    physics._native_suspension_step(*saved)
finally:
    native_math.call = original_call
args = list(wire[0]); header = list(args[0]); header[4] = float(header[4])
args[0] = tuple(header)
assert backend.release_suspension_step(*args) is None
class Conversion(object):
    def __float__(self):
        raise AssertionError('must not coerce a custom numeric value')
header[0] = Conversion(); args[0] = tuple(header)
assert backend.release_suspension_step(*args) is None
# A rejected solve returns None; the adapters hold the tick pose.
failures = native_math.snapshot()['failures']
p, state, ground, dt, pseudo, support = saved
assert physics.damper_suspension_step(dict(p, constraint_iterations=1.5), state,
                                      ground, dt, pseudo, support) is None
assert native_math.snapshot()['failures'] == failures + 1
gc.collect(); before = sys.getrefcount(saved[0]), sys.getrefcount(saved[1])
snapshot = copy.deepcopy(saved)
for unused in range(200):
    physics._native_suspension_step(*saved)
gc.collect(); assert before == (sys.getrefcount(saved[0]), sys.getrefcount(saved[1]))
assert saved == snapshot

# Named contract cases moved from tests/test_port_0922_vehicle_physics.py
# (VehiclePhysicsSuspensionTrialTests): the same descriptor-derived ten-spring
# trial, inputs and assertions, now evaluated against the native solver.
class Component(object):
    def __init__(self, **values):
        self.__dict__.update(values)


def trial_descriptor():
    chassis = 'trial-chassis'
    detailed = dict(roadWheelPositions=(-2.0, -1.0, 0.0, 1.0, 2.0),
        stiffnessFactors=(1.0, 1.0, 1.0, 1.0, 1.0), stiffness0=1.0,
        stiffness1=1.0, damping=0.2, bodyHeight=0.95,
        hullInertiaFactors=(1.0, 1.0, 1.8), wheelRadius=0.35)
    return Component(
        physics=native_simulation_motion_fixture.bot_descriptor_resolvers.physics(
            weight=21000.0, enginePower=430.0 * 735.5, trackCenterOffset=1.2),
        type=Component(xphysics={'detailed': {'chassis': {chassis: detailed}}}),
        chassis=Component(name=chassis, rotationSpeed=0.75,
            rotationIsAroundCenter=True, hullPosition=(0.0, 1.0, 0.0),
            hitTester=Component(bbox=((-1.4, -0.5, -2.6), (1.4, 0.7, 2.6)))),
        hull=Component(hitTester=Component(bbox=((-1.2, -0.65, -2.2), (1.2, 0.65, 2.2)))))


def trial_state(**overrides):
    state = dict(height=0.0, vertical_velocity=0.0, pitch=0.0,
                 pitch_velocity=0.0, roll=0.0, roll_velocity=0.0)
    state.update(overrides)
    return state


def plane_samples(params, x_gradient=0.0, z_gradient=0.0):
    return (tuple(x_gradient * s['x'] + z_gradient * s['z'] for s in params['springs']),
            tuple(x_gradient * c['x'] + z_gradient * c['z']
                  for c in params['pseudo_contacts']))


def shifted(samples, offset):
    return tuple(offset + value for value in samples)


def close(actual, expected, places=7, delta=None):
    if delta is None:
        assert round(abs(actual - expected), places) == 0, (actual, expected, places)
    else:
        assert abs(actual - expected) <= delta, (actual, expected, delta)


trial = physics.derive_suspension_params(trial_descriptor())
GRAVITY = physics.GRAVITY

# test_flat_support_stays_at_static_equilibrium
ground, pseudo = plane_samples(trial)
solved = physics.damper_suspension_step(trial, trial_state(), ground, 1.0 / 30.0, pseudo)
check('trial.flat_support', solved)
for key in ('height', 'vertical_velocity', 'pitch', 'roll'):
    close(0.0, solved[key], 12)
assert not solved['airborne'] and solved['contact_count'] == 18

# test_full_contact_solver_does_not_recompute_rotation_per_point (values only)
ground, pseudo = plane_samples(trial, 0.0, 0.15)
state = trial_state(pitch=-0.1, roll=0.05, vertical_velocity=-0.3,
                    pitch_velocity=0.03, roll_velocity=-0.01)
solved = physics.damper_suspension_step(trial, state, ground, 0.025, pseudo)
check('trial.full_contact_slope', solved)
assert not solved['airborne'] and solved['max_limit_excess'] <= 1.0e-6
assert state['pitch'] != solved['pitch'] and state['roll'] != solved['roll']

# test_airborne_step_integrates_without_unused_contact_rotations (values only)
state = trial_state(height=2.0, vertical_velocity=-3.0, pitch=0.2, roll=-0.3,
                    pitch_velocity=0.1)
dt = trial['fixed_step'] * 0.5
solved = physics.damper_suspension_step(trial, state, (None,) * 10, dt, (None,) * 12)
check('trial.airborne_half_step', solved)
assert solved['airborne'] and solved['contact_count'] == 0
velocity = -3.0 - GRAVITY * dt
close(velocity, solved['vertical_velocity'])
close(2.0 + velocity * dt, solved['height'])
assert state['pitch'] != solved['pitch']

# test_horizontal_travel_follows_a_continuous_slope_without_height_kick
gradient, horizontal_speed, dt, center_z = 0.35, 10.0, 1.0 / 60.0, -5.0
support_speed = physics.suspension_support_vertical_velocity(
    {'gradient_x': 0.0, 'gradient_z': gradient}, 0.0, horizontal_speed)
center_y = gradient * center_z
ground, pseudo = plane_samples(trial, z_gradient=gradient)
ground, pseudo = shifted(ground, center_y), shifted(pseudo, center_y)
state = trial_state(height=center_y)
for unused in range(240):
    state = physics.damper_suspension_step(trial, state, ground, dt, pseudo)
deltas = []
for unused in range(120):
    before = state['height']
    center_z += horizontal_speed * dt
    center_y = gradient * center_z
    ground, pseudo = plane_samples(trial, z_gradient=gradient)
    ground, pseudo = shifted(ground, center_y), shifted(pseudo, center_y)
    state = physics.damper_suspension_step(trial, state, ground, dt, pseudo,
                                           support_vertical_velocity=support_speed)
    deltas.append(state['height'] - before)
check('trial.slope_travel', state)
vectors.check('trial.slope_travel_deltas', [min(deltas), max(deltas)])
expected_delta = support_speed * dt
assert not state['airborne']
close(center_y, state['height'], delta=0.08)
close(support_speed, state['vertical_velocity'], delta=0.08)
assert 0.5 * expected_delta < min(deltas) and max(deltas) < 1.5 * expected_delta

# test_one_substep_does_not_apply_end_of_tick_ground_as_a_spring_kick
gradient, horizontal_speed, dt, center_z = 0.4, 20.0, 1.0 / 60.0, -12.0
support_speed = gradient * horizontal_speed
center_y = gradient * center_z
ground, pseudo = plane_samples(trial, z_gradient=gradient)
ground, pseudo = shifted(ground, center_y), shifted(pseudo, center_y)
state = trial_state(height=center_y)
for unused in range(300):
    state = physics.damper_suspension_step(trial, state, ground, dt, pseudo)
state['vertical_velocity'] = support_speed
for unused in range(60):
    center_z += horizontal_speed * dt
    center_y = gradient * center_z
    ground, pseudo = plane_samples(trial, z_gradient=gradient)
    ground, pseudo = shifted(ground, center_y), shifted(pseudo, center_y)
    state = physics.damper_suspension_step(trial, state, ground, dt, pseudo,
                                           support_vertical_velocity=support_speed)
    assert not state['airborne']
check('trial.no_end_of_tick_kick', state)
close(center_y, state['height'], delta=0.03)
close(support_speed, state['vertical_velocity'], delta=0.03)

# test_partial_cliff_contacts_release_with_world_slope_velocity
gradient, horizontal_speed, dt, center_z = 0.35, 10.0, 1.0 / 60.0, -4.0
support_speed = physics.suspension_support_vertical_velocity(
    {'gradient_x': 0.0, 'gradient_z': gradient}, 0.0, horizontal_speed)


def cliff_samples(points, body_z):
    return tuple(gradient * (body_z + point['z']) if body_z + point['z'] <= 0.0
                 else None for point in points)


state = trial_state(height=gradient * center_z)
full_ground = tuple(gradient * (center_z + s['z']) for s in trial['springs'])
full_pseudo = tuple(gradient * (center_z + c['z']) for c in trial['pseudo_contacts'])
for unused in range(240):
    state = physics.damper_suspension_step(trial, state, full_ground, dt, full_pseudo)
saw_partial, last_supported_speed, airborne_state, height_deltas = False, None, None, []
for unused in range(90):
    center_z += horizontal_speed * dt
    ground = cliff_samples(trial['springs'], center_z)
    pseudo = cliff_samples(trial['pseudo_contacts'], center_z)
    if 0 < sum(value is not None for value in ground) < len(ground):
        saw_partial = True
    velocity = (support_speed if any(value is not None for value in ground + pseudo)
                else 0.0)
    previous_height = state['height']
    state = physics.damper_suspension_step(trial, state, ground, dt, pseudo,
                                           support_vertical_velocity=velocity)
    height_deltas.append(state['height'] - previous_height)
    if state['airborne']:
        airborne_state = state
        break
    last_supported_speed = state['vertical_velocity']
assert saw_partial and airborne_state is not None and last_supported_speed is not None
check('trial.cliff_release', airborne_state)
vectors.check('trial.cliff_last_supported_speed', last_supported_speed)
assert min(height_deltas) > 0.0 and last_supported_speed > 0.0
close(last_supported_speed - GRAVITY * dt, airborne_state['vertical_velocity'], 10)

# test_longitudinal_plane_converges_to_pitch / test_one_side_plane_converges_to_roll
for label, x_gradient, z_gradient in (('pitch', 0.0, 0.16), ('roll', 0.14, 0.0)):
    ground, pseudo = plane_samples(trial, x_gradient, z_gradient)
    state = trial_state()
    for unused in range(240):
        state = physics.damper_suspension_step(trial, state, ground, 1.0 / 60.0, pseudo)
    check('trial.plane_' + label, state)
    if label == 'pitch':
        close(-math.asin(z_gradient), state['pitch'], delta=0.015)
    else:
        close(math.asin(x_gradient), state['roll'], delta=0.015)
    assert not state['airborne']

# test_hard_limit_projects_excess_without_a_time_step
ground = [None] * len(trial['springs'])
ground[0] = 1.0
spring = trial['springs'][0]
before = (spring['static_compression'] + 1.0 - float(spring.get('y', 0.0)) -
          spring['max_compression'])
solved = physics.damper_suspension_step(trial, trial_state(), ground, 0.0)
check('trial.hard_limit', solved)
assert before > 0.5 and solved['max_limit_excess'] < before * 0.01

# test_multi_contact_projection_converges_independent_of_order
gradient_x, gradient_z = 0.11178082363228886, 0.09193766567849293
center_y = 0.13635492625737228
ground = tuple(center_y + gradient_x * s['x'] + gradient_z * s['z'] for s in trial['springs'])
pseudo = tuple(center_y + gradient_x * c['x'] + gradient_z * c['z']
               for c in trial['pseudo_contacts'])
state = trial_state(height=-0.11332251894566656, vertical_velocity=-17.82973166273263,
    pitch=-0.2283978856788303, pitch_velocity=0.4857510890352834,
    roll=0.008904000398357759, roll_velocity=-0.05963721979826242)
solved = physics.damper_suspension_step(trial, state, ground, 1.0 / 60.0, pseudo)
reversed_trial = dict(trial)
reversed_trial['springs'] = tuple(reversed(trial['springs']))
reversed_trial['pseudo_contacts'] = tuple(reversed(trial['pseudo_contacts']))
reversed_solved = physics.damper_suspension_step(
    reversed_trial, state, tuple(reversed(ground)), 1.0 / 60.0, tuple(reversed(pseudo)))
check('trial.multi_contact', solved)
check('trial.multi_contact_reversed', reversed_solved)
assert solved['max_limit_excess'] <= 1.0e-6 and reversed_solved['max_limit_excess'] <= 1.0e-6
for name in ('height', 'vertical_velocity', 'pitch', 'pitch_velocity', 'roll', 'roll_velocity'):
    close(solved[name], reversed_solved[name], 12)

# test_airborne_state_falls_and_damps_angular_velocity
solved = physics.damper_suspension_step(
    trial, trial_state(height=5.0, pitch_velocity=2.0, roll_velocity=-2.0),
    (None,) * len(trial['springs']), 0.1, (None,) * len(trial['pseudo_contacts']))
check('trial.airborne_damping', solved)
assert solved['airborne'] and solved['height'] < 5.0 and solved['vertical_velocity'] < 0.0
assert abs(solved['pitch_velocity']) < 0.6 and abs(solved['roll_velocity']) < 0.6

# test_within_step_touch_is_distinct_from_final_airborne_state
ground, pseudo = plane_samples(trial)
solved = physics.damper_suspension_step(
    trial, trial_state(vertical_velocity=10.0), ground, 1.0 / 60.0, pseudo)
check('trial.within_step_touch', solved)
assert solved['contacted_this_step'] and solved['touched_contact_count'] > 0
assert solved['contact_count'] == 0 and solved['airborne']
assert solved['left_flying'] and solved['right_flying'] and solved['impact_speed'] is None

# test_symmetric_five_metre_drop_reports_one_unbiased_impact
state, impact = trial_state(height=5.0), None
for unused_tick in range(12):
    state = physics.damper_suspension_step(trial, state, ground, 0.1, pseudo)
    if state['impact_speed'] is not None:
        impact = state['impact_speed']
        break
check('trial.symmetric_drop', state)
assert impact is not None and impact <= -9.8
assert state['contacted_this_step'] and not state['airborne']
for key in ('pitch', 'pitch_velocity', 'roll', 'roll_velocity'):
    close(0.0, state[key], 10)

# test_final_substep_touch_preserves_threshold_crossing_speed
solved = physics.damper_suspension_step(
    trial, trial_state(height=1.1, vertical_velocity=-9.5), ground, 0.1, pseudo)
check('trial.final_substep_touch', solved)
assert not solved['airborne'] and solved['contact_count'] == 18
assert solved['contacted_this_step'] and solved['touched_contact_count'] == 18
close(-9.5 - GRAVITY * 0.1, solved['impact_speed'], 12)
assert physics.fall_damage(1000, -9.5) == 0
assert physics.fall_damage(1000, solved['impact_speed']) > 0

# test_soft_touch_records_the_first_negative_contact_speed
solved = physics.damper_suspension_step(
    trial, trial_state(height=0.1, vertical_velocity=-0.2), ground, 0.1, pseudo)
check('trial.soft_touch', solved)
assert solved['contacted_this_step'] and not solved['airborne']
close(-0.2, solved['impact_speed'], 12)
close(0.0, solved['pitch'], 10)
close(0.0, solved['roll'], 10)

p = parameters(); state = dict(height=.1, vertical_velocity=0., pitch=0.,
    pitch_velocity=0., roll=0., roll_velocity=0.)
ground = (0.,)*10; pseudo = (None,)*4
start = time.clock()
for unused in range(2000): physics.damper_suspension_step(p, state, ground, .15, pseudo)
print('suspension native ms/call', (time.clock()-start)*1000./2000.)
recorded = vectors.finish()
print('Current suspension conformance passed:', count[0], 'solves,', recorded,
      'fixed vectors; mutation, tuning, rejection and ownership checks')
