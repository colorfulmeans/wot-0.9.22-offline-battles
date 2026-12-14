import importlib.util
from pathlib import Path
import sys
import types
import unittest


ROOT = Path(__file__).resolve().parents[1]
PORT_ROOT = ROOT
PACKAGE_ROOT = (PORT_ROOT / 'src' / 'res' / 'scripts' / 'client' /
                'gui' / 'mods' / 'offline_lan_0922')
sys.path.insert(0, str(PORT_ROOT / 'server'))

from lan_battle_server import BattleState  # noqa: E402
from server_bot_ai import BotPlanner  # noqa: E402
from effective_params_fixture import bot_default_crew_factors  # noqa: E402
import bot_descriptor_resolvers
import native_host


def setUpModule():
    native_host.install_module()


def _load_bot_runtime():
    for name, path in (
            ('gui', PACKAGE_ROOT.parents[1]),
            ('gui.mods', PACKAGE_ROOT.parents[1]),
            ('gui.mods.offline_lan_0922', PACKAGE_ROOT),
            ('gui.mods.offline_lan_0922.ai', PACKAGE_ROOT / 'ai')):
        if name not in sys.modules:
            module = types.ModuleType(name)
            module.__path__ = [str(path)]
            sys.modules[name] = module
    name = 'gui.mods.offline_lan_0922.bot_runtime'
    sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location(
        name, PACKAGE_ROOT / 'bot_runtime.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _shell(kind, penetration, damage, speed=900.0):
    return {
        'shell': {
            'kind': kind,
            'piercingPower': (penetration, penetration),
            'damage': (damage, damage),
        },
        'speed': speed,
        'gravity': 9.81,
        'maxDistance': 5000.0,
    }


def _descriptor(max_ammo=60, clip=(1,)):
    shots = (
        _shell('ARMOR_PIERCING', 180.0, 300.0),
        _shell('ARMOR_PIERCING_CR', 260.0, 300.0, 1100.0),
        _shell('HIGH_EXPLOSIVE', 60.0, 420.0, 700.0),
    )
    gun = types.SimpleNamespace(
        shots=shots, maxAmmo=max_ammo, reloadTime=1.0, clip=clip,
        shotDispersionAngle=0.03)
    return types.SimpleNamespace(
        gun=gun, turret=types.SimpleNamespace(maxAmmo=max_ammo),
        maxAmmo=max_ammo)


def _profile(class_tag='mediumTank'):
    return {
        'class_tag': class_tag,
        'shells': [
            {'index': 0, 'kind': 'ARMOR_PIERCING',
             'penetration': 180.0, 'damage': 300.0, 'speed': 900.0},
            {'index': 1, 'kind': 'ARMOR_PIERCING_CR',
             'penetration': 260.0, 'damage': 300.0, 'speed': 1100.0},
            {'index': 2, 'kind': 'HIGH_EXPLOSIVE',
             'penetration': 60.0, 'damage': 420.0, 'speed': 700.0},
        ],
    }


def _native_weapon_state(test_case, module, descriptor, profile, state=None,
                         prepare=None, runtime=None):
    """Install a fresh Bot gun, ammunition and burst state natively.

    The round start builds ``_BotGunState``/``_BotAmmoState``/``BurstClock``
    and the native weapon store takes them over. ``prepare(gun, ammo)`` may
    set the fresh Python state first. With ``runtime`` (a BotRuntime) its own
    native simulation installs the Bot; otherwise a bare store does. Return
    the native gun and ammunition facades and the store, whose composite
    operations drive them as production does.
    """
    state = {'id': 11, 'fire_seq': 0} if state is None else state
    # The harness has no #1513 factor chain: the Bot default crew factors.
    original_factors = module.loadout.attribute_factors
    module.loadout.attribute_factors = bot_default_crew_factors
    try:
        gun = module._BotGunState(descriptor)
    finally:
        module.loadout.attribute_factors = original_factors
    ammo = module._BotAmmoState(descriptor, profile)
    if prepare is not None:
        prepare(gun, ammo)
    burst = module.burst_mechanics.BurstClock()
    actor_id = int(state['id'])
    if runtime is None:
        native_host.install(test_case)
        owner, weapons = native_host.native_weapons(
            test_case, {actor_id: (state, gun, ammo, burst)})
    else:
        owner = runtime
        runtime.states[actor_id] = state
        runtime._gun_states[actor_id] = gun
        runtime._ammo_states[actor_id] = ammo
        runtime._burst_states[actor_id] = burst
        weapons = native_host.open_simulation(test_case, runtime).weapons
    return (owner._gun_states[actor_id], owner._ammo_states[actor_id],
            weapons)


def _native_launch(module, weapons, actor_id, edge):
    """The launch BotRuntime freezes for one due burst edge.

    ``_local_launch_record`` builds it from the edge identity, as
    ``_commit_native_burst_edge`` does; no world ray is needed here.
    """
    return module._local_launch_record({
        'id': actor_id, 'fire_seq': edge['shot_seq'],
        'shell_index': edge['shell_index'],
        'burst_group_seq': edge['burst_group_seq'],
        'burst_index': edge['burst_index'],
        'burst_count': edge['burst_count'],
        'shells_before_shot': sum(weapons.actors[actor_id].ammo.remaining),
        'shot_yaw': 0.0, 'shot_pitch': 0.0}, 0)


def _native_shot(module, weapons, actor_id):
    """Trigger and debit one round as BotRuntime._fire does.

    ``begin`` arms the loaded round and returns its due edge; ``commit``
    debits it with the launch frozen from that edge. The aim, lane and world
    gates of ``_fire`` are not part of the ammunition law. Return whether
    the store committed the round.
    """
    edges = weapons.begin(actor_id, 1, 0.0, 1.0)
    return bool(edges) and weapons.commit(
        actor_id, _native_launch(module, weapons, actor_id, edges[0]),
        edges[0], 1.0)


class BotAmmunitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime_module = _load_bot_runtime()
        cls._attribute_factors = cls.runtime_module.loadout.attribute_factors
        cls.runtime_module.loadout.attribute_factors = \
            bot_default_crew_factors

    @classmethod
    def tearDownClass(cls):
        cls.runtime_module.loadout.attribute_factors = cls._attribute_factors

    def test_real_capacity_uses_sixty_thirty_ten_inventory(self):
        ammo = self.runtime_module._BotAmmoState(
            _descriptor(60), _profile())

        self.assertEqual([36, 18, 6], ammo.remaining)
        self.assertEqual(60, sum(ammo.remaining))
        self.assertEqual((0, 0), (ammo.loaded, ammo.next))

    def test_artillery_inventory_is_explosive_led(self):
        ammo = self.runtime_module._BotAmmoState(
            _descriptor(60), _profile('SPG'))

        self.assertEqual([0, 0, 60], ammo.remaining)
        self.assertEqual(60, sum(ammo.remaining))

    def test_latest_ready_single_selection_fires_and_conserves_inventory(self):
        descriptor = bot_descriptor_resolvers.fitted(_descriptor(6))
        runtime = native_host.bot_runtime(self, self.runtime_module.BotRuntime, 1, **bot_descriptor_resolvers.resolvers())
        runtime.round_id = 7
        state = {
            'id': 11, 'fire_seq': 0, 'shell_index': 0,
            'aim_yaw': 0.0, 'gun_pitch': 0.0, 'gun_aligned': True,
            'critical': {}, 'profile': _profile(),
        }
        gun, ammo, weapons = _native_weapon_state(
            self, self.runtime_module, descriptor, _profile(), state,
            lambda gun, ammo: setattr(gun, 'elapsed', 10.0), runtime)
        weapons.prepare(11, 0.0, 1.0, 1)
        weapons.prepare(11, 0.0, 1.0, 1)
        ammo.publish(state)

        self.assertTrue(runtime._fire(
            state, gun, 1.0, descriptor, ammo_state=ammo))

        self.assertEqual(1, state['fire_seq'])
        self.assertEqual(1, state['shell_index'])
        self.assertEqual(1, state['next_shell_index'])
        self.assertEqual([3, 1, 1], state['ammo_remaining'])
        self.assertTrue(state['ammo_reload_pending'])
        self.assertFalse(ammo.can_fire())

        weapons.prepare(11, 1.01, 1.0, 2)
        ammo.publish(state)
        self.assertEqual((2, 2), (
            state['shell_index'], state['next_shell_index']))
        self.assertFalse(state['ammo_reload_pending'])

    def test_autoloader_promotes_planned_shell_only_after_full_reload(self):
        descriptor = _descriptor(12, clip=(3, 0.2))
        gun, ammo, weapons = _native_weapon_state(
            self, self.runtime_module, descriptor, _profile(),
            prepare=lambda gun, ammo: setattr(gun, 'elapsed', 10.0))

        weapons.prepare(11, 0.0, 1.0, 1)
        self.assertTrue(_native_shot(self.runtime_module, weapons, 11))
        self.assertEqual((1, 1, 2), (ammo.loaded, ammo.next, gun.clip))

        # A completed reload clears the pending flag the shot set.
        weapons.prepare(11, 0.21, 1.0, 2)
        self.assertEqual(('intra', False), (gun.reload_kind, ammo.reload_pending))
        self.assertEqual((1, 2, 2), (ammo.loaded, ammo.next, gun.clip))
        self.assertTrue(ammo.can_fire())

        self.assertTrue(_native_shot(self.runtime_module, weapons, 11))
        weapons.prepare(11, 0.21, 1.0, 1)
        self.assertEqual((1, 1, 1), (ammo.loaded, ammo.next, gun.clip))

        self.assertTrue(_native_shot(self.runtime_module, weapons, 11))
        self.assertEqual((0, 'full'), (gun.clip, gun.reload_kind))
        weapons.prepare(11, 1.01, 1.0, 2)
        self.assertEqual(('full', False), (gun.reload_kind, ammo.reload_pending))
        self.assertEqual((2, 2, 3), (ammo.loaded, ammo.next, gun.clip))

    def test_autoloader_exhausted_shell_discards_clip_for_full_reload(self):
        descriptor = bot_descriptor_resolvers.fitted(
            _descriptor(6, clip=(3, 0.2)))
        runtime = native_host.bot_runtime(self, self.runtime_module.BotRuntime, 1, **bot_descriptor_resolvers.resolvers())
        runtime.round_id = 7
        state = {
            'id': 11, 'fire_seq': 0, 'shell_index': 0,
            'aim_yaw': 0.0, 'gun_pitch': 0.0, 'gun_aligned': True,
            'critical': {}, 'profile': _profile(),
        }

        def prepare(gun, ammo):
            ammo.remaining = [1, 2, 3]
            gun.elapsed = 10.0
        gun, ammo, weapons = _native_weapon_state(
            self, self.runtime_module, descriptor, _profile(), state,
            prepare, runtime)

        self.assertTrue(runtime._fire(
            state, gun, 1.0, descriptor, ammo_state=ammo))
        self.assertEqual((0, 'full'), (gun.clip, gun.reload_kind))
        self.assertEqual((0, 1, [0, 2, 3]), (
            ammo.loaded, ammo.next, ammo.remaining))

        # The full reload completes in prepare, which stages the requested
        # shell and refills the clip from that shell's three rounds.
        weapons.prepare(11, 1.01, 1.0, 2)
        self.assertEqual(('full', False), (gun.reload_kind, ammo.reload_pending))
        self.assertEqual((2, 2, 3), (ammo.loaded, ammo.next, gun.clip))
        self.assertTrue(ammo.can_fire())

    def test_server_uses_result_policy_instead_of_paper_armor(self):
        for armor in (0, 40, 150, 210, 900):
            for enabled in (False, True):
                self.assertEqual(0, BotPlanner._shell_index(
                    _profile(), {'armor': armor}, {'aggression': .5},
                    {'ammo_remaining': [30, 20, 10]}, enabled))
                self.assertEqual(2, BotPlanner._shell_index(
                    _profile(), {'armor': armor}, {'aggression': .5},
                    {'ammo_remaining': [30, 20, 10], 'ammo_policy_shell_index': 2}, enabled))
        self.assertEqual(2, BotPlanner._shell_index(
            _profile(), {}, {}, {'ammo_remaining': [0, 0, 10]}))

    def test_server_accepts_only_conserved_shot_decrement(self):
        identity = {
            'id': 11, 'team': 2, 'slot': 0, 'name': 'Bot',
            'vehicle': 'ussr:R11_MS-1', 'max_health': 1000,
            'profile': _profile(),
            'fitting': bot_descriptor_resolvers.wire('ussr:R11_MS-1'),
        }
        previous = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 0, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [30, 20, 10],
            'ammo_reload_pending': False,
        }, identity, None)
        current = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 1, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [29, 20, 10],
            'ammo_reload_pending': True,
        }, identity, previous)

        self.assertTrue(BattleState._validate_bot_ammo_transition(
            previous, current))
        invalid = dict(current, ammo_remaining=[29, 19, 10])
        with self.assertRaisesRegex(
                ValueError, 'inventory is not conserved'):
            BattleState._validate_bot_ammo_transition(previous, invalid)

    def test_server_accepts_planned_fallback_when_shot_exhausts_shell(self):
        identity = {
            'id': 11, 'team': 2, 'slot': 0, 'name': 'Bot',
            'vehicle': 'ussr:R11_MS-1', 'max_health': 1000,
            'profile': _profile(),
            'fitting': bot_descriptor_resolvers.wire('ussr:R11_MS-1'),
        }
        previous = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 0, 'shell_index': 0, 'next_shell_index': 0,
            'ammo_remaining': [1, 20, 10],
            'ammo_reload_pending': False,
        }, identity, None)
        fallback = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 1, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [0, 20, 10],
            'ammo_reload_pending': True,
        }, identity, previous)

        self.assertTrue(BattleState._validate_bot_ammo_transition(
            previous, fallback))

        still_available = dict(previous)
        still_available['ammo_remaining'] = [2, 20, 10]
        consumed = dict(fallback, ammo_remaining=[1, 20, 10])
        self.assertTrue(BattleState._validate_bot_ammo_transition(still_available, consumed))

        last_round = dict(
            previous, shell_index=2, next_shell_index=2,
            burst_shell_index=2, ammo_remaining=[0, 0, 1])
        empty = dict(
            fallback, shell_index=2, next_shell_index=0,
            burst_shell_index=2, ammo_remaining=[0, 0, 0])
        self.assertTrue(BattleState._validate_bot_ammo_transition(
            last_round, empty))

    def test_server_accepts_initial_reload_planning_boundaries(self):
        previous = {
            'fire_seq': 0, 'shell_index': 0, 'next_shell_index': 0,
            'ammo_remaining': [2, 2, 1],
            'ammo_reload_pending': False,
            'clip': 1, 'clip_size': 1,
            'reload_time': 0.1, 'reload_duration': 1.0,
        }
        ready = dict(
            previous, next_shell_index=1,
            reload_time=0.0, reload_duration=1.0)
        self.assertTrue(BattleState._validate_bot_ammo_transition(
            previous, ready))

        fired = dict(
            previous, fire_seq=1, next_shell_index=1,
            ammo_remaining=[1, 2, 1],
            ammo_reload_pending=True,
            reload_time=1.0, reload_duration=1.0)
        self.assertTrue(BattleState._validate_bot_ammo_transition(
            previous, fired))

        not_ready = dict(ready, reload_time=0.05)
        self.assertTrue(BattleState._validate_bot_ammo_transition(previous, not_ready))

    def test_initial_partial_and_empty_magazine_waits_for_first_full_reload(self):
        for inventory in ([1,0],[0,0],[2,0],[3,0]):
            previous=dict(fire_seq=0,shell_index=0,next_shell_index=0,
                ammo_remaining=inventory,ammo_reload_pending=False,
                ammo_magazine_started=False,clip=3,clip_size=3,
                reload_time=60.,reload_duration=60.)
            for remaining in (59.,30.,.1):
                current=dict(previous,reload_time=remaining)
                self.assertTrue(BattleState._validate_bot_ammo_transition(previous,current))
            ready=dict(previous,reload_time=0.,clip=min(3,sum(inventory)))
            self.assertTrue(BattleState._validate_bot_ammo_transition(previous,ready))
            illegal=dict(previous,ammo_remaining=[4,0],reload_time=59.)
            with self.assertRaises(ValueError):
                BattleState._validate_bot_ammo_transition(previous,illegal)

    def test_server_accepts_autoloader_shell_exhaustion_full_reload(self):
        previous = {
            'fire_seq': 0, 'shell_index': 0, 'next_shell_index': 0,
            'ammo_remaining': [1, 2, 3],
            'ammo_reload_pending': False,
            'clip': 3, 'clip_size': 3,
            'reload_time': 0.0, 'reload_duration': 0.2,
        }
        pending = dict(
            previous, fire_seq=1, next_shell_index=1,
            ammo_remaining=[0, 2, 3],
            ammo_reload_pending=True,
            clip=0, reload_time=1.0, reload_duration=1.0)
        self.assertTrue(BattleState._validate_bot_ammo_transition(
            previous, pending))

        ready = dict(
            pending, shell_index=1, next_shell_index=2,
            ammo_reload_pending=False,
            clip=2, reload_time=0.0, reload_duration=1.0)
        self.assertTrue(BattleState._validate_bot_ammo_transition(
            pending, ready))

    def test_server_accepts_unfired_single_retarget_at_or_after_reload(self):
        identity = {
            'id': 11, 'team': 2, 'slot': 0, 'name': 'Bot',
            'vehicle': 'ussr:R11_MS-1', 'max_health': 1000,
            'profile': _profile(),
            'fitting': bot_descriptor_resolvers.wire('ussr:R11_MS-1'),
        }
        pending = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 1, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [29, 20, 10],
            'ammo_reload_pending': True,
            'reload_time': 0.1, 'reload_duration': 1.0,
        }, identity, None)
        ready = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 1, 'shell_index': 1, 'next_shell_index': 2,
            'ammo_remaining': [29, 20, 10],
            'ammo_reload_pending': False,
        }, identity, pending)

        self.assertTrue(BattleState._validate_bot_ammo_transition(
            pending, ready))
        skipped = dict(ready, shell_index=2)
        self.assertTrue(BattleState._validate_bot_ammo_transition(pending, skipped))

        ready_changed = dict(ready, shell_index=2)
        self.assertTrue(BattleState._validate_bot_ammo_transition(ready, ready_changed))

    def test_server_accepts_reload_edge_and_fire_in_one_update(self):
        identity = {
            'id': 11, 'team': 2, 'slot': 0, 'name': 'Bot',
            'vehicle': 'ussr:R11_MS-1', 'max_health': 1000,
            'profile': _profile(),
            'fitting': bot_descriptor_resolvers.wire('ussr:R11_MS-1'),
        }
        previous = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 1, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [29, 20, 10],
            'ammo_reload_pending': True,
            'reload_time': 0.1, 'reload_duration': 1.0,
        }, identity, None)
        current = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 2, 'shell_index': 1, 'next_shell_index': 2,
            'ammo_remaining': [29, 19, 10],
            'ammo_reload_pending': True,
            'reload_time': 1.0, 'reload_duration': 1.0,
        }, identity, previous)

        self.assertTrue(BattleState._validate_bot_ammo_transition(
            previous, current))
        wrong_slot = dict(current, ammo_remaining=[28, 20, 10])
        with self.assertRaisesRegex(
                ValueError, 'inventory is not conserved'):
            BattleState._validate_bot_ammo_transition(previous, wrong_slot)

    def test_server_accepts_partial_clip_reload_and_fire_in_one_update(self):
        previous = {
            'fire_seq': 1, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [0, 2, 10],
            'ammo_reload_pending': True,
            'clip': 0, 'clip_size': 3,
            'reload_time': 1.0, 'reload_duration': 1.0,
        }
        current = dict(
            previous, fire_seq=2, shell_index=1, next_shell_index=2,
            ammo_remaining=[0, 1, 10], ammo_reload_pending=True,
            clip=1)

        self.assertTrue(BattleState._validate_bot_ammo_transition(
            previous, current))

    def test_server_accepts_new_plan_without_mutating_pending_loaded_shell(self):
        identity = {
            'id': 11, 'team': 2, 'slot': 0, 'name': 'Bot',
            'vehicle': 'ussr:R11_MS-1', 'max_health': 1000,
            'profile': _profile(),
            'fitting': bot_descriptor_resolvers.wire('ussr:R11_MS-1'),
        }
        previous = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 1, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [29, 20, 10],
            'ammo_reload_pending': True,
        }, identity, None)
        stable = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 1, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [29, 20, 10],
            'ammo_reload_pending': True,
        }, identity, previous)

        self.assertTrue(BattleState._validate_bot_ammo_transition(
            previous, stable))
        changed = dict(stable, next_shell_index=2)
        self.assertTrue(BattleState._validate_bot_ammo_transition(previous, changed))

    def test_server_distinguishes_intra_clip_and_full_reload_edges(self):
        identity = {
            'id': 11, 'team': 2, 'slot': 0, 'name': 'Bot',
            'vehicle': 'ussr:R11_MS-1', 'max_health': 1000,
            'profile': _profile(),
            'fitting': bot_descriptor_resolvers.wire('ussr:R11_MS-1'),
        }
        initial = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 0, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [30, 20, 10],
            'ammo_reload_pending': False, 'clip': 3, 'clip_size': 3,
        }, identity, None)
        intra_pending = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 1, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [29, 20, 10],
            'ammo_reload_pending': True, 'clip': 2, 'clip_size': 3,
        }, identity, initial)
        self.assertTrue(BattleState._validate_bot_ammo_transition(
            initial, intra_pending))

        intra_ready = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 1, 'shell_index': 0, 'next_shell_index': 2,
            'ammo_remaining': [29, 20, 10],
            'ammo_reload_pending': False, 'clip': 2, 'clip_size': 3,
        }, identity, intra_pending)
        self.assertTrue(BattleState._validate_bot_ammo_transition(
            intra_pending, intra_ready))
        wrong_loaded = dict(intra_ready, shell_index=1)
        with self.assertRaisesRegex(
                ValueError, 'intra-clip reload changed'):
            BattleState._validate_bot_ammo_transition(
                intra_pending, wrong_loaded)

        full_pending = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 2, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [28, 20, 10],
            'ammo_reload_pending': True, 'clip': 0, 'clip_size': 3,
            'reload_time': 1.0, 'reload_duration': 1.0,
        }, identity, None)
        full_ready = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 2, 'shell_index': 1, 'next_shell_index': 2,
            'ammo_remaining': [28, 20, 10],
            'ammo_reload_pending': False, 'clip': 3, 'clip_size': 3,
            'reload_time': 0.0, 'reload_duration': 1.0,
        }, identity, full_pending)
        self.assertTrue(BattleState._validate_bot_ammo_transition(
            full_pending, full_ready))

        full_ready_and_fired = BattleState._sanitize_bot_state({
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 3, 'shell_index': 1, 'next_shell_index': 2,
            'ammo_remaining': [28, 19, 10],
            'ammo_reload_pending': True, 'clip': 2, 'clip_size': 3,
            'reload_time': 0.2, 'reload_duration': 0.2,
        }, identity, full_pending)
        self.assertTrue(BattleState._validate_bot_ammo_transition(
            full_pending, full_ready_and_fired))

    def test_server_rejects_ready_exhausted_loaded_round(self):
        identity = {
            'id': 11, 'team': 2, 'slot': 0, 'name': 'Bot',
            'vehicle': 'ussr:R11_MS-1', 'max_health': 1000,
            'profile': _profile(),
            'fitting': bot_descriptor_resolvers.wire('ussr:R11_MS-1'),
        }
        raw = {
            'id': 11, 'health': 1000, 'alive': True,
            'fire_seq': 1, 'shell_index': 0, 'next_shell_index': 1,
            'ammo_remaining': [0, 20, 10],
            'ammo_reload_pending': False,
        }

        with self.assertRaisesRegex(
                ValueError, 'loaded ammunition is exhausted'):
            BattleState._sanitize_bot_state(raw, identity, None)
        raw['ammo_reload_pending'] = True
        pending = BattleState._sanitize_bot_state(raw, identity, None)
        self.assertTrue(pending['ammo_reload_pending'])


if __name__ == '__main__':
    unittest.main()
