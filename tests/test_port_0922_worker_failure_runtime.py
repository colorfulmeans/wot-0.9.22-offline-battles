"""A real BattleRuntime's failure record, from its log to the leave frame.

These tests drive the BattleRuntime contract fixture of
test_port_0922_battle_runtime. Only the descriptor resolver, the line-up
tier choice or the catalog vehicle filter is patched, so one round fails in
its own roster preparation. The error text tests make _fail's own cleanup
steps raise.
"""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

import test_port_0922_battle_runtime as brt
from gui.mods.offline_lan_0922 import bot_lineup
from gui.mods.offline_lan_0922 import bot_runtime
from gui.mods.offline_lan_0922 import ui_i18n
from gui.mods.offline_lan_0922.authority_worker import WorkerSession
import native_host
import test_port_0922_lan_client_queue as lcq


# A CJK and a Latin-1 message, and the escaped ASCII the failure keeps.
NON_ASCII = 'missing ' + chr(0x6e38) + chr(0x620f) + ' file ' + chr(0xe9)
ESCAPED = 'missing \\u6e38\\u620f file \\xe9'
UNLISTED = 'ussr:R00_Unlisted'
NO_SUBSTITUTE = "#1513 vehicle 'ussr:R00_Unlisted' has no loadable substitute"
ROSTER_DETAIL = (
    'player 3 (vehicle ussr:R00_Unlisted): RuntimeError: ' + NO_SUBSTITUTE)
ROSTER_ERROR = (
    'the Bot roster is not available in this client: ' + ROSTER_DETAIL)
ROSTER_LOG = (
    '[Offline LAN 0.9.22] Bot roster preparation failed for ' +
    ROSTER_DETAIL + '\nTraceback (most recent call last):\n')


class _Python2Text(RuntimeError):
    """An error whose str() fails as Python 2's does on a non-ASCII text."""

    def __str__(self):
        raise UnicodeEncodeError(
            'ascii', NON_ASCII, 8, 9, 'ordinal not in range(128)')


def setUpModule():
    native_host.install_module()


def _human(player_id, vehicle, team=2, slot=0):
    return {'id': player_id, 'team': team, 'slot': slot, 'name': 'Human',
            'vehicle': vehicle, 'x': 0.0, 'y': 0.0, 'z': 0.0}


def _bots():
    return [{'id': 11, 'team': 1, 'slot': 1, 'name': 'Bot 1'}]


class _RosterFailureFixture(unittest.TestCase):
    """The contract fixture world with one unloadable human vehicle."""

    def setUp(self):
        patch = mock.patch.dict(
            sys.modules,
            {'CurrentVehicle': brt._mounted_current_vehicle_module()})
        patch.start()
        self.addCleanup(patch.stop)
        factors = mock.patch.object(
            bot_runtime, '_bot_default_crew_factors',
            side_effect=brt._plain_bot_factors)
        factors.start()
        self.addCleanup(factors.stop)
        brt._serve_navigation_graphs(self)
        self.runtime = brt._runtime()
        self.battle = brt.with_runtime(brt.BattleRuntime(), self.runtime)
        original = self.battle._resolve_descriptor

        def resolve(name, *args, **kwargs):
            if name == UNLISTED:
                raise RuntimeError(
                    '#1513 vehicle %r has no loadable substitute' % name)
            return original(name, *args, **kwargs)

        self.battle._resolve_descriptor = resolve

    def _run_callbacks(self):
        while self.runtime.bigworld.callbacks:
            self.runtime.bigworld.callbacks.pop(0)()

    def _start_visible(self, start):
        client = brt._Client()
        events = []
        client.on_event = lambda kind, message: events.append(
            (kind, dict(message)))
        output = io.StringIO()
        with mock.patch.object(sys, 'stdout', output):
            with mock.patch(brt._ORACLE, return_value=object()):
                started = self.battle.start({
                    'map': '01_karelia', 'vehicle': 'ussr:R11_MS-1',
                    'name': 'Player'}, start, client)
            self._run_callbacks()
        return started, output.getvalue(), events


