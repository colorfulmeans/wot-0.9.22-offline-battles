"""A human whose collision body cannot be built still plays the round.

When the worker cannot resolve a human's descriptor, the resolved descriptor
gives no finite chassis body, or that human's effective parameters are
invalid, the human has no collision body for the rest of the round: Bot
traffic, contact motion, ram receipts, the contact
solver, wreck navigation hulls, gun-angle relocation and parking leave the
human out, and nothing replaces the missing body. The start manifest carries
an ``unavailable`` record in place of the body; the LAN server accepts it and
still requires exactly one record for every present player.
"""
import io
import math
import unittest
from contextlib import redirect_stdout
from unittest import mock

import bot_descriptor_resolvers
import bot_state_rows
import native_host
import test_port_0922_battle_runtime as client_fixture
import test_port_0922_bot_runtime as bot_fixture
import vehicle_catalog_fixture
from runtime_bundle_fixture import with_runtime
from test_port_0922_input_ledger import _frame
from test_port_0922_server_projectiles import _player_ram_contact, _state
from test_port_0922_simulation_worker import (
    _Connection, _manifest, _player_hello, _worker_hello)

import lan_battle_server
from lan_battle_server import BattleState, SIMULATION_WORKER_AUTHORITY_ID
import bot_tactics_fixture


VEHICLE = 'ussr:R11_MS-1'
CHASSIS_ERROR = '#1513 chassis hull position is unavailable'
UNAVAILABLE_LOG = 'PLAYER COLLISION BODY unavailable player=%d '
IGNORED_FOR_ROUND = (
    '; Bot traffic, contact, ram damage and parking ignore this vehicle '
    'for the rest of the round')


def setUpModule():
    native_host.install_module()


def _body(player_id, vehicle=VEHICLE):
    return {
        'id': player_id, 'vehicle': vehicle, 'mass': 25000.0,
        'shape': [1.5, 3.5, -0.8, 1.6],
        'ram_profile': {'spall_coefficient': 1.0, 'ramming_bonus': 0.0},
    }


def _unavailable(player_id, unavailable='descriptor', vehicle=VEHICLE):
    return {'id': player_id, 'vehicle': vehicle, 'unavailable': unavailable}


def _manifest_message(state, records):
    return {'round_id': state.round_id, 'bots': [],
            'player_collision_profiles': records}


def _descriptor_without_hull_position():
    """A resolved descriptor whose chassis body cannot be read."""
    descriptor = bot_fixture._combat_descriptor()
    descriptor.chassis = bot_fixture._Strict1513Component(
        hitTester=bot_fixture._HitTester1513(
            (-1.5, -0.8, -3.5), (1.5, 0.8, 3.5)),
        rotationSpeed=0.75,
        rotationIsAroundCenter=True, topRightCarryingPoint=(1.5, 3.5),
        shotDispersionFactors=(0.14, 0.14),
        maxHealth=170, maxRegenHealth=130)
    return descriptor


def _non_finite_descriptor(value):
    """A resolved descriptor whose chassis hit tester has one bad bound."""
    descriptor = bot_fixture._combat_descriptor()
    descriptor.chassis = bot_fixture._Strict1513Component(
        hitTester=bot_fixture._HitTester1513(
            (-1.5, value, -3.5), (1.5, 0.8, 3.5)),
        hullPosition=(0.0, 0.6, 0.0), rotationSpeed=0.75,
        rotationIsAroundCenter=True, topRightCarryingPoint=(1.5, 3.5),
        shotDispersionFactors=(0.14, 0.14),
        maxHealth=170, maxRegenHealth=130)
    return descriptor


