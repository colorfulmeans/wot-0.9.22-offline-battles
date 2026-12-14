"""Cold spawn registries, continuous Bot tree sweeps and blocked responders.

The report supplies actor positions and the pinned catalog supplies geometry.
Native streaming/destruction are controlled contracts, not Windows acceptance.
"""
import contextlib
import math
import sys
import types
import unittest
from unittest import mock

import test_port_0922_battle_runtime as runtime_fixture
import test_port_0922_destructibles as destructible_fixture
import test_port_0922_server_bot_ai as server_fixture
from gui.mods.offline_lan_0922 import world_collision
from gui.mods.offline_lan_0922 import destructibles_sensor as sensor
from gui.mods.offline_lan_0922.ai.adapter import BotAdapter
import bot_descriptor_resolvers
from runtime_bundle_fixture import with_runtime
import native_host


def setUpModule():
    native_host.install_module()


class AirfieldSpawnTests(unittest.TestCase):
    def test_slow_uphill_progress_does_not_trigger_periodic_reverse(self):
        from gui.mods.offline_lan_0922.ai.driver import LocalDriver
        driver=LocalDriver();modes=[]
        for frame in range(200):
            position=(0.,0.,frame*.004)
            order=driver.drive(17,0,position,0.,.04,.1,(0.,0.,100.),[],lambda *a: True,
                               progress_target=(0.,0.,100.))
            modes.append(order['recovery_mode'])
        self.assertEqual({'drive'},set(modes))

    def test_short_clear_avoidance_step_aligns_before_forward_drive(self):
        from gui.mods.offline_lan_0922.ai.driver import LocalDriver
        driver=LocalDriver()
        with mock.patch.object(driver,'_choose_yaw',return_value=.78):
            state=driver._state(9,0,(0.,0.,0.));state['steering_reason']='avoid'
            order=driver.drive(9,0,(0.,0.,0.),0.,0.,.1,(3.,0.,3.),[],lambda *a: True)
        self.assertEqual('avoid',order['recovery_mode']);self.assertEqual(0.,order['throttle'])
        self.assertGreater(order['turn'],0)
    def setUp(self):
        self.cleanup = destructible_fixture.DestructiblesCompatibilityTests()
        self.cleanup.setUp()
        self.addCleanup(self.cleanup.tearDown)
        sensor.xrange = range

    @contextlib.contextmanager
    def tree_scene(self, streamed=True):
        vector = destructible_fixture._Vector
        scene = self.cleanup._tree_motion_fixture((vector(0, 0, 0),), streamed=streamed)
        manager, area, bigworld, math_module, tree_descriptor, authority, destroyed, calls = scene
        # The Bots drive a vehicle whose descriptor carries its #1513 physics
        # and a chassis turning at 38 degrees per second about its centre.
        tree_descriptor.physics = bot_descriptor_resolvers.physics()
        tree_descriptor.chassis = types.SimpleNamespace(
            rotationSpeed=math.radians(38.0), rotationIsAroundCenter=True)
        battle = with_runtime(runtime_fixture.BattleRuntime(), runtime_fixture._runtime())
        battle._worker_mode = True
        battle._config = {'map': '31_airfield'}
        battle._formation_pose = lambda team, slot: ((0., 0., -2.), 0.)
        battle._avatar = types.SimpleNamespace(spaceID=1)
        battle._destructibles = sensor
        battle._runtime.bigworld = bigworld
        battle._runtime.math = math_module
        states = [dict(id=i, x=0., y=0., z=-2., yaw=0., alive=True,
                       movement_dir=1, rotation_dir=0) for i in (8, 18, 25, 30)]
        battle._bots = types.SimpleNamespace(
            states={s['id']: s for s in states},
            _ordered_states=lambda: states,
            _descriptors={s['id']: tree_descriptor for s in states},
            _turn_speeds={}, motion_world_corridor_reusable=lambda *unused: True,
            _descriptor_pairs={})
        battle._records = {'bot:%d' % s['id']: dict(ready=True) for s in states}
        with mock.patch.dict(sys.modules, {'AreaDestructibles': area,
                'BigWorld': bigworld, 'Math': math_module}), \
                mock.patch.object(sensor, '_get_destr_authority', return_value=authority), \
                mock.patch.object(sensor, '_catalog_hull_contact', return_value=False), \
                mock.patch.object(sensor, '_catalog_motion_blocked',
                    return_value={'status': 'clear'}), \
                mock.patch.object(battle, '_report_local_tree_motion'), \
                mock.patch.object(sys, 'stdout', mock.Mock()):
            yield battle, tree_descriptor, manager, calls

    def test_spawn_warming_visits_both_teams_and_does_not_require_speed(self):
        with self.tree_scene() as (battle, unused_desc, unused_mgr, calls):
            with mock.patch.object(sensor, 'prewarm_tree_registry',
                                   return_value={'status': 'ready'}) as warm:
                for unused in range(2):
                    battle._prewarm_bot_destructible_registries(1.)
                self.assertEqual(4, warm.call_count)
            self.assertEqual([], calls)
            self.assertEqual(0, battle._bot_registry_cursor)

    def test_candidate_probe_never_fells_tree(self):
        # The tree-only scene has no native chassis descriptor. Supply its
        # collision seam explicitly: readonly probes must not reuse the
        # realised-action corridor receipt, and must never fell the tree.
        for status in ('clear', 'hard'):
            with self.subTest(status=status), self.tree_scene() as scene:
                battle, desc, unused_mgr, calls = scene
                with mock.patch.object(world_collision,
                        'check_horizontal_collision', return_value=status) as sweep:
                    self.assertEqual(status, battle._resolve_bot_motion(
                        8, (0., 0., -2.), 0., 20., desc, .2, 1., commit_enabled=False))
                sweep.assert_called_once()
                self.assertFalse(sweep.call_args.kwargs['commit_enabled'])
                self.assertEqual([], calls)

    def test_pending_registry_does_not_bypass_native_wall(self):
        with self.tree_scene(streamed=False) as (battle, desc, unused_mgr, calls):
            with mock.patch('gui.mods.offline_lan_0922.battle_runtime.'
                    'world_collision.check_horizontal_collision', return_value='hard'):
                # Bypass corridor reuse so the genuine world sweep owns verdict.
                battle._bots.motion_world_corridor_reusable = lambda *a: False
                self.assertEqual('hard', battle._resolve_bot_motion(
                    8, (0., 0., -2.), 0., 20., desc, .2, 1.))
            self.assertEqual([], calls)
            self.assertEqual({}, battle._bot_tree_contacts_pending)

    def test_deferred_tree_contact_does_not_cross_space_lifecycle(self):
        with self.tree_scene() as (battle, desc, unused_mgr, calls):
            with mock.patch.object(sensor, 'commit_tree_contacts',
                    return_value={'status': 'pending'}):
                battle._resolve_bot_motion(8, (0., 0., -2.), 0., 20., desc, .2, 1.)
            battle._avatar.spaceID = 2
            battle._retry_bot_tree_contacts(2.)
            self.assertEqual([], calls)
            self.assertEqual({}, battle._bot_tree_contacts_pending)

    def test_deferred_tree_contact_does_not_cross_round_with_reused_space(self):
        with self.tree_scene() as (battle, desc, unused_mgr, calls):
            battle._start_message={'round_id': 1}
            with mock.patch.object(sensor, 'commit_tree_contacts',
                    return_value={'status': 'pending'}):
                battle._resolve_bot_motion(8, (0., 0., -2.), 0., 20., desc, .2, 1.)
            battle._start_message={'round_id': 2}
            battle._retry_bot_tree_contacts(2.)
            self.assertEqual([], calls)
            self.assertEqual({}, battle._bot_tree_contacts_pending)

    def test_navigation_wait_is_bounded_but_escape_still_checks_walls(self):
        adapter = BotAdapter('31_airfield', 1,
                             navigation_target=lambda bot, pos, *unused: pos)
        state = dict(id=25, slot=9, team=2, position=(-295.6, 0., -176.9),
                     yaw=0., speed=0., dt=.1, neighbours=[], half_length=3.6,
                     half_width=1.8, collision_shape=bot_descriptor_resolvers.SHAPE,
                     pose_clear=lambda unused: True)
        state['navigation_recovery_allowed'] = True
        order = dict(combat_mode='route', move_position=(-318., 0., -134.),
                     throttle_override=None)
        commands = [adapter.decide_with_order(state, order, lambda *unused: True)
                    for unused in range(120)]
        self.assertTrue(all(c['recovery_mode'] == 'nav_wait' for c in commands[:35]))
        self.assertTrue(any(c['throttle'] != 0. or c['turn'] != 0.
                            for c in commands[35:70]))
        self.assertTrue(all(c['recovery_mode'] == 'nav_wait' for c in commands[85:]))
        for unused in range(30):
            command = adapter.decide_with_order(state, order, lambda *unused: False)
            self.assertEqual(0., command['throttle'])

    def test_bot_pivot_checks_real_static_wall_before_any_structure_breaks(self):
        runtime = runtime_fixture._runtime()
        battle = with_runtime(runtime_fixture.BattleRuntime(), runtime)
        battle._avatar = runtime.bigworld.avatar
        battle._bots = types.SimpleNamespace(states={25: {'alive': True}})
        battle._destructibles = types.SimpleNamespace(
            native_replacement_bsp_active=lambda: False,
            _vehicle_body_bbox=lambda unused: (
                (-1.7, -.4, -3.5), (1.7, 1.8, 3.2), None))
        battle._destructible_pose_sweep = mock.Mock(return_value={
            'status': 'clear', 'requires_commit': False})
        with mock.patch('gui.mods.offline_lan_0922.battle_runtime.'
                'world_collision.check_horizontal_collision',
                side_effect=('clear', 'hard')) as native:
            self.assertFalse(battle._resolve_bot_rotation(
                25, (-295.6, 0., -176.9), 0., .04,
                runtime_fixture._Descriptor(), .1, 1., 0.))
        self.assertEqual(2, native.call_count)
        self.assertTrue(
            battle._bots.states[25]['_rotation_contact_trace']['posed_body'])

    def test_blocked_base_responder_is_replaced_while_arrived_one_is_retained(self):
        planner = server_fixture.BotPlanner()
        route = server_fixture._route('field', [(0, -300, False), (0, 100, False)])
        manifest = [server_fixture._bot(i, 1, i-8, route, 'mediumTank') for i in (8, 9)]
        states = [server_fixture._state(8, 1, 0, -55),
                  server_fixture._state(9, 1, 0, -120)]
        defense = dict(bases={'1': [dict(id='1:0', x=0., y=0., z=0.)]},
                       states={'1': dict(invaders=1, time_left=90.)})
        def responders(now):
            orders = planner.build_orders(manifest, states, [], now, defense)['orders']
            return {o['id'] for o in orders if o['combat_mode']=='base_defense'}
        self.assertEqual({8}, responders(1.))
        self.assertEqual({8}, responders(2.))
        self.assertEqual({9}, responders(13.))
        states[1]['z'] = 0.
        self.assertEqual({9}, responders(14.))
        self.assertEqual({9}, responders(50.))


if __name__ == '__main__':
    unittest.main()
