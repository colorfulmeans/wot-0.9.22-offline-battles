import contextlib
import io
import math
import sys
from pathlib import Path
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src/res/scripts/client'))
from gui.mods.offline_lan_0922 import spotting
import test_port_0922_battle_runtime as fixtures
from runtime_bundle_fixture import with_runtime


class LegacyDetectionPointsTests(unittest.TestCase):
    def client_descriptor(self):
        # Exact #1513 client descriptors do not run the IS_CELLAPP block.
        return {
            'chassis': {'hullPosition': (0.2, 0.5, 0.1)},
            'hull': {'turretPositions': ((0, 1.5, -2),),
                     'hitTester': {'bbox': ((-1.5, 0, -3), (1.5, 2, 4), 0)}},
            'turret': {'gunPosition': (0, 0.5, 1),
                       'hitTester': {'bbox': ((-1, 0, -1), (1, 1.5, 1), 0)}},
            'gun': {'staticTurretYaw': None},
        }

    def test_client_builds_all_six_points_without_cell_only_attributes(self):
        descriptor = self.client_descriptor()
        points = spotting.descriptor_check_points(descriptor)
        self.assertEqual(((0, 3.5, 0), (0.2, 2.5, -0.9),
                          (0.2, 1.5, 4.1), (0.2, 1.5, -2.9),
                          (1.7, 2.5, 0.6), (-1.3, 2.5, 0.6)), points)

    def test_rear_turret_does_not_move_the_chassis_observer_back(self):
        descriptor = self.client_descriptor()
        pose = {'position': (100, 10, 100), 'turret_yaw': math.pi}
        static = spotting.vehicle_check_points(descriptor, pose, True, 0)[0]
        dynamic = spotting.vehicle_check_points(descriptor, pose, True, 1)[0]
        self.assertEqual((100, 13.5, 100), static)
        self.assertAlmostEqual(100.2, dynamic[0])
        self.assertAlmostEqual(12.5, dynamic[1])
        self.assertAlmostEqual(97.1, dynamic[2])

    def test_real_client_descriptor_exposes_high_point_above_ridge(self):
        runtime, battle = self.battle()
        runtime.bigworld.wg_collideSegment = lambda space, start, end, mask: (
            None if end.y >= 3.0 else (fixtures._Vector(50, 2, 0),))
        descriptor = self.client_descriptor()
        result = battle._spot_geometry({'position': (0, 0, 0)},
            {'position': (100, 0, 0)}, descriptor, descriptor)
        self.assertTrue(result['line_of_sight'])

    def descriptor(self):
        descriptor = fixtures._Descriptor()
        descriptor.visibilityCheckPoints = (
            (0, 4, 0), (0, 2, 1), (0, 1, 3), (0, 1, -3),
            (2, 2, 0), (-2, 2, 0))
        descriptor.chassis.hullPosition = (0, 0, 0)
        descriptor.hull.turretPositions = ((0, 0, 0),)
        return descriptor

    def battle(self):
        runtime = fixtures._runtime()
        battle = with_runtime(fixtures.BattleRuntime(), runtime)
        battle._avatar = runtime.bigworld.avatar
        battle._clock = lambda: 0.0
        return runtime, battle

    def test_exposed_tall_turret_is_detected_above_a_ridge(self):
        runtime, battle = self.battle()
        rays = []
        def ridge(space, start, end, mask, *args):
            rays.append((start, end))
            return None if end.y >= 3.0 else (fixtures._Vector(50, 2, 0),)
        runtime.bigworld.wg_collideSegment = ridge
        descriptor = self.descriptor()
        descriptor.computeBaseInvisibility = lambda *args: (0.0, 0.0)
        self.assertTrue(battle._spot_line_of_sight(
            ((0, 0, 0), descriptor, None), (100, 0, 0), descriptor))
        self.assertEqual(1, len(rays))  # Open first native checkpoint short-circuits.

    def test_blocked_pairs_have_a_six_ray_bound(self):
        runtime, battle = self.battle()
        rays = []
        def wall(*args):
            rays.append(args)
            return (fixtures._Vector(10, 1, 0),)
        runtime.bigworld.wg_collideSegment = wall
        descriptor = self.descriptor()
        result = battle._spot_geometry({'position': (0, 0, 0)},
            {'position': (100, 0, 0)}, descriptor, descriptor)
        self.assertFalse(result['line_of_sight'])
        self.assertEqual(6, len(rays))

    def test_dynamic_port_tracks_turret_and_hull_yaw(self):
        descriptor = self.descriptor()
        static = spotting.vehicle_check_points(descriptor,
            {'position': (100, 0, 0), 'yaw': math.pi / 2,
             'turret_yaw': math.pi / 2}, observer=True, phase=0)[0]
        dynamic = spotting.vehicle_check_points(descriptor,
            {'position': (100, 0, 0), 'yaw': math.pi / 2,
             'turret_yaw': math.pi / 2}, observer=True, phase=1)[0]
        self.assertEqual((100, 4, 0), static)
        self.assertAlmostEqual(100.0, dynamic[0])
        self.assertAlmostEqual(2.0, dynamic[1])
        self.assertAlmostEqual(-1.0, dynamic[2])

    def test_proxy_still_ignores_a_wall_and_445_ceiling_still_applies(self):
        runtime, battle = self.battle()
        runtime.bigworld.wg_collideSegment = lambda *args: (_ for _ in ()).throw(
            AssertionError('no geometry probe expected'))
        descriptor = self.descriptor()
        observer = ((0, 0, 0), descriptor, None)
        self.assertTrue(battle._spot_line_of_sight(observer, (50, 0, 0), descriptor))
        self.assertFalse(battle._spot_line_of_sight(observer, (446, 0, 0), descriptor))


