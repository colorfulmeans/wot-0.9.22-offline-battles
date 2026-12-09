"""The current projectile manager's complete chord math through native.

Requires an actual CPython 2.7 host extension path passed by the existing
native driver conformance entrypoint. Results are compared with
tools/native_vectors/projectile_math.json, recorded from the reviewed build.
Does not prove embedded #1513 latency.
"""
from __future__ import print_function

import os
import random
import sys


def run(backend):
    from native_fixed_vectors import Vectors
    from gui.mods.offline_lan_0922 import native_math
    from gui.mods.offline_lan_0922 import projectile_runtime as runtime
    from gui.mods.offline_lan_0922 import projectile_manager
    previous_backend, previous_attempted = (
        native_math._backend, native_math._attempted)
    rng = random.Random(15131011)
    vectors = Vectors('projectile_math')
    checks = [0, 0]

    def admitted():
        return native_math.snapshot()['projectile_math']

    def compare_chord(vectors_in, scalars):
        before = admitted()
        actual = runtime.prepare_chord(*(vectors_in + scalars))
        assert admitted() == before + 1, ('native chord rejected', vectors_in, scalars)
        assert type(actual[3]) is bool
        vectors.check('chord', actual)
        checks[0] += 1

    def manager_trace():
        manager = projectile_manager.InFlightProjectiles(
            initial_time=0., maximum_substep=.035)
        for index in range(9):
            assert manager.launch('shot-%d' % index,
                (index * 3., 1., 0.), (70. + index * 17., index * 3., 7.),
                (0., -9.81, 0.), 0., 1.25, 20. + index * 24.,
                {'index': index})
        events = []
        terminals = []

        def chord(state, start, end, beginning, ending):
            events.append((state['key'], state['cursor_time'], start, end,
                           beginning, ending, state['distance']))
            if state['key'] == 'shot-7' and beginning >= .07:
                return {'reason': 'hit', 'fraction': .37}
            if state['key'] == 'shot-8' and beginning >= .04:
                return {'reason': 'hit', 'fraction': 0.}
            return None

        def terminal(state, record):
            terminals.append((state, record))

        for interval in (.04, .12, .20, .28, .44, .61, .87, 1.25):
            assert manager.advance(interval, chord, terminal, maximum_chords=18)
        assert manager.advance(1.25, chord, terminal)
        return events, terminals, manager.snapshot(), manager.last_advance_metrics()

    try:
        native_math._backend, native_math._attempted = backend, True
        for unused in range(800):
            vectors_in = tuple(tuple(rng.uniform(-400., 400.) for i in range(3))
                               for j in range(3))
            launch = rng.uniform(0., 500.)
            start = launch + rng.uniform(0., 15.)
            end = start + rng.choice((0., .001, .01, .05, .2))
            limit = rng.choice((0., 10., 400., rng.uniform(0., 15000.)))
            travelled = rng.choice((0., limit, max(0., limit - rng.uniform(0., 5.))))
            compare_chord(vectors_in, (launch, start, end, limit, travelled))
            # Retired moving-target draws keep the seeded chord inputs.
            [rng.uniform(-250., 250.) for unused in range(12)]
            rng.uniform(-.5, 1.5), rng.uniform(-.5, 1.5)

        # Direct native admission must not invoke a custom numeric converter.
        class Trap(object):
            def __float__(self):
                raise AssertionError('native called user conversion')
        assert backend.projectile_math(0,
            ((0., 0., 0.), (1., Trap(), 1.), (0., -9.81, 0.)),
            (0., 0., .05, 100., 0.)) is None
        assert backend.projectile_math(0,
            ((0., 0., 0.), (1., 1., 1.), (0., -9.81, 0.)),
            (0., 0., float('inf'), 100., 0.)) is None
        assert backend.projectile_math(9, (), ()) is None
        # A rejected chord raises; the projectile owner settles that shot.
        try:
            runtime.prepare_chord((0., 0., 0.), (1., 1., 1.), (0., -9.81, 0.),
                                  0., 0., float('inf'), 100., 0.)
        except native_math.NativeOperationError:
            pass
        else:
            raise AssertionError('rejected chord returned a result')

        vectors.check('manager trace', manager_trace())
        checks[1] += 1
        print('Projectile math fixed vectors:', vectors.finish(), 'outputs;', checks,
              '; native admitted; manager callback/ledger and rejection passed')
        return checks
    finally:
        native_math._backend, native_math._attempted = (
            previous_backend, previous_attempted)


if __name__ == '__main__':
    import imp
    if len(sys.argv) != 2:
        raise SystemExit('usage: check_native_projectile_math.py HOST_EXTENSION')
    sys.dont_write_bytecode = True
    sys.platform = 'linux'
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:0] = [os.path.join(root, 'tools'),
                   os.path.join(root, 'src/res/scripts/client')]
    import native_simulation_motion_fixture
    run(imp.load_dynamic('offline_math_batch_native', sys.argv[1]))
