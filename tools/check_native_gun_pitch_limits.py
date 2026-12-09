"""Current-release pitch curves through the actual native frontier.

Run with a host extension path, or call run(backend) from the aiming check.
Outputs are compared exactly (float32 results and their signs) with
tools/native_vectors/gun_pitch_limits.json, recorded from the reviewed build.
This check does not substitute for the embedded #1513 runtime acceptance.
"""
from __future__ import print_function

import math
import os
import random
import struct
import sys


def run(backend):
    from native_fixed_vectors import Vectors
    from gui.mods.offline_lan_0922 import native_math
    from gui.mods.offline_lan_0922 import gun_pitch_limits as module
    saved = native_math._backend, native_math._attempted
    native_math._backend, native_math._attempted = backend, True
    # The rounded float32 arithmetic is platform independent: exact compare.
    vectors = Vectors('gun_pitch_limits', tolerance=0.0)
    checks = [0]

    def admitted():
        return native_math.snapshot()['driver_aim']

    def compare(yaw, limits):
        before = admitted()
        actual = module.calc_pitch_limits(yaw, limits)
        assert admitted() == before + 1, ('native rejected', yaw, limits)
        assert type(actual) is tuple and all(type(x) is float for x in actual)
        vectors.check('pitch limits', (actual, tuple(math.copysign(1.0, x) for x in actual)))
        checks[0] += 1
        return actual

    try:
        rng = random.Random(1513141309)
        for unused in range(1500):
            limits = {'absolute': (12.0, 13.0)}
            for name in ('minPitch', 'maxPitch'):
                count = rng.randrange(2, 25)
                # Keep distinct nodes separated after float32 rounding on both
                # Python 2 and 3, whose random selection paths need not coincide.
                nodes = ([0.0] + [(i + rng.uniform(0.1, 0.9)) * 2.0 * math.pi / (count - 1)
                                   for i in range(count - 2)] + [2.0 * math.pi])
                limits[name] = [[x, rng.uniform(-0.8, 0.8)] for x in nodes]
            compare(rng.uniform(-4.0 * math.pi, 4.0 * math.pi), limits)

        # Independent knot grids, negative yaw, exact seams and adjacent float32s.
        limits = {'minPitch': [(0.0, -0.785398), (2.1, -0.785398),
                               (2.2, -0.244346), (4.1, -0.244346),
                               (4.2, -0.785398), (2.0 * math.pi, -0.785398)],
                  'maxPitch': [(0.0, 0.0349066), (0.87, 0.0349066),
                               (0.96, 0.0872665), (5.32, 0.0872665),
                               (5.41, 0.0349066), (2.0 * math.pi, 0.0349066)]}
        for degrees in range(-720, 721):
            compare(math.radians(degrees), limits)
        for curve in limits.values():
            for yaw, unused in curve:
                bits = struct.unpack('<I', struct.pack('<f', yaw))[0]
                for neighbor in (max(0, bits - 1), bits, bits + 1):
                    adjacent = struct.unpack('<f', struct.pack('<I', neighbor))[0]
                    compare(adjacent, limits)
                    compare(adjacent - 2.0 * math.pi, limits)
        for value in (0.0, -0.0, 1.e-40, -1.e-40):
            flat = {'minPitch': ((0.0, value), (2.0 * math.pi, value)),
                    'maxPitch': ((0.0, value), (2.0 * math.pi, value))}
            for yaw in (0.0, -0.0, math.pi, -math.pi, 2.0 * math.pi):
                compare(yaw, flat)

        # Named #1513 vehicle curves (fraction of a turn, degrees) with the
        # exact float32 envelopes of the former oracle tests.
        def projected(minimum, maximum):
            return {'minPitch': tuple((2.0 * math.pi * f, math.radians(p)) for f, p in minimum),
                    'maxPitch': tuple((2.0 * math.pi * f, math.radians(p)) for f, p in maximum),
                    'absolute': (12.0, 13.0)}
        type59 = projected(((0.0, -20.0), (1.0, -20.0)),
                           ((0.0, 7.0), (0.366894, 7.0), (0.420751, 7.0), (0.430556, 6.0),
                            (0.569444, 6.0), (0.584101, 7.0), (0.633106, 7.0), (1.0, 7.0)))
        for yaw, expected in ((0.0, (-0.3490658402442932, 0.12217304855585098)),
                              (math.pi, (-0.3490658402442932, 0.10471975803375244)),
                              (-math.pi, (-0.3490658402442932, 0.10471975803375244)),
                              (2.0 * math.pi * 0.4256535, (-0.3490658402442932, 0.11344636976718903)),
                              (2.0 * math.pi, (-0.3490658402442932, 0.12217304855585098))):
            assert compare(yaw, type59) == expected, ('Type 59', yaw)
        t34 = projected(((0.0, -18.0), (1.0, -18.0)),
                        ((0.0, 5.0), (0.297449, 5.0), (0.361111, 0.0),
                         (0.638889, 0.0), (0.702551, 5.0), (1.0, 5.0)))
        assert compare(math.pi, t34) == (-0.3141592741012573, 0.0)
        assert compare(0.0, t34) == (-0.3141592741012573, 0.0872664600610733)
        waffentrager = projected(((0.0, -45.0), (0.333333, -45.0), (0.347222, -14.0),
                                  (0.652778, -14.0), (0.666667, -45.0), (1.0, -45.0)),
                                 ((0.0, 2.0), (0.138889, 2.0), (0.152778, 5.0),
                                  (0.847222, 5.0), (0.861111, 2.0), (1.0, 2.0)))
        for yaw, expected in ((math.pi, (-0.24434609711170197, 0.0872664600610733)),
                              (2.0 * math.pi * ((0.333333 + 0.347222) * 0.5),
                               (-0.5148729085922241, 0.0872664675116539)),
                              (2.0 * math.pi * ((0.138889 + 0.152778) * 0.5),
                               (-0.7853981852531433, 0.06108652055263519))):
            assert compare(yaw, waffentrager) == expected, ('Waffentrager', yaw)
        # Per-operation rounding at its independent knots and adjacent float32s.
        for name in ('minPitch', 'maxPitch'):
            for yaw, unused in waffentrager[name]:
                bits = struct.unpack('<I', struct.pack('<f', yaw))[0]
                for neighbor in (max(0, bits - 1), bits, bits + 1):
                    adjacent = struct.unpack('<f', struct.pack('<I', neighbor))[0]
                    compare(adjacent, waffentrager)
                    compare(adjacent - 2.0 * math.pi, waffentrager)

        before = compare(0.5, limits)
        limits['maxPitch'][0] = (0.0, 0.2)
        assert compare(0.5, limits) != before
        saved_curves = repr(limits)
        compare(0.6, limits)
        assert repr(limits) == saved_curves, 'native modified caller curves'

        # Rejection must be callback-free.
        class Trap(object):
            def __float__(self):
                raise AssertionError('native invoked Python conversion')

        class SequenceTrap(list):
            def __len__(self):
                raise AssertionError('native invoked Python sequence protocol')

        good = ((0.0, -0.3), (2.0 * math.pi, -0.3))
        for bad in ((), ((0.0, 0.1),), ((0.0, Trap()), (1.0, 0.1)),
                    SequenceTrap(good), ((0.0, float('nan')), (1.0, 0.1)),
                    ((0.0, float('inf')), (1.0, 0.1)),
                    ((0.0, 1.e100), (1.0, 0.1))):
            assert backend.driver_aim(4, (0.0, bad, good), ()) is None
        # A rejected envelope is unusable: ValueError, as for every malformed
        # curve; callers then have no pitch envelope and do not fire.
        yielded = []

        def generated():
            for point in good:
                yielded.append(point)
                yield point
        for bad in (((1.0, -0.3), (1.0 + 1.e-9, -0.2)),
                    ((0.0, float('nan')), (1.0, 0.1)), (),
                    ((0.0, 1.e100), (1.0, 0.1)), generated()):
            try:
                module.calc_pitch_limits(1.0, {'minPitch': bad, 'maxPitch': good})
            except ValueError:
                pass
            else:
                raise AssertionError('invalid curve unexpectedly accepted')
        assert yielded == [], 'native rejection consumed an iterator'
        print('Gun pitch fixed vectors:', vectors.finish(), 'outputs;', checks[0],
              'comparisons; supported calls admitted; rejection passed')
        return checks[0]
    finally:
        native_math._backend, native_math._attempted = saved


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    sys.platform = 'linux'
    if len(sys.argv) != 2:
        raise SystemExit('usage: check_native_gun_pitch_limits.py HOST_EXTENSION')
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:0] = [os.path.join(root, 'tools'),
                   os.path.join(root, 'src/res/scripts/client')]
    import imp
    import native_simulation_motion_fixture
    run(imp.load_dynamic('offline_math_batch_native', sys.argv[1]))
