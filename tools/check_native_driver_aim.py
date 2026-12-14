"""Actual CPython 2.7 aiming frontier against recorded native outputs.

Every admitted primitive must enter native; the results are compared with
tools/native_vectors/driver_aim.json, recorded from the reviewed build.
"""
from __future__ import print_function
import os, sys, imp, random, math
sys.platform = 'linux'
sys.dont_write_bytecode = True
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(root, 'tools'), os.path.join(root, 'src/res/scripts/client')]
import native_simulation_motion_fixture
from native_fixed_vectors import Vectors
from gui.mods.offline_lan_0922 import native_math
from gui.mods.offline_lan_0922.ai import driver
backend = imp.load_dynamic('offline_math_batch_native', sys.argv[1])
native_math._backend = backend
native_math._attempted = True
rng = random.Random(141309)
vectors = Vectors('driver_aim')
modes = [None, 'engage', 'reverse_withdraw', 'avoid', 'blocked', 'reverse_turn',
         'pivot_recovery', 'forward_escape', 'short_forward_escape',
         'short_reverse_escape', 'contact_escape', 'wreck_push', 'friendly_yield',
         'nav_wait', 'physical_hold']
types = {'combat_hull_aim': (float, float, bool), 'limited_traverse_target': float,
         'barrel_direction': (float, float, float)}
checks = 0

def check(name, args):
    global checks
    before = native_math.snapshot()['driver_aim']
    actual = getattr(driver, name)(*args)
    deferred = (name == 'combat_hull_aim' and driver._rear_laying_deferred(
        args[0], args[1], args[2], args[3], args[11], args[12]))
    # A rejected tactical episode must not enter the aiming law. Every
    # admitted primitive still has to use native.
    expected_calls = 0 if deferred else 1
    assert native_math.snapshot()['driver_aim'] == before + expected_calls, ('admission', name, args)
    if deferred:
        assert actual == (float(args[4]), float(args[5]), False), ('cooldown takeover', args, actual)
    expected_type = types[name]
    if isinstance(expected_type, tuple):
        assert [type(x) for x in actual] == list(expected_type), (name, actual)
    else:
        assert type(actual) is expected_type, (name, actual)
    vectors.check(name, actual)
    checks += 1

for case in range(1500):
    hull, target = [rng.uniform(-math.pi * 4, math.pi * 4) for unused in range(2)]
    minimum, maximum = rng.choice([(-math.pi, math.pi), (-1.57, 1.57),
        (0., 0.), (-.1, .4), (-.4, .1), (-math.pi + .1, math.pi - .1)])
    turn, throttle = [rng.uniform(-1., 1.) for unused in range(2)]
    rear = rng.choice((-1., 0., 1.))
    check('combat_hull_aim', (hull, target, minimum, maximum, turn, throttle,
        rng.choice(modes), rng.choice((False, True)), rng.choice((None, 'engage', 'withdraw')),
        rng.choice((False, True)), rng.choice((False, True)), rear, rng.choice((False, True))))
    relative = driver._angle_delta(target, hull)
    check('limited_traverse_target', (relative, minimum, maximum, rear))
    # The first draw is unused; it keeps the recorded seeded sequence.
    unused_draw, pitch = [rng.uniform(-1., 1.) for unused in range(2)]
    check('barrel_direction', (target, pitch))

# Exact inequality edges, +/-pi seam, fixed and asymmetric traverse, held modes.
for minimum, maximum in [(-math.pi, math.pi), (0., 0.), (-.1, .4), (-1.57, 1.57)]:
    margin = min(.04, max(0., maximum - minimum) * .25)
    for relative in [minimum, maximum, minimum + margin, maximum - margin,
                     -math.pi, math.pi, -math.pi/2, math.pi/2, -.35, .35]:
        for epsilon in [-1.e-12, 0., 1.e-12]:
            for mode in modes:
                for rear in [-1., 0., 1.]:
                    check('combat_hull_aim', (0., relative + epsilon, minimum, maximum,
                        .5, -.5, mode, True, 'engage', False, True, rear, True))
            check('limited_traverse_target', (relative + epsilon, minimum, maximum, 1.))
assert backend.driver_aim(3, (float('inf'), 0.), ()) is None
assert backend.driver_aim(0, (0.,)*7, (0, 2, 0, 0, 0, 0)) is None
assert backend.driver_aim(4, (), ()) is None
# Unsupported numeric objects never invoke Python conversion inside C++.
class Trap(object):
    def __float__(self):
        raise AssertionError('native invoked user conversion')
assert backend.driver_aim(3, (Trap(), 0.), ()) is None
# A rejected aim decision, traverse target or barrel ray is absent; the
# callers then stop, hold and do not fire (the R1 rule of the native-op
# deletion).
assert driver.combat_hull_aim(1000., 0., -.1, .1, .3, 1., 'drive') is None
assert driver.limited_traverse_target(1000., -.1, .1, 1.) is None
assert driver.barrel_direction(float('inf'), 0.) is None
print('Driver aim fixed vectors:', vectors.finish(), 'outputs;', checks,
      'comparisons; admitted calls used native and cooldown refusals preserved controls')
from native_aim_scenarios import run as run_aim_scenarios
run_aim_scenarios(backend)
from check_native_gun_pitch_limits import run as check_pitch_limits
check_pitch_limits(backend)
