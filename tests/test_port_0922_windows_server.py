from pathlib import Path
import os
import sys
import unittest
from unittest import mock


PORT_ROOT = Path(__file__).resolve().parents[1]
SERVER_ROOT = PORT_ROOT / 'server'
sys.path.insert(0, str(SERVER_ROOT))

import windows_server  # noqa: E402

# The required inputs that launcher/core.py server_environment always sets,
# plus the Bot tactics document that wot_launcher.py _start_server adds.
TACTICS_PATH = (r'C:\Users\Player\AppData\Local\WoTOfflineBattles'
                r'\bot_tactics\active.json')
LAUNCHER_ENVIRONMENT = {
    windows_server.SERVER_TEAM1_SIZE_ENV: '15',
    windows_server.SERVER_TEAM2_SIZE_ENV: '15',
    windows_server.SERVER_BOT_LINEUP_ENV: '[]',
    windows_server.SERVER_BOT_EXCLUDED_VEHICLES_ENV: '[]',
    windows_server.SERVER_VEHICLE_OVERLAY_ROOT_ENV: r'C:\Games\WoT',
    windows_server.SERVER_BOT_TACTICS_PATH_ENV: TACTICS_PATH,
}


def launcher_environment(changes=None):
    environment = dict(LAUNCHER_ENVIRONMENT)
    environment.update(changes or {})
    return environment


