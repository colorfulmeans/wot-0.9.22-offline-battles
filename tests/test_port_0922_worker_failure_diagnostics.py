"""Why a worker failure ended a round: leave frame, server record, garage.

The hidden worker names its failure in its leave frame. The server keeps a
validated record, ends the round with that reason and publishes the player.
The visible client names the failure when the room returns to waiting.
"""
import io
import json
import os
import re
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
CLIENT_ROOT = ROOT / 'src' / 'res' / 'scripts' / 'client'
SERVER_ROOT = ROOT / 'server'
for _path in (SERVER_ROOT, CLIENT_ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import lan_battle_server as server_module  # noqa: E402
from lan_battle_server import (  # noqa: E402
    BattleState, CLIENT_BUILD_0922, ClientHandler, Player,
    SIMULATION_WORKER_AUTHORITY_ID, SimulationWorker, ThreadedTCPServer)
from gui.mods.offline_lan_0922 import authority_worker  # noqa: E402
from gui.mods.offline_lan_0922 import battle_runtime  # noqa: E402
from gui.mods.offline_lan_0922 import lan_client as lan_client_module  # noqa: E402
from gui.mods.offline_lan_0922 import ui_i18n  # noqa: E402
from gui.mods.offline_lan_0922.authority_worker import (  # noqa: E402
    WorkerSession, _WorldDrawLease)
from gui.mods.offline_lan_0922.lan_client import (  # noqa: E402
    CLIENT_CAPABILITIES, WORKER_AUTHORITY_ID)
import bot_tactics_fixture  # noqa: E402
import test_port_0922_authority_worker_client as awt  # noqa: E402
import test_port_0922_lan_client_queue as lcq  # noqa: E402
import test_port_0922_lan_session as lst  # noqa: E402
import test_port_0922_simulation_worker as swt  # noqa: E402


ROSTER_DETAIL = ("player 3 (vehicle ussr:R00_Unlisted): RuntimeError: "
                 "#1513 vehicle 'ussr:R00_Unlisted' has no loadable "
                 "substitute")
ROSTER_ERROR = ('the Bot roster is not available in this client: ' +
                ROSTER_DETAIL)
NAMED_NOTICE = (
    "The room simulator could not prepare the Bot line-up for this battle "
    "(player %s's vehicle). The battle has ended.")
UNNAMED_NOTICE = (
    'The room simulator could not prepare the Bot line-up for this battle. '
    'The battle has ended.')
GENERIC_NOTICE = (
    'The room simulator failed during this battle. The battle has ended.')
OWN_FAILURE = 'Battle could not start (%s). Returning to the map picker.'
ROSTER_REASON = 'the Bot line-up for this battle could not be prepared'
LOG_HINT = 'see the diagnostic logs for details'
# Control characters, a Latin-1 letter and a CJK character, then overflow.
UNPRINTABLE_DETAIL = 'ab\x00\n\tc' + chr(0xe9) + chr(0x5931) + 'x' * 300
DROPPED = 'WORKER LEAVE failure record dropped '
# A CJK and a Latin-1 message, and the escaped ASCII the failure keeps.
NON_ASCII = 'missing ' + chr(0x6e38) + chr(0x620f) + ' file ' + chr(0xe9)
ESCAPED = 'missing \\u6e38\\u620f file \\xe9'
# The text of a Windows connection reset, as a Python 2 socket error on a
# Chinese system carries it: GBK bytes.
CONNECTION_RESET = ('\u8fdc\u7a0b\u4e3b\u673a\u5f3a\u8feb\u5173\u95ed\u4e86'
                    '\u4e00\u4e2a\u73b0\u6709\u7684\u8fde\u63a5\u3002')


class _Python2Text(RuntimeError):
    """An error whose str() fails as Python 2's does on a non-ASCII text."""

    def __str__(self):
        raise UnicodeEncodeError(
            'ascii', NON_ASCII, 8, 9, 'ordinal not in range(128)')


def _record(round_id=7, code='bot_roster_failed', player_id=3,
            detail=ROSTER_DETAIL):
    return {'round_id': round_id, 'code': code, 'player_id': player_id,
            'detail': detail}


def _failing_room(player_ids=(3,)):
    """One worker-owned battle with frozen human participants."""
    state = BattleState(
        map_name='01_karelia', team1_size=15, team2_size=15,
        bot_tactics_path=bot_tactics_fixture.EMPTY_PATH,
        bot_excluded_vehicles=[])
    state.client_build = CLIENT_BUILD_0922
    state.phase = 'battle'
    connections = {}
    for player_id in player_ids:
        connection = swt._Connection()
        state.players[player_id] = Player(
            player_id, connection, ('127.0.0.1', 1000 + player_id),
            vehicle='ussr:R11_MS-1', team=1, slot=player_id,
            capabilities=CLIENT_CAPABILITIES)
        connections[player_id] = connection
    state.round_participants = dict(
        ('account-%d' % player_id, {'player_id': player_id})
        for player_id in player_ids)
    worker = SimulationWorker(swt._Connection(), ('127.0.0.1', 1))
    state.simulation_worker = worker
    state.bot_authority_id = SIMULATION_WORKER_AUTHORITY_ID
    return state, worker, connections


class ServerLeaveFailureTests(unittest.TestCase):
    def _end_round(self, state, worker, raw, dropped=None):
        """The worker leave branch, then the handler's worker cleanup.

        ``dropped`` is the check a dropped record failed, which the server
        names in one line; a kept record logs no such line.
        """
        with mock.patch.object(server_module, '_server_log') as log:
            accepted = state.accept_worker_leave_failure(worker, raw)
            failure = worker.leave_failure
            removed, failed = state.remove_simulation_worker(
                worker, failure['code'] if failure else None)
        self.assertIs(worker, removed)
        self.assertTrue(failed)
        logged = [call.args[0] for call in log.call_args_list]
        lines = [line for line in logged
                 if line.startswith('WORKER FAILURE ')]
        self.assertEqual(1, len(lines))
        drops = [line for line in logged if line.startswith(DROPPED)]
        if dropped is None:
            self.assertEqual([], drops)
        else:
            self.assertEqual(1, len(drops))
            self.assertTrue(
                drops[0].startswith(DROPPED + '(%s)' % dropped), drops[0])
        return accepted, lines[0]

    def _assert_dropped(self, make_raw, check):
        state, worker, unused_connections = _failing_room()
        round_id = state.round_id
        accepted, line = self._end_round(
            state, worker, make_raw(round_id), dropped=check)
        self.assertFalse(accepted)
        self.assertIsNone(worker.leave_failure)
        self.assertEqual(
            "WORKER FAILURE round=%d reason=worker_disconnected player=None "
            "detail=''; round terminated" % round_id, line)
        self.assertEqual('worker_disconnected', state.battle_result['reason'])
        self.assertEqual('worker_disconnected', state.worker_failure_reason)
        self.assertIsNone(state.worker_failure_player_id)

    def test_valid_record_names_the_reason_player_and_detail(self):
        state, worker, unused_connections = _failing_room()
        round_id = state.round_id

        accepted, line = self._end_round(
            state, worker, _record(round_id=round_id))

        self.assertTrue(accepted)
        self.assertEqual(
            "WORKER FAILURE round=%d reason=bot_roster_failed player=3 "
            "detail=%r; round terminated" % (round_id, ROSTER_DETAIL), line)
        self.assertEqual('bot_roster_failed', state.battle_result['reason'])
        self.assertEqual('bot_roster_failed', state.worker_failure_reason)
        self.assertEqual(3, state.worker_failure_player_id)
        self.assertEqual({
            'worker_status': 'failed',
            'worker_failure_reason': 'bot_roster_failed',
            'worker_failure_player_id': 3,
        }, state._authority_fields())
        roster = state.lobby_message()
        self.assertEqual('battle', roster['phase'])
        self.assertEqual('bot_roster_failed', roster['worker_failure_reason'])
        self.assertEqual(3, roster['worker_failure_player_id'])

    def test_generic_record_names_no_player(self):
        state, worker, unused_connections = _failing_room()
        accepted, line = self._end_round(state, worker, _record(
            round_id=state.round_id, code='worker_failed', player_id=None,
            detail='worker lobby restoration timed out'))

        self.assertTrue(accepted)
        self.assertIn("reason=worker_failed player=None "
                      "detail='worker lobby restoration timed out'", line)
        self.assertEqual('worker_failed', state.battle_result['reason'])
        self.assertEqual('worker_failed', state.worker_failure_reason)
        self.assertIsNone(state.worker_failure_player_id)

    def test_record_must_name_the_current_round(self):
        for make_round in (lambda current: None,
                           lambda current: current - 1,
                           lambda current: current + 1,
                           lambda current: True,
                           lambda current: float(current),
                           lambda current: str(current)):
            with self.subTest(round_id=make_round(1)):
                self._assert_dropped(
                    lambda current: _record(round_id=make_round(current)),
                    'wrong round')

    def test_record_code_must_be_a_known_worker_failure(self):
        for code in ('worker_disconnected', 'battle_timeout', '', None, 1,
                     ['bot_roster_failed']):
            with self.subTest(code=code):
                self._assert_dropped(
                    lambda current: _record(round_id=current, code=code),
                    'unknown code')

    def test_record_player_is_a_round_participant_or_none(self):
        for player_id in (4, True, '3', 3.0):
            with self.subTest(player_id=player_id):
                self._assert_dropped(lambda current: _record(
                    round_id=current, player_id=player_id),
                    'player not a participant')
        # A participant whose socket already closed is still this round's.
        state, worker, unused_connections = _failing_room(player_ids=(3, 5))
        del state.players[5]
        self.assertTrue(state.accept_worker_leave_failure(
            worker, _record(round_id=state.round_id, player_id=5)))
        self.assertEqual(5, worker.leave_failure['player_id'])

    def test_record_detail_keeps_printable_ascii_cut_to_160(self):
        state, worker, unused_connections = _failing_room()
        self.assertTrue(state.accept_worker_leave_failure(
            worker, _record(round_id=state.round_id,
                            detail=UNPRINTABLE_DETAIL)))
        self.assertEqual('abc' + 'x' * 157, worker.leave_failure['detail'])
        self.assertEqual(160, server_module.WORKER_FAILURE_DETAIL_LIMIT)
        for detail in (None, 7, b'bytes'):
            with self.subTest(detail=detail):
                self._assert_dropped(lambda current: _record(
                    round_id=current, detail=detail), 'malformed')

    def test_malformed_record_is_dropped(self):
        for raw in (None, [], 'bot_roster_failed'):
            with self.subTest(raw=raw):
                self._assert_dropped(lambda current: raw, 'malformed')

    def test_record_from_a_replaced_or_disconnected_worker_is_dropped(self):
        state, worker, unused_connections = _failing_room()
        state.simulation_worker = SimulationWorker(
            swt._Connection(), ('127.0.0.1', 2))
        with mock.patch.object(server_module, '_server_log') as log:
            self.assertFalse(state.accept_worker_leave_failure(
                worker, _record(round_id=state.round_id)))
            state.simulation_worker = worker
            worker._mark_disconnected()
            self.assertFalse(state.accept_worker_leave_failure(
                worker, _record(round_id=state.round_id)))
        self.assertIsNone(worker.leave_failure)
        self.assertEqual(
            [mock.call(DROPPED + '(worker not current or disconnected)')] * 2,
            log.call_args_list)

    def test_dropped_record_line_names_its_check_and_bounded_values(self):
        state, worker, unused_connections = _failing_room()
        current = state.round_id
        cases = (
            ('r' * 400, "(malformed): record='" + 'r' * 159),
            (_record(round_id=current, detail=b'bytes'),
             "(malformed): detail=b'bytes'"),
            (_record(round_id=current + 1),
             '(wrong round): round_id=%d current=%d' % (
                 current + 1, current)),
            (_record(round_id=current, code='caf' + chr(0xe9)),
             "(unknown code): code='caf\\xe9'"),
            (_record(round_id=current, code='x' * 400),
             "(unknown code): code='" + 'x' * 159),
            (_record(round_id=current, player_id=4),
             '(player not a participant): player_id=4'),
        )
        for raw, line in cases:
            with self.subTest(line=line[:48]):
                with mock.patch.object(server_module, '_server_log') as log:
                    self.assertFalse(
                        state.accept_worker_leave_failure(worker, raw))
                log.assert_called_once_with(DROPPED + line)
                self.assertIsNone(worker.leave_failure)

    def test_another_reason_keeps_no_player_or_detail(self):
        state, worker, unused_connections = _failing_room()
        round_id = state.round_id
        self.assertTrue(state.accept_worker_leave_failure(
            worker, _record(round_id=round_id)))
        with mock.patch.object(server_module, '_server_log') as log:
            state.remove_simulation_worker(worker, 'worker_send_stalled')
        log.assert_called_once_with(
            "WORKER FAILURE round=%d reason=worker_send_stalled player=None "
            "detail=''; round terminated" % round_id)
        self.assertIsNone(state.worker_failure_player_id)

    def test_failure_player_is_cleared_with_the_reason(self):
        state, worker, unused_connections = _failing_room()
        self._end_round(state, worker, _record(round_id=state.round_id))
        self.assertEqual(3, state.worker_failure_player_id)
        state._reset_round()
        self.assertEqual('', state.worker_failure_reason)
        self.assertIsNone(state.worker_failure_player_id)
        self.assertNotIn('worker_failure_player_id', state._authority_fields())

        state, worker, unused_connections = _failing_room()
        self._end_round(state, worker, _record(round_id=state.round_id))
        state.phase = 'waiting'
        replacement, error = state.add_simulation_worker(
            swt._Connection(), ('127.0.0.1', 2), swt._worker_hello())
        self.assertIsNone(error)
        self.assertIsNotNone(replacement)
        self.assertIsNone(state.worker_failure_player_id)

        # A worker that leaves while no round is active fails nothing.
        state, worker, unused_connections = _failing_room()
        state.worker_failure_player_id = 3
        state.phase = 'waiting'
        self.assertTrue(state.accept_worker_leave_failure(
            worker, _record(round_id=state.round_id)))
        unused_removed, failed = state.remove_simulation_worker(
            worker, 'bot_roster_failed')
        self.assertFalse(failed)
        self.assertEqual('', state.worker_failure_reason)
        self.assertIsNone(state.worker_failure_player_id)

    def test_terminal_snapshot_carries_the_failure_player(self):
        state, worker, connections = _failing_room()
        self._end_round(state, worker, _record(round_id=state.round_id))
        state.tick_once(1.0 / server_module.TICK_HZ)
        snapshots = [message for message in connections[3].messages
                     if message.get('type') == 'snapshot']
        self.assertTrue(snapshots)
        self.assertEqual('failed', snapshots[-1]['worker_status'])
        self.assertEqual('bot_roster_failed',
                         snapshots[-1]['worker_failure_reason'])
        self.assertEqual(3, snapshots[-1]['worker_failure_player_id'])
        self.assertEqual('bot_roster_failed',
                         snapshots[-1]['battle_result']['reason'])


class ServerLeaveSocketTests(unittest.TestCase):
    """The exact bytes a worker LANClient sends, through the real handler."""

    def setUp(self):
        self.state = BattleState(
            map_name='01_karelia', max_players=1, team1_size=1,
            team2_size=1, bot_tactics_path=bot_tactics_fixture.EMPTY_PATH,
            bot_excluded_vehicles=[])
        self.server = ThreadedTCPServer(('127.0.0.1', 0), ClientHandler)
        self.server.game_server = type(
            'GameServer', (), {'state': self.state})()
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.daemon = True
        self.thread.start()
        self.peers = []

    def tearDown(self):
        for peer in self.peers:
            peer.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2.0)

    def _connect(self):
        peer = swt._Peer(self.server.server_address)
        self.peers.append(peer)
        return peer

    def _loading_round(self):
        worker = self._connect()
        worker.send(swt._worker_hello())
        worker.receive_until('welcome')
        player = self._connect()
        player.send(swt._player_hello('Alice'))
        player_id = player.receive_until('welcome')['player_id']
        player.send(swt.vehicle_catalog_fixture.message())
        player.send({'type': 'start_battle', 'round_id': self.state.round_id})
        player.receive_until('battle_start')
        worker.receive_until('battle_start')
        self.assertEqual('loading', self.state.phase)
        return worker, player, player_id

    @staticmethod
    def _failed_roster(peer):
        for unused in range(64):
            message = peer.receive_until('roster')
            if message.get('worker_status') == 'failed':
                return message
        raise AssertionError('no failed roster')

    def test_worker_leave_frame_ends_the_round_with_its_reason(self):
        worker, player, player_id = self._loading_round()
        round_id = self.state.round_id
        detail = ROSTER_DETAIL.replace('player 3', 'player %d' % player_id)
        payload = lan_client_module._leave_payload(
            _record(round_id=round_id, player_id=player_id, detail=detail))

        with mock.patch.object(server_module, '_server_log') as log:
            worker.stream.write(payload)
            worker.stream.flush()
            swt._wait_until(lambda: self.state.simulation_worker is None)
            roster = self._failed_roster(player)

        self.assertEqual('bot_roster_failed', self.state.worker_failure_reason)
        self.assertEqual(player_id, self.state.worker_failure_player_id)
        self.assertEqual('bot_roster_failed',
                         self.state.battle_result['reason'])
        self.assertEqual(round_id, roster['round_id'])
        self.assertEqual('battle', roster['phase'])
        self.assertEqual('bot_roster_failed', roster['worker_failure_reason'])
        self.assertEqual(player_id, roster['worker_failure_player_id'])
        log.assert_any_call(
            "WORKER FAILURE round=%d reason=bot_roster_failed player=%d "
            "detail=%r; round terminated" % (round_id, player_id, detail))
        self.assertEqual([], [call for call in log.call_args_list
                              if call.args[0].startswith(DROPPED)])

    def test_invalid_leave_record_reads_as_a_disconnect(self):
        worker, player, unused_player_id = self._loading_round()
        round_id = self.state.round_id
        payload = lan_client_module._leave_payload(
            _record(round_id=round_id + 1))

        with mock.patch.object(server_module, '_server_log') as log:
            worker.stream.write(payload)
            worker.stream.flush()
            swt._wait_until(lambda: self.state.simulation_worker is None)
            roster = self._failed_roster(player)

        self.assertEqual('worker_disconnected', roster['worker_failure_reason'])
        self.assertIsNone(roster['worker_failure_player_id'])
        log.assert_any_call(
            "WORKER FAILURE round=%d reason=worker_disconnected player=None "
            "detail=''; round terminated" % round_id)
        self.assertEqual([mock.call(
            DROPPED + '(wrong round): round_id=%d current=%d' % (
                round_id + 1, round_id))], [
            call for call in log.call_args_list
            if call.args[0].startswith(DROPPED)])


