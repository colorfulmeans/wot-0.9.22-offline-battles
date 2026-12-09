"""Actual CPython 2.7 projectile spatial frontier against recorded outputs.

Called by the existing native-driver conformance job with a rebuilt host
extension. Results are compared with tools/native_vectors/
projectile_spatial.json, recorded from the reviewed native build. Only #1513
Windows gameplay tests establish engine behavior.
"""
from __future__ import print_function
import gc
import math
import random
import sys


def run(backend):
    from native_fixed_vectors import Vectors
    from gui.mods.offline_lan_0922 import native_math
    from gui.mods.offline_lan_0922 import projectile_runtime as laws
    old_backend, old_attempted = native_math._backend, native_math._attempted
    native_math._backend = backend
    native_math._attempted = True
    rng = random.Random(20261011)
    vectors = Vectors('projectile_spatial')
    # Operation 4 (parabolic chord error) has no client entry point.
    names = {0: 'point_segment_distance_sq',
             1: 'point_in_expanded_segment_bounds',
             2: 'ideal_reflection_velocity',
             3: 'ricochet_departure_origin',
             5: 'curvature_limited_substep'}
    checked = dict((op, 0) for op in names)

    def compare(op, args, admitted=True):
        before = native_math.snapshot()['projectile_spatial']
        try:
            outcome = ('ok', getattr(laws, names[op])(*args))
        except native_math.NativeOperationError:
            # A rejected input raises; the projectile owner settles the shot.
            outcome = ('rejected',)
        if admitted:
            assert outcome[0] == 'ok' and native_math.snapshot()[
                'projectile_spatial'] == before + 1, (
                'native rejected supported call', names[op], args)
        else:
            assert outcome == ('rejected',), (names[op], args, outcome)
        vectors.check(names[op], outcome)
        checked[op] += 1

    try:
        for case in range(1200):
            a, b, c = [tuple(rng.uniform(-200., 200.) for j in range(3))
                       for unused in range(3)]
            if case % 30 == 0:
                a = b
            if case % 91 == 0:
                c = b
            compare(0, (a, b, c))
            compare(1, (a, b, c, rng.uniform(-10., 30.)))
            compare(2, (a, b))
            if case % 40:
                compare(3, (a, b, c))
            gravity = rng.choice((None, 0., -9.81, 9.81, (0., -9.81, 0.),
                                  (1., 2., 3.), [0., 1., 0.]))
            duration = rng.uniform(-.3, 3.)
            # A projectile carries its frozen gravity vector; a scalar or
            # None gravity is rejected.
            compare(5, (gravity, duration, rng.uniform(0., 1.)),
                    admitted=isinstance(gravity, (tuple, list)))

        zero, unit = (0., 0., 0.), (0., 1., 0.)
        for v in (-0., 0., 1.e-320, -1.e-320, 1.e-12, -1.e-12, 1., 1.e150):
            x = (v, v, v)
            compare(0, (x, zero, unit))
            compare(1, (x, zero, unit, abs(v)))
            compare(2, (unit, x))
            # A numerically degenerate normal has no departure origin.
            normal_length = math.sqrt(sum(t*t for t in x))
            compare(3, (unit, unit, x), admitted=normal_length > 1.e-12)
        for step in (0., .0001, .001, .05, .2, 2.):
            for error in (0., 1.e-12, 1.e-9, .05, .3):
                compare(5, ((0., -9.81, 0.), step, error))

        for invalid in (None, 'x', (1.,),
                        (0., 0., float('nan')),
                        (0., 0., float('inf'))):
            compare(0, (invalid, zero, unit), admitted=False)
            compare(1, (invalid, zero, unit, 1.), admitted=False)
            compare(2, (zero, invalid), admitted=False)
            compare(3, (zero, zero, invalid), admitted=False)
            compare(5, (invalid, .2, .05), admitted=False)
        for gravity in (9.81, 0., (0., -9.81), (0., -9.81, 0., 0.)):
            compare(5, (gravity, .2, .05), admitted=False)

        class Trap(object):
            def __float__(self):
                raise AssertionError('native invoked user conversion')
            def __iter__(self):
                raise AssertionError('native invoked user iteration')
        assert backend.projectile_spatial(0, ((Trap(), 0., 0.), zero, unit), ()) is None
        assert backend.projectile_spatial(1, (zero, zero, unit), (Trap(),)) is None
        assert backend.projectile_spatial(2, (zero, Trap()), ()) is None
        assert backend.projectile_spatial(3, (zero, zero, (Trap(), 0., 0.)), ()) is None
        assert backend.projectile_spatial(5, (unit,), (Trap(), .1, .05, .05)) is None
        assert backend.projectile_spatial(6, (), ()) is None

        # No Python or engine references are stored after a native query.
        source = [2., 3., 4.]
        owned = (source, zero, unit)
        before_ref = sys.getrefcount(source)
        before_data = tuple(source)
        for unused in range(1000):
            laws.point_segment_distance_sq(*owned)
        gc.collect()
        assert before_ref == sys.getrefcount(source)
        assert before_data == tuple(source)
        print('Projectile spatial fixed vectors:', vectors.finish(), 'outputs;', checked,
              'native admission, rejection and ownership passed')
        return checked
    finally:
        native_math._backend, native_math._attempted = old_backend, old_attempted