class RuntimeRosterFailureTests(_RosterFailureFixture):
    def test_human_vehicle_failure_names_player_vehicle_and_traceback(self):
        start = brt._minimal_start(round_id=7)
        start['players'].append(_human(3, UNLISTED))
        start['bots'] = _bots()

        started, output, events = self._start_visible(start)

        self.assertFalse(started)
        self.assertEqual('failed', self.battle.state)
        self.assertIn(ROSTER_LOG, output)
        # The traceback reaches the frame that raised, not the generic
        # roster check in _create_entities.
        traceback_text = output.split(ROSTER_LOG, 1)[1]
        self.assertIn('in resolve', traceback_text)
        self.assertIn('RuntimeError: ' + NO_SUBSTITUTE, traceback_text)
        self.assertEqual(ROSTER_ERROR, self.battle.error)
        self.assertEqual({
            'round_id': 7, 'code': 'bot_roster_failed', 'player_id': 3,
            'detail': ROSTER_DETAIL}, self.battle.failure_record)
        self.assertEqual([('battle_failed', {
            'message': ROSTER_ERROR, 'round_id': 7, 'lobby_restored': True,
            'code': 'bot_roster_failed', 'player_id': 3})], events)
        self.assertEqual(
            'the Bot line-up for this battle could not be prepared',
            ui_i18n.failure_reason(events[0][1]['message']))

    def test_bot_slot_failure_names_no_player(self):
        start = brt._minimal_start(round_id=7)
        start['bots'] = _bots()

        with mock.patch.object(
                bot_lineup, 'bot_match_tiers',
                side_effect=ValueError('no shared battle-tier window')):
            started, output, events = self._start_visible(start)

        detail = 'the Bot slots: ValueError: no shared battle-tier window'
        self.assertFalse(started)
        self.assertIn(
            '[Offline LAN 0.9.22] Bot roster preparation failed for ' +
            detail + '\nTraceback (most recent call last):\n', output)
        self.assertEqual(
            'the Bot roster is not available in this client: ' + detail,
            self.battle.error)
        self.assertEqual({
            'round_id': 7, 'code': 'bot_roster_failed', 'player_id': None,
            'detail': detail}, self.battle.failure_record)
        self.assertEqual(1, len(events))
        self.assertEqual('bot_roster_failed', events[0][1]['code'])
        self.assertIsNone(events[0][1]['player_id'])

    def test_error_without_text_is_named_by_its_type(self):
        class Unprintable(Exception):
            def __str__(self):
                raise ValueError('no text')

        def resolve(name, *args, **kwargs):
            raise Unprintable()

        self.battle._resolve_descriptor = resolve
        start = brt._minimal_start(round_id=7)
        start['players'].append(_human(3, UNLISTED))

        started, output, events = self._start_visible(start)

        detail = 'player 3 (vehicle %s): Unprintable' % UNLISTED
        self.assertFalse(started)
        self.assertIn(
            '[Offline LAN 0.9.22] Bot roster preparation failed for ' +
            detail + '\nTraceback (most recent call last):\n', output)
        self.assertEqual({
            'round_id': 7, 'code': 'bot_roster_failed', 'player_id': 3,
            'detail': detail}, self.battle.failure_record)
        self.assertEqual(1, len(events))

    def test_long_failure_text_is_bounded(self):
        start = brt._minimal_start(round_id=7)
        start['bots'] = _bots()

        with mock.patch.object(bot_lineup, 'bot_match_tiers',
                               side_effect=ValueError('x' * 400)):
            self._start_visible(start)

        detail = self.battle.failure_record['detail']
        self.assertEqual(160, len(detail))
        self.assertTrue(detail.startswith('the Bot slots: ValueError: xxx'))
        self.assertEqual(
            'the Bot roster is not available in this client: ' + detail,
            self.battle.error)

    def test_non_ascii_failure_text_is_escaped_to_ascii(self):
        # Python 2 cannot interpolate UTF-8 bytes into the JSON Unicode of a
        # vehicle name, and str() of non-ASCII Unicode fails, so the failure
        # text keeps every other character as an ASCII escape.
        def resolve(name, *args, **kwargs):
            raise RuntimeError('missing \u6e38\u620f file \xe9')

        self.battle._resolve_descriptor = resolve
        start = brt._minimal_start(round_id=7)
        start['players'].append(_human(3, UNLISTED))

        started, output, events = self._start_visible(start)

        detail = ('player 3 (vehicle %s): RuntimeError: missing '
                  '\\u6e38\\u620f file \\xe9' % UNLISTED)
        self.assertFalse(started)
        self.assertIn(
            '[Offline LAN 0.9.22] Bot roster preparation failed for ' +
            detail + '\n', output)
        self.assertEqual(detail, self.battle.failure_record['detail'])
        self.assertEqual(
            'the Bot roster is not available in this client: ' + detail,
            self.battle.error)
        self.assertEqual(1, len(events))
        self.assertEqual(self.battle.error, events[0][1]['message'])

    def test_line_up_checks_name_their_reason_for_the_bot_slots(self):
        # These checks returned False with no log line and no detail; each
        # now raises into the handler that reports a preparation error.
        cases = (
            ('No eligible vehicle fits Bot tier mode random at tier 1', (),
             mock.patch.object(self.battle, '_vehicle_excluded',
                               return_value=True)),
            ('Bot lineup row has no integer team and slot: team x, slot 0',
             ({'team': 'x', 'slot': 0},), None),
            ('Bot lineup row is outside teams 1-2 and slots 0-14: '
             'team 3, slot 0', ({'team': 3, 'slot': 0},), None),
            ('Bot lineup vehicle ussr:R00_Missing for team 1, slot 9 is '
             'not eligible',
             ({'team': 1, 'slot': 9, 'vehicle': 'ussr:R00_Missing'},), None),
        )
        for reason, lineup, patch in cases:
            with self.subTest(reason=reason):
                start = brt._minimal_start(round_id=7)
                start['bots'] = [
                    {'id': 11, 'team': 1, 'slot': 1, 'name': 'Bot 1'},
                    {'id': 12, 'team': 2, 'slot': 0, 'name': 'Bot 2'}]
                start['bot_lineup'] = list(lineup)
                with patch or contextlib.nullcontext():
                    started, output, events = self._start_visible(start)

                detail = 'the Bot slots: ValueError: ' + reason
                self.assertFalse(started)
                self.assertIn(
                    '[Offline LAN 0.9.22] Bot roster preparation failed '
                    'for ' + detail + '\nTraceback (most recent call '
                    'last):\n', output)
                self.assertEqual({
                    'round_id': 7, 'code': 'bot_roster_failed',
                    'player_id': None, 'detail': detail},
                    self.battle.failure_record)
                self.assertEqual([('battle_failed', {
                    'message': ('the Bot roster is not available in this '
                                'client: ' + detail),
                    'round_id': 7, 'lobby_restored': True,
                    'code': 'bot_roster_failed', 'player_id': None})],
                    events)

    def test_a_line_up_row_that_is_not_an_object_fails_in_the_slot_filters(
            self):
        # The slot filters read every line-up row first, so a row that is
        # not an object fails there, and the handler reports that error for
        # the Bot slots.
        for row, type_name in ((5, 'int'), ([1, 1], 'list')):
            with self.subTest(row=row):
                start = brt._minimal_start(round_id=7)
                start['bots'] = [
                    {'id': 11, 'team': 1, 'slot': 1, 'name': 'Bot 1'},
                    {'id': 12, 'team': 2, 'slot': 0, 'name': 'Bot 2'}]
                start['bot_lineup'] = [row]

                started, output, events = self._start_visible(start)

                error = ("AttributeError: '%s' object has no attribute "
                         "'get'" % type_name)
                detail = 'the Bot slots: ' + error
                log = ('[Offline LAN 0.9.22] Bot roster preparation failed '
                       'for ' + detail + '\nTraceback (most recent call '
                       'last):\n')
                self.assertFalse(started)
                self.assertIn(log, output)
                traceback_text = output.split(log, 1)[1]
                self.assertIn('in _prepare_bot_vehicle_assignments',
                              traceback_text)
                self.assertIn('\n' + error + '\n', traceback_text)
                self.assertEqual({
                    'round_id': 7, 'code': 'bot_roster_failed',
                    'player_id': None, 'detail': detail},
                    self.battle.failure_record)
                self.assertEqual([('battle_failed', {
                    'message': ('the Bot roster is not available in this '
                                'client: ' + detail),
                    'round_id': 7, 'lobby_restored': True,
                    'code': 'bot_roster_failed', 'player_id': None})],
                    events)

    def test_a_later_round_starts_without_the_old_record(self):
        start = brt._minimal_start(round_id=7)
        start['players'].append(_human(3, UNLISTED))
        self._start_visible(start)
        self.assertIsNotNone(self.battle.failure_record)

        with mock.patch(brt._ORACLE, return_value=object()), \
                mock.patch.object(sys, 'stdout', io.StringIO()):
            self.assertTrue(self.battle.start({
                'map': '01_karelia', 'vehicle': 'ussr:R11_MS-1',
                'name': 'Player'}, brt._minimal_start(round_id=8),
                brt._Client()))
        self.addCleanup(self.battle.stop, restore_account=False)
        self.assertIsNone(self.battle.failure_record)
        self.assertIsNone(self.battle._bot_roster_failure)