class LeaveFrameTests(unittest.TestCase):
    @staticmethod
    def _client(worker=True):
        return lcq.LanClientQueueTests.activate(None, worker=worker)

    @staticmethod
    def _frames(sock):
        return [json.loads(payload.decode('utf-8')) for payload in sock.sent]

    def test_stop_sends_the_failure_record_in_the_leave_frame(self):
        client = self._client()
        sock = client.sock
        client.leave_failure = _record()

        client.stop()

        self.assertEqual([{'type': 'leave', 'failure': _record()}],
                         self._frames(sock))
        self.assertIsNone(client.leave_failure)
        self.assertTrue(sock.closed)

    def test_failure_record_belongs_to_one_stop(self):
        client = self._client()
        client.leave_failure = _record()
        client.stop()
        sock = lcq.RecordingSocket()
        client.sock = sock
        client.running = True
        client.connected = True
        client._stopping = False
        with client._outbound_lock:
            client._outbound_accepting = True

        client.stop()

        self.assertEqual([{'type': 'leave'}], self._frames(sock))

    def test_leave_frame_detail_is_printable_ascii_cut_to_160(self):
        payload = lan_client_module._leave_payload(_record(
            round_id='7', player_id='3', detail=UNPRINTABLE_DETAIL))
        self.assertTrue(payload.endswith(b'\n'))
        self.assertEqual({
            'type': 'leave', 'failure': {
                'round_id': 7, 'code': 'bot_roster_failed', 'player_id': 3,
                'detail': 'abc' + 'x' * 157}},
            json.loads(payload.decode('utf-8')))
        self.assertEqual(160, lan_client_module.LEAVE_FAILURE_DETAIL_LIMIT)
        # An exception object as detail is sent as its text.
        payload = lan_client_module._leave_payload(_record(
            code='worker_failed', player_id=None,
            detail=RuntimeError('map loading timed out')))
        self.assertEqual(_record(
            code='worker_failed', player_id=None,
            detail='map loading timed out'),
            json.loads(payload.decode('utf-8'))['failure'])

    def test_unencodable_record_falls_back_to_the_plain_leave(self):
        self.assertEqual(lan_client_module.LEAVE_PAYLOAD,
                         lan_client_module._leave_payload(None))
        self.assertEqual(lan_client_module.LEAVE_PAYLOAD,
                         lan_client_module._leave_payload(['not', 'a', 'dict']))

    def test_busy_sender_lock_sends_no_failure_frame(self):
        client = self._client()
        sock = client.sock
        client.leave_failure = _record()
        self.assertTrue(client._send_lock.acquire(False))
        try:
            client.stop()
        finally:
            client._send_lock.release()
        self.assertEqual([], sock.sent)
        self.assertIsNone(client.leave_failure)


