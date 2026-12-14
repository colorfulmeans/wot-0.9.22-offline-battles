"""Persistent native weapon state and outboxes against fixed vectors.

Usage: python2.7 tools/check_native_simulation_weapons.py EXTENSION [CLIENT_SCRIPTS]

The client keeps no Python gun, ammunition or burst law: the Python state
classes only build the initial state that NativeWeapons.install migrates, as
production does. Synthetic descriptors drive only the native store through
the production NativeWeapons facade. Its outputs are compared in order with
tools/native_vectors/simulation_weapons.json, recorded from the reviewed
native build (tools/native_fixed_vectors.py). Floats are recorded to twelve
significant digits and compared within native_fixed_vectors.TOLERANCE;
outputs of the float32 pitch curves compare within FLOAT32_TOLERANCE.

Two production readers remain references: the Python ballistic_intercept
(artillery_controller) and the native-backed calc_pitch_limits. Install
migration, ledger, lifecycle and rejection checks need no recording. This is
host conformance, not BigWorld/Windows physics or frame-pacing acceptance.
"""
from __future__ import print_function
import sys
sys.dont_write_bytecode = True
import imp
import json
import math
import os
import random
import types

HERE = os.path.dirname(os.path.abspath(__file__))
# Yaw-dependent pitch limits are float32 curves. The weapon store rounds them
# with plain float casts, which an i686 x87 host build (no -mfpmath=sse) does
# not apply; outputs derived from the curves then agree to float32 precision.
FLOAT32_TOLERANCE = 2.0 ** -23
RELOAD_FIELDS = ('clip', 'elapsed', 'reload_duration', 'reload_kind',
                 'reload_factor', '_burst_remaining')
AIM_FIELDS = ('current_dispersion_factor', 'aiming_start_factor',
              'aiming_elapsed', 'dispersion', 'motion_dispersion_squared')
EDGE_FIELDS = ('shot_seq', 'burst_group_seq', 'burst_index', 'burst_count',
               'shell_index', 'final', 'due_offset')


def load_sources(path):
    module_dir = os.path.join(path, 'gui', 'mods', 'offline_lan_0922')
    if not os.path.isfile(os.path.join(module_dir, 'bot_runtime.py')):
        module_dir = path
    for name in ('gui', 'gui.mods', 'gui.mods.offline_lan_0922'):
        package = types.ModuleType(name)
        package.__path__ = [module_dir]
        sys.modules[name] = package
    name = 'gui.mods.offline_lan_0922.ai'
    package = types.ModuleType(name)
    package.__path__ = [os.path.join(module_dir, 'ai')]
    sys.modules[name] = package
    from gui.mods.offline_lan_0922 import bot_runtime, native_weapons
    return bot_runtime, native_weapons


def equal(left, right, label):
    if left != right:
        raise AssertionError('%s\nexpected=%r\nnative=%r' % (label, left, right))


def compact(value):
    """Twelve significant digits; the comparison tolerance is far wider."""
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return value
        return float('%.12g' % value)
    if isinstance(value, (list, tuple)):
        return [compact(item) for item in value]
    if isinstance(value, dict):
        return dict((key, compact(item)) for key, item in value.items())
    return value


def listed(value):
    """Tuples as lists, the shape native_fixed_vectors.close expects."""
    if isinstance(value, (list, tuple)):
        return [listed(item) for item in value]
    return value


def descriptor(clip, burst):
    return dict(gun=dict(shotDispersionAngle=0.035, aimingTime=2.2,
                        reloadTime=0.6, clip=(clip, 0.17), burst=burst,
                        shotDispersionFactors=dict(afterShot=2.1,
                                                  afterShotInBurst=0.6,
                                                  turretRotation=0.08),
                        shots=({}, {}, {}), maxAmmo=90),
                chassis=dict(shotDispersionFactors=(0.12, 0.15)))


def inventory(gun, ammo, burst, fields):
    result = dict((name, getattr(gun, name))
                  for name in fields.CONFIG_FIELDS + fields.GUN_FIELDS)
    result['ammo'] = (list(ammo.remaining), ammo.loaded, ammo.next,
                      ammo.reload_pending, ammo.plan_pending)
    result['burst'] = tuple(getattr(burst, name) for name in fields.BURST_FIELDS)
    return result