class FailErrorTextTests(unittest.TestCase):
    """_fail reads every error's text through error_text._error_text.

    Python 2's str() fails on a non-ASCII Unicode message, so the first one
    used to skip cleanup and the report. These run on Python 3, where they
    prove the escaped text; Python 2.7 is replayed outside this suite.
    """

    def _fail(self, error, patch=lambda runtime, battle: None):
        runtime = brt._runtime()
        battle = brt.with_runtime(brt.BattleRuntime(), runtime)
        battle._start_message = {'round_id': 7}
        battle._cleanup = lambda: None
        runtime.compatibility.restore_lobby_account = lambda: None
        events = []
        battle.client = types.SimpleNamespace(
            on_event=lambda kind, message: events.append(
                (kind, dict(message))))
        patch(runtime, battle)
        output = io.StringIO()
        with mock.patch.object(sys, 'stdout', output):
            battle._fail(error)
            while runtime.bigworld.callbacks:
                runtime.bigworld.callbacks.pop(0)()
        self.output = output.getvalue()
        self.assertEqual('failed', battle.state)
        self.assertEqual(1, len(events))
        self.assertEqual(battle.error, events[0][1]['message'])
        self.assertIn(
            '[Offline LAN 0.9.22] battle failed: %s\n' % battle.error,
            output.getvalue())
        return battle

    def test_non_ascii_error_text_is_escaped_ascii(self):
        battle = self._fail(RuntimeError(NON_ASCII))
        self.assertEqual(ESCAPED, battle.error)
        self.assertEqual({
            'round_id': 7, 'code': 'worker_failed', 'player_id': None,
            'detail': ESCAPED}, battle.failure_record)

    def test_cleanup_restore_and_disconnect_errors_are_escaped_ascii(self):
        def cleanup_and_disconnect_raise(runtime, battle):
            battle._cleanup = mock.Mock(side_effect=RuntimeError(NON_ASCII))
            runtime.compatibility.disconnect = mock.Mock(
                side_effect=RuntimeError(NON_ASCII))

        def restore_scheduling_raises(runtime, battle):
            battle._schedule_lobby_restore = mock.Mock(
                side_effect=RuntimeError(NON_ASCII))

        battle = self._fail(RuntimeError('first failure'),
                            cleanup_and_disconnect_raise)
        self.assertEqual(
            'first failure; cleanup failed: %s; offline disconnect failed: '
            '%s' % (ESCAPED, ESCAPED), battle.error)
        battle = self._fail(RuntimeError('first failure'),
                            restore_scheduling_raises)
        self.assertEqual(
            'first failure; lobby restore scheduling failed: %s' % ESCAPED,
            battle.error)

    def test_lobby_restore_and_disconnect_errors_are_escaped_ascii(self):
        # The deferred lobby restore sends the battle_failed report through
        # on_complete; a text that raised before it lost the report.
        for error, text in ((RuntimeError(NON_ASCII), ESCAPED),
                            (_Python2Text(), '_Python2Text')):
            with self.subTest(text=text):
                def restore_and_disconnect_raise(runtime, battle):
                    runtime.compatibility.restore_lobby_account = mock.Mock(
                        side_effect=error)
                    runtime.compatibility.disconnect = mock.Mock(
                        side_effect=error)

                battle = self._fail(RuntimeError('first failure'),
                                    restore_and_disconnect_raise)
                self.assertEqual(
                    'first failure; lobby restore failed: %s' % text,
                    battle.error)
                self.assertIn(
                    '[Offline LAN 0.9.22] deferred lobby restore failed: '
                    '%s\n' % text, self.output)
                self.assertIn(
                    '[Offline LAN 0.9.22] offline disconnect after lobby '
                    'restore failure failed: %s\n' % text, self.output)

    def test_lobby_completion_error_is_escaped_ascii(self):
        # Nothing may escape this callback into BigWorld's dispatcher.
        for error, text in ((RuntimeError(NON_ASCII), ESCAPED),
                            (_Python2Text(), '_Python2Text')):
            with self.subTest(text=text):
                runtime = brt._runtime()
                battle = brt.with_runtime(brt.BattleRuntime(), runtime)
                runtime.compatibility.restore_lobby_account = lambda: None
                completion = mock.Mock(side_effect=error)
                output = io.StringIO()
                with mock.patch.object(sys, 'stdout', output):
                    battle._schedule_lobby_restore(on_complete=completion)
                    while runtime.bigworld.callbacks:
                        runtime.bigworld.callbacks.pop(0)()
                completion.assert_called_once_with(True)
                self.assertIn(
                    '[Offline LAN 0.9.22] deferred lobby completion failed: '
                    '%s\n' % text, output.getvalue())

    def test_unreadable_error_is_named_by_its_type(self):
        class Unprintable(Exception):
            def __str__(self):
                raise ValueError('no text')

        battle = self._fail(Unprintable())
        self.assertEqual('Unprintable', battle.error)
        self.assertEqual('Unprintable', battle.failure_record['detail'])