class FailureReasonTextTests(unittest.TestCase):
    def test_bot_roster_failure_has_its_own_reason(self):
        for value in (ROSTER_ERROR,
                      'the Bot roster is not available in this client',
                      ROSTER_ERROR + '; cleanup failed: native failure'):
            with self.subTest(value=value):
                with mock.patch.dict(os.environ,
                                     {ui_i18n.LANGUAGE_ENV: 'en'}):
                    self.assertEqual(ROSTER_REASON,
                                     ui_i18n.failure_reason(value))
                with mock.patch.dict(os.environ,
                                     {ui_i18n.LANGUAGE_ENV: 'zh'}):
                    self.assertEqual(ui_i18n._ZH[ROSTER_REASON],
                                     ui_i18n.failure_reason(value))
                    self.assertEqual(
                        ui_i18n._ZH[OWN_FAILURE] % ui_i18n._ZH[ROSTER_REASON],
                        ui_i18n.tr(OWN_FAILURE) %
                        ui_i18n.failure_reason(value))

    def test_other_failures_keep_the_diagnostic_log_hint(self):
        with mock.patch.dict(os.environ, {ui_i18n.LANGUAGE_ENV: 'en'}):
            for value in ('invalid entity property',
                          'Bot roster: the Bot roster is not available in '
                          'this client'):
                with self.subTest(value=value):
                    self.assertEqual(LOG_HINT, ui_i18n.failure_reason(value))

    def test_every_new_text_has_a_chinese_translation(self):
        for source in (ROSTER_REASON, NAMED_NOTICE, UNNAMED_NOTICE,
                       GENERIC_NOTICE):
            with self.subTest(source=source):
                self.assertIn(source, ui_i18n._ZH)
                self.assertNotEqual(source, ui_i18n._ZH[source])