def reload_row(gun, ammo):
    """Clip, reload clock and ammunition staging of one mirrored actor."""
    return [getattr(gun, name) for name in RELOAD_FIELDS] + [[
        list(ammo.remaining), ammo.loaded, ammo.next, ammo.reload_pending,
        ammo.plan_pending]]


def aim_row(gun, burst, fields):
    """Dispersion clocks and burst schedule of one mirrored actor."""
    return [getattr(gun, name) for name in AIM_FIELDS] + [[
        getattr(burst, name) for name in fields.BURST_FIELDS]]


def state_row(gun, ammo, burst, fields):
    return reload_row(gun, ammo) + aim_row(gun, burst, fields)


def config_row(gun, fields):
    return [getattr(gun, name) for name in fields.CONFIG_FIELDS]


def edge_rows(edges):
    for edge in edges:
        equal(sorted(EDGE_FIELDS), sorted(edge), 'burst edge fields')
    return [[edge[name] for name in EDGE_FIELDS] for edge in edges]


def launch(actor_id, seq, edge, artillery=False):
    result = dict(id=actor_id, fire_seq=seq, shell_index=edge['shell_index'],
                  shot_yaw=0.15, shot_pitch=0.02,
                  class_tag='SPG' if artillery else 'mediumTank',
                  burst_group_seq=edge['burst_group_seq'],
                  burst_index=edge['burst_index'], burst_count=edge['burst_count'],
                  launch_time_us=seq * 123456,
                  launch_pose=(1.0, 2.0, 3.0, 0.1, -0.03, 0.02),
                  shot_origin=(1.1, 2.2, 3.3))
    if artillery:
        result.update(shot_velocity=(10.0, 200.0, 30.0), shot_gravity=10.0,
                      shot_max_distance=1000.0, shot_max_time_ms=1400,
                      shot_proof_key=('launch', actor_id, 'human', 101,
                                      edge['shell_index'], seq,
                                      result['shot_origin'], 0.15, 0.02,
                                      1000.0, 10.0, 1000.0, 1.4))
    return result


def check_long_session_timestamps(source, native, backend):
    """Exercise the real Win32-safe launch payload and immutable outbox."""
    runtime = types.ModuleType('long_session_weapon_fixture')
    actor_id = 41
    params = descriptor(1, (1, 0.0))
    runtime.states = {actor_id: dict(fire_seq=0)}
    runtime._gun_states = {actor_id: source._BotGunState(params)}
    runtime._ammo_states = {actor_id: source._BotAmmoState(params, dict(shells=(
        dict(index=0, kind='armor_piercing', penetration=100),)))}
    runtime._burst_states = {actor_id: source.burst_mechanics.BurstClock()}
    runtime._pending_launches = []
    handle = backend.sim_open(2, 1)
    owner = native.NativeWeapons(runtime, backend, handle).install_all()
    checks = [0]

    def check(expected, actual, label):
        equal(expected, actual, label)
        checks[0] += 1

    timestamps = (2 ** 31, 2 ** 32, 14400 * 1000000,
                  86400 * 1000000 + 123456, 2 ** 53 - 1)
    rejected = (0.5, float('nan'), float('inf'), -float('inf'),
                float(2 ** 53), -float(2 ** 53))
    try:
        for index, timestamp in enumerate(timestamps):
            owner.prepare(actor_id, 2.0, 1.0, 0)
            edges = owner.begin(actor_id, 1, 0.0, 1.0)
            check(1, len(edges), 'long session trigger')
            edge = edges[0]
            record = launch(actor_id, edge['shot_seq'], edge)
            record['launch_time_us'] = timestamp
            row = native._launch_row(record, edge)
            check(float, type(row[1]), 'timestamp input uses a float payload')
            check(timestamp, int(row[1]), 'timestamp input retains every integer bit')
            if index == 0:
                before_state = backend.sim_weapon_snapshot(handle, 1, actor_id)
                before_pending = backend.sim_weapon_pending(handle)
                for invalid in rejected:
                    invalid_record = dict(record, launch_time_us=invalid)
                    invalid_row = native._launch_row(invalid_record, edge)
                    check(float, type(invalid_row[1]), 'invalid timestamp also uses the real serializer')
                    check(None, backend.sim_weapon_commit(
                        handle, 1, actor_id, invalid_row, 1.0, 1),
                        'invalid timestamp rejected at the native bridge')
                    check(before_state, backend.sim_weapon_snapshot(handle, 1, actor_id),
                          'rejected timestamp preserves ammo, reload and burst')
                    check(before_pending, backend.sim_weapon_pending(handle),
                          'rejected timestamp preserves the launch ledger')
            check(True, owner.commit(actor_id, record, edge, 1.0,
                                     runtime.states[actor_id]), 'long session commit')
            raw_pending = backend.sim_weapon_pending(handle)
            check(1, len(raw_pending), 'one long session launch is pending')
            check(float, type(raw_pending[0][3]), 'native timestamp output uses a float payload')
            check(timestamp, int(raw_pending[0][3]), 'native timestamp output is exact')
            pending = owner.pending()
            check(timestamp, pending[0]['launch_time_us'], 'facade restores the exact timestamp')
            check(type(int(timestamp)), type(pending[0]['launch_time_us']),
                  'facade restores the timestamp as an integer')
            check(True, owner.ack(actor_id, edge['shot_seq']), 'long session launch ack')
            check((), owner.pending(), 'ack removes the long session launch')
            check(False, owner.ack(actor_id, edge['shot_seq']), 'duplicate long session ack is harmless')
    finally:
        owner.detach()
        backend.sim_close(handle)
    return checks[0], len(timestamps), len(rejected)


