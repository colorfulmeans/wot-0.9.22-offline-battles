"""A rejected native pose or observation batch leaves that actor or batch out."""
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/res/scripts/client'))
from gui.mods.offline_lan_0922 import native_control_core as control
import native_fake
import native_host

# The extension's pose row of a state at (1, 2, 3).
POSE = ((1.0, 2.0, 3.0), (1.0, 2.0, 3.0) + (0.0,) * 10, 527)


class _ControlStore(object):
    """Records native control-store calls and accepts each of them."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if not name.startswith('sim_control_'):
            raise AttributeError(name)

        def call(unused_handle, *args):
            self.calls.append((name,) + args)
            return 1
        return call

    def named(self, name):
        return [call[1:] for call in self.calls if call[0] == name]


class NativeControlRejectionTests(unittest.TestCase):
    def owner(self, states, store):
        runtime = types.SimpleNamespace(
            states=states, round_id=1, sight_owner=None,
            _radio_network=None, _human_last_alive_critical={},
            _visibility_fire_sequence=lambda source: None,
            _visibility_decision_due=lambda source, now: True,
            _selected_visibility_target=lambda source: None)
        native_host.sight(self, runtime)
        owner = control.NativeControl.__new__(control.NativeControl)
        owner.runtime, owner.backend, owner.handle = runtime, store, 1
        owner._config, owner._config_projections = {}, {}
        owner._present, owner._sequence, owner._open = (), 0, False
        owner._visibility_frontier = None
        owner.radio = types.SimpleNamespace(refresh=lambda: None)
        owner._actor_config = lambda source, tick: (
            (1, 0) + (0.0,) * 14, False, False)
        owner._install_template = lambda source, key, processed=False: None
        return owner

    def test_rejected_pose_leaves_the_actor_out_of_the_frame_without_forgetting_it(self):
        # The extension answers actor 1; actor 2's pose is rejected.
        real = native_host.load().control_pose
        native_host.install(self, module=control.native_math).script(
            'control_pose',
            lambda source: real(source) if source['id'] == 1 else None)
        store = _ControlStore()
        owner = self.owner({1: dict(id=1, team=1, alive=True,
                                    x=1.0, y=2.0, z=3.0),
                            2: dict(id=2, team=2, alive=True)}, store)
        owner._present = ((1, 2), (1, 3))
        self.assertTrue(owner.begin((), 5.0))
        self.assertEqual([((((1, 1), POSE, -1, 9, None),),)],
                         store.named('sim_control_update'))
        self.assertEqual(((1, 1),), store.named('sim_control_begin')[0][2])
        self.assertEqual([((1, 3),)], store.named('sim_control_forget'))
        self.assertEqual(((1, 1), (1, 2)), owner._present)
        self.assertIn((1, 2), owner._sources)

    def test_rejected_pose_keeps_the_last_accepted_actor_delta(self):
        backend = native_fake.install(self, module=control.native_math)
        store = _ControlStore()
        owner = self.owner({}, store)
        previous = dict(id=1, kind='bot', network_id=1, alive=True)
        template, pose_free = dict(id=1, alive=True), dict(id=1)
        owner._sources = {(1, 1): previous}
        owner._templates, owner._pose_free = {(1, 1): template}, {(1, 1): pose_free}
        owner._visibility_tick, owner._scheduling, owner._now = {}, {}, 5.0
        owner._visibility_frontier = mock.Mock()
        self.assertFalse(owner.update_actor(dict(id=1, team=1, alive=False)))
        self.assertEqual([], store.named('sim_control_update'))
        self.assertIs(previous, owner._sources[(1, 1)])
        self.assertEqual(({(1, 1): template}, {(1, 1): pose_free}),
                         (owner._templates, owner._pose_free))
        owner._visibility_frontier.update.assert_not_called()
        # The extension answers the next pose.
        backend.script('control_pose', native_host.load().control_pose)
        self.assertTrue(owner.update_actor(
            dict(id=1, team=1, alive=False, x=1.0, y=2.0, z=3.0)))
        self.assertEqual([((((1, 1), POSE, -1, 8, None),),)],
                         store.named('sim_control_update'))
        self.assertEqual(({}, {}), (owner._templates, owner._pose_free))
        owner._visibility_frontier.update.assert_called_once_with((1, 1))

    def test_rejected_own_pose_perceives_nothing_without_a_query(self):
        owner = control.NativeControl.__new__(control.NativeControl)
        owner.backend = types.SimpleNamespace(sim_control_contacts_materialized=mock.Mock(
            side_effect=AssertionError('fused query')))
        owner.update_actor = mock.Mock(return_value=False)
        owner.contacts = mock.Mock(side_effect=AssertionError('contact query'))
        owner._sync_events = mock.Mock(side_effect=AssertionError('event drain'))
        self.assertEqual(([], {}), owner.contacts_for({'id': 1, 'kind': 'bot'}, [], 0.))
        owner.update_actor.assert_called_once_with(
            {'id': 1, 'kind': 'bot'}, 'bot', processed=False)

    def test_rejected_observation_batch_applies_no_event(self):
        backend = native_fake.install(self, module=control.native_math)
        owner = control.NativeControl.__new__(control.NativeControl)
        owner.runtime = types.SimpleNamespace(_visible_target_poses={}, _spot_until={})
        owner._sources = {(0, 1): dict(team=1)}
        owner._templates = {}
        aggregate, team = {}, {}
        owner.observations = lambda: ()
        owner._sync_events(aggregate, team)
        self.assertEqual(0, backend.calls['control_observation_rows'])
        owner.observations = lambda: (((0, 1), (1, 12), 10.0, 14.0, POSE),)
        owner._sync_events(aggregate, team)
        self.assertEqual(1, backend.calls['control_observation_rows'])
        self.assertEqual(({}, {}), (owner.runtime._visible_target_poses,
                                    owner.runtime._spot_until))
        self.assertEqual(({}, {}), (aggregate, team))


if __name__ == '__main__':
    unittest.main()