PLAYERS = [
    {'id': 'p1', 'name': 'P', 'x': 1, 'y': 2, 'z': 3,
     'vehicle': 'ussr:T-34'},
    {'id': 'p2', 'name': 'Alice', 'x': 4, 'y': 5, 'z': 6,
     'vehicle': 'ussr:T-34'},
]
WAITING = {'phase': 'waiting', 'round_id': 8, 'map_pool': ['01_karelia']}


def _failed(round_id=7, code='bot_roster_failed', player_id='p2', **extra):
    """A battle-phase server message after the worker failed the round."""
    message = {
        'phase': 'battle', 'round_id': round_id,
        'worker_status': 'failed', 'worker_failure_reason': code,
        'worker_failure_player_id': player_id,
        'map_pool': ['01_karelia'],
    }
    message.update(extra)
    return message


class GarageNoticeTests(unittest.TestCase):
    """LANSession with the fakes of test_port_0922_lan_session."""

    def setUp(self):
        self._build_session()

    def _build_session(self):
        self.module = lst._load()
        self.module.port_config.load_waiting_room_state = mock.Mock(
            return_value={
                'schema': 1, 'map': None, 'team': 0, 'team_sizes': {}})
        self.module.port_config.save_waiting_room_state = mock.Mock(
            return_value=True)
        self.clients = []
        self.battle_runtime = lst._BattleRuntime()
        self.statuses = []

        def client_factory(*args, **kwargs):
            client = lst._Client(*args, **kwargs)
            self.clients.append(client)
            return client

        self.session = self.module.LANSession(
            {'host': '10.0.0.5', 'port': 28782, 'name': 'P',
             'vehicle': 'ussr:MS-1', 'startupTimeoutSeconds': 12.0},
            client_factory=client_factory,
            queue_factory=lst._Queue,
            picker_opener=lambda: True,
            battle_runtime=self.battle_runtime,
            vehicle_provider=lambda: ('ussr:R11_MS-1', 90),
            vehicle_compact_provider=lambda: 'YQ==',
            on_snapshot=lambda unused_message: None,
            status_notifier=self.statuses.append,
            queue_screen_factory=lst._QueueScreen)
        self.assertTrue(self.session.start())
        self.session._picker_requested = True
        self.client = self.clients[0]
        self.emit('welcome', {'phase': 'waiting', 'map_pool': ['01_karelia']})

    def emit(self, kind, message):
        if kind == 'welcome':
            self.client.ready = True
            self.client.phase = message.get('phase', self.client.phase)
        if 'players' in message:
            self.client.roster = list(message['players'])
        self.client.on_event(kind, message)

    def _start(self, round_id=7):
        self.emit('battle_start', {
            'round_id': round_id, 'map': '01_karelia',
            'players': [dict(player) for player in PLAYERS]})
        self.assertTrue(self.session._battle_started)
        self.assertEqual(round_id, self.session._active_round_id)

    def test_worker_roster_failure_names_the_player_once(self):
        self._start()
        self.emit('roster', _failed(players=[dict(p) for p in PLAYERS]))
        self.assertNotIn(NAMED_NOTICE % 'Alice', self.statuses)

        self.emit('roster', dict(WAITING))
        self.emit('roster', dict(WAITING))

        self.assertEqual(1, self.statuses.count(NAMED_NOTICE % 'Alice'))
        self.assertEqual([False], self.battle_runtime.stopped)
        self.assertEqual('waiting', self.session.state)

    def test_notice_keeps_the_name_after_that_player_leaves(self):
        self._start()
        self.emit('snapshot', _failed())
        # Later messages repeat the failure after Alice left the room.
        self.emit('roster', _failed(players=[dict(PLAYERS[0])]))
        self.emit('snapshot', _failed())
        self.emit('roster', dict(WAITING))
        self.assertEqual(1, self.statuses.count(NAMED_NOTICE % 'Alice'))
        self.assertNotIn(UNNAMED_NOTICE, self.statuses)

    def test_notice_is_shown_in_the_selected_language(self):
        with mock.patch.dict(os.environ, {ui_i18n.LANGUAGE_ENV: 'zh'}):
            self._start()
            self.emit('snapshot', _failed(battle_result={'winner': 0}))
            self.emit('roster', dict(WAITING))
        self.assertEqual(ui_i18n._ZH[NAMED_NOTICE] % 'Alice',
                         self.statuses[-1])

    def test_snapshot_and_events_also_name_the_failure(self):
        for kind in ('snapshot', 'events'):
            with self.subTest(kind=kind):
                self._build_session()
                self._start()
                self.emit(kind, _failed(events=[]))
                self.emit('roster', dict(WAITING))
                self.assertEqual(NAMED_NOTICE % 'Alice', self.statuses[-1])

    def test_failure_without_a_known_player_names_no_one(self):
        for player_id in (None, 'p9'):
            with self.subTest(player_id=player_id):
                self._build_session()
                self._start()
                self.emit('snapshot', _failed(player_id=player_id))
                self.emit('roster', dict(WAITING))
                self.assertEqual(UNNAMED_NOTICE, self.statuses[-1])

    def test_generic_worker_failure_has_its_own_notice(self):
        self._start()
        self.emit('snapshot', _failed(code='worker_failed', player_id=None))
        self.emit('roster', dict(WAITING))
        self.assertEqual(GENERIC_NOTICE, self.statuses[-1])

    def test_unknown_reason_or_another_round_shows_nothing(self):
        for message in (_failed(code='worker_disconnected'),
                        _failed(code='battle_timeout'),
                        _failed(round_id=6),
                        _failed(worker_status='connected')):
            with self.subTest(message=message):
                self._build_session()
                self._start()
                self.emit('roster', message)
                before = list(self.statuses)
                self.emit('roster', dict(WAITING))
                self.assertEqual(before, self.statuses)

    def test_player_who_left_the_battle_still_sees_the_notice(self):
        self._start()
        self.emit('snapshot', _failed())
        self.assertTrue(self.battle_runtime.started[0]['on_local_leave']())
        self.assertFalse(self.session._battle_started)
        self.assertEqual(7, self.session._departed_round_id)

        self.emit('roster', dict(WAITING))

        self.assertEqual(1, self.statuses.count(NAMED_NOTICE % 'Alice'))

    def test_own_start_failure_shows_only_the_start_failure(self):
        def fail_start(config, message=None, lan_client=None,
                       on_local_leave=None):
            self.battle_runtime.restore_pending = True
            return False

        self.battle_runtime.start = fail_start
        self.emit('battle_start', {
            'round_id': 7, 'map': '01_karelia',
            'players': [dict(player) for player in PLAYERS]})
        self.assertFalse(self.session._battle_started)
        # The worker failed the same way; this client never ran the round.
        self.emit('roster', _failed())
        self.battle_runtime.restore_pending = False
        self.emit('battle_failed', {
            'round_id': 7, 'lobby_restored': True,
            'message': ('the Bot roster is not available in this client: '
                        'player p2 (vehicle ussr:T-34): KeyError: x'),
            'code': 'bot_roster_failed', 'player_id': 'p2'})

        self.emit('roster', dict(WAITING))

        self.assertEqual([OWN_FAILURE % ROSTER_REASON], [
            status for status in self.statuses
            if 'room simulator' in status or 'could not start' in status])

    def test_own_failure_after_a_worker_failure_replaces_the_notice(self):
        self._start()
        self.emit('snapshot', _failed())
        self.emit('battle_failed', {
            'round_id': 7, 'lobby_restored': True,
            'message': 'invalid entity property'})
        self.emit('roster', dict(WAITING))
        self.assertNotIn(NAMED_NOTICE % 'Alice', self.statuses)
        self.assertIn(OWN_FAILURE % LOG_HINT, self.statuses)

    def test_a_started_round_discards_an_unshown_notice(self):
        # A notice left by an earlier room that reused this round id.
        self.session._worker_failure_notice = (7, 'bot_roster_failed', 'Bob')
        self._start(7)
        self.emit('roster', dict(WAITING))
        self.assertNotIn(NAMED_NOTICE % 'Bob', self.statuses)


