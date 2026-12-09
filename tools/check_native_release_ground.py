"""CPython 2.7 conformance for current turn sweeps and passive ground contacts.

Native outputs are compared with fixed vectors recorded from the reviewed
extension (tools/native_vectors/check_native_release_ground.json). These
analytic fixtures establish numerical results and lazy witness ordering, not
embedded BigWorld performance or gameplay acceptance.
"""
from __future__ import print_function
import sys, os, imp, json, random, math, time, gc
sys.platform = 'linux'
sys.dont_write_bytecode = True
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(root, 'tools'), os.path.join(root, 'src/res/scripts/client')]
import native_simulation_motion_fixture as fixture
from gui.mods.offline_lan_0922 import native_math, vehicle_physics as physics, battle_runtime as battle
from native_fixed_vectors import Vectors
backend = imp.load_dynamic('offline_math_batch_native', sys.argv[1])
native_math._backend, native_math._attempted = backend, True
vectors = Vectors('check_native_release_ground')
rng = random.Random(1010)
checks = [0]


def check(label, value):
    vectors.check(label, value)
    checks[0] += 1


params = dict(mass=45000., specificFriction=.6867, terrainResist=(.8, 1., 1.5))
for case in range(1000):
    p = dict(params, mass=rng.uniform(.1, 180000.), specificFriction=rng.uniform(.01, 2.))
    yaw = rng.uniform(-math.pi, math.pi)
    dt = rng.choice((0., -.01, .005, 1./30., .2))
    normal = rng.uniform(-.2, 1.2)
    velocity = (rng.uniform(-20., 20.), rng.uniform(-20., 20.))
    shape = (rng.uniform(.2, 3.), rng.uniform(.3, 6.))
    rolling = bool(case % 2)
    terrain = rng.choice((-3, -1, 0, 1, 2))
    omega = rng.uniform(-2., 2.)
    check('ground%d' % case, (
        physics.contact_push_decel(p, rolling, terrain, normal),
        physics.contact_push_step(p, velocity[0], velocity[1], yaw, dt, rolling, terrain, normal),
        physics.wreck_contact_step(p, velocity[0], velocity[1], omega, yaw, shape, dt, normal)))

vector = fixture.Vec
for case in range(1000):
    low = (-rng.uniform(.1, 3.), -rng.uniform(.1, 2.), -rng.uniform(.1, 6.))
    high = (rng.uniform(.1, 3.), rng.uniform(.1, 3.), rng.uniform(.1, 6.))
    bbox = low, high
    pivot = rng.uniform(-2., 2.)
    angle = rng.uniform(0., math.pi)
    actual = backend.rotation_envelope(bbox, angle, pivot)
    assert actual is not None
    assert battle._destructible_rotation_interval_bbox(bbox, angle, pivot) == actual
    check('envelope%d' % case, actual)
    position = tuple(rng.uniform(-200., 200.) for unused in range(3))
    start = rng.uniform(-math.pi, math.pi)
    end = start + rng.uniform(-.5, .5)
    pitch, roll = rng.uniform(-1.5, 1.5), rng.uniform(-1.5, 1.5)
    travel = rng.uniform(-1., 1.), rng.uniform(-1., 1.)
    point = vector(*(position[i]+rng.uniform(-6., 6.) for i in range(3)))
    normal = vector(*(rng.uniform(-1., 1.) for unused in range(3)))
    previous = [(point, normal)] if case % 2 else []
    calls = []
    def witness():
        calls.append(case)
        return previous
    current = battle._rotation_departing_contact(
        position, bbox, start, end, pitch, roll, witness, travel, pivot)
    # The lazy exact-footprint witness is queried only when the native proof
    # leaves an outside hit undecided.
    check('departure%d' % case, (current((point, normal)), len(calls)))