class PlayerCollisionUnavailableWorkerTests(unittest.TestCase):
    setUp = bot_fixture.BotRuntimeTests.setUp
    tearDown = bot_fixture.BotRuntimeTests.tearDown

    def _human(self, offset=0):
        return self.module.HUMAN_TARGET_ID_BASE + offset

    @staticmethod
    def _player(player_id, **values):
        row = {
            'id': player_id, 'team': 1, 'vehicle': VEHICLE,
            'vehicle_compact_descr': 'compact-%d' % player_id,
            'x': 0.0, 'y': 0.0, 'z': 0.0, 'yaw': 0.0, 'speed': 0.0,
            'alive': True,
        }
        row.update(values)
        return bot_fixture._admit_player(row)

    def _resolve_all_but(self, runtime, *unresolved):
        """Resolve every human except ``unresolved``; record each request."""
        calls = []
        descriptor = bot_fixture._combat_descriptor()

        def resolve(raw):
            calls.append(int(raw['id']))
            return None if int(raw['id']) in unresolved else descriptor

        runtime.player_descriptor_resolver = resolve
        return calls

    def test_unresolved_descriptor_leaves_no_body_for_the_rest_of_the_round(self):
        calls = self._resolve_all_but(self.runtime, 2)
        raw = self._player(2)
        output = io.StringIO()

        with redirect_stdout(output):
            resolved = self.runtime._player_collision_profile(self._player(1))
            first = self.runtime._player_collision_profile(raw)
            later_frame = self.runtime._player_collision_profile(
                dict(raw, x=5.0, z=-3.0))
            # The resolver would succeed now; the round does not recover.
            self.runtime.player_descriptor_resolver = (
                lambda unused: bot_fixture._combat_descriptor())
            after_recovery = self.runtime._player_collision_profile(raw)

        self.assertEqual(4, len(resolved['shape']))
        self.assertIsNone(first)
        self.assertIsNone(later_frame)
        self.assertIsNone(after_recovery)
        # One request for the failing key: it is not retried every frame.
        self.assertEqual([1, 2], calls)
        self.assertEqual(1, output.getvalue().count(UNAVAILABLE_LOG % 2))
        self.assertIn(
            'PLAYER COLLISION BODY unavailable player=2 vehicle=%s: player '
            'collision descriptor is unavailable%s' % (
                VEHICLE, IGNORED_FOR_ROUND), output.getvalue())

    def test_invalid_effective_params_leave_no_body(self):
        calls = self._resolve_all_but(self.runtime)
        raw = {'id': 2, 'team': 1, 'vehicle': VEHICLE, 'x': 0.0, 'z': 0.0}
        output = io.StringIO()

        with redirect_stdout(output):
            first = self.runtime._player_collision_profile(raw)
            second = self.runtime._player_collision_profile(raw)

        self.assertIsNone(first)
        self.assertIsNone(second)
        self.assertEqual([], calls)
        self.assertEqual(1, output.getvalue().count(UNAVAILABLE_LOG % 2))
        self.assertIn(
            'PLAYER COLLISION BODY unavailable player=2 vehicle=%s: player '
            'effective parameters are missing or invalid%s' % (
                VEHICLE, IGNORED_FOR_ROUND), output.getvalue())

    def test_non_finite_body_leaves_no_body_for_the_rest_of_the_round(self):
        broken = {2: _non_finite_descriptor(float('nan')),
                  3: _non_finite_descriptor(float('inf'))}
        self.runtime.player_descriptor_resolver = (
            lambda raw: broken[int(raw['id'])])
        output = io.StringIO()

        with redirect_stdout(output):
            first = [self.runtime._player_collision_profile(self._player(i))
                     for i in (2, 3)]
            later = [self.runtime._player_collision_profile(self._player(i))
                     for i in (2, 3)]

        self.assertEqual([None, None], first)
        self.assertEqual([None, None], later)
        for player_id in (2, 3):
            self.assertEqual(
                1, output.getvalue().count(UNAVAILABLE_LOG % player_id))
            self.assertIn(
                'PLAYER COLLISION BODY unavailable player=%d vehicle=%s: '
                'player collision body is not finite%s' % (
                    player_id, VEHICLE, IGNORED_FOR_ROUND),
                output.getvalue())

    def test_chassis_error_leaves_no_body_for_the_rest_of_the_round(self):
        broken = _descriptor_without_hull_position()
        self.runtime.player_descriptor_resolver = lambda unused: broken
        chassis_shape = self.module.tank_collision.chassis_shape
        reads = []

        def counted(descriptor):
            reads.append(descriptor)
            return chassis_shape(descriptor)

        output = io.StringIO()
        with mock.patch.object(self.module.tank_collision, 'chassis_shape',
                               counted), redirect_stdout(output):
            first = self.runtime._player_collision_profile(self._player(2))
            later_frame = self.runtime._player_collision_profile(
                self._player(2, x=5.0, z=-3.0))

        self.assertIsNone(first)
        self.assertIsNone(later_frame)
        # One read for the failing key: it is not retried every frame.
        self.assertEqual(1, len(reads))
        self.assertIs(broken, reads[0])
        self.assertEqual(1, output.getvalue().count(UNAVAILABLE_LOG % 2))
        self.assertIn(
            'PLAYER COLLISION BODY unavailable player=2 vehicle=%s: %s%s' % (
                VEHICLE, CHASSIS_ERROR, IGNORED_FOR_ROUND), output.getvalue())

    def test_row_without_a_valid_player_id_is_skipped(self):
        self.runtime.battle_start(self.start)
        own = self.runtime.states[11]
        for player_id in ('two', [2]):
            with self.subTest(player_id=player_id):
                raw = dict(self._player(2), id=player_id)
                output = io.StringIO()
                with redirect_stdout(output):
                    profile = self.runtime._player_collision_profile(raw)
                    neighbours = self.runtime._player_neighbours([raw])
                    bodies = self.runtime._contact_motion_bodies([raw])
                    self.runtime._contact_players = [raw]
                    occupied = self.runtime._physical_parking_occupancy(own)

                self.assertIsNone(profile)
                self.assertEqual([], neighbours)
                self.assertEqual([11], [body['id'] for body in bodies])
                self.assertEqual([], occupied)
                self.assertNotIn('PLAYER COLLISION BODY', output.getvalue())

    def test_body_unavailable_is_logged_once_per_player_per_round(self):
        self._resolve_all_but(self.runtime, 2)
        start = dict(self.start, human_ram_timeline=True, players=[
            self._player(1, z=-60.0), self._player(2, z=60.0)])
        output = io.StringIO()

        with redirect_stdout(output):
            self.runtime.battle_start(start)
            for index in range(4):
                players = [self._player(1, z=-60.0),
                           self._player(2, x=float(index), z=60.0,
                                        alive=index < 2)]
                self.runtime.update(0.04, 1.0 + 0.04 * index, players=players)
            # The next round builds a new BotRuntime and reports again.
            next_round = native_host.bot_runtime(
                self, self.module.BotRuntime, 1,
                **bot_descriptor_resolvers.resolvers(
                    lambda unused: bot_fixture._combat_descriptor()))
            self._resolve_all_but(next_round, 2)
            next_round._player_collision_profile(self._player(2))
            next_round._player_collision_profile(self._player(2))

        self.assertEqual(2, output.getvalue().count(UNAVAILABLE_LOG % 2))
        self.assertEqual(0, output.getvalue().count(UNAVAILABLE_LOG % 1))

    def test_unbuilt_vehicle_profile_log_names_the_rest_of_the_round(self):
        self._resolve_all_but(self.runtime, 2)
        output = io.StringIO()

        with redirect_stdout(output):
            profile = self.runtime._player_vehicle_profile(self._player(2))
            self.runtime._player_vehicle_profile(self._player(2))

        self.assertEqual('unknown', profile['class_tag'])
        self.assertEqual(1, output.getvalue().count(
            'PLAYER VEHICLE PROFILE unavailable player=2 vehicle=%s; class '
            'unknown for the rest of the round\n' % VEHICLE))
        self.assertNotIn('until it builds', output.getvalue())

    def test_start_manifest_gives_one_unavailable_record_per_failed_human(self):
        descriptor = bot_fixture._combat_descriptor()
        calls = []

        def resolve(raw):
            calls.append(int(raw['id']))
            if int(raw['id']) == 3:
                raise RuntimeError('vehicle descriptor mismatch')
            return None if int(raw['id']) == 2 else descriptor

        self.runtime.player_descriptor_resolver = resolve
        start = dict(self.start, human_ram_timeline=True, players=[
            self._player(4), self._player(3), self._player(2),
            {'id': 5, 'team': 1, 'vehicle': VEHICLE},
            self._player(1)])
        output = io.StringIO()

        with redirect_stdout(output):
            outgoing = self.runtime.battle_start(start)
            # Later frames keep the start decision for the same key.
            later = [self.runtime._player_collision_profile(self._player(i))
                     for i in (2, 3)]
            later.append(self.runtime._player_collision_profile(
                {'id': 5, 'team': 1, 'vehicle': VEHICLE}))

        records = outgoing[0]['player_collision_profiles']
        self.assertEqual([1, 2, 3, 4, 5], [row['id'] for row in records])
        self.assertEqual(_unavailable(2), records[1])
        self.assertEqual(_unavailable(3), records[2])
        self.assertEqual(_unavailable(5, 'effective_params'), records[4])
        for row in (records[0], records[3]):
            self.assertEqual(
                {'id', 'vehicle', 'mass', 'shape', 'ram_profile'}, set(row))
        self.assertEqual([None, None, None], later)
        self.assertEqual([4, 3, 2, 1], calls)
        text = output.getvalue()
        for player_id in (1, 4):
            self.assertEqual(0, text.count(UNAVAILABLE_LOG % player_id))
        for player_id in (2, 3, 5):
            self.assertEqual(1, text.count(UNAVAILABLE_LOG % player_id))
        self.assertIn(
            'PLAYER COLLISION BODY unavailable player=3 vehicle=%s: '
            'RuntimeError: vehicle descriptor mismatch%s' % (
                VEHICLE, IGNORED_FOR_ROUND), text)

    def test_start_manifest_gives_an_unavailable_record_for_a_non_finite_body(self):
        descriptor = bot_fixture._combat_descriptor()
        broken = {2: _non_finite_descriptor(float('nan')),
                  3: _non_finite_descriptor(float('inf'))}
        self.runtime.player_descriptor_resolver = (
            lambda raw: broken.get(int(raw['id']), descriptor))
        start = dict(self.start, human_ram_timeline=True, players=[
            self._player(3), self._player(2), self._player(1)])
        output = io.StringIO()

        with redirect_stdout(output):
            outgoing = self.runtime.battle_start(start)
            later = [self.runtime._player_collision_profile(self._player(i))
                     for i in (2, 3)]

        records = outgoing[0]['player_collision_profiles']
        self.assertEqual([1, 2, 3], [row['id'] for row in records])
        self.assertEqual([_unavailable(2), _unavailable(3)], records[1:])
        self.assertEqual(
            {'id', 'vehicle', 'mass', 'shape', 'ram_profile'}, set(records[0]))
        self.assertEqual([None, None], later)
        text = output.getvalue()
        self.assertEqual(0, text.count(UNAVAILABLE_LOG % 1))
        for player_id in (2, 3):
            self.assertEqual(1, text.count(UNAVAILABLE_LOG % player_id))
            self.assertIn(
                'PLAYER COLLISION BODY unavailable player=%d vehicle=%s: '
                'player collision body is not finite%s' % (
                    player_id, VEHICLE, IGNORED_FOR_ROUND), text)

    def test_unreadable_chassis_error_still_leaves_no_body(self):
        # chassis_shape formatted its error with %; on Python 2 a non-ASCII
        # message raised there instead of the RuntimeError that marks the
        # body unavailable.
        class Python2Text(TypeError):
            def __str__(self):
                raise UnicodeEncodeError(
                    'ascii', 'x' + chr(0x6e38), 1, 2,
                    'ordinal not in range(128)')

        fresh = bot_fixture._combat_descriptor()
        self.runtime.player_descriptor_resolver = lambda unused: fresh
        output = io.StringIO()
        with mock.patch.object(self.module.tank_collision, '_bbox',
                               side_effect=Python2Text()), \
                redirect_stdout(output):
            profile = self.runtime._player_collision_profile(self._player(2))

        self.assertIsNone(profile)
        self.assertIn(
            'PLAYER COLLISION BODY unavailable player=2 vehicle=%s: '
            '#1513 vehicle collision descriptor is invalid: Python2Text%s' % (
                VEHICLE, IGNORED_FOR_ROUND), output.getvalue())

    def test_start_manifest_gives_an_unavailable_record_for_a_chassis_error(self):
        descriptor = bot_fixture._combat_descriptor()
        broken = _descriptor_without_hull_position()
        self.runtime.player_descriptor_resolver = (
            lambda raw: broken if int(raw['id']) == 2 else descriptor)
        start = dict(self.start, human_ram_timeline=True, players=[
            self._player(2), self._player(1)])
        output = io.StringIO()

        with redirect_stdout(output):
            outgoing = self.runtime.battle_start(start)
            later = self.runtime._player_collision_profile(self._player(2))

        records = outgoing[0]['player_collision_profiles']
        self.assertEqual([1, 2], [row['id'] for row in records])
        self.assertEqual(_unavailable(2), records[1])
        self.assertEqual(
            {'id', 'vehicle', 'mass', 'shape', 'ram_profile'}, set(records[0]))
        self.assertIsNone(later)
        text = output.getvalue()
        self.assertEqual(0, text.count(UNAVAILABLE_LOG % 1))
        self.assertEqual(1, text.count(UNAVAILABLE_LOG % 2))
        self.assertIn(
            'PLAYER COLLISION BODY unavailable player=2 vehicle=%s: %s%s' % (
                VEHICLE, CHASSIS_ERROR, IGNORED_FOR_ROUND), text)

    def test_worker_manifest_with_unavailable_humans_is_accepted(self):
        self._resolve_all_but(self.runtime, 2)
        start = dict(self.start, human_ram_timeline=True, players=[
            self._player(1), self._player(2),
            {'id': 3, 'team': 1, 'vehicle': VEHICLE}])
        with redirect_stdout(io.StringIO()):
            outgoing = self.runtime.battle_start(start)
        server = _state(players=3)
        server.bot_roster = [dict(row) for row in self.start['bots']]

        accepted = server.update_bot_manifest(
            SIMULATION_WORKER_AUTHORITY_ID, {
                'round_id': server.round_id,
                'bots': bot_state_rows.bots(outgoing[0]),
                'player_collision_profiles':
                    outgoing[0]['player_collision_profiles']})

        self.assertTrue(accepted, server.last_bot_manifest_reject)
        self.assertEqual('', server.last_bot_manifest_reject_code)
        self.assertEqual([1], sorted(server.human_collision_profiles))
        self.assertEqual([11], sorted(server.bot_states))
        self.assertTrue(server.simulation_worker.connected)
        self.assertIsNone(server.battle_result)
        # Both reasons the worker can send are reasons the server accepts.
        self.assertEqual(
            {self.module.PLAYER_COLLISION_UNAVAILABLE_DESCRIPTOR,
             self.module.PLAYER_COLLISION_UNAVAILABLE_EFFECTIVE_PARAMS},
            set(lan_battle_server.HUMAN_COLLISION_UNAVAILABLE_REASONS))

    def _fresh_runtime(self):
        """Another runtime, built the way BotRuntimeTests.setUp builds one."""
        return native_host.bot_runtime(self, self.module.BotRuntime,
            1, **bot_descriptor_resolvers.resolvers(
                lambda unused: bot_fixture._combat_descriptor()),
            adapter_factory=lambda *args: bot_fixture._Adapter(*args),
            direction_probe=lambda *unused: {'clear': True, 'slope': .2},
            ground_probe=lambda *unused: 0.0,
            physics_ground_probe=lambda *unused: 0.0,
            spawn_resolver=bot_fixture._spawn_resolver,
            baked_graph=bot_fixture._graph())

    def test_frames_with_a_human_without_a_body_complete(self):
        # With the start manifest, as in production, frames reuse the start
        # decision; without it the first frame meets the failure itself.
        for timeline in (True, False):
            with self.subTest(human_ram_timeline=timeline):
                runtime = self._fresh_runtime()
                calls = self._resolve_all_but(runtime, 2)
                start = dict(self.start, players=[
                    self._player(1), self._player(2)])
                if timeline:
                    start['human_ram_timeline'] = True
                lookups = []
                lookup = runtime._player_collision_profile

                def spy(raw, lookup=lookup, lookups=lookups):
                    profile = lookup(raw)
                    lookups.append((raw.get('id'), profile is None))
                    return profile

                runtime._player_collision_profile = spy
                requests = []
                with redirect_stdout(io.StringIO()):
                    runtime.battle_start(start)
                    for index in range(6):
                        players = [
                            self._player(1, x=-4.0, z=-40.0),
                            self._player(2, x=4.0, z=float(index),
                                         speed=3.0, alive=index < 3)]
                        runtime.update(
                            0.04, 1.0 + 0.04 * index, players=players)
                        requests.append(len(calls))

                self.assertIn((1, False), lookups)
                self.assertIn((2, True), lookups)
                self.assertNotIn((2, False), lookups)
                # No per-frame retry after the first frame.
                self.assertEqual([requests[0]] * 6, requests)
                self.assertIn(11, runtime.states)

    def test_frames_with_a_human_whose_chassis_errors_complete(self):
        # The start manifest (as in production) or the first frame meets the
        # chassis error; later frames do not read that chassis again.
        for timeline in (True, False):
            with self.subTest(human_ram_timeline=timeline):
                runtime = self._fresh_runtime()
                descriptor = bot_fixture._combat_descriptor()
                broken = _descriptor_without_hull_position()
                runtime.player_descriptor_resolver = (
                    lambda raw, broken=broken, descriptor=descriptor:
                    broken if int(raw['id']) == 2 else descriptor)
                start = dict(self.start, players=[
                    self._player(1), self._player(2)])
                if timeline:
                    start['human_ram_timeline'] = True
                chassis_shape = self.module.tank_collision.chassis_shape
                reads = []

                def counted(value, chassis_shape=chassis_shape,
                            broken=broken, reads=reads):
                    if value is broken:
                        reads.append(value)
                    return chassis_shape(value)

                output = io.StringIO()
                with mock.patch.object(
                        self.module.tank_collision, 'chassis_shape',
                        counted), redirect_stdout(output):
                    runtime.battle_start(start)
                    for index in range(6):
                        players = [
                            self._player(1, x=-4.0, z=-40.0),
                            self._player(2, x=4.0, z=float(index),
                                         speed=3.0, alive=index < 3)]
                        runtime.update(
                            0.04, 1.0 + 0.04 * index, players=players)
                    profile = runtime._player_collision_profile(
                        self._player(2))

                self.assertIsNone(profile)
                self.assertEqual(1, len(reads))
                self.assertEqual(
                    1, output.getvalue().count(UNAVAILABLE_LOG % 2))
                self.assertIn(11, runtime.states)

    def test_traffic_neighbours_leave_out_a_human_without_a_body(self):
        self._resolve_all_but(self.runtime, 2)
        with redirect_stdout(io.StringIO()):
            neighbours = self.runtime._player_neighbours([
                self._player(1, z=10.0), self._player(2, z=-10.0)])

        self.assertEqual([self._human(1)], [row['id'] for row in neighbours])

    def test_contact_motion_bodies_leave_out_a_human_without_a_body(self):
        self.runtime.battle_start(self.start)
        self._resolve_all_but(self.runtime, 2)
        with redirect_stdout(io.StringIO()):
            bodies = self.runtime._contact_motion_bodies([
                self._player(1, z=10.0), self._player(2, z=-10.0)])

        self.assertEqual([11, self._human(1)], [body['id'] for body in bodies])

    def _ram_receipt_runtime(self, resolvable):
        """The pre-correction receipt fixture of test_port_0922_bot_runtime."""
        descriptor = bot_fixture._combat_descriptor()
        descriptor.physics['weight'] = 25000.0
        descriptor.hull.hitTester = bot_fixture._HitTester1513(
            (-1.5, -1.0, -3.5), (1.5, 1.0, 3.5))
        runtime = native_host.bot_runtime(self, self.module.BotRuntime,
            1, **bot_descriptor_resolvers.resolvers(lambda unused: descriptor),
            adapter_factory=lambda *unused, **kwargs: bot_fixture._FixedAdapter(
                bot_fixture.BotRuntimeTests._stationary_command()),
            direction_probe=lambda *unused: {'clear': True, 'slope': 0.0},
            ground_probe=lambda *unused: 0.0,
            physics_ground_probe=lambda *unused: 0.0,
            spawn_resolver=bot_fixture._spawn_resolver,
            baked_graph=bot_fixture._graph())
        runtime.battle_start(self.start)
        if not resolvable:
            runtime.player_descriptor_resolver = lambda unused: None
        current = runtime.states[11]
        current.update(x=0.0, y=0.0, z=6.5, yaw=math.pi,
                       speed=0.0, push_x=0.0, push_z=0.0)
        historical = dict(current, ram_vx=0.0, ram_vz=0.0)
        player = bot_fixture._admit_player({
            'id': 2, 'team': 1, 'vehicle': VEHICLE,
            'x': 0.0, 'y': 0.0, 'z': -2.0, 'yaw': 0.0,
            'speed': 0.0, 'alive': True,
            'ram_contact': {
                'seq': 7, 'bot_id': 11, 'bot_state_revision': 37,
                'presentation_time_us': 150000,
                'native_contact_time_us': 150000,
                'contact_x': 0.0, 'contact_y': 0.0, 'contact_z': 3.25,
                'contact_normal_x': 0.0, 'contact_normal_z': -1.0,
                'contact_armor_player': 20.0, 'contact_armor_bot': 20.0,
                'contact_spall_player': 1.0, 'contact_bonus_player': 0.0,
                'contact_screened_player': False,
                'contact_screened_bot': False,
                'x': 0.0, 'y': 0.0, 'z': 0.0, 'yaw': 0.0,
                'vx': 0.0, 'vy': 0.0, 'vz': 16.0,
                'bot_vx': 0.0, 'bot_vy': 0.0, 'bot_vz': 0.0,
            },
            '_ram_contact_bot_state': historical,
        })
        return runtime, player

    def test_ram_receipt_of_a_human_without_a_body_ends_with_zero_damage(self):
        for resolvable in (True, False):
            with self.subTest(resolvable=resolvable):
                runtime, player = self._ram_receipt_runtime(resolvable)
                with redirect_stdout(io.StringIO()):
                    first = runtime._resolve_human_ram_receipts([player], 10.0)
                    repeated = runtime._resolve_human_ram_receipts(
                        [player], 10.1)
                    settled = runtime._resolve_human_ram_receipts(
                        [dict(player, ram_contact_resolved_seq=7)], 10.2)

                self.assertEqual(1, len(first))
                self.assertEqual((11, 'human', 2, 2, 7), (
                    first[0]['bot_id'], first[0]['target_kind'],
                    first[0]['target_id'], first[0]['ram_contact_player_id'],
                    first[0]['ram_contact_seq']))
                damage = (first[0]['damage_to_bot'],
                          first[0]['damage_to_target'])
                if resolvable:
                    self.assertGreater(min(damage), 0)
                else:
                    self.assertEqual((0, 0), damage)
                self.assertEqual(first, repeated)
                self.assertEqual([], settled)
                self.assertEqual({2: 7}, runtime._human_ram_receipt_seq)

    def test_contact_solver_leaves_out_a_human_without_a_body(self):
        self.runtime.battle_start(self.start)
        self._resolve_all_but(self.runtime, 2)
        rosters = []
        contact_roster = self.module.tank_collision.contact_roster

        def record(tanks, *args, **kwargs):
            rosters.append(sorted(int(tank['id']) for tank in tanks))
            return contact_roster(tanks, *args, **kwargs)

        with redirect_stdout(io.StringIO()), mock.patch.object(
                self.module.tank_collision, 'contact_roster',
                side_effect=record):
            self.runtime._resolve_tank_contacts([
                self._player(1, z=40.0), self._player(2, z=-40.0)], 1.0, 0.1)

        self.assertEqual([[11, self._human(1)]], rosters)

    def test_wreck_without_a_body_is_not_navigation_geometry(self):
        self.runtime.battle_start(self.start)
        self._resolve_all_but(self.runtime, 2)
        grid = self.runtime.navigator.grid
        with redirect_stdout(io.StringIO()), mock.patch.object(
                grid, 'set_static_hulls') as publish:
            self.runtime._publish_static_hulls([
                self._player(1, alive=False, z=40.0),
                self._player(2, alive=False, z=-40.0)])

        hulls = publish.call_args.args[0]
        self.assertEqual([self._human(1)], [
            hull[0] for hull in hulls if hull[0] >= self._human()])

    def test_gun_angle_relocation_ignores_a_human_without_a_body(self):
        self.runtime.battle_start(self.start)
        state = self.runtime.states[11]
        state.update(x=0.0, y=0.0, z=0.0, yaw=0.0, pitch=0.0, roll=0.0)
        self._resolve_all_but(self.runtime, 2)
        self.runtime._contact_players = [
            self._player(1, z=9.0), self._player(2, z=9.0)]

        with redirect_stdout(io.StringIO()):
            blocked = self.runtime._gun_angle_target_fraction(
                state, {'kind': 'human', 'network_id': 1}, 0.0, 20.0)
            ignored = self.runtime._gun_angle_target_fraction(
                state, {'kind': 'human', 'network_id': 2}, 0.0, 20.0)

        self.assertLess(blocked, 1.0)
        self.assertIsNone(ignored)

    def test_parking_occupancy_leaves_out_a_human_without_a_body(self):
        self.runtime.battle_start(self.start)
        own = self.runtime.states[11]
        self._resolve_all_but(self.runtime, 2)
        self.runtime._contact_players = [
            self._player(1, x=10.0), self._player(2, x=-10.0)]

        with redirect_stdout(io.StringIO()):
            occupied = self.runtime._physical_parking_occupancy(own)

        self.assertEqual([(10.0, 0.0, 0.0)],
                         [tuple(entry[1]) for entry in occupied])