class _StopRecordingClient(awt._WorkerClient):
    """Worker transport fake: keeps the record each stop() would send."""

    def __init__(self):
        awt._WorkerClient.__init__(self)
        self.round_id = 7
        self.leave_failure = None
        self.leaves = []

    def stop(self):
        self.leaves.append(self.leave_failure)
        self.leave_failure = None
        self.stopped = True


class _RecordRuntime(awt._WorkerRuntime):
    """A worker runtime fake that publishes its own failure record."""

    def __init__(self, failure_record=None, start_result=True,
                 start_error=None, error=None):
        awt._WorkerRuntime.__init__(self)
        self.failure_record = failure_record
        self.start_result = start_result
        self.start_error = start_error
        self.error = error

    def start(self, config, message=None, lan_client=None,
              on_local_leave=None):
        awt._WorkerRuntime.start(self, config, message, lan_client,
                                 on_local_leave)
        if self.start_error is not None:
            raise self.start_error
        return self.start_result


def _worker_start(round_id=7):
    return {'round_id': round_id, 'map': '01_karelia', 'players': [
        awt._human(3), {
            'id': WORKER_AUTHORITY_ID, 'name': 'SimulationWorker',
            'vehicle': 'ussr:R11_MS-1',
            'x': 0.0, 'y': -500.0, 'z': 0.0}]}