# The held/airborne paths must preserve the source's early-return contract.
assert physics.wreck_contact_step({}, 1., 2., .5, 0., (), .1, airborne=True) == (1., 2., .5)
assert physics.contact_push_step({}, 1., 2., 0., 0.) == (1., 2.)
assert backend.rotation_envelope((low, high), float('nan'), 0.) is None
assert backend.rotation_envelope((high, low), .1, 0.) is None
assert physics._native_contact_ground(1, params, (float('nan'), 0., 0., .1, False, 0, 1.)) is None
assert physics._native_contact_ground(0, params, (False, 3, 1.)) is None
# A rejected solve holds: no proved track hold, zero push, a held wreck, and
# an unproved turn envelope or departure blocks.
failures = native_math.snapshot()['failures']
assert physics.contact_push_decel(params, False, 3, 1.) is None
assert physics.contact_push_step(params, 1., 2., 0., .1, False, 3, 1.) == (0., 0.)
assert physics.wreck_contact_step(dict(params, mass=float('nan')), 1., 2., .5, 0.,
                                  (1.5, 3.5), .1) == (0., 0., 0.)
assert battle._destructible_rotation_interval_bbox((high, low), .1, 0.) is None
blocked = battle._rotation_departing_contact(
    (0., 0., 0.), ((-1.5, -.8, -3.5), (1.5, 2., 3.5)), 0., .1,
    translation=(float('nan'), 0.))
assert blocked((vector(0., 1., 0.), vector(0., 0., -1.))) is False
assert native_math.snapshot()['failures'] == failures + 5
checks[0] += 5

# Mutable tuning is read at every call, including the constraint iteration count.
base = physics.wreck_contact_step(params, 1., -2., .5, .7, (1.5, 3.5), .1, .7)
check('tuning.base', base)
for key, value in [('GRAVITY', 7.3), ('SLIDE_HOLD_TAN', .34),
                   ('SLOPE_GRIP_SDW_MIN', .08), ('SERVER_PHYSICS_CONSTRAINT_ITERATIONS', 3)]:
    old = getattr(physics, key)
    try:
        setattr(physics, key, value)
        check('tuning.' + key, physics.wreck_contact_step(
            params, 1., -2., .5, .7, (1.5, 3.5), .1, .7))
    finally:
        setattr(physics, key, old)

# Named contract cases moved from tests/test_port_0922_vehicle_physics.py
# (ContactPushLawTests and PushedPairTests): the same inputs and assertions,
# now evaluated against the native ground law and release drive.
def close(actual, expected, places=7):
    assert round(abs(actual - expected), places) == 0, (actual, expected, places)


def hull(mass, horsepower):
    result = fixture.bot_descriptor_resolvers.drive_params()
    result.update(mass=float(mass), powerW=float(horsepower) * 735.49875,
                  speedFwd=55.0 / 3.6, speedBwd=15.0 / 3.6)
    return result


medium = hull(30000.0, 500.0)
rolling, parked = physics.contact_push_decel(medium, True), physics.contact_push_decel(medium, False)
check('push_law.decel', [rolling, parked])
# test_a_rolling_hull_resists_a_shove_along_it_with_rolling_drag_only
close(physics.rolling_resist_force(medium, 0, False) / medium['mass'], rolling[0])
assert parked[0] > rolling[0] * 4.0
# test_a_parked_hull_resists_with_the_static_perch_hold
close(physics.SLIDE_HOLD_TAN * physics.GRAVITY, parked[0])
# test_tracks_always_scrub_sideways_even_while_the_hull_rolls
close(rolling[1], parked[1])
assert rolling[1] > rolling[0] * 4.0
# test_side_grip_releases_the_lateral_hold_on_a_steep_bank
flat = physics.contact_push_decel(medium, False, 0, 1.0)
bank = physics.contact_push_decel(medium, False, 0, math.cos(math.radians(29.0)))
check('push_law.bank', [flat, bank])
assert bank[1] < flat[1] * 0.2
# test_a_shove_stops_dead_instead_of_creeping
push = (0.0, 0.4)
for unused in range(200):
    push = physics.contact_push_step(medium, push[0], push[1], 0.0, 1.0 / 60.0)