class WorkerLeaveFromRuntimeTests(_RosterFailureFixture):
    """A real WorkerSession reads the real runtime's record."""

    def _worker_session(self, config=None):
        client = brt._hidden_worker_client()
        client.phase = 'loading'
        client.round_id = 7
        client.leave_failure = None
        leaves = []

        def stop():
            leaves.append(client.leave_failure)

        client.stop = stop
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        session = WorkerSession(
            dict(config or {}), battle_factory=lambda: self.battle,
            bigworld=self.runtime.bigworld,
            status_path=str(Path(directory.name) / 'status.json'))
        session._callback = lambda unused_delay, unused_function: 1
        session._cancel_callback = lambda unused_id: None
        session.client = client
        client.on_event = session._on_event
        failures = []
        worker_failure = session._worker_failure

        def record_failure(error, failure=None):
            failures.append((sys._getframe(1).f_code.co_name, str(error),
                             failure))
            return worker_failure(error, failure)

        session._worker_failure = record_failure
        return session, client, leaves, failures

    @staticmethod
    def _sent_frames(record):
        """Send one record through a real worker LANClient.stop()."""
        wire = lcq.LanClientQueueTests.activate(None, worker=True)
        sock = wire.sock
        wire.leave_failure = record
        wire.stop()
        return [json.loads(payload.decode('utf-8')) for payload in sock.sent]

    def test_rejected_start_sends_the_roster_failure_once(self):
        session, client, leaves, failures = self._worker_session()
        start = {
            'round_id': 7, 'map': '01_karelia', 'bot_authority_id': -1,
            'players': [_human(3, UNLISTED), brt._worker_carrier()],
            'bots': _bots()}

        with mock.patch.object(sys, 'stdout', io.StringIO()):
            with mock.patch(brt._ORACLE, return_value=object()):
                session._on_event('battle_start', start)
            self._run_callbacks()
            session._monitor()

        record = {'round_id': 7, 'code': 'bot_roster_failed',
                  'player_id': 3, 'detail': ROSTER_DETAIL}
        # BattleRuntime.start returned False; the deferred battle_failed
        # finds no event handler, so this is the only report.
        self.assertEqual([('_start_round', ROSTER_ERROR, record)], failures)
        self.assertIs(self.battle.failure_record, failures[0][2])
        self.assertEqual([record], leaves)
        self.assertIsNone(client.on_event)
        self.assertEqual([{'type': 'leave', 'failure': record}],
                         self._sent_frames(leaves[0]))

    def test_monitor_sends_an_asynchronous_failure_once(self):
        # A running Bot-only round whose manifest is never enqueued fails
        # in a later frame, after BattleRuntime.start has returned True.
        self.runtime.bigworld.defer_vehicle_entry = True
        session, client, leaves, failures = self._worker_session(
            {'startupTimeoutSeconds': 0.5})
        client.send_bot_manifest = (
            lambda unused_bots, unused_profiles=None: False)
        start = {
            'round_id': 7, 'map': '01_karelia', 'bot_authority_id': -1,
            'players': [brt._worker_carrier()],
            'bots': [{'id': 11, 'team': 2, 'slot': 0, 'name': 'Enemy 1'}]}

        with mock.patch.object(sys, 'stdout', io.StringIO()):
            with mock.patch(brt._ORACLE, return_value=object()):
                session._on_event('battle_start', start)
                self.runtime.bigworld.callbacks.pop(0)()
                self.runtime.bigworld.enter_pending_vehicle(
                    self.battle._server.vehicle_id)
                self.runtime.bigworld.callbacks.pop(0)()
            self.assertEqual('running', self.battle.state)
            self.assertEqual([], failures)
            for unused in range(8):
                if self.battle.state == 'failed':
                    break
                self.runtime.bigworld.now += 0.25
                self.battle._frame()
            self.assertEqual('failed', self.battle.state)
            self.assertEqual([], leaves)
            session._monitor()
            self._run_callbacks()
            session._monitor()

        record = {'round_id': 7, 'code': 'worker_failed', 'player_id': None,
                  'detail': 'worker bot manifest enqueue timed out'}
        self.assertEqual([(
            '_monitor', 'worker bot manifest enqueue timed out', record)],
            failures)
        self.assertIs(self.battle.failure_record, failures[0][2])
        self.assertEqual([record], leaves)
        self.assertEqual([{'type': 'leave', 'failure': record}],
                         self._sent_frames(leaves[0]))


if __name__ == '__main__':
    unittest.main()