class WorkerFailureCallSiteTests(unittest.TestCase):
    """Each of the 16 WorkerSession._worker_failure call sites."""

    def setUp(self):
        stdout = mock.patch('sys.stdout')
        stdout.start()
        self.addCleanup(stdout.stop)

    def _session(self, runtime=None, active_round_id=None, **options):
        world = awt._DrawWorld()
        client = _StopRecordingClient()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        session = WorkerSession(
            {}, bigworld=world,
            status_path=str(Path(directory.name) / 'status.json'),
            **options)
        session._callback = mock.Mock(return_value=1)
        session._cancel_callback = mock.Mock()
        session._draw = _WorldDrawLease(world)
        session.client = client
        if runtime is not None:
            runtime.client = client
            runtime.world = world
            session.runtime = runtime
            session._active_round_id = active_round_id
        return session, client

    def _factory_session(self, runtime):
        session, client = self._session(battle_factory=lambda: runtime)
        runtime.world = session._bigworld
        return session, client

    def _assert_one_leave(self, client, expected):
        self.assertEqual([expected], client.leaves)
        self.assertTrue(client.stopped)

    # Runtime failures: the runtime's own record for this round, if any.

    def test_monitor_failed_runtime_uses_its_record_for_the_round(self):
        runtime = _RecordRuntime(failure_record=_record(), error=ROSTER_ERROR)
        runtime.state = 'failed'
        session, client = self._session(runtime, active_round_id=7)
        session._monitor()
        session._monitor()
        self._assert_one_leave(client, _record())

    def test_monitor_failed_runtime_without_its_record_is_worker_failed(self):
        for record in (None, _record(round_id=6), ['not', 'a', 'record']):
            with self.subTest(record=record):
                runtime = _RecordRuntime(
                    failure_record=record, error='map loading timed out')
                runtime.state = 'failed'
                session, client = self._session(runtime, active_round_id=7)
                session._monitor()
                self._assert_one_leave(client, _record(
                    code='worker_failed', player_id=None,
                    detail='map loading timed out'))

    def test_rejected_start_uses_the_runtime_record(self):
        runtime = _RecordRuntime(
            failure_record=_record(), start_result=False, error=ROSTER_ERROR)
        session, client = self._factory_session(runtime)
        self.assertFalse(session._start_round(_worker_start()))
        self._assert_one_leave(client, _record())

        runtime = _RecordRuntime(start_result=False, error='rejected')
        session, client = self._factory_session(runtime)
        self.assertFalse(session._start_round(_worker_start()))
        self._assert_one_leave(client, _record(
            code='worker_failed', player_id=None, detail='rejected'))

    def test_raising_start_uses_the_runtime_record(self):
        record = _record(code='worker_failed', player_id=None,
                         detail='entity loading failed')
        runtime = _RecordRuntime(
            failure_record=record,
            start_error=RuntimeError('entity loading failed; cleanup failed'))
        session, client = self._factory_session(runtime)
        self.assertFalse(session._start_round(_worker_start()))
        self._assert_one_leave(client, record)

        runtime = _RecordRuntime(start_error=RuntimeError('adapter raised'))
        session, client = self._factory_session(runtime)
        self.assertFalse(session._start_round(_worker_start()))
        self._assert_one_leave(client, _record(
            code='worker_failed', player_id=None, detail='adapter raised'))

    def test_battle_failed_event_names_its_code_and_player(self):
        message = ROSTER_ERROR + '; cleanup failed: native retirement failed'
        session, client = self._session(_RecordRuntime(), active_round_id=7)
        session._on_event('battle_failed', {
            'message': message, 'round_id': 7, 'lobby_restored': False,
            'code': 'bot_roster_failed', 'player_id': 3})
        self._assert_one_leave(client, _record(detail=message))

        session, client = self._session(_RecordRuntime(), active_round_id=7)
        session._on_event('battle_failed', {'round_id': 7})
        self._assert_one_leave(client, _record(
            code='worker_failed', player_id=None,
            detail='worker battle failed'))

    # The worker's own failures: worker_failed with the error's text.

    def test_worker_own_failures_are_worker_failed_with_detail(self):
        def adapter_exception():
            holder = []

            def factory(unused_host, unused_port, on_event=None,
                        bigworld=None):
                del bigworld
                client = _StopRecordingClient()
                client.on_event = on_event
                client.start = lambda: True
                holder.append(client)
                return client

            session, unused_client = self._session(client_factory=factory)
            session.client = None
            session._on_event = mock.Mock(
                side_effect=RuntimeError('native adapter failed'))
            self.assertTrue(session._connect())
            holder[0].on_event('battle_live', {})
            return holder[0], 'native adapter failed'

        def lobby_timeout():
            session, client = self._session()
            session._pending_start = _worker_start()
            session._pending_start_deadline = 0.0
            session._monitor()
            return client, 'worker lobby restoration timed out'

        def monitor_lobby_raises():
            session, client = self._session(
                lobby_ready=mock.Mock(side_effect=RuntimeError('lobby probe')))
            session._pending_start = _worker_start()
            session._monitor()
            return client, 'lobby probe'

        def progress_raises():
            session, client = self._session(
                _RecordRuntime(), active_round_id=7)
            session._publish_simulation_progress = mock.Mock(
                side_effect=RuntimeError('progress boundary failed'))
            session._monitor()
            return client, 'progress boundary failed'

        def draw_raises():
            session, client = self._session(
                _RecordRuntime(), active_round_id=7)
            session._publish_simulation_progress = mock.Mock(
                return_value=False)
            session._draw.acquire = mock.Mock(
                side_effect=RuntimeError('draw readback mismatch'))
            session._monitor()
            return client, 'draw readback mismatch'

        def previous_round_retire_raises():
            runtime = _RecordRuntime()
            runtime.fail_stop = True
            session, client = self._session(runtime, active_round_id=6)
            session._start_round(_worker_start())
            return client, 'native teardown failed'

        def start_lobby_raises():
            session, client = self._session(
                lobby_ready=mock.Mock(side_effect=RuntimeError('lobby read')))
            session._start_round(_worker_start())
            return client, 'lobby read'

        def overlapping_pending_rounds():
            session, client = self._session(
                lobby_ready=mock.Mock(return_value=False))
            session._pending_start = _worker_start(6)
            session._start_round(_worker_start())
            return client, 'worker received overlapping pending rounds'

        def overlapping_round_lifecycles():
            session, client = self._session(
                _RecordRuntime(), active_round_id=6)
            session._retire_runtime = mock.Mock(return_value=True)
            session._start_round(_worker_start())
            return client, 'worker received overlapping round lifecycles'

        def dummy_missing():
            session, client = self._session()
            session._start_round({'round_id': 7, 'players': [awt._human(3)]})
            return client, 'worker dummy Avatar projection is missing'

        def authority_loss_retire_raises():
            runtime = _RecordRuntime()
            runtime.fail_stop = True
            session, client = self._session(runtime, active_round_id=7)
            client.bot_authority_id = None
            session._monitor()
            return client, 'native teardown failed'

        def transport_lost():
            session, client = self._session()
            session._on_event('connection_lost', {'message': 'socket closed'})
            return client, 'socket closed (connection_lost)'

        sites = (adapter_exception, lobby_timeout, monitor_lobby_raises,
                 progress_raises, draw_raises, previous_round_retire_raises,
                 start_lobby_raises, overlapping_pending_rounds,
                 overlapping_round_lifecycles, dummy_missing,
                 authority_loss_retire_raises, transport_lost)
        self.assertEqual(12, len(sites))
        for site in sites:
            with self.subTest(site=site.__name__):
                client, detail = site()
                self._assert_one_leave(client, _record(
                    code='worker_failed', player_id=None, detail=detail))

    # Every error's text is read through error_text._error_text.

    def _failure_output(self, session, error):
        output = io.StringIO()
        with mock.patch.object(sys, 'stdout', output):
            result = session._worker_failure(error)
        self.assertFalse(session._handling_failure)
        return result, output.getvalue()

    def test_error_text_has_one_definition(self):
        # Imported here, so that only this test fails where the module is
        # missing.
        from gui.mods.offline_lan_0922 import bot_runtime, error_text
        self.assertIs(error_text._error_text, battle_runtime._error_text)
        self.assertIs(error_text._error_text, authority_worker._error_text)
        self.assertIs(error_text._error_text, bot_runtime._error_text)

    def test_non_ascii_error_text_is_escaped_ascii(self):
        # Python 2's str() fails on a non-ASCII Unicode message and left
        # _handling_failure set; both Pythons keep the escaped text.
        session, client = self._session()
        result, output = self._failure_output(session, RuntimeError(NON_ASCII))
        self.assertTrue(result)
        self._assert_one_leave(client, _record(
            code='worker_failed', player_id=None, detail=ESCAPED))
        self.assertIn(
            '[Offline LAN 0.9.22] simulation worker failed: %s\n' % ESCAPED,
            output)

        def runtime_stop_raises():
            runtime = _RecordRuntime()
            runtime.stop = mock.Mock(side_effect=RuntimeError(NON_ASCII))
            return self._session(runtime, active_round_id=7)[0]

        def transport_stop_raises():
            session, client = self._session()
            client.stop = mock.Mock(side_effect=RuntimeError(NON_ASCII))
            return session

        def retry_raises():
            session, unused_client = self._session()
            session._callback = mock.Mock(
                side_effect=RuntimeError(NON_ASCII))
            return session

        for make_session, text in (
                (runtime_stop_raises, 'worker cleanup failed'),
                (transport_stop_raises, 'worker transport cleanup failed'),
                (retry_raises, 'worker retry failed')):
            with self.subTest(text=text):
                result, output = self._failure_output(
                    make_session(), RuntimeError('first failure'))
                self.assertFalse(result)
                self.assertIn('[Offline LAN 0.9.22] %s: %s\n' % (
                    text, ESCAPED), output)

    def test_unreadable_error_is_named_by_its_type(self):
        class Unprintable(Exception):
            def __str__(self):
                raise ValueError('no text')

        session, client = self._session()
        result, output = self._failure_output(session, Unprintable())
        self.assertTrue(result)
        self._assert_one_leave(client, _record(
            code='worker_failed', player_id=None, detail='Unprintable'))
        self.assertIn(
            '[Offline LAN 0.9.22] simulation worker failed: Unprintable\n',
            output)

    def test_connect_failure_text_is_escaped_and_retried(self):
        # The text was formatted with %; on Python 2 a non-ASCII message
        # raised there, before the retry was scheduled.
        for error, text in ((RuntimeError(NON_ASCII), ESCAPED),
                            (_Python2Text(), '_Python2Text')):
            with self.subTest(text=text):
                def refusing_client(*unused_args, **unused_options):
                    client = mock.Mock()
                    client.start.side_effect = error
                    return client

                session, unused_client = self._session(
                    client_factory=refusing_client)
                session.client = None
                session._schedule_retry = mock.Mock()
                output = io.StringIO()
                with mock.patch.object(sys, 'stdout', output):
                    self.assertFalse(session._connect())
                self.assertIsNone(session.client)
                session._schedule_retry.assert_called_once_with()
                self.assertIn(
                    '[Offline LAN 0.9.22] worker connect failed: %s\n' % text,
                    output.getvalue())

    def test_bounded_failure_reason_is_escaped_ascii(self):
        reason = battle_runtime.BattleRuntime._bounded_failure_reason
        self.assertEqual(ESCAPED, reason(RuntimeError(NON_ASCII)))
        self.assertEqual('_Python2Text', reason(_Python2Text()))
        self.assertEqual('one line', reason(RuntimeError('one\n  line')))
        self.assertEqual('one', reason(RuntimeError('one line'), limit=3))
        self.assertEqual('RuntimeError', reason(RuntimeError('')))