class ClientRadioPresentationTests(unittest.TestCase):
    def battle(self):
        runtime = fixtures._runtime()
        battle = with_runtime(fixtures.BattleRuntime(), runtime)
        battle.client = fixtures._Client()
        battle._avatar = runtime.bigworld.avatar
        battle._records = {
            'player:1': {'local': True, 'state': {'team': 1, 'alive': True}},
            'bot:9': {'kind': 'bot', 'network_id': 9, 'state': {'team': 2},
                      'presentation': False, 'spot_until': 0.0}}
        return battle

    def contact(self, **overrides):
        row = {'observing_team': 1, 'target_kind': 'bot', 'target_id': 9,
               'visible': True, 'time_left': 10.0, 'visible_by_player_ids': [],
               'visible_by_bot_ids': [11], 'radio_recipients': []}
        row.update(overrides)
        return row

    def test_disconnected_receiver_cannot_use_another_observers_lease(self):
        battle = self.battle()
        contact = self.contact(radio_recipients=[
            {'kind': 'human', 'id': 1, 'time_left': 6.0}])
        message = {'type': 'bot_observation', 'contacts': [contact]}
        battle._apply_team_observation(message, 10.0)
        self.assertEqual(16.0, battle._records['bot:9']['radio_spot_until'])
        contact['radio_recipients'] = []
        battle._apply_team_observation(message, 11.0)
        self.assertEqual(11.0, battle._records['bot:9']['radio_spot_until'])

    def test_a_contact_without_radio_recipients_is_ignored(self):
        battle = self.battle()
        contact = self.contact(visible_by_player_ids=[1])
        del contact['radio_recipients']
        message = {'type': 'bot_observation', 'contacts': [contact]}
        battle._apply_team_observation(message, 10.0)
        self.assertEqual(0.0, battle._records['bot:9']['radio_spot_until'])

    def test_empty_radio_links_clear_prior_ally_minimap_knowledge(self):
        battle = self.battle()
        message = {'type': 'bot_observation', 'contacts': [],
                   'radio_links': [{'kind': 'human', 'id': 1,
                       'allies': [{'kind': 'bot', 'id': 11}]}]}
        battle._apply_team_observation(message, 10.0)
        self.assertEqual({('bot', 11)}, battle._radio_ally_contacts)
        message['radio_links'] = []
        battle._apply_team_observation(message, 11.0)
        self.assertEqual(set(), battle._radio_ally_contacts)

    def two_target_battle(self):
        battle = self.battle()
        battle._records['bot:10'] = {
            'kind': 'bot', 'network_id': 10, 'state': {'team': 2},
            'presentation': False, 'spot_until': 0.0}
        return battle

    def leased(self, target_id, time_left):
        return self.contact(target_id=target_id, radio_recipients=[
            {'kind': 'human', 'id': 1, 'time_left': time_left}])

    BAD_TIMES = (
        ('unreadable', {'time_left': 'soon'}),
        ('unreadable', {'time_left': None}),
        ('not finite', {'time_left': float('nan')}),
        ('not finite', {'time_left': float('inf')}),
        ('out of range', {'time_left': -1.0}),
        ('out of range',
         {'time_left': spotting.MAX_SPOT_MEMORY_SECONDS + 1.0}),
        ('inconsistent with visible', {'visible': False}),
        ('inconsistent with visible', {'time_left': 0.0}),
    )

    def test_a_bad_spot_memory_time_skips_only_its_contact(self):
        for reason, overrides in self.BAD_TIMES:
            with self.subTest(reason=reason, overrides=overrides):
                battle = self.two_target_battle()
                bad = self.leased(9, 6.0)
                bad.update(overrides)
                message = {'type': 'bot_observation',
                           'contacts': [bad, self.leased(10, 4.0)]}
                with contextlib.redirect_stdout(io.StringIO()) as log:
                    battle._apply_team_observation(message, 10.0)
                self.assertEqual(
                    0.0, battle._records['bot:9']['radio_spot_until'])
                self.assertEqual(
                    14.0, battle._records['bot:10']['radio_spot_until'])
                self.assertIn(
                    'skipped the contact for bot 9: its spot memory time '
                    'is %s' % reason, log.getvalue())

    def test_each_bad_time_reason_is_logged_once(self):
        battle = self.two_target_battle()
        unreadable = self.leased(9, 6.0)
        unreadable['time_left'] = 'soon'
        negative = self.leased(10, 4.0)
        negative['time_left'] = -1.0
        message = {'type': 'bot_observation',
                   'contacts': [unreadable, negative, dict(unreadable)]}
        with contextlib.redirect_stdout(io.StringIO()) as log:
            battle._apply_team_observation(message, 10.0)
            battle._apply_team_observation(message, 11.0)
        lines = log.getvalue().splitlines()
        self.assertEqual(2, len(lines))
        self.assertIn('bot 9: its spot memory time is unreadable', lines[0])
        self.assertIn('bot 10: its spot memory time is out of range',
                      lines[1])

    def test_a_bad_spot_memory_time_does_not_fail_the_round(self):
        battle = self.two_target_battle()
        battle.state = 'running'
        battle._start_message = {'round_id': 7}
        battle._clock = lambda: 10.0
        failures = []
        battle._fail = failures.append
        bad = self.leased(9, 6.0)
        bad['time_left'] = float('nan')
        message = {'type': 'bot_observation', 'round_id': 7,
                   'contacts': [bad, self.leased(10, 4.0)]}
        with contextlib.redirect_stdout(io.StringIO()):
            battle.on_bot_observation(message)
        self.assertEqual([], failures)
        self.assertEqual('running', battle.state)
        self.assertEqual(0.0, battle._records['bot:9']['radio_spot_until'])
        self.assertEqual(14.0, battle._records['bot:10']['radio_spot_until'])

    def observe(self, battle, message, now=10.0):
        with contextlib.redirect_stdout(io.StringIO()) as log:
            battle._apply_team_observation(message, now)
        return log.getvalue()

    BAD_IDS = (None, 'one', float('nan'), float('inf'), [1])

    def test_a_bad_radio_link_id_skips_only_that_row(self):
        for bad in self.BAD_IDS:
            with self.subTest(id=bad):
                battle = self.battle()
                message = {'type': 'bot_observation', 'contacts': [],
                           'radio_links': [
                               {'kind': 'human', 'id': bad,
                                'allies': [{'kind': 'bot', 'id': 12}]},
                               {'kind': 'human', 'id': 1,
                                'allies': [{'kind': 'bot', 'id': 11}]}]}
                log = self.observe(battle, message)
                self.assertEqual({('bot', 11)}, battle._radio_ally_contacts)
                self.assertIn('team observation skipped a radio link row: '
                              'its id is unreadable', log)

    def test_a_bad_ally_id_skips_only_that_ally(self):
        for bad in self.BAD_IDS:
            with self.subTest(id=bad):
                battle = self.battle()
                message = {'type': 'bot_observation', 'contacts': [],
                           'radio_links': [{'kind': 'human', 'id': 1,
                               'allies': [{'kind': 'bot', 'id': bad},
                                          {'kind': 'human', 'id': 3},
                                          {'kind': 'bot', 'id': 11}]}]}
                log = self.observe(battle, message)
                self.assertEqual({('player', 3), ('bot', 11)},
                                 battle._radio_ally_contacts)
                self.assertIn('skipped an ally row of the radio link for '
                              'player 1: its id is unreadable', log)

    def test_a_bad_observing_team_skips_only_its_contact(self):
        for bad in self.BAD_IDS:
            with self.subTest(observing_team=bad):
                battle = self.two_target_battle()
                contact = self.leased(9, 6.0)
                contact['observing_team'] = bad
                log = self.observe(battle, {
                    'type': 'bot_observation',
                    'contacts': [contact, self.leased(10, 4.0)]})
                self.assertEqual(
                    0.0, battle._records['bot:9']['radio_spot_until'])
                self.assertEqual(
                    14.0, battle._records['bot:10']['radio_spot_until'])
                self.assertIn('team observation skipped a contact: its '
                              'observing team is unreadable', log)

    def test_a_bad_target_id_skips_only_its_contact(self):
        for bad in self.BAD_IDS:
            with self.subTest(target_id=bad):
                battle = self.two_target_battle()
                contact = self.leased(9, 6.0)
                contact['target_id'] = bad
                log = self.observe(battle, {
                    'type': 'bot_observation',
                    'contacts': [contact, self.leased(10, 4.0)]})
                self.assertEqual(
                    0.0, battle._records['bot:9']['radio_spot_until'])
                self.assertEqual(
                    14.0, battle._records['bot:10']['radio_spot_until'])
                self.assertIn('team observation skipped a contact: its '
                              'target id is unreadable', log)

    def test_a_bad_radio_recipient_id_skips_only_that_row(self):
        for bad in self.BAD_IDS:
            with self.subTest(id=bad):
                battle = self.battle()
                contact = self.contact(radio_recipients=[
                    {'kind': 'human', 'id': bad, 'time_left': 9.0},
                    {'kind': 'human', 'id': 1, 'time_left': 6.0}])
                log = self.observe(battle, {'type': 'bot_observation',
                                            'contacts': [contact]})
                self.assertEqual(
                    16.0, battle._records['bot:9']['radio_spot_until'])
                self.assertIn('skipped a radio recipient row of the contact '
                              'for bot 9: its id is unreadable', log)

    BAD_RADIO_TIMES = (
        ('unreadable', 'soon'),
        ('unreadable', None),
        ('not finite', float('nan')),
        ('not finite', float('inf')),
        ('out of range', -1.0),
        ('out of range', spotting.MAX_SPOT_MEMORY_SECONDS + 1.0),
    )

    def test_a_bad_radio_recipient_time_skips_only_that_row(self):
        for reason, bad in self.BAD_RADIO_TIMES:
            with self.subTest(reason=reason, time_left=bad):
                battle = self.battle()
                contact = self.contact(radio_recipients=[
                    {'kind': 'human', 'id': 1, 'time_left': bad},
                    {'kind': 'human', 'id': 1, 'time_left': 3.0}])
                log = self.observe(battle, {'type': 'bot_observation',
                                            'contacts': [contact]})
                self.assertEqual(
                    13.0, battle._records['bot:9']['radio_spot_until'])
                self.assertIn('skipped a radio recipient row of the contact '
                              'for bot 9: its spot memory time is %s'
                              % reason, log)

    def test_each_bad_row_reason_is_logged_once(self):
        battle = self.two_target_battle()
        bad_team = self.leased(9, 6.0)
        bad_team['observing_team'] = 'blue'
        bad_rows = self.contact(target_id=10, radio_recipients=[
            {'kind': 'human', 'id': 'one', 'time_left': 2.0},
            {'kind': 'human', 'id': 1, 'time_left': float('nan')},
            {'kind': 'human', 'id': 1, 'time_left': 4.0}])
        message = {'type': 'bot_observation',
                   'contacts': [bad_team, bad_rows, dict(bad_team),
                                dict(bad_rows)],
                   'radio_links': [
                       {'kind': 'human', 'id': 'one'},
                       {'kind': 'human', 'id': 1,
                        'allies': [{'kind': 'bot', 'id': 'x'},
                                   {'kind': 'bot', 'id': 'y'}]}]}
        with contextlib.redirect_stdout(io.StringIO()) as log:
            battle._apply_team_observation(message, 10.0)
            battle._apply_team_observation(message, 11.0)
        lines = log.getvalue().splitlines()
        self.assertEqual(5, len(lines))
        for expected, line in zip((
                'skipped a radio link row: its id is unreadable',
                'skipped an ally row of the radio link for player 1: its id '
                'is unreadable',
                'skipped a contact: its observing team is unreadable',
                'skipped a radio recipient row of the contact for bot 10: '
                'its id is unreadable',
                'skipped a radio recipient row of the contact for bot 10: '
                'its spot memory time is not finite'), lines):
            self.assertIn(expected, line)
        self.assertEqual(15.0, battle._records['bot:10']['radio_spot_until'])

    def test_a_bad_contact_does_not_hide_the_local_vehicle_from_sixth_sense(
            self):
        battle = self.battle()
        observed = []
        battle._sixth_sense = types.SimpleNamespace(
            observe=lambda visible, now: observed.append(visible))
        message = {'type': 'bot_observation', 'contacts': [
            {'target_kind': 'human', 'target_id': 'me',
             'observing_team': 2, 'fresh': True},
            {'target_kind': 'human', 'target_id': 1,
             'observing_team': None, 'fresh': True},
            {'target_kind': 'human', 'target_id': 1,
             'observing_team': 2, 'fresh': True}]}
        with contextlib.redirect_stdout(io.StringIO()) as log:
            self.assertTrue(battle._observe_local_vehicle(message, 10.0))
            self.assertTrue(battle._observe_local_vehicle(message, 10.4))
        self.assertEqual([True, True], observed)
        lines = log.getvalue().splitlines()
        self.assertEqual(2, len(lines))
        self.assertIn('Sixth Sense observation skipped a contact: its target '
                      'id is unreadable', lines[0])
        self.assertIn('Sixth Sense observation skipped the contact for '
                      'player 1: its observing team is unreadable', lines[1])

    def test_bad_rows_and_contacts_do_not_fail_the_round(self):
        battle = self.two_target_battle()
        battle.state = 'running'
        battle._start_message = {'round_id': 7}
        battle._clock = lambda: 10.0
        failures = []
        battle._fail = failures.append
        observed = []
        battle._sixth_sense = types.SimpleNamespace(
            observe=lambda visible, now: observed.append(visible))
        bad_team = self.leased(9, 6.0)
        bad_team['observing_team'] = 'blue'
        good = self.contact(target_id=10, radio_recipients=[
            {'kind': 'human', 'id': None, 'time_left': 9.0},
            {'kind': 'human', 'id': 1, 'time_left': 'soon'},
            {'kind': 'human', 'id': 1, 'time_left': 4.0}])
        sixth = {'target_kind': 'human', 'target_id': 'me',
                 'observing_team': 2, 'fresh': True}
        message = {'type': 'bot_observation', 'round_id': 7,
                   'radio_links': [
                       {'kind': 'human', 'id': 'one'},
                       {'kind': 'human', 'id': 1,
                        'allies': [{'kind': 'bot', 'id': None},
                                   {'kind': 'bot', 'id': 11}]}],
                   'contacts': [bad_team, good, sixth]}
        with contextlib.redirect_stdout(io.StringIO()):
            battle.on_bot_observation(message)
        self.assertEqual([], failures)
        self.assertEqual('running', battle.state)
        self.assertEqual(0.0, battle._records['bot:9']['radio_spot_until'])
        self.assertEqual(14.0, battle._records['bot:10']['radio_spot_until'])
        self.assertEqual({('bot', 11)}, battle._radio_ally_contacts)
        self.assertEqual([False], observed)


if __name__ == '__main__':
    unittest.main()
