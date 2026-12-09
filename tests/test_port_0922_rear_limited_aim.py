"""Rear threats must be reachable before a limited turret resumes tactics.

The hull-laying and traverse rules run natively; their named cases with real
native answers are in tools/native_aim_scenarios.py.
"""
import math
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/res/scripts/client'))
from gui.mods.offline_lan_0922.ai import driver
import test_port_0922_bot_runtime as harness
import bot_descriptor_resolvers
import native_fake
import native_host


def setUpModule():
    native_host.install_module()


def _update_until_seen(runtime, players, pair, dt=.05):
    """Update every ``dt`` until the native sight frontier answered ``pair``.

    The frontier answers a pair in a later frame than the one that asked;
    return the time of the update that carried the answer.
    """
    times = []

    def update(attempt):
        times.append(dt * (attempt + 1))
        runtime.update(dt, times[-1], players=players)
    native_host.until_seen(runtime.sight_owner, update, [pair])
    return times[-1]


class RearLimitedAimTests(unittest.TestCase):
    def aim(self, bearing, mode='withdraw', recovery='reverse_withdraw',
            limits=(-math.pi / 2, math.pi / 2), rear_turn=0, has_target=True):
        return driver.combat_hull_aim(
            0, bearing, limits[0], limits[1], -.2, -1, recovery,
            has_target, combat_mode=mode, movement_intent=True,
            rear_turn=rear_turn)

    def recorded(self):
        """Record each native aim decision; the extension answers it."""
        calls = []
        real = native_host.load().driver_aim

        def observed(values, flags):
            answer = real(0, values, flags)
            calls.append((values, flags, answer))
            return answer
        native_host.install(self).script_op('driver_aim', 0, observed)
        return calls

    def test_artillery_departure_keeps_travel_controls_against_rear_threat(self):
        for bearing in (2.9, -2.9):
            with self.subTest(bearing=bearing), \
                    mock.patch.object(driver.native_math, 'call', side_effect=AssertionError('rear laying admitted')):
                self.assertEqual((-.2, -1., False), self.aim(bearing, 'artillery_deploy', limits=(-.1, .1), rear_turn=1.))

    def test_physical_and_navigation_recovery_keep_control(self):
        # Every physical or navigation recovery reaches the native policy as
        # the held mode (1); the policy answer is returned unchanged.
        calls = self.recorded()
        recoveries = ('avoid', 'blocked', 'reverse_turn', 'pivot_recovery',
                      'forward_escape', 'short_forward_escape',
                      'short_reverse_escape', 'contact_escape', 'wreck_push',
                      'friendly_yield', 'nav_wait', 'physical_hold')
        for recovery in recoveries:
            result = self.aim(2.9, recovery=recovery)
            answer = calls[-1][2]
            self.assertEqual((answer[0], answer[1], bool(answer[2])), result)
        self.assertEqual([1] * len(recoveries), [call[1][0] for call in calls])
        self.aim(2.9, recovery='reverse_withdraw')
        self.aim(2.9, recovery='drive')
        self.assertEqual([2, 0], [call[1][0] for call in calls[-2:]])

    def test_lost_target_does_not_turn_toward_last_known_enemy(self):
        calls = self.recorded()
        self.aim(2.9, has_target=False)
        values, flags, unused_answer = calls[-1]
        # Withdrawal mode 2, no target, no engagement, moving, no laying.
        self.assertEqual((2, 0, 0, 1, 0, 1), flags)
        self.assertEqual((0, 2.9, -math.pi / 2, math.pi / 2, -.2, -1, 0), values)

    def test_rejected_aim_decision_is_absent_but_cooldown_still_answers(self):
        backend = native_fake.install(self)
        backend.script_op('driver_aim', 0, lambda *unused: None)
        self.assertIsNone(self.aim(2.9))
        # The tactical cooldown still answers without the native policy.
        self.assertEqual((.2, 1., False), driver.combat_hull_aim(
            0., 2.9, -.1, .1, .2, 1., 'drive', True, combat_mode='withdraw',
            movement_intent=True, allow_rear_start=False))

    def test_rejected_traverse_target_and_barrel_ray_are_absent(self):
        backend = native_fake.install(self)
        backend.script_op('driver_aim', 1, lambda *unused: None)
        backend.script_op('driver_aim', 3, lambda *unused: None)
        self.assertIsNone(driver.limited_traverse_target(2.9, -.1, .1, 1.))
        self.assertIsNone(driver.barrel_direction(.2, -.05))