class ErrorTextBytesTests(unittest.TestCase):
    """_ascii_text keeps bytes that are not UTF-8 as escapes of each byte."""

    def setUp(self):
        from gui.mods.offline_lan_0922 import error_text
        self.error_text = error_text

    def test_bytes_that_are_not_utf8_keep_every_byte_as_an_escape(self):
        raw = b'[Errno 10054] ' + CONNECTION_RESET.encode('gbk')

        text = self.error_text._ascii_text(raw)

        # The whole text is judged: GBK pairs such as d4 b6 also decode as
        # UTF-8 on their own, and such characters could not be read back as
        # GBK.
        self.assertTrue(text.startswith('[Errno 10054] '))
        escapes = text[len('[Errno 10054] '):]
        self.assertRegex(escapes, r'^(\\x[0-9a-f]{2})+$')
        self.assertEqual(CONNECTION_RESET, bytes(
            int(code, 16) for code in re.findall(
                r'\\x([0-9a-f]{2})', escapes)).decode('gbk'))

    def test_utf8_names_keep_their_unicode_escapes(self):
        player = 'Pilot ' + chr(0x5766) + chr(0x514b)
        vehicle = 'germany:' + chr(0x9e7f)
        for value, escaped in (
                (player, 'Pilot \\u5766\\u514b'),
                (vehicle, 'germany:\\u9e7f'),
                ('germany:Pz35t', 'germany:Pz35t')):
            with self.subTest(value=escaped):
                self.assertEqual(escaped, self.error_text._ascii_text(value))
                self.assertEqual(escaped, self.error_text._ascii_text(
                    value.encode('utf-8')))


if __name__ == '__main__':
    unittest.main()