assert push == (0.0, 0.0)
# test_a_shove_bleeds_in_the_hull_frame_not_the_world_frame
along = physics.contact_push_step(medium, 2.0, 0.0, math.pi / 2.0, 0.1, rolling=True)[0]
across = physics.contact_push_step(medium, 0.0, 2.0, math.pi / 2.0, 0.1, rolling=True)[1]
check('push_law.hull_frame', [along, across])
assert along > 1.9 and across < 1.45
# test_a_push_never_reverses_through_zero
assert physics.contact_push_step(medium, 0.0, 0.05, 0.0, 1.0) == (0.0, 0.0)


def drive_into(pusher, target, target_rolling, seconds=6.0, step=1.0 / 30.0):
    # Nose-to-tail pure one-dimensional contact: cancel the closing speed,
    # then let each hull spend its own native track budget.
    speed = push = travel = elapsed = 0.0
    while elapsed < seconds:
        speed = physics.longitudinal_step(pusher, speed, 1.0, False, 0.0, step)
        if speed > push:
            shared = ((pusher['mass'] * speed + target['mass'] * push) /
                      (pusher['mass'] + target['mass']))
            speed, push = shared, shared
        unused_x, push = physics.contact_push_step(
            target, 0.0, push, 0.0, step, rolling=target_rolling)
        travel += push * step
        elapsed += step
    return travel


# PushedPairTests: who moves whom, from engine power and track laws alone.
pairs = [('heavy_shoves_parked_medium', (68000.0, 1050.0), (32000.0, 500.0), False),
         ('medium_cannot_shove_parked_heavy', (32000.0, 500.0), (68000.0, 1050.0), False),
         ('light_cannot_shove_parked_heavy', (21000.0, 430.0), (68000.0, 1050.0), False),
         ('medium_shoves_its_twin', (32000.0, 500.0), (32000.0, 500.0), False),
         ('rolling_twin_gives_way', (32000.0, 500.0), (32000.0, 500.0), True)]
travel = {}
for label, pusher, target, target_rolling in pairs:
    travel[label] = drive_into(hull(*pusher), hull(*target), target_rolling)
    check('pushed_pair.' + label, travel[label])
assert travel['heavy_shoves_parked_medium'] > 5.0
assert travel['medium_cannot_shove_parked_heavy'] < 0.25
assert travel['light_cannot_shove_parked_heavy'] < 0.25
assert travel['medium_shoves_its_twin'] > 2.0
assert travel['rolling_twin_gives_way'] > travel['medium_shoves_its_twin'] * 1.5

# Named contract cases moved from tests/test_port_0922_battle_runtime.py,
# tests/test_port_0922_track_pivot.py,
# tests/test_port_0922_contact_navigation_regressions.py and
# tests/test_port_0922_wreck_dynamics.py.
# test_rotation_interval_bbox_covers_every_intermediate_hull_corner and
# test_interval_box_contains_every_true_arc_corner
for label, hull, half, offsets, slop in (
        ('centre', ((-1.7, -0.2, -3.1), (1.4, 1.4, 3.8)), 0.23, (0.0,), 0.0),
        ('pivot', ((-1.7, -.2, -3.1), (1.4, 1.4, 3.8)), .31, (-1.5, 1.5), 1e-9)):
    for offset in offsets:
        box = battle._destructible_rotation_interval_bbox(hull, half, offset)
        check('envelope.%s%s' % (label, offset), box)
        for index in range(101):
            angle = -half + 2. * half * index / 100.
            centre = physics.track_pivot_position((0., 0., 0.), 0., angle, offset)
            for x in (hull[0][0], hull[1][0]):
                for z in (hull[0][2], hull[1][2]):
                    world_x = centre[0] + x * math.cos(angle) + z * math.sin(angle)
                    world_z = centre[2] - x * math.sin(angle) + z * math.cos(angle)
                    assert box[0][0] - slop <= world_x <= box[1][0] + slop
                    assert box[0][2] - slop <= world_z <= box[1][2] + slop