class PlayerCollisionUnavailableServerTests(unittest.TestCase):
    @staticmethod
    def _state():
        state = _state(players=2)
        state.bot_roster = []
        return state

    def test_manifest_accepts_an_unavailable_record_in_place_of_a_body(self):
        state = self._state()

        self.assertTrue(state.update_bot_manifest(
            SIMULATION_WORKER_AUTHORITY_ID, _manifest_message(
                state, [_body(1), _unavailable(2)])))

        self.assertEqual('', state.last_bot_manifest_reject_code)
        self.assertEqual([1], sorted(state.human_collision_profiles))
        self.assertEqual((1.5, 3.5, -0.8, 1.6),
                         state.human_collision_profiles[1]['shape'])

    def test_manifest_accepts_every_player_unavailable(self):
        state = self._state()

        self.assertTrue(state.update_bot_manifest(
            SIMULATION_WORKER_AUTHORITY_ID, _manifest_message(state, [
                _unavailable(1), _unavailable(2, 'effective_params')])))

        self.assertEqual({}, state.human_collision_profiles)
        self.assertEqual(SIMULATION_WORKER_AUTHORITY_ID,
                         state.human_collision_profile_authority_id)

    def test_manifest_still_requires_one_record_for_every_present_player(self):
        state = self._state()
        rejected = {
            'missing_record': [_body(1)],
            'missing_unavailable_only': [_unavailable(1)],
            'duplicate_record': [_body(1), _unavailable(1), _unavailable(2)],
            'unknown_reason': [_body(1), _unavailable(2, 'unknown')],
            'reason_not_text': [_body(1), _unavailable(2, True)],
            'reason_number': [_body(1), _unavailable(2, 1)],
            'extra_field': [_body(1), dict(_unavailable(2), mass=25000.0)],
            'wrong_vehicle': [_body(1), _unavailable(2, vehicle='ussr:R04_T-34')],
            'unknown_player': [_body(1), _unavailable(2), _unavailable(9)],
        }
        for name, records in sorted(rejected.items()):
            with self.subTest(case=name):
                self.assertFalse(state.update_bot_manifest(
                    SIMULATION_WORKER_AUTHORITY_ID,
                    _manifest_message(state, records)))
                self.assertEqual('human_collision_profiles',
                                 state.last_bot_manifest_reject_code)
                self.assertEqual({}, state.human_collision_profiles)

        self.assertTrue(state.update_bot_manifest(
            SIMULATION_WORKER_AUTHORITY_ID, _manifest_message(
                state, [_body(1), _unavailable(2)])))

    def test_round_goes_live_with_a_human_whose_body_is_unavailable(self):
        state = BattleState(
            map_name='01_karelia', team1_size=1, team2_size=1,
            bot_tactics_path=bot_tactics_fixture.EMPTY_PATH,
            bot_excluded_vehicles=[])
        worker, error = state.add_simulation_worker(
            _Connection(), ('127.0.0.1', 1000), _worker_hello())
        self.assertIsNone(error)
        player, error = state.add_player(
            _Connection(), ('127.0.0.1', 1001), _player_hello())
        self.assertIsNone(error)
        vehicle_catalog_fixture.publish(state, player.player_id)
        start, error = state.request_start(player.player_id)
        self.assertIsNone(error)

        self.assertTrue(state.update_bot_manifest(
            SIMULATION_WORKER_AUTHORITY_ID, {
                'round_id': state.round_id,
                'bots': _manifest(bot_state_rows.bots(start)),
                'player_collision_profiles': [
                    _unavailable(player.player_id)]}))
        self.assertIsNone(state.mark_battle_ready(
            player.player_id, {'round_id': state.round_id}))
        live = state.mark_battle_ready(
            SIMULATION_WORKER_AUTHORITY_ID, {'round_id': state.round_id})

        self.assertIsNotNone(live)
        self.assertEqual('battle', state.phase)
        self.assertIsNone(state.battle_result)
        self.assertTrue(worker.connected)
        self.assertIs(worker, state.simulation_worker)
        self.assertEqual({}, state.human_collision_profiles)

    def test_human_pair_rams_skip_a_player_without_a_profile(self):
        for profiled in ((1, 2), (1,)):
            with self.subTest(profiled=profiled):
                state = _state(players=2)
                state.human_collision_profile_authority_id = (
                    state.bot_authority_id)
                state.human_collision_profiles = dict(
                    (player_id, dict(_body(player_id),
                                     shape=(1.5, 3.5, -0.8, 1.6)))
                    for player_id in profiled)
                for unused in range(3):
                    for player_id, x in ((1, 0.0), (2, 0.5)):
                        self.assertTrue(state.update_input(
                            player_id, _frame(state, player_id, x=x, z=0.0)))

                state._resolve_human_rams()

                self.assertEqual(
                    [(1, 2)] if len(profiled) == 2 else [],
                    list(state.human_ram_pair_frontiers))
                self.assertEqual({}, state.human_ram_probe_requests)

    def test_ram_armor_results_naming_a_player_without_a_profile_are_refused(self):
        for profiled in ((1, 2), (1,)):
            with self.subTest(profiled=profiled):
                state = _state(players=2)
                state.human_collision_profiles = dict(
                    (player_id, _body(player_id)) for player_id in profiled)
                # A retired pair is the only result accepted without a live
                # request, which isolates the profile check.
                state.human_ram_retired_probe_pairs[1] = (1, 2)

                results = state._validated_human_ram_armors([{
                    'seq': 1, 'first_id': 1, 'second_id': 2,
                    'available': False}])

                if len(profiled) == 2:
                    self.assertIsNotNone(results)
                else:
                    self.assertIsNone(results)

    def test_stack_mass_of_a_player_without_a_profile_is_zero(self):
        state = _state(players=2)
        state.human_collision_profiles = {1: _body(1)}

        self.assertEqual(25000.0, state._stack_actor_mass(('player', 1)))
        self.assertEqual(0.0, state._stack_actor_mass(('player', 2)))

    def test_live_ram_contact_without_a_profile_is_terminally_rejected(self):
        state = self._state()
        self.assertTrue(state.update_bot_manifest(
            SIMULATION_WORKER_AUTHORITY_ID, _manifest_message(
                state, [_body(1), _unavailable(2)])))
        player = state.players[2]
        self.assertTrue(state.update_input(2, _frame(state, 2)))

        self.assertEqual(
            (None, 'missing_collision_profile'),
            state._normalize_ram_contact_envelope(
                player, _player_ram_contact(seq=1)))
        with mock.patch.object(lan_battle_server, '_server_log') as log:
            self.assertTrue(state.update_input(2, _frame(
                state, 2, forward=0.5,
                ram_contacts=[_player_ram_contact(seq=1)])))

        self.assertEqual(2, player.input_seq)
        self.assertEqual(0.5, player.forward)
        self.assertEqual((1, 1), (player.ram_contact_seq,
                                  player.ram_contact_resolved_seq))
        self.assertIn(
            'RAM CONTACT rejected player=2 seq=1 '
            'reason=missing_collision_profile',
            [call.args[0] for call in log.call_args_list])
        self.assertEqual({}, dict(player.ram_contacts))


