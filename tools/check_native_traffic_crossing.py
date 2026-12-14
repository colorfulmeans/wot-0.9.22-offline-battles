"""Current 0.10.0 pair-crossing and peer-roster C++ conformance.

Run against the actual CPython 2.7 extension from check_native_driver_geometry.
Results are compared with tools/native_vectors/traffic_crossing.json,
recorded from the reviewed native build, including mutable inputs, pair
priority, roster ownership and the rejection rule.
"""
from __future__ import print_function

import math
import random


def run(backend):
    from native_fixed_vectors import Vectors
    from gui.mods.offline_lan_0922 import native_math
    from gui.mods.offline_lan_0922.ai import traffic
    old_backend, old_attempted = native_math._backend, native_math._attempted
    native_math._backend, native_math._attempted = backend, True
    rng = random.Random(16110922)
    vectors = Vectors('traffic_crossing')
    counts = dict(begin=0, cleared=0, separation=0, roster=0)

    def sample(actor):
        width, length = rng.uniform(.9, 2.8), rng.uniform(2., 6.)
        row = dict(id=actor, team=rng.choice((None,1,2)), alive=rng.choice((True,True,False)),
                   position=(rng.uniform(-20.,20.),rng.uniform(-4.,4.),rng.uniform(-20.,20.)),
                   yaw=rng.uniform(-math.pi,math.pi),
                   pitch=rng.uniform(-.7,.7),roll=rng.uniform(-.5,.5),
                   velocity=(rng.uniform(-10.,10.),0.,rng.uniform(-10.,10.)),
                   half_width=width,half_length=length)
        if rng.randrange(5):
            row['shape'] = (width,length,-.8,2.)
        if rng.randrange(6) == 0:
            row['position'] = (row['position'][0],None,row['position'][2])
        return row

    def admitted():
        return native_math.snapshot()['driver_geometry']

    def used(before, label):
        assert admitted() == before + 1, ('native rejected', label)

    try:
        for case in range(1100):
            first, second = sample(1), sample(2)
            if case % 11 == 0:
                first.update(position=(0.,0.,0.),yaw=0.,velocity=(0.,0.,5.))
                second.update(position=(rng.uniform(-3.,3.),0.,rng.uniform(4.,15.)),
                              yaw=math.pi,velocity=(0.,0.,-5.))
            if case % 7 == 0:
                first.update(position=(0.,0.,0.),yaw=0.,velocity=(0.,0.,5.))
                second.update(position=(rng.uniform(-3.,3.),0.,rng.uniform(2.,9.)),
                              yaw=math.pi*.5,velocity=(5.,0.,0.))
            coordinator = traffic.TrafficCoordinator()
            now = rng.uniform(0.,100.)
            if case % 3 == 0:
                coordinator._held[first['id']] = now - rng.uniform(0.,2.)
            if case % 4 == 0:
                coordinator._held[second['id']] = now - rng.uniform(0.,2.)
            before = admitted()
            lease = coordinator._begin(first,second,now)
            used(before,'begin')
            vectors.check('begin', lease)
            counts['begin'] += 1
            if lease:
                before = admitted()
                cleared = traffic.TrafficCoordinator._cleared(lease,first,second)
                used(before,'cleared')
                assert type(cleared) is bool
                vectors.check('cleared', cleared)
                counts['cleared'] += 1
            before = admitted()
            vectors.check('separation', traffic._separation(first,second))
            used(before,'separation')
            counts['separation'] += 1
            # All supported calls reread mutable positions, yaw and dimensions.
            second['yaw'] += .07
            second['position'] = (second['position'][0]+.03,
                                  second['position'][1],second['position'][2]-.02)
            before = admitted()
            vectors.check('mutable separation', traffic._separation(first,second))
            used(before,'mutable separation')
            counts['separation'] += 1
            if case < 500:
                neighbours = [sample(i+3) for i in range(29)]
                if case % 10 == 0: neighbours[3]['id'] = neighbours[2]['id']
                before = admitted()
                roster = traffic._adjust_roster(first,neighbours)
                used(before,'adjust roster')
                # Record which borrowed row owns each id (the last duplicate).
                owners = []
                for key in sorted(roster):
                    rows = [index for index, row in enumerate(neighbours)
                            if row is roster[key]]
                    assert rows, ('roster copied a row', case)
                    owners.append((key, rows[0]))
                vectors.check('roster', owners)
                counts['roster'] += 1

        # Runtime modifications to timing laws cannot be concealed in native defaults.
        first = dict(id=1,position=(0.,0.,0.),yaw=0.,velocity=(0.,0.,5.),
                     shape=(1.6,3.5,-.8,2.))
        second = dict(first,id=2,position=(0.,0.,5.),yaw=math.pi,
                      velocity=(0.,0.,-5.))
        previous = (traffic.PREDICTION_SECONDS,traffic.YIELD_SECONDS,
                    traffic.HEAD_ON_OFFSET,traffic._EPSILON)
        try:
            for prediction in (.1,1.,2.):
                for yield_seconds in (.1,1.5,3.):
                    traffic.PREDICTION_SECONDS = prediction
                    traffic.YIELD_SECONDS = yield_seconds
                    traffic.HEAD_ON_OFFSET = .37
                    traffic._EPSILON = 1.e-8
                    coordinator = traffic.TrafficCoordinator()
                    before = admitted()
                    vectors.check('mutable tuning', coordinator._begin(first,second,8.))
                    used(before,'mutable tuning')
                    counts['begin'] += 1
        finally:
            (traffic.PREDICTION_SECONDS,traffic.YIELD_SECONDS,
             traffic.HEAD_ON_OFFSET,traffic._EPSILON) = previous

        # Never call Python conversion/equality/iteration inside native code.
        class Trap(dict):
            def get(self,*args):
                raise AssertionError('native called custom mapping')
        class FloatTrap(float):
            pass
        assert backend.driver_geometry(5,(first,Trap(second)),(0,0),
                                       (1.,1.,1.5,.42,1.e-9)) is None
        assert backend.driver_geometry(5,(dict(first,yaw=FloatTrap(0.)),second),
                                       (0,0),(1.,1.,1.5,.42,1.e-9)) is None
        assert backend.driver_geometry(7,(first,Trap(second)),(),()) is None
        assert backend.driver_geometry(8,first,[Trap(second)],()) is None

        # A rejected pair or roster creates no lease and holds the actor.
        coordinator = traffic.TrafficCoordinator()
        assert coordinator._begin(first,Trap(second),8.) is None
        assert traffic._separation(first,Trap(second)) is None
        assert traffic._adjust_roster(first,[Trap(second)]) is None
        command = dict(throttle=1.,turn=.3,movement_intent=True,
                       combat_mode='route',recovery_mode='drive')
        held = coordinator.adjust(1,first,command,[Trap(second)],8.,lambda yaw: True)
        assert (held['throttle'],held['turn'],held['brake'],held['traffic_mode']) == \
            (0.,0.,True,'native_rejected')
        assert not coordinator._pairs
        print('Traffic crossing fixed vectors:',vectors.finish(),'outputs;',counts)
        from native_traffic_scenarios import run as run_scenarios
        run_scenarios(backend)
        return counts
    finally:
        native_math._backend, native_math._attempted = old_backend, old_attempted