# test_malinovka_report_can_turn_out_but_not_deeper
with open(os.path.join(root, 'tests', 'fixtures', 'collision_144629_contacts.json')) as stream:
    reported = json.load(stream)
for index in (1, 6):
    row = reported[index]
    hw, back, front = row['extents']
    hull = ((-hw, 0.0, -back), (hw, 2.0, front))
    hit = (vector(*row['hit']), vector(*row['normal']))
    for delta, expected in ((0.02, True), (-0.02, False)):
        predicate = battle._rotation_departing_contact(
            tuple(row['position']), hull, row['yaw'], row['yaw'] + delta,
            row['pitch'], row['roll'])
        assert predicate(hit) is expected, (index, delta)
# test_wall_outside_start_hull_does_not_become_an_escape
predicate = battle._rotation_departing_contact(
    (0, 0, 0), ((-1.5, 0, -3), (1.5, 2, 3)), 0.0, 0.2)
assert predicate((vector(1.6, 1, 2), vector(-1, 0, 0))) is False
# test_enclosing_lane_cannot_skip_a_corner_whose_farther_volume_is_occupied
predicate = battle._rotation_departing_contact(
    (0, 0, 0), ((-1.5, 0, -3), (1.5, 2, 3)), 0.0, 0.02)
assert predicate((vector(1.53, 1, 0), vector(0, 0, -1))) is False
# test_sliding_track_friction_does_not_apply_a_second_full_yaw_brake (the
# fixture Bot's descriptor-derived physics parameters)
fixture_bot = dict(brakeDecel=15.941250000000002, mass=5730.0,
    minPlaneNormalY=0.9063077870366499, nativePowerRatio=1.0, powerW=33097.44375,
    rotSpd=0.75, rotationIsAroundCenter=True, specificFriction=0.6867, speedBwd=7.0,
    speedFwd=14.0, terrainResist=(1.1, 1.4, 2.6), trackCenter=1.5)
hull_shape = (1.5, 3.5, -0.8, 2.0)
inertia = (hull_shape[0] ** 2 + hull_shape[1] ** 2) / 3.
for sign in (-1., 1.):
    vx, vz, omega = physics.wreck_contact_step(fixture_bot, 0., 5., sign * .4, 0., hull_shape, .1)
    check('wreck_friction%s' % sign, (vx, vz, omega))
    close(0., vx)
    assert sign * omega > 0. and vx * vx + vz * vz + inertia * omega * omega < 25. + inertia * .16
assert physics.wreck_contact_step(fixture_bot, 0., 0., .4, 0., hull_shape, .1) == (0., 0., 0.)

gc.collect()
references = sys.getrefcount(params), sys.getrefcount(bbox)
for unused in range(100):
    physics.wreck_contact_step(params, 1., -2., .5, .7, (1.5, 3.5), .1, .7)
    backend.rotation_envelope(bbox, .1, .3)
gc.collect()
assert references == (sys.getrefcount(params), sys.getrefcount(bbox))

def bench(function):
    start = time.clock()
    for unused in range(2000):
        function()
    return (time.clock()-start)*1000./2000.

hit = vector(0., 1., 0.), vector(0., 0., -1.)
turn_native = battle._rotation_departing_contact(
    (0., 0., 0.), ((-1.5, -.8, -3.5), (1.5, 2., 3.5)), 0., .1)
check('departure.turn', turn_native(hit))
print('rotation_departure native ms per hit', bench(lambda: turn_native(hit)))
for name, operation in [
        ('wreck', lambda: physics.wreck_contact_step(params, 1., -2., .5, .7, (1.5, 3.5), .1, .7)),
        ('rotation_envelope', lambda: battle._destructible_rotation_interval_bbox(bbox, .1, .3))]:
    print(name, 'native ms per call', bench(operation))
recorded = vectors.finish()
print('Current ground and turn laws passed:', checks[0], 'checks;', recorded,
      'fixed vectors; lazy witnesses, tuning, guards and owned refs')
