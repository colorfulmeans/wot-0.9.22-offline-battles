"""Recovery keeps physical exit proofs without cumulative travel quotas."""
import unittest
from unittest import mock
from gui.mods.offline_lan_0922.ai.adapter import BotAdapter
import bot_descriptor_resolvers
import native_host


def setUpModule():
    native_host.install_module()


class RecoveryReturnBudgetTests(unittest.TestCase):
    def test_sti_centimetre_push_does_not_revoke_a_proved_reverse_exit(self):
        adapter = BotAdapter('34_redshire', 1)
        state = dict(id=17, slot=1, team=1, yaw=0., half_length=3.28, dt=.1,
                     speed=0., neighbours=[], half_width=1.7,
                     collision_shape=bot_descriptor_resolvers.SHAPE)
        strategic = dict(combat_mode='route', move_position=(0.,0.,-20.))
        for cycle in range(4):
            for z in (0., .0798, .21955, .1404, -1., -2.):
                state['position'] = (0.,0.,z)
                with mock.patch.object(adapter.driver, 'drive', return_value=dict(
                        throttle=-1., turn=0., target_yaw=0., recovery_mode='reverse_turn')):
                    command = adapter._drive_order_controls(17,state,state['position'],
                                                           strategic,lambda *a: True)
                self.assertEqual(-1.,command['throttle'], (cycle,z))
                self.assertNotIn('backtrack_budget',command)
                self.assertNotIn('navigation_replan',command)

    def test_short_exit_still_uses_real_collision_proofs(self):
        adapter=BotAdapter('34_redshire',1)
        memory=adapter.driver._state(17,0,(0.,0.,0.))
        blocked=adapter.driver._short_escape(memory,(0.,0.,0.),0.,0.,.1,0.,0.,[],
                                             lambda *a:False,3.28,1.61)
        self.assertIsNone(blocked)
        admitted=adapter.driver._short_escape(memory,(0.,0.,0.),0.,0.,.1,0.,0.,[],
            lambda heading,*a: __import__('math').cos(heading)<-.5,3.28,1.61)
        self.assertIsNotNone(admitted)
        self.assertLess(admitted['throttle'],0.)


class RecoveryPocketLogTests(unittest.TestCase):
    def test_diagnostic_summary_is_bounded_and_basic_mode_does_not_sample(self):
        import test_port_0922_bot_runtime as fixture
        harness = fixture.BotRuntimeTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        runtime = harness.runtime
        runtime.navigator = fixture._installed_navigator(harness.module)
        runtime.adapter = fixture._installed_adapter(runtime)
        state = dict(id=7, name='Recovery test', vehicle='ussr:R81_IS8', team=2,
            x=0., y=0., z=0., yaw=1., speed=2.,
            _execution_window={'actions': [{'outcome': {
                'at': 29., 'yaw': 0.5, 'final': [0., 0., 1.],
                'unbounded_history': list(range(10000))}}]})
        command = dict(movement_intent=True, recovery_mode='reverse_turn',
                       throttle=-1., turn=1., forward_blocked_by=19,
                       planning_receipt=dict(id=[1,7,3,10.],sampled_at=10.),
                       partial_pivot_search=dict(reason='all_arcs_refused', candidates=[]))
        runtime._server_orders[7] = dict(travel_task=dict(kind='defense',index=2,route_id='old'))
        from gui.mods.offline_lan_0922 import native_input_diagnostics as logs
        with mock.patch.object(harness.module, 'detailed_enabled', return_value=False), \
                mock.patch.object(logs, 'write_json_record') as writer:
            runtime._log_recovery_pocket(state, command, {}, 0.)
            self.assertNotIn('_recovery_pocket_log', state)
            writer.assert_not_called()
        with mock.patch.object(harness.module, 'detailed_enabled', return_value=True), \
                mock.patch.object(logs, 'write_json_record') as writer:
            for now in (0., 14., 15., 16., 29., 30.):
                runtime._log_recovery_pocket(state, command, dict(water=False), now, [0., 0.])
            self.assertEqual(2, writer.call_count)
            self.assertEqual('BOT RECOVERY POCKET', writer.call_args.args[0])
            self.assertEqual(30., writer.call_args.args[1]['age'])
            row = writer.call_args.args[1]
            self.assertEqual([-1., 1.], row['requested_controls'])
            self.assertEqual([0., 0.], row['applied_controls'])
            self.assertEqual([19, None], row['blockers'])
            self.assertEqual(0.5, row['last_execution']['yaw'])
            self.assertEqual(1., row['last_execution_age'])
            self.assertEqual('authority_time', row['last_execution_clock'])
            self.assertEqual(('Recovery test','ussr:R81_IS8',2),(row['name'],row['vehicle'],row['team']))
            self.assertEqual(dict(kind='defense',index=2,route_id='old'),row['travel_task'])
            self.assertNotIn('unbounded_history', row['last_execution'])
            self.assertEqual([1,7,3,10.], row['decision_id'])
            self.assertEqual(10., row['decision_sampled_at'])
            self.assertEqual('all_arcs_refused', row['partial_pivot_search']['reason'])
            self.assertEqual('driver_elapsed_seconds', row['short_escape_observation']['clock_basis'])

    def test_basic_feedback_skips_diagnostic_copy_but_preserves_replan(self):
        import test_port_0922_bot_combat_manoeuvre as fixture
        harness = fixture.LocalActionFeedbackTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        runtime = harness.runtime
        module = __import__(runtime.__class__.__module__, fromlist=['detailed_enabled'])

        class NoDiagnosticCopy(dict):
            def keys(self):
                raise AssertionError('basic entry copied diagnostic collision history')

        proof = dict(kind='local_sweep', yaw=0., native_sweep=dict(
            clear=False, proved=True, status='hard', source='authoritative_body_sweep'))
        command = dict(move_position=(0.,0.,20.), movement_intent=True,
                       recovery_mode='blocked')
        state = dict(id=7, yaw=0., _rotation_contact_trace=NoDiagnosticCopy(x=1),
                     _translation_motion_receipt=NoDiagnosticCopy(x=1))
        runtime.navigator.report_blocked_local_action = mock.Mock(return_value=True)
        with mock.patch.object(module, 'detailed_enabled', return_value=False):
            self.assertTrue(runtime._report_blocked_planner((0.,0.,0.), command,
                {}, state, 10., [proof]))
        runtime.navigator.report_blocked_local_action.assert_called_once()
        self.assertNotIn('_planner_blocked_handoff', state)