class WindowsServerLauncherTests(unittest.TestCase):
    def test_session_identity_uses_environment_or_standalone_release_version(self):
        environment = {
            windows_server.BUILD_SEMANTIC_VERSION_ENV: '0.6.1',
            windows_server.BUILD_IDENTITY_ENV: 'test-build-a',
        }

        self.assertEqual(
            ('0.6.1', 'test-build-a'),
            windows_server._session_identity(environment))
        self.assertEqual(
            ('1.1.3', 'unknown'),
            windows_server._session_identity({}))

    def test_launcher_environment_drives_the_fixed_server_contract(self):
        run_server = mock.Mock()
        with mock.patch.dict(
                os.environ, launcher_environment(), clear=True), \
                mock.patch.object(
                    windows_server, '_load_server',
                    return_value=('server_random', run_server)), \
                mock.patch.object(
                    windows_server, '_ensure_windows_firewall_rule') as ensure:
            with mock.patch.object(sys, 'argv', ['server.exe', '--port', '1']):
                self.assertEqual(0, windows_server.main())

        ensure.assert_called_once_with(28782)
        run_server.assert_called_once_with(
            '0.0.0.0', 28782, 'server_random', 30,
            team_size=15,
            team1_size=15, team2_size=15,
            bot_lineup=[],
            bot_excluded_vehicles=sorted(
                windows_server.RETIRED_BOT_VEHICLES_0922),
            vehicle_overlay_root=r'C:\Games\WoT',
            bot_tactics_path=TACTICS_PATH,
        )

    def test_every_launcher_input_is_required_before_server_bind(self):
        for name in LAUNCHER_ENVIRONMENT:
            environment = launcher_environment()
            del environment[name]
            run_server = mock.Mock()
            with self.subTest(name=name), mock.patch.dict(
                    os.environ, environment, clear=True), \
                    mock.patch.object(
                        windows_server, '_load_server',
                        return_value=('server_random', run_server)), \
                    mock.patch.object(
                        windows_server,
                        '_ensure_windows_firewall_rule') as ensure, \
                    mock.patch.object(
                        windows_server.traceback, 'print_exc') as print_exc:
                self.assertEqual(1, windows_server.main())
                ensure.assert_not_called()
                run_server.assert_not_called()
                print_exc.assert_called_once_with()

    def test_missing_launcher_input_names_the_variable(self):
        readers = {
            windows_server.SERVER_TEAM1_SIZE_ENV:
                windows_server._team_sizes_from_environment,
            windows_server.SERVER_TEAM2_SIZE_ENV:
                windows_server._team_sizes_from_environment,
            windows_server.SERVER_BOT_LINEUP_ENV:
                windows_server._bot_lineup_from_environment,
            windows_server.SERVER_BOT_EXCLUDED_VEHICLES_ENV:
                windows_server._bot_excluded_vehicles_from_environment,
            windows_server.SERVER_VEHICLE_OVERLAY_ROOT_ENV:
                windows_server._vehicle_overlay_root_from_environment,
            windows_server.SERVER_BOT_TACTICS_PATH_ENV:
                windows_server._bot_tactics_path_from_environment,
        }
        self.assertEqual(set(LAUNCHER_ENVIRONMENT), set(readers))
        for name, reader in readers.items():
            environment = launcher_environment()
            del environment[name]
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, name + ' is required'):
                    reader(environment)

    def test_blank_host_game_folder_is_an_error(self):
        name = windows_server.SERVER_VEHICLE_OVERLAY_ROOT_ENV
        with self.assertRaisesRegex(ValueError, name):
            windows_server._vehicle_overlay_root_from_environment(
                launcher_environment({name: '  '}))

    def test_blank_bot_tactics_path_is_an_error(self):
        name = windows_server.SERVER_BOT_TACTICS_PATH_ENV
        with self.assertRaisesRegex(ValueError, name):
            windows_server._bot_tactics_path_from_environment(
                launcher_environment({name: ''}))

    def test_firewall_request_precedes_server_bind(self):
        events = []

        def ensure(port):
            events.append(('firewall', port))

        def run_server(host, port, map_name, max_players, **options):
            events.append(('server', host, port, map_name, max_players,
                           options['team_size'],
                           options['team1_size'], options['team2_size']))

        with mock.patch.dict(
                os.environ, launcher_environment(), clear=True), \
                mock.patch.object(
                    windows_server, '_load_server',
                    return_value=('server_random', run_server)), \
                mock.patch.object(
                    windows_server, '_ensure_windows_firewall_rule',
                    side_effect=ensure):
            self.assertEqual(0, windows_server.main())

        self.assertEqual([
            ('firewall', 28782),
            ('server', '0.0.0.0', 28782, 'server_random', 30, 15, 15, 15),
        ], events)

    def test_hidden_coordinator_loopback_mode_skips_firewall(self):
        run_server = mock.Mock()
        with mock.patch.dict(
                os.environ,
                launcher_environment(
                    {windows_server.SERVER_LOOPBACK_ONLY_ENV: '1'}),
                clear=True), \
                mock.patch.object(
                    windows_server, '_load_server',
                    return_value=('server_random', run_server)), \
                mock.patch.object(
                    windows_server,
                    '_ensure_windows_firewall_rule') as ensure:
            self.assertEqual(0, windows_server.main())

        ensure.assert_not_called()
        run_server.assert_called_once_with(
            '127.0.0.1', 28782, 'server_random', 30,
            team_size=15,
            team1_size=15, team2_size=15,
            bot_lineup=[],
            bot_excluded_vehicles=sorted(
                windows_server.RETIRED_BOT_VEHICLES_0922),
            vehicle_overlay_root=r'C:\Games\WoT',
            bot_tactics_path=TACTICS_PATH,
        )

    def test_launcher_environment_selects_independent_team_capacities(self):
        run_server = mock.Mock()
        with mock.patch.dict(os.environ, launcher_environment({
                windows_server.SERVER_TEAM1_SIZE_ENV: '3',
                windows_server.SERVER_TEAM2_SIZE_ENV: '8',
        }), clear=True), mock.patch.object(
                windows_server, '_load_server',
                return_value=('server_random', run_server)), \
                mock.patch.object(
                    windows_server, '_ensure_windows_firewall_rule'):
            self.assertEqual(0, windows_server.main())

        self.assertEqual(3, run_server.call_args.kwargs['team1_size'])
        self.assertEqual(8, run_server.call_args.kwargs['team2_size'])

    def test_launcher_environment_forwards_the_exact_bot_lineup(self):
        run_server = mock.Mock()
        lineup = [{
            'team': 2, 'slot': 4, 'vehicle': 'germany:G12_Ltraktor',
        }]
        with mock.patch.dict(os.environ, launcher_environment({
                windows_server.SERVER_BOT_LINEUP_ENV:
                    '[{"team":2,"slot":4,'
                    '"vehicle":"germany:G12_Ltraktor"}]',
                windows_server.SERVER_BOT_EXCLUDED_VEHICLES_ENV:
                    '["germany:G12_Ltraktor"]',
        }), clear=True), mock.patch.object(
                windows_server, '_load_server',
                return_value=('server_random', run_server)), \
                mock.patch.object(
                    windows_server, '_ensure_windows_firewall_rule'):
            self.assertEqual(0, windows_server.main())

        self.assertEqual(lineup, run_server.call_args.kwargs['bot_lineup'])
        self.assertEqual(
            sorted(set(('germany:G12_Ltraktor',)).union(
                windows_server.RETIRED_BOT_VEHICLES_0922)),
            run_server.call_args.kwargs['bot_excluded_vehicles'])

    def test_invalid_bot_exclusions_do_not_silently_use_an_empty_list(self):
        for value in ('{bad json', '{}', 'null'):
            with self.assertRaises(ValueError):
                windows_server._bot_excluded_vehicles_from_environment({
                    windows_server.SERVER_BOT_EXCLUDED_VEHICLES_ENV: value})

    def test_invalid_exact_bot_lineup_json_fails_before_server_bind(self):
        run_server = mock.Mock()
        with mock.patch.dict(
                os.environ,
                launcher_environment(
                    {windows_server.SERVER_BOT_LINEUP_ENV: '{bad json'}),
                clear=True), \
                mock.patch.object(
                    windows_server, '_load_server',
                    return_value=('server_random', run_server)), \
                mock.patch.object(
                    windows_server,
                    '_ensure_windows_firewall_rule') as ensure, \
                mock.patch.object(windows_server.traceback, 'print_exc'):
            self.assertEqual(1, windows_server.main())

        ensure.assert_not_called()
        run_server.assert_not_called()

    def test_invalid_launcher_team_size_fails_before_server_bind(self):
        run_server = mock.Mock()
        with mock.patch.dict(
                os.environ,
                launcher_environment(
                    {windows_server.SERVER_TEAM1_SIZE_ENV: '16'}),
                clear=True), \
                mock.patch.object(
                    windows_server, '_load_server',
                    return_value=('server_random', run_server)), \
                mock.patch.object(
                    windows_server, '_ensure_windows_firewall_rule') as ensure, \
                mock.patch.object(windows_server.traceback, 'print_exc'):
            self.assertEqual(1, windows_server.main())

        ensure.assert_not_called()
        run_server.assert_not_called()

    def test_source_process_never_checks_or_changes_firewall(self):
        with mock.patch.object(
                windows_server, '_is_frozen_windows_executable',
                return_value=False), \
                mock.patch.object(
                    windows_server, '_windows_firewall_rule_exists') as exists, \
                mock.patch.object(
                    windows_server, '_request_windows_firewall_rule') as request:
            self.assertFalse(
                windows_server._ensure_windows_firewall_rule(28782))

        exists.assert_not_called()
        request.assert_not_called()

    def test_existing_rule_does_not_request_uac_again(self):
        with mock.patch.object(
                windows_server, '_is_frozen_windows_executable',
                return_value=True), \
                mock.patch.object(
                    windows_server, '_windows_firewall_rule_exists',
                    return_value=True) as exists, \
                mock.patch.object(
                    windows_server, '_request_windows_firewall_rule') as request:
            self.assertTrue(
                windows_server._ensure_windows_firewall_rule(28782))

        exists.assert_called_once()
        request.assert_not_called()

    def test_missing_rule_requests_narrow_elevated_netsh_rule(self):
        calls = []

        def shell_execute(*args):
            calls.append(args)
            return 42

        path = r'C:\Games\WoT LAN\wot-0.9.22-offline-battles.exe'
        netsh_path = r'C:\Windows\System32\netsh.exe'
        rule_name = windows_server._windows_firewall_rule_name(path, 28782)

        self.assertTrue(windows_server._request_windows_firewall_rule(
            rule_name, path, 28782, shell_execute=shell_execute,
            netsh_path=netsh_path))
        self.assertEqual(1, len(calls))
        _, verb, executable, arguments, _, _ = calls[0]
        self.assertEqual('runas', verb)
        self.assertEqual(netsh_path, executable)
        self.assertIn('dir=in', arguments)
        self.assertIn('action=allow', arguments)
        self.assertIn('protocol=TCP', arguments)
        self.assertIn('localport=28782', arguments)
        self.assertIn('remoteip=any', arguments)
        self.assertIn('program=' + path, arguments)

    def test_rule_identity_is_stable_across_windows_path_case(self):
        first = windows_server._windows_firewall_rule_name(
            r'C:\Games\WoT\server.exe', 28782)
        second = windows_server._windows_firewall_rule_name(
            r'c:/games/wot/SERVER.EXE', 28782)
        self.assertEqual(first, second)
        self.assertFalse(set('*?[') & set(first))

    def test_rule_lookup_is_bounded_and_uses_literal_safe_identity(self):
        result = mock.Mock(returncode=0)
        runner = mock.Mock(return_value=result)
        powershell_path = (
            r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe')
        rule_name = windows_server._windows_firewall_rule_name(
            r'C:\Games\WoT\server.exe', 28782)

        self.assertTrue(windows_server._windows_firewall_rule_exists(
            rule_name, runner=runner, powershell_path=powershell_path))

        args, kwargs = runner.call_args
        self.assertEqual(powershell_path, args[0][0])
        script = args[0][-1]
        self.assertIn(rule_name, script)
        self.assertIn("$_.Direction -eq 'Inbound'", script)
        self.assertIn("$_.Enabled -eq 'True'", script)
        self.assertIn("$_.Action -eq 'Allow'", script)
        self.assertNotIn('-Direction Inbound', script)
        self.assertNotIn('-Enabled True', script)
        self.assertNotIn('-Action Allow', script)
        self.assertEqual(windows_server.FIREWALL_QUERY_TIMEOUT_SECONDS,
                         kwargs['timeout'])

    def test_uac_cancellation_is_nonfatal(self):
        self.assertFalse(windows_server._request_windows_firewall_rule(
            'test', r'C:\server.exe', 28782,
            shell_execute=lambda *args: 5,
            netsh_path=r'C:\Windows\System32\netsh.exe'))

    def test_netsh_path_comes_from_windows_system_directory(self):
        calls = []

        def get_system_directory(buffer, size):
            calls.append(size)
            buffer.value = r'C:\Windows\System32'
            return len(buffer.value)

        self.assertEqual(
            r'C:\Windows\System32\netsh.exe',
            windows_server._windows_system_netsh_path(
                get_system_directory=get_system_directory))
        self.assertEqual([32768], calls)

    def test_powershell_path_comes_from_windows_system_directory(self):
        def get_system_directory(buffer, size):
            buffer.value = r'C:\Windows\System32'
            return len(buffer.value)

        self.assertEqual(
            r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe',
            windows_server._windows_system_path(
                r'WindowsPowerShell\v1.0\powershell.exe',
                get_system_directory=get_system_directory))

    def test_startup_error_returns_failure_without_hiding_the_traceback(self):
        run_server = mock.Mock(side_effect=OSError('busy'))
        with mock.patch.dict(
                os.environ, launcher_environment(), clear=True), \
                mock.patch.object(
                    windows_server, '_load_server',
                    return_value=('server_random', run_server)), \
                mock.patch.object(
                    windows_server, '_ensure_windows_firewall_rule'), \
                mock.patch.object(
                    windows_server.traceback, 'print_exc') as print_exc:
            self.assertEqual(1, windows_server.main())

        run_server.assert_called_once()
        print_exc.assert_called_once_with()

    def test_packaged_import_error_is_reported(self):
        with mock.patch.object(
                windows_server, '_load_server',
                side_effect=ImportError('missing bundled module')):
            with mock.patch.object(windows_server.traceback,
                                   'print_exc') as print_exc:
                self.assertEqual(1, windows_server.main())

        print_exc.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