class RearTraverseRuntimeTests(unittest.TestCase):
    def test_existing_hold_acquires_movement_budget_before_replacing_order(self):
        state=self.state
        state.update(x=0.,y=0.,z=0.)
        targets={2:dict(id=2,alive=True,position=(0.,0.,-20.)),
                 3:dict(id=3,alive=True,position=(0.,0.,-20.))}
        for now,target_id in ((1.,2),(4.,3),(7.,2),(9.1,3)):
            state['_rear_aim_episode']=dict(identity=('bot',target_id),
                target_id=target_id,start=now-.1,fire_seq=state.get('fire_seq',0))
            order=dict(combat_mode='magazine_reload_retreat',target_id=target_id,
                       move_position=(0.,0.,20.))
            result=self.runtime._rear_laying_order(state,order,targets,now)
            self.assertEqual(1.,state['_rear_motion_lease']['start'])
            if now<9.:
                self.assertEqual('engage',result['combat_mode'])
            else:
                self.assertIs(order,result)
                self.assertTrue(state['_rear_motion_blocked'])
        state['z']=20.
        self.runtime._rear_laying_order(state,order,targets,9.2)
        self.assertNotIn('_rear_motion_lease',state)
        self.assertFalse(state['_rear_motion_blocked'])

    def test_switching_rear_enemies_cannot_renew_stationary_movement_budget(self):
        state=self.state
        state['_rear_motion_lease']=dict(start=0.,origin=(0.,0.,0.))
        targets={2:dict(alive=True),3:dict(alive=True)}
        for now,target_id in ((1.,2),(4.,3),(7.,2),(9.,3)):
            state['_rear_aim_episode']=dict(identity=('human',target_id),
                target_id=target_id,start=now-.1,fire_seq=state.get('fire_seq',0))
            order=dict(combat_mode='withdraw',target_id=target_id,
                       move_position=(0.,0.,20.))
            result=self.runtime._rear_laying_order(state,order,targets,now)
            self.assertEqual(0.,state['_rear_motion_lease']['start'])
            if now<8.:
                self.assertEqual('engage',result['combat_mode'])
            else:
                self.assertEqual('withdraw',result['combat_mode'])
                self.assertTrue(state['_rear_motion_blocked'])
                self.assertNotIn('_rear_aim_episode',state)
                control=driver.combat_hull_aim(0.,2.9,-.1,.1,.2,1.,'drive',True,
                    combat_mode='withdraw',movement_intent=True,
                    allow_rear_start=not state['_rear_motion_blocked'])
                self.assertEqual((.2,1.,False),control)

    def test_real_travel_arrival_and_cooldown_release_rear_motion_budget(self):
        for action in ('travel','arrival','cooldown'):
            state=dict(self.state)
            state.pop('_rear_aim_episode',None)
            state['_rear_motion_lease']=dict(start=0.,origin=(0.,0.,0.))
            if action=='travel':state['z']=20.
            if action=='cooldown':state['_rear_motion_lease']['retry_until']=8.
            goal=(state['x'],state['y'],state['z']) if action=='arrival' else (0.,0.,50.)
            # Arrival needs the admitted movement goal, not a temporary
            # engage/current-position order substituted during the attempt.
            state['_rear_motion_lease']['goal']=goal
            order=dict(combat_mode='withdraw',target_id=2,move_position=goal)
            self.runtime._rear_laying_order(state,order,{2:dict(alive=True)},9.)
            self.assertNotIn('_rear_motion_lease',state)
            self.assertFalse(state['_rear_motion_blocked'])

    def test_world_refused_t95_laying_yields_in_next_real_update(self):
        descriptor = harness._combat_descriptor(
            turret_yaw_limits=(-math.radians(10), math.radians(11)), turret_speed=1.)
        runtime = native_host.bot_runtime(self, self.fixture.module.BotRuntime,
            1, **bot_descriptor_resolvers.resolvers(lambda unused: descriptor),
            direction_probe=lambda *unused: dict(clear=True, slope=0.),
            ground_probe=lambda *unused: 0., physics_ground_probe=lambda *unused: 0.,
            rotation_resolver=lambda *unused: False,
            spawn_resolver=lambda *unused: ((0., 0., 0.), 0.),
            firing_lane_probe=lambda *unused: True,
            baked_graph=harness._flat_open_graph())
        runtime.battle_start(self.fixture.start)
        # Within 50 m the native control sees the target in the first frame
        # without a sight ray, so the first decision already lays the hull.
        point = (4.5, 0., -45.)
        runtime._apply_orders(dict(bot_order_revision=1, bot_orders=[dict(
            id=11, team=2, combat_mode='advance', target_kind='human', target_id=2,
            move_position=(50., 0., 20.), aim_position=point, face_position=point,
            fire_range=500., fire_allowed=True, throttle_override=None)]))
        player = harness._admit_player(dict(id=2, team=1, alive=True, x=4.5, y=0., z=-45.))
        runtime.update(.05, .05, players=[player])
        state = runtime.states[11]
        self.assertIn('_rear_aim_episode', state)
        self.assertTrue(state['_blocked_rotations'])
        runtime.update(.05, .1, players=[player])
        self.assertNotIn('_rear_aim_episode', state)
        self.assertGreater(state['_rear_aim_retry'][1], .1)
        self.assertEqual(0, state['fire_seq'])

    def test_native_world_refusal_releases_rear_hold_and_keeps_retry_cooldown(self):
        state = self.state
        state.update(fire_seq=0, _rear_aim_episode=dict(
            target_id=2, identity=('human', 2), fire_seq=0, start=0.),
            _blocked_rotations={1: ((0., 0., 0.), 0., .001, 4.)})
        order = dict(target_id=2, combat_mode='advance', move_position=(100., 0., 0.))
        target = dict(id=2, alive=True, position=(0., 0., -100.))
        self.assertIs(order, self.runtime._rear_laying_order(state, order, {2: target}, 2.))
        self.assertNotIn('_rear_aim_episode', state)
        self.assertNotIn('_rear_hull_aim', state)
        self.assertGreater(state['_rear_aim_retry'][1], 2.)

    def setUp(self):
        self.fixture = harness.BotRuntimeTests()
        self.fixture.setUp()
        self.runtime = self.fixture.runtime
        self.runtime.battle_start(self.fixture.start)
        self.descriptor = bot_descriptor_resolvers.fitted(harness._combat_descriptor(
            turret_yaw_limits=(-math.pi / 2, math.pi / 2), turret_speed=1.))
        self.runtime._descriptors[11] = self.descriptor
        self.runtime._gun_yaw_limits[11] = (-math.pi / 2, math.pi / 2, True)
        self.state = self.runtime.states[11]
        self.state.update(x=0., y=0., z=0., yaw=0., pitch=0., roll=0.,
                          turret_yaw=math.pi / 2, aim_yaw=math.pi / 2,
                          gun_pitch=0., _rear_hull_aim=(('human', 2), 1.))
        # Place the native aim at the +90 degree stop, as installation does.
        self.runtime._native_simulation.weapons.actors[11].command(
            23, (math.pi / 2, 0., 0., 0))

    def tearDown(self):
        self.fixture.tearDown()

    def aim(self, target_id=2):
        """One native aim tick toward a rear target; return the aim inputs."""
        bearing = -math.pi + .001
        target = dict(id=target_id, network_id=target_id, kind='human', alive=True,
                      position=(math.sin(bearing) * 100., 0., math.cos(bearing) * 100.))
        command = {'_ballistic_solution': dict(
            aim_position=target['position'], yaw=bearing, pitch=0., flight_time=1.)}
        weapons = self.runtime._native_simulation.weapons
        inputs = []
        aim_input = weapons.aim_input

        def observed(*args):
            inputs.append(args)
            return aim_input(*args)
        weapons.aim_input = observed
        try:
            self.runtime._update_gun_aim(self.state, command, target, .1, {})
        finally:
            del weapons.aim_input
        return inputs

    def test_native_slew_receives_same_stop_but_exact_alignment_stays_denied(self):
        inputs = self.aim()
        # The rear target selects the +90 degree stop; the turret holds there.
        self.assertEqual(math.pi / 2, inputs[-1][0])
        self.assertAlmostEqual(math.pi / 2, self.state['turret_yaw'])
        self.assertFalse(self.state['gun_aligned'])
        self.assertLess(self.state['_diagnostic_aim_intent']['turret_yaw'], -3.)

    def test_changed_target_does_not_inherit_previous_traverse_side(self):
        self.aim(target_id=3)
        self.assertLess(self.state['turret_yaw'], math.pi / 2)

    def test_rejected_traverse_target_holds_turret_and_denies_fire(self):
        # The rear-turn target asks the native traverse target, which rejects.
        backend = native_host.install(self)
        backend.script_op('driver_aim', 1, lambda *unused: None)
        self.state['gun_aligned'] = True
        inputs = self.aim()
        self.assertEqual(math.pi / 2, inputs[-1][0])
        self.assertEqual(math.pi / 2, self.state['turret_yaw'])
        self.assertFalse(self.state['gun_aligned'])

    def test_rejected_barrel_ray_is_an_unavailable_shot_direction(self):
        backend = native_host.install(self)
        backend.script_op('driver_aim', 3, lambda *unused: None)
        self.assertIsNone(self.fixture.module.BotRuntime._exact_shot_direction(
            self.state, self.descriptor))
        self.assertIsNone(self.runtime._exact_shot_origin(
            self.state, self.descriptor))

    def test_runtime_brakes_reverse_for_rear_target_and_clears_lock_on_loss(self):
        runtime = native_host.bot_runtime(self, self.fixture.module.BotRuntime,
            1, **bot_descriptor_resolvers.resolvers(lambda unused: self.descriptor),
            direction_probe=lambda *unused: dict(clear=True, slope=0.),
            ground_probe=lambda *unused: 0., physics_ground_probe=lambda *unused: 0.,
            spawn_resolver=lambda *unused: ((0., 0., 0.), 0.),
            firing_lane_probe=lambda *unused: True,
            baked_graph=harness._flat_open_graph())
        runtime.battle_start(self.fixture.start)
        order = dict(id=11, team=2, combat_mode='magazine_reload_retreat',
                     target_kind='human', target_id=2, move_position=(0., 0., -20.),
                     aim_position=(.1, 0., -100.), face_position=(.1, 0., -100.),
                     fire_range=500., fire_allowed=True, throttle_override=None)
        runtime._apply_orders(dict(bot_order_revision=1, bot_orders=[order]))
        player = harness._admit_player(dict(
            id=2, team=1, alive=True, x=.1, y=0., z=-100.))
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            now = _update_until_seen(runtime, [player], (11, 2))
        state = runtime.states[11]
        self.assertTrue(state['hull_aiming'])
        self.assertGreater(state['yaw'], 0.)
        self.assertEqual(0, state['movement_dir'])
        self.assertEqual(('human', 2), state['_rear_hull_aim'][0])
        self.assertEqual(0, state['fire_seq'])
        order.update(target_kind=None, target_id=None, fire_allowed=False)
        runtime._apply_orders(dict(bot_order_revision=2, bot_orders=[order]))
        with contextlib.redirect_stdout(io.StringIO()):
            runtime.update(.05, now + .45, players=[])
        self.assertNotIn('_rear_hull_aim', state)

    def test_rejected_aim_decision_stops_the_drive_and_denies_fire(self):
        import contextlib
        import io
        observed = {}
        for rejected in (False, True):
            backend = native_host.install(self)
            if rejected:
                backend.script_op('driver_aim', 0, lambda *unused: None)
            runtime = native_host.bot_runtime(self, self.fixture.module.BotRuntime,
                1, **bot_descriptor_resolvers.resolvers(lambda unused: self.descriptor),
                direction_probe=lambda *unused: dict(clear=True, slope=0.),
                ground_probe=lambda *unused: 0., physics_ground_probe=lambda *unused: 0.,
                spawn_resolver=lambda *unused: ((0., 0., 0.), 0.),
                firing_lane_probe=lambda *unused: True,
                baked_graph=harness._flat_open_graph())
            runtime.battle_start(self.fixture.start)
            order = dict(id=11, team=2, combat_mode='magazine_reload_retreat',
                         target_kind='human', target_id=2, move_position=(0., 0., -20.),
                         aim_position=(.1, 0., -100.), face_position=(.1, 0., -100.),
                         fire_allowed=True, fire_range=500., throttle_override=None)
            runtime._apply_orders(dict(bot_order_revision=1, bot_orders=[order]))
            player = harness._admit_player(dict(
                id=2, team=1, alive=True, x=.1, y=0., z=-100.))
            # The traffic guard receives the controls the aim decision left.
            inputs = []
            safe_controls = runtime._traffic_coordinator.safe_controls

            def capture(body, command, *rest):
                inputs.append(dict(command))
                return safe_controls(body, command, *rest)
            runtime._traffic_coordinator.safe_controls = capture
            with contextlib.redirect_stdout(io.StringIO()):
                _update_until_seen(runtime, [player], (11, 2))
            observed[rejected] = inputs[-1], runtime.states[11]
        controls, state = observed[False]
        self.assertTrue(controls['fire_allowed'])
        self.assertTrue(state['hull_aiming'])
        controls, state = observed[True]
        self.assertFalse(controls['fire_allowed'])
        self.assertEqual(0.0, controls['throttle'])
        self.assertFalse(state['hull_aiming'])
        self.assertNotIn('_rear_hull_aim', state)

    def test_artillery_departure_releases_old_episode_without_restarting_hold(self):
        target = dict(id=2, kind='human', position=(0., 0., -100.), alive=True)
        state = self.state
        state.update(fire_seq=0, _rear_hull_aim=(('human', 2), 1.),
            _rear_aim_episode=dict(target_id=2, identity=('human', 2), fire_seq=0, start=0.))
        order = dict(target_id=2, combat_mode='artillery_deploy', move_position=(100., 0., 0.), fire_allowed=True)
        result = self.runtime._rear_laying_order(state, order, {2: target}, 2.)
        self.assertIs(order, result)
        self.assertNotIn('_rear_aim_episode', state)
        self.assertNotIn('_rear_hull_aim', state)
        for frame in range(10):
            self.assertIs(order, self.runtime._rear_laying_order(state, order, {2: target}, 2.+frame*.1))
            self.assertEqual((-.2, 1., False), driver.combat_hull_aim(
                0., 2.9, -.1, .1, -.2, 1., 'drive', True,
                combat_mode='artillery_deploy', movement_intent=True))

    def test_rear_episode_holds_route_until_shot_or_absolute_deadline(self):
        state = self.state
        target = dict(id=2, kind='human', position=(0., 0., -100.), alive=True)
        order = dict(target_id=2, combat_mode='advance', move_position=(100., 0., 0.),
                     fire_allowed=True)
        for end in ('fired', 'timeout', 'changed', 'parking'):
            with self.subTest(end=end):
                state.update(fire_seq=0, _rear_hull_aim=(('human', 2), 1.),
                    _rear_aim_episode=dict(target_id=2, identity=('human', 2),
                                           fire_seq=0, start=0.))
                held = self.runtime._rear_laying_order(state, order, {2: target}, 2.)
                self.assertEqual('engage', held['combat_mode'])
                self.assertEqual((0., 0., 0.), held['move_position'])
                self.assertEqual((100., 0., 0.), order['move_position'])
                ending = dict(order)
                if end == 'fired': state['fire_seq'] = 1
                if end == 'changed': ending['target_id'] = 3
                if end == 'parking': ending['parking_phase'] = 'waiting'
                self.assertEqual(ending, self.runtime._rear_laying_order(
                    state, ending, {2: target}, 8. if end == 'timeout' else 3.))
                self.assertNotIn('_rear_aim_episode', state)
                self.assertNotIn('_rear_hull_aim', state)

    def test_parking_approach_keeps_steering_after_releasing_rear_episode(self):
        descriptor = harness._combat_descriptor(
            turret_yaw_limits=(-math.radians(12), math.radians(12)), turret_speed=1.)
        runtime = native_host.bot_runtime(self, self.fixture.module.BotRuntime,
            1, **bot_descriptor_resolvers.resolvers(lambda unused: descriptor),
            direction_probe=lambda *unused: dict(clear=True, slope=0.),
            ground_probe=lambda *unused: 0., physics_ground_probe=lambda *unused: 0.,
            spawn_resolver=lambda *unused: ((0., 0., 0.), -.5735985158321341),
            firing_lane_probe=lambda *unused: True,
            baked_graph=harness._flat_open_graph())
        runtime.battle_start(self.fixture.start)
        bearing = -.5735985158321341 + math.pi / 2 + .001
        point = (math.sin(bearing)*100., 0., math.cos(bearing)*100.)
        runtime.states[11].update(_rear_hull_aim=(('human', 2), 1.),
            _rear_aim_episode=dict(target_id=1000002, identity=('human', 2),
                                   fire_seq=0, start=0.))
        runtime._apply_orders(dict(bot_order_revision=1, bot_orders=[dict(
            id=11, team=2, combat_mode='parking_approach', parking_phase='approach',
            parking_slot=0, target_kind='human', target_id=2,
            move_position=(-22., 0., -1.3), aim_position=point, face_position=point,
            arrival_radius=1., fire_range=500., fire_allowed=True,
            throttle_override=None)]))
        player = harness._admit_player(dict(
            id=2, team=1, alive=True, x=point[0], y=0., z=point[2]))
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            for frame in range(1, 9):
                runtime.update(.05, frame*.05, players=[player])
                self.assertNotIn('_rear_aim_episode', runtime.states[11])
                self.assertNotIn('_rear_hull_aim', runtime.states[11])
                self.assertFalse(runtime.states[11]['hull_aiming'])
        self.assertLess(runtime.states[11]['yaw'], -.5735985158321341)
        self.assertEqual(0, runtime.states[11]['fire_seq'])

    def test_reported_183_real_adapter_completes_aim_without_false_route_recovery(self):
        descriptor = harness._combat_descriptor(
            turret_yaw_limits=(-math.pi/4, math.pi/4), turret_speed=1.)
        runtime = native_host.bot_runtime(self, self.fixture.module.BotRuntime,
            1, **bot_descriptor_resolvers.resolvers(lambda unused: descriptor),
            direction_probe=lambda *unused: dict(clear=True, slope=0.),
            ground_probe=lambda *unused: 0., physics_ground_probe=lambda *unused: 0.,
            spawn_resolver=lambda *unused: ((0., 0., 0.), math.radians(84.9)),
            firing_lane_probe=lambda *unused: True,
            baked_graph=harness._flat_open_graph())
        runtime.battle_start(self.fixture.start)
        bearing = math.radians(176.3)
        point = (math.sin(bearing)*100., 0., math.cos(bearing)*100.)
        runtime._apply_orders(dict(bot_order_revision=1, bot_orders=[dict(
            id=11, team=2, combat_mode='advance', target_kind='human', target_id=2,
            move_position=(50., 0., 20.), aim_position=point, face_position=point,
            fire_range=500., fire_allowed=True, throttle_override=None)]))
        player = harness._admit_player(dict(
            id=2, team=1, alive=True, x=point[0], y=0., z=point[2]))
        import contextlib
        import io
        aligned = False
        with contextlib.redirect_stdout(io.StringIO()):
            for frame in range(1, 121):
                runtime.update(.05, frame*.05, players=[player])
                aligned = aligned or runtime.states[11]['gun_aligned']
                if runtime.states[11]['fire_seq']:
                    break
        self.assertTrue(aligned)
        self.assertGreater(runtime.states[11]['fire_seq'], 0)
        self.assertEqual(0, runtime.adapter.driver.states[11]['recovery_count'])


if __name__ == '__main__':
    unittest.main()