class DeadPlayerOpenRamReceiptTests(unittest.TestCase):
    """A dead player's frames while one of its ram receipts is still open."""

    def _round(self, record):
        state = _state(players=1)
        state.bot_roster = []
        self.assertTrue(state.update_bot_manifest(
            SIMULATION_WORKER_AUTHORITY_ID, _manifest_message(state, [record])))
        return state, state.players[1]

    @staticmethod
    def _client():
        battle = with_runtime(client_fixture.BattleRuntime(),
                              client_fixture._runtime())
        battle.client = client_fixture._Client()
        return battle

    @staticmethod
    def _ack(battle, state, player):
        battle._ack_local_ram_contacts({'players': [
            state._public_player(player, include_outfits=False)]})

    def test_without_a_profile_later_dead_frames_apply_the_wreck_pose(self):
        state, player = self._round(_unavailable(1))
        battle = self._client()
        self.assertEqual({}, state.human_collision_profiles)

        # Alive, the server ends the receipt at once and the client drops it.
        battle._local_ram_receipts[1] = _player_ram_contact(seq=1)
        with mock.patch.object(lan_battle_server, '_server_log') as log:
            self.assertTrue(state.update_input(1, _frame(
                state, ram_contacts=battle.local_ram_contacts())))
        self._ack(battle, state, player)
        self.assertIn(
            'RAM CONTACT rejected player=1 seq=1 '
            'reason=missing_collision_profile',
            [call.args[0] for call in log.call_args_list])
        self.assertEqual((1, 1), (player.ram_contact_seq,
                                  player.ram_contact_resolved_seq))
        self.assertEqual([], list(battle._local_ram_receipts))

        # The next receipt opens just before death; every frame that carries
        # it arrives after the death commit.
        battle._local_ram_receipts[2] = _player_ram_contact(seq=2)
        player.alive, player.health = False, 0
        for index in range(5):
            contacts = battle.local_ram_contacts()
            self.assertEqual([2], [contact['seq'] for contact in contacts])
            processed = player.input_processed_seq
            self.assertTrue(state.update_input(1, _frame(
                state, wreck_pose=True, x=5.0 + index, z=7.0,
                ram_contacts=contacts)))
            self._ack(battle, state, player)

            # Folded as inactive: no sequence gap, and the wreck pose applies.
            self.assertEqual(processed + 1, player.input_processed_seq)
            self.assertEqual((5.0 + index, 7.0), (player.x, player.z))

        # An inactive frame processes no contact, so receipt 2 stays open on
        # the client, as it does for a player with a profile.
        self.assertEqual((1, 1), (player.ram_contact_seq,
                                  player.ram_contact_resolved_seq))
        self.assertEqual([2], list(battle._local_ram_receipts))
        # The round and the worker are unaffected.
        self.assertEqual('battle', state.phase)
        self.assertIsNone(state.battle_result)
        self.assertTrue(state.simulation_worker.connected)

    def test_with_a_profile_the_same_dead_frames_apply_the_wreck_pose(self):
        state, player = self._round(_body(1))
        battle = self._client()
        self.assertTrue(state.update_input(1, _frame(state)))

        battle._local_ram_receipts[2] = _player_ram_contact(seq=2)
        player.alive, player.health = False, 0
        for index in range(3):
            self.assertTrue(state.update_input(1, _frame(
                state, wreck_pose=True, x=5.0 + index, z=7.0,
                ram_contacts=battle.local_ram_contacts())))
            self._ack(battle, state, player)
            self.assertEqual((5.0 + index, 7.0), (player.x, player.z))

        # The receipt stays open here too; it is harmless because the frame
        # envelope accepts it.
        self.assertEqual([2], [
            contact['seq'] for contact in battle.local_ram_contacts()])

    def test_a_bad_contact_still_rejects_a_dead_frame_without_a_profile(self):
        # Every check of the contact itself runs before the profile check.
        contacts = {
            'malformed_contact': _player_ram_contact(seq=2, contact_x=True),
            'invalid_contact_contract': _player_ram_contact(
                seq=2, contact_screened_player=True),
            'contact_normal_mismatch': _player_ram_contact(
                seq=2, contact_normal_z=1.0),
            'invalid_history_bracket': _player_ram_contact(
                seq=2, bot_history_bracket='bad'),
            'invalid_ram_motion_identity': _player_ram_contact(
                seq=2, bot_ram_motion_seq=0),
            'invalid_track_contact': _player_ram_contact(
                seq=2, track_contacts_player=['not_a_track']),
        }
        for reason, contact in sorted(contacts.items()):
            with self.subTest(reason=reason):
                state, player = self._round(_unavailable(1))
                self.assertTrue(state.update_input(1, _frame(state)))
                self.assertEqual(
                    (None, reason),
                    state._normalize_ram_contact_envelope(player, contact))

                player.alive, player.health = False, 0
                processed = player.input_processed_seq
                self.assertFalse(state.update_input(1, _frame(
                    state, wreck_pose=True, x=5.0, z=7.0,
                    ram_contacts=[contact])))
                # Rejected whole and consumed: no sequence gap, but the wreck
                # pose of this frame is not applied.
                self.assertEqual(processed + 1, player.input_processed_seq)
                self.assertEqual(
                    ('envelope_contacts', 'ram_contacts', True, False),
                    (player.last_input_reject['reason'],
                     player.last_input_reject['field'],
                     player.last_input_reject['consumed'],
                     player.last_input_reject['active']))
                self.assertEqual((0.0, 0.0), (player.x, player.z))


if __name__ == '__main__':
    unittest.main()