def main():
    extension = os.path.abspath(sys.argv[1])
    source_path = (sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        os.path.dirname(HERE), 'src', 'res', 'scripts', 'client'))
    source, native = load_sources(source_path)
    backend = imp.load_dynamic('offline_math_batch_native', extension)
    sys.path.insert(0, HERE)
    from native_fixed_vectors import Vectors, close
    vectors = Vectors('simulation_weapons')
    # The pitch curves and the barrel ray are native operations as well.
    from gui.mods.offline_lan_0922 import native_math as client_native_math
    client_native_math._backend, client_native_math._attempted = backend, True
    source._bot_default_crew_factors = lambda *args, **kwargs: {}
    source.loadout.modifiers = lambda *args, **kwargs: dict(
        dispersion_factor=1.05, aim_time_factor=1.1, reload_factor=0.95,
        crew_factor=1.0, gun_rotation_factor=1.0)
    # Every mirrored gun field is recorded in exactly one row group.
    equal(sorted(native.GUN_FIELDS), sorted(RELOAD_FIELDS + AIM_FIELDS),
          'recorded gun field groups')
    checks = [0]

    def check(label, value, tolerance=None):
        vectors.check(label, compact(value), tolerance)

    runtime = types.ModuleType('weapon_fixture')
    runtime.states = {}
    runtime._gun_states = {}
    runtime._ammo_states = {}
    runtime._burst_states = {}
    runtime._pending_launches = []
    installed = {}
    for actor_id, clip, burst in ((1, 1, (1, 0.0)), (2, 6, (3, 0.08)),
                                  (3, 4, (4, 0.12)), (4, 1, (1, 0.0)),
                                  (5, 3, (1, 0.0))):
        params = descriptor(clip, burst)
        if actor_id >= 4:
            params['gun'].update(reloadTime=0.1, clip=(clip, 0.1), maxAmmo=1800)
        # The constructors only build the state the native store migrates.
        gun = source._BotGunState(params)
        ammo = source._BotAmmoState(params, dict(shells=(
            dict(index=0, kind='armor_piercing', penetration=100),
            dict(index=1, kind='armor_piercing', penetration=150),
            dict(index=2, kind='high_explosive', penetration=20))))
        clock = source.burst_mechanics.BurstClock()
        installed[actor_id] = inventory(gun, ammo, clock, native)
        runtime._gun_states[actor_id] = gun
        runtime._ammo_states[actor_id] = ammo
        runtime._burst_states[actor_id] = clock
        runtime.states[actor_id] = dict(fire_seq=0)
    handle = backend.sim_open(1, 1)
    owner = native.NativeWeapons(runtime, backend, handle).install_all()

    def mirrors(actor_id):
        return (runtime._gun_states[actor_id], runtime._ammo_states[actor_id],
                runtime._burst_states[actor_id])

    for actor_id in sorted(installed):
        gun, ammo, burst = mirrors(actor_id)
        equal(installed[actor_id], inventory(gun, ammo, burst, native),
              'exact install %d' % actor_id)
        checks[0] += 1
        check('installed config %d' % actor_id, config_row(gun, native))
        # Partially reload and aim each gun through the production phases.
        owner.prepare(actor_id, 0.123, 1.0, 0)
        owner.after_motion(actor_id, 0.1, 2.0, 0.3, 0.1, 1.0, 1.0)
        check('installed clocks %d' % actor_id, state_row(gun, ammo, burst, native))
    rng = random.Random(982341)
    pending = []
    count_launches = 0
    for frame in range(180):
        dt = (0.013, 0.099, 0.2, 0.351)[frame % 4]
        factor = (1.0, 1.3, 0.8)[(frame // 11) % 3]
        for actor_id in sorted(installed):
            gun, ammo, burst = mirrors(actor_id)
            requested = (frame // 7) % 3
            owner.prepare(actor_id, dt, factor, requested)
            check('prepare %d/%d' % (frame, actor_id), reload_row(gun, ammo))
            values = (abs(math.sin(frame) * 8.0), abs(math.cos(frame) * 0.4),
                      rng.uniform(0.0, 0.6), 1.0 + 0.1 * (frame % 3),
                      1.0 + 0.2 * (frame % 2))
            edges = owner.after_motion(actor_id, dt, *values)
            check('after motion %d/%d' % (frame, actor_id),
                  [edge_rows(edges)] + aim_row(gun, burst, native))
            acted = bool(edges)
            if not edges and not burst.active and gun.ready(factor) and ammo.can_fire():
                amount = min(gun.burst_count, ammo.remaining[ammo.loaded], gun.clip)
                if amount > 0:
                    edges = owner.begin(actor_id, amount, gun.burst_interval, factor)
                    check('trigger %d/%d' % (frame, actor_id), [amount, edge_rows(edges)])
                    acted = True
            for edge in edges:
                if frame % 19 == 8 and edge['burst_index'] > 0:
                    check('cancel %d/%d' % (frame, actor_id), owner.cancel(actor_id))
                    break
                record = launch(actor_id, edge['shot_seq'], edge, actor_id == 1)
                if actor_id == 2 and frame % 5 == 0:
                    record['class_tag'] = 'unknown'
                equal(True, owner.commit(actor_id, record, edge, values[3],
                                         runtime.states[actor_id]), 'native atomic commit')
                # The facade publishes the native debit; the ledger must agree.
                record['shells_before_shot'] = runtime.states[actor_id]['shells_before_shot']
                pending.append(record)
                count_launches += 1
                equal(False, owner.enqueue(record), 'same immutable identity is idempotent')
                checks[0] += 2
            if acted:
                check('frame end %d/%d' % (frame, actor_id), state_row(gun, ammo, burst, native))
        equal(tuple(pending), owner.pending(), 'complete frozen outbox')
        checks[0] += 1
        if pending and frame % 3 == 0:
            head = pending[0]
            later = next((row for row in pending if row['id'] == head['id'] and
                          row['fire_seq'] != head['fire_seq']), None)
            if later:
                equal(False, owner.ack(later['id'], later['fire_seq']), 'out-of-order actor ack')
            equal(True, owner.ack(head['id'], head['fire_seq']), 'actor head ack')
            pending.pop(0)
            checks[0] += 1

    # Aim curves, static crossing, yaw limits and dispersion use one phase.
    curves = dict(minPitch=((0.0, -0.25), (1.2, -0.15), (3.1, -0.18), (6.2831854, -0.25)),
                  maxPitch=((0.0, 0.12), (1.2, 0.08), (3.1, 0.11), (6.2831854, 0.12)))
    owner.install_aim(1, curves['minPitch'], curves['maxPitch'], 0.6, 0.3, -0.01)
    aim_names = ('turret_yaw', 'gun_pitch', 'desired_gun_pitch', 'gun_aligned')
    for index in range(80):
        raw_yaw, raw_pitch, dt = rng.uniform(-math.pi, math.pi), rng.uniform(-0.4, 0.25), 0.13
        limited = index % 3 == 0
        target = index % 4 != 0
        valid = index % 11 != 0
        override = (-0.01, -0.01) if index % 9 == 0 else None
        inputs = owner.aim_input(raw_yaw, raw_pitch, dt, target, limited, valid,
                                 -0.8, 0.8, 0.93, 0.7, 0.81, override)
        output = {}
        owner.after_motion(1, dt, 2.0, 0.1, -999.0, 1.0, 1.0, inputs, output)
        equal(sorted(aim_names), sorted(output), 'published aim fields')
        check('fused aim %d' % index, [output[name] for name in aim_names],
              FLOAT32_TOLERANCE)
    # Explicitly cover the old near-aligned window: no first shell while
    # 0.05 rad of traverse or 0.025 rad of elevation still remains.
    owner.install_aim(1, ((0., -.9), (6.2831854, -.9)),
                      ((0., .9), (6.2831854, .9)), .6, .3, None)
    raw_yaw = output['turret_yaw'] + .11
    raw_pitch = output['gun_pitch']
    inputs = owner.aim_input(raw_yaw, raw_pitch, .1, True, False, True,
                             -math.pi, math.pi, 1., 1., 1., None)
    output = {}
    owner.after_motion(1, .1, 0., 0., 0., 1., 1., inputs, output)
    equal(False, output['gun_aligned'], 'unfinished turret cannot fire')
    owner.after_motion(1, .1, 0., 0., 0., 1., 1., inputs, output)
    equal(True, output['gun_aligned'], 'completed turret can fire')
    inputs = owner.aim_input(raw_yaw, raw_pitch + .055, .1, True, False, True,
                             -math.pi, math.pi, 1., 1., 1., None)
    owner.after_motion(1, .1, 0., 0., 0., 1., 1., inputs, output)
    equal(False, output['gun_aligned'], 'unfinished pitch cannot fire')
    owner.after_motion(1, .1, 0., 0., 0., 1., 1., inputs, output)
    equal(True, output['gun_aligned'], 'completed pitch can fire')
    checks[0] += 4
    owner.install_aim(1, curves['minPitch'], curves['maxPitch'], 0.6, 0.3, -0.01)
    for index in range(150):
        yaw = rng.uniform(-math.pi, math.pi)
        # Both readers are native float32 curves of the same envelope.
        close(owner.pitch_limits(1, yaw),
              listed(source.gun_pitch_limits.calc_pitch_limits(yaw, curves)),
              FLOAT32_TOLERANCE, 'float32 curves %d' % index)
        start = (1.0, 3.0, -2.0)
        target = (rng.uniform(-200.0, 200.0), rng.uniform(-15.0, 30.0), rng.uniform(20.0, 400.0))
        velocity = (rng.uniform(-12.0, 12.0), 0.0, rng.uniform(-12.0, 12.0))
        arguments = (start, target, velocity, 750.0, 9.81, -1.4, 1.4, False, 20.0)
        close(owner.ballistic_intercept(*arguments),
              listed(source.ballistics.ballistic_intercept(*arguments)),
              where='intercept %d' % index)
        for base in (None, (0.31, 0.08, 0.94)):
            arguments = (1, 27, index + 1, yaw, -0.15, 0.038, index % 3, index // 3 + 1, base)
            check('frozen entropy scatter %d/%d' % (index, base is not None),
                  owner.scattered_angles(*arguments))
        checks[0] += 2
    # Strict-ready boundary and mode descriptor adoption.
    native_gun, native_ammo, native_burst = mirrors(3)
    check('idle burst cancel', native_burst.cancel(0))
    changed = descriptor(native_gun.clip_size, (4, 0.12))
    changed['gun'].update(reloadTime=1.7, aimingTime=3.4, shotDispersionAngle=0.041)
    previous_duration = native_gun.reload_duration
    check('mode adopt changed', native_gun.adopt_descriptor(changed))
    equal(previous_duration, native_gun.reload_duration, 'mode adopt keeps active reload')
    check('complete adopted state', [config_row(native_gun, native)] +
          state_row(native_gun, native_ammo, native_burst, native))
    native_gun.elapsed = native_gun.duration(0.8)
    equal(False, native_gun.ready(0.8), 'exact duration is not strictly ready')
    # The reload phase completes a reload only strictly after its duration.
    owner.prepare(3, 0.0, 0.8, native_ammo.next)
    equal(True, native_ammo.reload_pending, 'exact duration completes no reload')
    check('strict completion', reload_row(native_gun, native_ammo))
    owner.prepare(3, 1e-9, 0.8, native_ammo.next)
    equal(False, native_ammo.reload_pending, 'an overrun completes the reload')
    check('strict completion overrun', reload_row(native_gun, native_ammo))
    check('ready boundary after descriptor switch',
          state_row(native_gun, native_ammo, native_burst, native))
    # An absolute pair retains double precision, unlike float32 yaw curves.
    fixed = (-0.30000000001, 0.10000000003)
    owner.install_aim(3, (), (), 0.4, 0.3, None, fixed)
    equal(fixed, owner.pitch_limits(3, -0.273), 'absolute pair is not quantized')
    checks[0] += 5
    # A reused identity with changed content must leave the ledger unchanged.
    before = owner.pending()
    if before:
        changed = dict(before[0], shot_yaw=before[0]['shot_yaw'] + 0.01)
        try:
            owner.enqueue(changed)
        except RuntimeError:
            pass
        else:
            raise AssertionError('changed frozen identity was accepted')
        equal(before, owner.pending(), 'ledger unchanged on duplicate conflict')
        equal(False, owner.remove(before[0]['id']), 'pending owner cannot disappear')
        checks[0] += 2
    snapshots = dict((key, inventory(runtime._gun_states[key], runtime._ammo_states[key],
                                     runtime._burst_states[key], native)) for key in installed)
    owner.detach()
    owner.detach()
    for key in installed:
        equal(snapshots[key], inventory(runtime._gun_states[key], runtime._ammo_states[key],
                                        runtime._burst_states[key], native), 'same-round detach state')
    equal(list(before), runtime._pending_launches, 'detach retains admitted outbox')
    backend.sim_close(handle)
    equal(None, backend.sim_weapon_snapshot(handle, 1, 1), 'closed lifetime rejected')
    # Install the detached state into a new generation without a clock reset.
    handle2 = backend.sim_open(1, 2)
    restored = native.NativeWeapons(runtime, backend, handle2).install_all()
    equal(before, restored.pending(), 'same-round outbox migration')
    for key in installed:
        equal(snapshots[key], inventory(runtime._gun_states[key], runtime._ammo_states[key],
                                        runtime._burst_states[key], native), 'same-round state migration')
    restored.detach()
    backend.sim_close(handle2)
    checks[0] += 3 + 2 * len(installed)
    # Failed multi-actor installation must expose no partial facade aliases.
    original_refs = dict(runtime._gun_states)
    original_outbox = list(runtime._pending_launches)
    runtime._gun_states[2].fully_aimed_dispersion = -1.0
    handle3 = backend.sim_open(1, 3)
    failed = native.NativeWeapons(runtime, backend, handle3)
    try:
        failed.install_all()
    except RuntimeError:
        pass
    else:
        raise AssertionError('invalid installation did not fail')
    equal(True, all(runtime._gun_states[key] is value for key, value in original_refs.items()),
          'failed install publishes no aliases')
    failed.detach()
    equal(original_outbox, runtime._pending_launches, 'failed install preserves original outbox')
    backend.sim_close(handle3)
    checks[0] += 2
    timestamp_checks, timestamp_launches, timestamp_rejections = check_long_session_timestamps(
        source, native, backend)
    checks[0] += timestamp_checks
    recorded = vectors.finish()
    print(json.dumps(dict(result='pass', fixed_vectors=recorded, strict_checks=checks[0],
                          physical_launches=count_launches,
                          remaining_pending=len(before), python=sys.version.split()[0],
                          long_session_launches=timestamp_launches,
                          rejected_timestamp_payloads=timestamp_rejections,
                          coverage=dict(
                              fixed_vectors=['gun', 'ammo', 'burst', 'fused_aim', 'scatter',
                                             'descriptor_adoption', 'strict_ready',
                                             'tenth_second_custom_guns',
                                             'pending_reload_retarget',
                                             'unstarted_magazine_retarget'],
                              production_reference=['ballistics', 'float32_curves'],
                              strict=['exact_install_migration', 'immutable_launch_fifo',
                                      'unknown_class_tag', 'near_aligned_window',
                                      'unquantized_absolute_limits', 'detach',
                                      'same_round_migration', 'closed_lifetime',
                                      'atomic_install_failure',
                                      'long_session_launch_timestamps',
                                      'exact_double_timestamp_boundary',
                                      'invalid_timestamp_bridge_rejection'])),
                     sort_keys=True))


if __name__ == '__main__':
    main()
