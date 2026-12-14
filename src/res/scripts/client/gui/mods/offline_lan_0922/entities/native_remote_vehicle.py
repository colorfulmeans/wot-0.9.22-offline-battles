"""Exact-#1513 stock presentation for remote ``Vehicle`` entities.

The retail entity owns its CompoundAppearance, WGVehicleFilter and
PyTrackScroll.  The LAN server still owns gameplay poses: #1513 exposes no
legal transform setter for a client-created remote Vehicle, so the copied
physics pose is published through the same narrow compatibility overlay used
by the local tank. Only the visible client presents remote vehicles this way;
the hidden worker uses the compound-only implementation in remote_vehicle.py.
"""

from __future__ import print_function

import math
import sys
import os

from gui.mods.offline_lan_0922.entities.remote_vehicle import (
    _RemoteShotPresenter, _blend_angle, _component_aim_angles,
    _write_changed_pose, _native_ypr,
    clear_ground_decal_visibility_state, close_stock_presentation_extras,
    set_model_attachment_visibility)
from gui.mods.offline_lan_0922.error_text import _error_text



def _activate_revealed_engine(entity, detailed):
    import BigWorld
    from constants import ARENA_PERIOD
    from vehicle_systems.components import engine_state
    avatar = BigWorld.player()
    arena = getattr(avatar, 'arena', None)
    if detailed is None or arena is None:
        return False
    period = arena.period
    if period == ARENA_PERIOD.BATTLE:
        # This is the exact stock hook for a vehicle first presented mid-battle.
        engine_state.checkEngineStart(detailed, period)
    elif period == ARENA_PERIOD.PREBATTLE:
        engine_state.notifyEngineOnArenaPeriodChange(
            detailed, period, arena.periodEndTime, BigWorld.serverTime())
    else:
        return False
    sys.stdout.write('[Offline LAN 0.9.22] ENGINE_AUDIO reveal id=%s period=%s start_requested=True\n' %
                     (getattr(entity, 'id', '?'), period))
    return True


def _audio_rebuild_log(entity, phase, **values):
    """Diagnostics cannot retire a working native sound owner."""
    try:
        fields = ' '.join('%s=%r' % (key, values[key]) for key in sorted(values))
        sys.stdout.write('[Offline LAN 0.9.22] AUDIO_REBUILD_R11 id=%s phase=%s %s\n' %
                         (getattr(entity, 'id', '?'), phase, fields))
    except Exception:
        pass


def _activate_new_audio_owner(entity, appearance, audition):
    """R11 trial: activate ONLY a freshly assembled receiver on an active parent.

    Stock initial construction activates the parent system before startSystems
    attaches the sound model.  A hot-added receiver misses that explicit parent
    transition.  The pinned native VehicleAudition exposes activate(); the AD
    traces do NOT prove whether native addComponent already activates it. This
    is a one-variable lifecycle trial, not an assertion about that C++ code.

    An unavailable/raising activation must not destroy the otherwise usable
    R9D2 receiver (which supplies GUN as well as ENGINE). Do not toggle old
    components, restart the engine, or write any SoundObject.volume field.
    """
    if os.environ.get('OFFLINE_LAN_0922_CLIENT_MODE') == 'simulation_worker':
        return 'worker_skipped'
    if bool(getattr(entity, 'isPlayerVehicle', False)):
        return 'player_skipped'
    if getattr(appearance, 'engineAudition', None) is not audition:
        return 'owner_changed'
    if not bool(getattr(appearance, 'activated', False)):
        _audio_rebuild_log(entity, 'activate_skipped', reason='parent_not_active')
        return 'parent_not_active'
    try:
        activate = getattr(audition, 'activate', None)
        if not callable(activate):
            _audio_rebuild_log(entity, 'activate_unavailable', keep_receiver=True)
            return 'unavailable'
        _audio_rebuild_log(entity, 'activate_begin', owner=id(audition),
                           parent_active=True)
        activate()
    except Exception as error:
        _audio_rebuild_log(entity, 'activate_error', error_type=type(error).__name__,
                           error=_error_text(error), keep_receiver=True)
        return 'error'
    _audio_rebuild_log(entity, 'activate_returned', owner=id(audition),
                       audible_not_verified=True)
    return 'returned'


def _audio_owner_is_current(entity, appearance, audition, detailed, model):
    alive = getattr(entity, 'isAlive', None)
    alive = alive() if callable(alive) else bool(alive)
    return (alive and getattr(entity, 'inWorld', False) and
            getattr(entity, 'isStarted', False) and
            getattr(entity, 'appearance', None) is appearance and
            getattr(appearance, 'engineAudition', None) is audition and
            getattr(appearance, 'detailedEngineState', None) is detailed and
            getattr(appearance, 'compoundModel', None) is model and
            getattr(appearance, '_offlineLANMutedEngine', None) is None)


def set_engine_audible(entity, audible):
    """Retire hidden sound owners and assemble a fresh one on reveal.

    A Svarog component wrapper cannot transfer ownership twice. Keeping the
    Python wrapper after ComponentDescriptor removal does not keep its native
    component alive; re-adding it triggers the #1513 py_systems.cpp assertion
    "This wrapper own nothing" seen in report 83fea4595275. Retain only the
    live appearance generation, never the removed wrapper or its callbacks.
    """
    if bool(getattr(entity, 'isPlayerVehicle', False)):
        return False
    appearance = getattr(entity, 'appearance', None)
    if appearance is None:
        return False
    saved = getattr(appearance, '_offlineLANMutedEngine', None)
    audition = getattr(appearance, 'engineAudition', None)
    detailed = getattr(appearance, 'detailedEngineState', None)
    if not audible:
        if audition is None:
            return saved is not None
        # Publish ownership before the ComponentDescriptor can re-enter.
        from gui.mods.offline_lan_0922 import engine_audio
        engine_audio.install_appearance_cleanup(type(appearance))
        appearance._offlineLANMutedEngine = (
            detailed, getattr(appearance, 'compoundModel', None))
        if detailed is not None:
            engine_audio.suspend(appearance)
        appearance.engineAudition = None
        return True
    if saved is None:
        return False
    alive = getattr(entity, 'isAlive', None)
    alive = alive() if callable(alive) else bool(alive)
    model = getattr(appearance, 'compoundModel', None)
    if (not alive or not getattr(entity, 'inWorld', False) or
            audition is not None or detailed is not saved[0] or
            model is not saved[1]):
        # Death/model rebuilding may already have installed a new owner.
        appearance._offlineLANMutedEngine = None
        return False
    if not getattr(entity, 'isStarted', False):
        # startVisual will replay the visibility gate once the owner is live.
        return False
    # Consume the request before a native assembly call can re-enter Python.
    appearance._offlineLANMutedEngine = None
    try:
        from vehicle_systems import model_assembler
        import DataLinks

        sensor = appearance.waterSensor
        weapon_energy = appearance._CompoundAppearance__weaponEnergy
        if detailed is None or model is None or sensor is None:
            raise RuntimeError('stock engine-audition inputs are unavailable')
        underwater = DataLinks.createBoolLink(sensor, 'isUnderWater')
        in_water = DataLinks.createBoolLink(sensor, 'isInWater')
        # Use the installed client's assembler for vehicle-specific sounds,
        # speed/track/flying links, siege sounds and its NPC update period.
        try:
            model_assembler.assembleVehicleAudition(False, appearance)
        except Exception:
            # Assembly may assign a new owner and then fail. This partial
            # receiver belongs to this attempt and must remain retryable.
            audition = getattr(appearance, 'engineAudition', None)
            raise
        audition = appearance.engineAudition
        # Complete the stock vehicle_assembler / __startSystems bindings.
        audition.setIsUnderwaterInfo(underwater)
        audition.setIsInWaterInfo(in_water)
        # Only this newly-created receiver is touched.  Initial/continuous
        # visible owners never enter this branch.  Follow stock initial order:
        # component activation, model connection, then engine event delivery.
        activation = _activate_new_audio_owner(entity, appearance, audition)
        if not _audio_owner_is_current(entity, appearance, audition, detailed, model):
            _audio_rebuild_log(entity, 'superseded', at='activation')
            return False
        audition.setWeaponEnergy(weapon_energy)
        audition.attachToModel(model)
        if not _audio_owner_is_current(entity, appearance, audition, detailed, model):
            _audio_rebuild_log(entity, 'superseded', at='model_attach')
            return False
        model_assembler.subscribeEngineAuditionToEngineState(
            audition, detailed)
        # The observer retained native start/state events while the audition
        # was absent. Seed the NEW sound owner after model/water attachment;
        # another start request alone cannot transfer an already-running state.
        from gui.mods.offline_lan_0922 import engine_audio
        relay = engine_audio.register(appearance)
        if relay is not None:
            relay.bind(audition, detailed)
            if relay.last_start is None:
                _activate_revealed_engine(entity, detailed)
        # These are availability checks, NOT a claim that the audio device
        # played an event. Failure of diagnostics does not remove the owner.
        sources = {}
        try:
            from vehicle_systems.tankStructure import TankSoundObjectsIndexes
            for name in ('ENGINE', 'GUN'):
                sources[name.lower()] = audition.getSoundObject(
                    getattr(TankSoundObjectsIndexes, name)) is not None
        except Exception as error:
            sources['probe_error'] = type(error).__name__
        _audio_rebuild_log(entity, 'complete', activation=activation,
                           receiver_present=appearance.engineAudition is audition,
                           sources=sources, audible_not_verified=True)
    except Exception as error:
        # A Python-side assembly/binding failure is local to this sound
        # owner. Retire any partial component and let a later reveal retry;
        # never put an old wrapper back or abort the model visibility edge.
        if (getattr(entity, 'appearance', None) is appearance and
                getattr(appearance, 'detailedEngineState', None) is detailed and
                getattr(appearance, 'compoundModel', None) is model and
                getattr(entity, 'inWorld', False) and
                getattr(entity, 'isStarted', False) and
                (getattr(appearance, 'engineAudition', None) is audition or
                 getattr(appearance, 'engineAudition', None) is None)):
            if detailed is not None:
                from gui.mods.offline_lan_0922 import engine_audio
                engine_audio.suspend(appearance)
            appearance.engineAudition = None
            appearance._offlineLANMutedEngine = saved
        if not getattr(appearance, '_offlineLANEngineRestoreReported', False):
            appearance._offlineLANEngineRestoreReported = True
            sys.stdout.write(
                '[Offline LAN 0.9.22] remote engine sound rebuild failed: '
                '%s\n' % _error_text(error))
        return False
    return True


def set_draw_visibility(entity, visible):
    """Use the stock compound gate so a hidden tank cannot cast a shadow."""
    show = getattr(entity, 'show', None)
    appearance = getattr(entity, 'appearance', None)
    change_visibility = getattr(appearance, 'changeVisibility', None)
    if not callable(show) or not callable(change_visibility):
        raise RuntimeError(
            '#1513 native vehicle visibility gate is unavailable')
    visible = bool(visible)
    if not visible:
        # Retire effect timelines while their sound/node owners are still
        # live. Audio retirement below then follows the unchanged R11 path.
        close_stock_presentation_extras(appearance, False)
    set_engine_audible(entity, visible)
    # Vehicle.show controls the model draw pass while CompoundAppearance owns
    # the compound, stickers and crashed-track visibility.  Keep both native
    # layers symmetric: the initial enemy gate may already have selected the
    # shadow-only pass, which changeVisibility(True) cannot restore by itself.
    show(visible)
    change_visibility(visible)
    # Neither of those two stock layers touches the model's attachment draw
    # flag, so every node-bound effect (fire, smoke, exhaust, ground dust)
    # keeps drawing over a hidden tank.  Gate the attachments too.
    set_model_attachment_visibility(
        getattr(appearance, 'compoundModel', None), visible)
    # That flag is one unproven native property.  Close the stock owners it
    # would have covered directly as well: the ground occlusion decals, the
    # camera-distance dust/exhaust selectors and the terrain track marks,
    # which are a separate component and no attachment at all.
    if visible:
        close_stock_presentation_extras(appearance, True)
    return True


def present_shot_impulse(math_module, appearance, direction, impulse):
    """Feed one retail hull shot impulse through a stock CompoundAppearance.

    Exact #1513 ``Vehicle.showDamageFromShot`` passes the first decoded hit
    point's world-space axis and ``shotEffects[effectsIndex]['targetImpulse']``
    to ``CompoundAppearance.receiveShotImpulse(dir, impulse)``.  That method
    skips a damaged model, forwards to ``swingingAnimator.receiveShotImpulse``
    and to ``CrashedTracksController.receiveShotImpulse``, which is a no-op in
    this build.  The native animator method only accumulates ``dir * impulse``
    into its own shot-swinging vector, so a live stock animator is the whole
    requirement: it reads no filter, physics body, node or model.  Stock
    dereferences ``swingingAnimator`` without a guard, so a missing animator
    must be rejected here instead of raising inside stock code.
    """
    if appearance is None or getattr(
            appearance, 'swingingAnimator', None) is None:
        return False
    receive = getattr(appearance, 'receiveShotImpulse', None)
    if not callable(receive):
        return False
    try:
        impulse = float(impulse)
        if hasattr(direction, 'x'):
            values = [float(direction.x), float(direction.y),
                      float(direction.z)]
        else:
            values = [float(direction[index]) for index in range(3)]
    except (AttributeError, IndexError, KeyError, TypeError, ValueError,
            OverflowError):
        return False
    if impulse <= 0.0 or math.isnan(impulse) or math.isinf(impulse):
        return False
    if any(math.isnan(value) or math.isinf(value) for value in values):
        return False
    length = math.sqrt(sum(value * value for value in values))
    if length <= 1.0e-6:
        return False
    # Retail's direction is a hit component's transformed unit axis and the
    # native accumulator scales it by the impulse.  Normalise this runtime's
    # contact direction rather than rejecting a denormalised one, so the
    # rocking magnitude stays the retail impulse.
    receive(math_module.Vector3(values[0] / length, values[1] / length,
                                values[2] / length), impulse)
    return True


class _AimTarget(object):

    def __init__(self, math_module):
        self.turretMatrix = math_module.Matrix()
        self.turretMatrix.setIdentity()
        self.gunMatrix = math_module.Matrix()
        self.gunMatrix.setIdentity()


class _NativeRemoteState(object):

    def __init__(self, bigworld, math_module, compatibility, data_links,
                 position, rotation, capability_report=None):
        self._bigworld = bigworld
        self._capability_report = capability_report
        self._math = math_module
        self._compatibility = compatibility
        self._data_links = data_links
        self.position = math_module.Vector3(position)
        self.yaw, self.pitch, self.roll = _native_ypr(
            (rotation[2], rotation[1], rotation[0]))
        self.speed = 0.0
        self.turn_speed = 0.0
        # Keep stable callable objects alive for the native #1513 data-link
        # setters.  Re-reading a bound method would create a temporary object.
        self._vehicle_speed_link = self._read_vehicle_speed
        self._vehicle_rotation_speed_link = \
            self._read_vehicle_rotation_speed
        self.velocity = math_module.Vector3(0.0, 0.0, 0.0)
        self.acceleration = math_module.Vector3(0.0, 0.0, 0.0)
        self._last_pose_time = None
        # The model is bound directly to this matrix: SnapshotSync already
        # supplies a remote pose on every render frame.
        self.matrix = math_module.Matrix()
        self._write_matrix(self.matrix)
        self._identity_placing_compensation = math_module.Matrix()
        self._identity_placing_compensation.setIdentity()
        self.aim = _AimTarget(math_module)
        self._aim_relative_yaw = None
        self._aim_gun_pitch = None
        self.entity = None
        self.model_changed = None
        self.track_scroll = None
        self.track_mode = None
        self._track_feed = None
        self._track_feed_hidden = False
        self.track_outcome = 'never fed'
        self.track_written = None
        self.presentation_capabilities = {}
        self.presentation_errors = {}
        self._capabilities_changed = False

    def _write_matrix(self, matrix):
        previous = getattr(self, '_matrix_pose', None)
        # A failed rotation/translation pair may have changed the provider.
        # The next sample must repair it even if it returns to the old pose.
        self._matrix_pose = None
        self._matrix_pose = _write_changed_pose(
            matrix, self.position, (self.yaw, self.pitch, self.roll),
            previous)

    def _write_aim_pitch(self, gun_pitch):
        gun_pitch = float(gun_pitch)
        if gun_pitch == self._aim_gun_pitch:
            return False
        self.aim.gunMatrix.setRotateYPR((0.0, gun_pitch, 0.0))
        self._aim_gun_pitch = gun_pitch
        return True

    def _rebind_provider(self):
        """Move every stock motion consumer to this pose matrix."""
        entity = getattr(self, 'entity', None)
        if entity is None or getattr(entity, 'model', None) is None:
            return False
        entity.model.matrix = self.matrix
        self._track_feed = None
        self._bind_stock_motion()
        self._publish_pose()
        return True

    def reconcile_wreck_pose(self, now=None, force=False):
        """Restore a dead compound whose native death writer retained an old pose.

        Never change physics or the pose stream. Read the actual compound,
        then rebind the already-owned provider only on a proved mismatch.
        """
        entity = self.entity
        if not self._engine_owns_entity():
            return False
        alive = getattr(entity, 'isAlive', None)
        if (alive() if callable(alive) else bool(alive) if alive is not None
                else float(getattr(entity, 'health', 1.0)) > 0.0):
            return False
        model = getattr(entity, 'model', None)
        if model is None:
            return False
        stamp = float(now) if now is not None else 0.0
        previous = getattr(self, '_wreck_pose_probe', None)
        if (not force and previous is not None and previous[0] is model and
                0.0 <= stamp-previous[1] < .5):
            return False
        def point(value):
            return (float(value.x), float(value.y), float(value.z))
        expected = self._math.Matrix(self.matrix)
        actual = self._math.Matrix(model.matrix)
        target = point(expected.translation)
        before = point(actual.translation)
        position_error = math.sqrt(sum((a-b)**2 for a,b in zip(before,target)))
        axis_error = max(abs(a-b) for index in range(3)
            for a,b in zip(point(actual.applyToAxis(index)),
                           point(expected.applyToAxis(index))))
        self._wreck_pose_probe = (model,stamp)
        if position_error <= .001 and axis_error <= .0001:
            return False
        # Death/model callbacks can replace or copy the provider after the
        # final pose was deduplicated. Bind the current model, never an old one.
        model.matrix = self.matrix
        after = self._math.Matrix(model.matrix)
        after_position = point(after.translation)
        verified = (all(abs(a-b) <= .001 for a,b in zip(after_position,target)) and
            all(abs(a-b) <= .0001 for index in range(3)
                for a,b in zip(point(after.applyToAxis(index)),
                               point(expected.applyToAxis(index)))))
        from ..native_input_diagnostics import write_json_record
        write_json_record('WRECK POSE',dict(entity=int(entity.id),phase='rebind',
            expected=target,before=before,after=after_position,
            position_error=position_error,axis_error=axis_error,verified=verified,
            forced=bool(force),provider=type(self.matrix).__name__))
        return verified

    def _engine_owns_entity(self):
        entity = self.entity
        if entity is None:
            return False
        entities = getattr(self._bigworld, 'entities', None)
        lookup = getattr(entities, 'get', None)
        if not callable(lookup):
            return False
        try:
            return (lookup(int(entity.id)) is entity and
                    bool(getattr(entity, 'inWorld', False)) and
                    bool(getattr(entity, 'isStarted', False)))
        except (AttributeError, KeyError, TypeError, ValueError,
                ReferenceError):
            return False

    def _record_capability(self, name, available, error=None):
        if self.presentation_capabilities.get(name) is not bool(available):
            self._capabilities_changed = True
        self.presentation_capabilities[name] = bool(available)
        if error is None:
            self.presentation_errors.pop(name, None)
        elif name not in self.presentation_errors:
            self.presentation_errors[name] = _error_text(error)
        entity = self.entity
        if entity is not None and self._engine_owns_entity():
            entity._offlinePresentationCapabilities = \
                self.presentation_capabilities
            entity._offlinePresentationErrors = self.presentation_errors
        return bool(available)

    def _publish_capabilities(self):
        """Report the binding outcome once each set of records is complete.

        ``_bind_stock_motion`` fills five records one at a time, so reporting
        every write would publish partial sets.  Call this at the two stable
        points instead: after the initial rebind and after the first belt
        write settles the engine-owned record.
        """
        # update_tracks reaches this on every belt write, so the steady
        # state must cost one boolean test rather than a dict sort.
        if not self._capabilities_changed:
            return False
        self._capabilities_changed = False
        if not callable(self._capability_report):
            return False
        try:
            return bool(self._capability_report(self))
        except Exception:
            # update_tracks runs under an optional-feature guard that retires
            # belt animation for the whole round on an exception.  A failed
            # diagnostic write must never cost the presentation, and it
            # cannot report its own failure, so stop reporting instead.
            self._capability_report = None
            return False

    def _read_vehicle_speed(self):
        return float(self.speed)

    def _read_vehicle_rotation_speed(self):
        return float(self.turn_speed)

    def _bind_stock_motion(self):
        """Rebind stock #1513 presentation components to copied LAN motion."""
        entity = self.entity
        appearance = getattr(entity, 'appearance', None)
        if appearance is None:
            return False

        detailed = getattr(appearance, 'detailedEngineState', None)
        engine_ready = False
        if detailed is not None:
            # Motion state remains live while its sound component is absent.
            # A newly assembled audition reads these same links on reveal.
            try:
                # #1513 accepts a callable here.  DataLinks.createFloatLink
                # only supports native data-link owners; passing this plain
                # Python state creates an empty std::function and crashes the
                # next DetailedEngineState update with bad_function_call.
                from gui.mods.offline_lan_0922 import engine_audio
                engine_ready = engine_audio.bind_motion(
                    appearance, self._vehicle_speed_link,
                    self._vehicle_rotation_speed_link)
            except Exception as error:
                self._record_capability(
                    'engine_audio_motion', False, error)
        if engine_ready:
            self._record_capability('engine_audio_motion', True)
        elif 'engine_audio_motion' not in self.presentation_errors:
            self._record_capability(
                'engine_audio_motion', False,
                'stock DetailedEngineState is unavailable')

        swinging = getattr(appearance, 'swingingAnimator', None)
        if swinging is not None:
            restore = None
            try:
                restore = (
                    swinging.placingCompensationMatrix,
                    swinging.worldMatrix)
                # CompoundAppearance initially binds this to the entity's
                # native filter matrices.  Our model is driven by the copied
                # LAN pose matrix whose root already contains the
                # authoritative ground pitch and roll.  Keep acceleration
                # rocking on that provider, but replace the stale native
                # placing compensation so ground placement is applied once.
                swinging.placingCompensationMatrix = \
                    self._identity_placing_compensation
                swinging.worldMatrix = self.matrix
                self._record_capability('body_swinging', True)
            except Exception as error:
                rollback_errors = []
                if restore is not None:
                    for name, value in (
                            ('placingCompensationMatrix', restore[0]),
                            ('worldMatrix', restore[1])):
                        try:
                            setattr(swinging, name, value)
                        except Exception as rollback_error:
                            rollback_errors.append('%s: %s' % (
                                name, _error_text(rollback_error)))
                if rollback_errors:
                    error = RuntimeError('%s; rollback failed: %s' % (
                        _error_text(error), '; '.join(rollback_errors)))
                self._record_capability('body_swinging', False, error)
        else:
            self._record_capability(
                'body_swinging', False,
                'stock SwingingAnimator is unavailable')

        # CompoundAppearance.activate binds the stock LodCalculator after it
        # links the compound to the entity filter.  We replace that compound
        # matrix with the copied LAN provider after stock activation, so the
        # old position link would otherwise remain at the filter's spawn pose.
        # WheelsAnimator, suspension and other stock components share this LOD
        # state; belts can keep scrolling through PyTrackScroll while the
        # wheels themselves stop updating once the camera leaves that stale
        # position.  Repeat #1513's exact public binding for our provider.
        lod = getattr(appearance, 'lodCalculator', None)
        link_translation = getattr(
            self._data_links, 'linkMatrixTranslation', None)
        setup_position = getattr(lod, 'setupPosition', None)
        lod_ready = False
        if callable(link_translation) and callable(setup_position):
            try:
                setup_position(link_translation(self.matrix))
                lod_ready = True
            except Exception as error:
                self._record_capability(
                    'stock_motion_lod', False, error)
        if lod_ready:
            self._record_capability('stock_motion_lod', True)
        elif 'stock_motion_lod' not in self.presentation_errors:
            self._record_capability(
                'stock_motion_lod', False,
                'stock LodCalculator/DataLinks are unavailable')

        wheels = getattr(appearance, 'wheelsAnimator', None)
        suspension = getattr(appearance, 'suspension', None)
        if suspension is None:
            suspension = getattr(appearance, 'leveredSuspension', None)
        self._record_capability(
            'stock_wheels', wheels is not None,
            None if wheels is not None else
            'stock WheelsAnimator is unavailable')
        self._record_capability(
            'stock_suspension', suspension is not None,
            None if suspension is not None else
            'stock suspension is unavailable')
        self._publish_capabilities()
        return bool(engine_ready or swinging is not None or
                    wheels is not None or suspension is not None)

    def _publish_pose(self):
        entity = self.entity
        if entity is None:
            return False
        self._compatibility.set_vehicle_pose_overlay(
            entity, self.position, self.yaw, self.matrix,
            self.speed, self.turn_speed, self.velocity, self.acceleration)
        return True

    def _update_motion(self, previous_position, previous_yaw, now):
        velocity = self._math.Vector3(0.0, 0.0, 0.0)
        acceleration = self._math.Vector3(0.0, 0.0, 0.0)
        speed = 0.0
        turn_speed = 0.0
        if now is not None:
            now = float(now)
            previous_time = self._last_pose_time
            if previous_time is not None and now > previous_time:
                elapsed = now - previous_time
                velocity = (self.position - previous_position).scale(
                    1.0 / elapsed)
                acceleration = (velocity - self.velocity).scale(
                    1.0 / elapsed)
                # BigWorld's yaw zero points down the model's +Z axis.
                speed = (float(velocity.x) * math.sin(self.yaw) +
                         float(velocity.z) * math.cos(self.yaw))
                turn_speed = _blend_angle(
                    previous_yaw, self.yaw, 1.0) - previous_yaw
                turn_speed /= elapsed
            self._last_pose_time = now
        self.velocity = velocity
        self.acceleration = acceleration
        self.speed = float(speed)
        self.turn_speed = float(turn_speed)

    def settle_motion(self, now=None):
        """Clear pose-derived motion after the rendered pose stops changing."""
        if now is not None:
            self._last_pose_time = float(now)
        self.velocity = self._math.Vector3(0.0, 0.0, 0.0)
        self.acceleration = self._math.Vector3(0.0, 0.0, 0.0)
        self.speed = 0.0
        self.turn_speed = 0.0
        if self.entity is not None:
            self._publish_pose()
        return True

    def attach(self, entity):
        self.entity = entity
        entity._offlineNativeRemote = True
        entity.targetCaps = []
        entity._offlineNativeMarkerVisible = bool(getattr(
            entity, '_offlineNativeMarkerVisible', True))
        entity._offlineNativeDrawVisible = bool(getattr(
            entity, '_offlineNativeDrawVisible', True))
        entity._offlineNativeMotionState = self
        entity._aim_yaw = self.yaw
        entity._gun_pitch = 0.0
        entity.team = int(entity.publicInfo['team'])
        entity.bw_entity_id = int(entity.id)
        entity.set_pose = self.set_pose
        entity.set_aim = self.set_aim
        entity.settle_motion = self.settle_motion
        entity.reconcile_wreck_pose = self.reconcile_wreck_pose
        entity.update_tracks = self.update_tracks
        entity.track_scroll_readback = self.track_scroll_readback
        entity.track_feed_state = self.track_feed_state
        entity.model.matrix = self.matrix
        self._publish_pose()
        appearance = entity.appearance
        self.track_scroll = getattr(
            appearance, '_CompoundAppearance__trackScrollCtl', None)
        entity.track_scroll = self.track_scroll
        setup = getattr(appearance, 'setupGunMatrixTargets', None)
        if not callable(setup):
            raise RuntimeError(
                '#1513 CompoundAppearance aim-target boundary is unavailable')
        setup(self.aim)
        self._bind_stock_motion()

        def on_model_changed(*unused_args, **unused_kwargs):
            if self.entity is not None and self.entity.appearance is not None:
                self._rebind_provider()
                self.entity.appearance.setupGunMatrixTargets(self.aim)
                # Stock may replace the scroll controller together with the
                # chassis fashion.  Re-read it at that lifecycle boundary and
                # make the next 20 Hz feed replay both engine mode and speed.
                self.track_scroll = getattr(
                    self.entity.appearance,
                    '_CompoundAppearance__trackScrollCtl', None)
                self.entity.track_scroll = self.track_scroll
                self.track_mode = None
                self._track_feed = None
                # CompoundAppearance may replace the model after damage or a
                # streaming refresh.  Stock startVisual makes that replacement
                # visible again, so restore the runtime-owned spotting gates
                # after every relink without touching marker registration.
                set_draw_visibility(self.entity, bool(getattr(
                    self.entity, '_offlineNativeDrawVisible', True)))
                # The runtime owns cursor selection using the current pose.
                # A refreshed model must not restore the native picker.
                self.entity.targetCaps = []

        changed = getattr(appearance, 'onModelChanged', None)
        if changed is not None:
            changed += on_model_changed
            self.model_changed = on_model_changed
        return entity

    def set_pose(self, position, rotation, unused_relax_time=None, now=None):
        yaw, pitch, roll = _native_ypr(
            (rotation[2], rotation[1], rotation[0]))
        previous_position = self.position
        previous_yaw = self.yaw
        self.position = self._math.Vector3(position)
        self.roll = roll
        self.pitch = pitch
        self.yaw = yaw
        self._write_matrix(self.matrix)
        self._update_motion(previous_position, previous_yaw, now)
        entity = self.entity
        if entity is not None:
            entity._aim_yaw = getattr(entity, '_aim_yaw', self.yaw)
            self._publish_pose()
        return True

    def set_aim(self, hull_yaw, aim_yaw, gun_pitch):
        relative = ((float(aim_yaw) - float(hull_yaw) + math.pi) %
                    (2.0 * math.pi) - math.pi)
        raw_gun_pitch = float(gun_pitch)
        descriptor = getattr(self.entity, 'typeDescriptor', None)
        component_yaw, component_pitch = _component_aim_angles(
            descriptor, relative, raw_gun_pitch)
        if component_yaw != self._aim_relative_yaw:
            self.aim.turretMatrix.setRotateYPR((
                component_yaw, 0.0, 0.0))
            self._aim_relative_yaw = component_yaw
        self._write_aim_pitch(component_pitch)
        entity = self.entity
        if entity is not None:
            entity._aim_yaw = float(aim_yaw)
            entity._gun_pitch = raw_gun_pitch
        return True

    def present_hit_impulse(self, direction, impulse):
        """Rock the hull like retail, only while stock still owns the model."""
        if not self._engine_owns_entity():
            # Once BigWorld releases the PyEntity, reading ``appearance`` can
            # already dereference freed native memory.
            return False
        if self.presentation_capabilities.get('body_swinging') is not True:
            # This runtime rebinds the stock animator's world matrix to the
            # copied LAN provider.  Without that proven rebind the animator
            # is either absent or still swinging around a stale spawn pose.
            return False
        return present_shot_impulse(
            self._math, getattr(self.entity, 'appearance', None),
            direction, impulse)

    def update_tracks(self, left, right, mode):
        entity = self.entity
        if entity is None:
            self.track_outcome = 'detached'
            return False
        if not self._engine_owns_entity():
            # Once BigWorld releases the PyEntity, even reading a component
            # can dereference native memory.  Record the fallback state only
            # in Python and leave every engine object untouched.
            self.presentation_capabilities[
                'engine_owned_track_motion'] = False
            self.presentation_errors.setdefault(
                'engine_owned_track_motion',
                'BigWorld no longer owns the Vehicle entity')
            self.track_outcome = 'not engine owned'
            return False
        appearance = getattr(entity, 'appearance', None)
        if appearance is None:
            self.track_outcome = 'no appearance'
            return False
        left = float(left)
        right = float(right)
        # Retail owns no presentation writer for a vehicle the client cannot
        # see: an unspotted or out-of-AOI entity is simply absent.  A LAN
        # remote never leaves AOI, so this runtime is that writer and must
        # stop driving belt speed and engine mode while the tank is hidden.
        # Settle the belts once on the hide edge, then feed nothing.
        hidden = not bool(getattr(entity, '_offlineNativeDrawVisible', True))
        if hidden:
            if self._track_feed_hidden:
                # The belts are already settled behind a hidden compound, so
                # the caller's authoritative speed is deliberately not fed.
                self.track_outcome = 'hidden and settled'
                return False
            self._track_feed_hidden = True
            left = 0.0
            right = 0.0
            self._track_feed = None
        elif self._track_feed_hidden:
            # The reveal must replay both the engine mode and the belt speed,
            # so drop the dedupe caches that would otherwise swallow it.
            self._track_feed_hidden = False
            self._track_feed = None
            self.track_mode = None
        flying = getattr(appearance, 'flyingInfoProvider', None)
        left_contact = not bool(getattr(
            flying, 'isLeftSideFlying', False))
        right_contact = not bool(getattr(
            flying, 'isRightSideFlying', False))
        feed = (round(left, 3), round(right, 3), tuple(mode),
                left_contact, right_contact)
        if feed == self._track_feed:
            self.track_outcome = 'deduplicated'
            return bool(self.presentation_capabilities.get(
                'engine_owned_track_motion'))
        native_updated = False
        vehicle_filter = getattr(entity, 'filter', None)
        appearance_filter = getattr(appearance, 'filter', None)
        setter = getattr(vehicle_filter, 'setTracksSpeed', None)
        movement_info = getattr(vehicle_filter, 'movementInfo', None)
        if (appearance_filter is vehicle_filter and callable(setter) and
                movement_info is not None):
            try:
                # This native call is fatal on an unattached WGVehicleFilter.
                # The identity/ownership checks above are therefore part of
                # the ABI boundary, not just a best-effort optimisation. The
                # #1513 wrapper parses float/bool/float/bool in this order.
                setter(left, left_contact, right, right_contact)
                native_updated = True
                self._record_capability('engine_owned_track_motion', True)
            except Exception as error:
                self._record_capability(
                    'engine_owned_track_motion', False, error)
        else:
            self._record_capability(
                'engine_owned_track_motion', False,
                'Appearance/filter ownership or movementInfo is unavailable')
        self._publish_capabilities()
        if not hidden and mode != self.track_mode:
            appearance.changeEngineMode(mode, True)
            self.track_mode = mode
        # PyTrackScroll remains the safe belt/audio fallback when the exact
        # native wheel input is absent.  It never calls WGVehicleFilter APIs.
        appearance.updateTracksScroll(left, right)
        # Merely finding the controller does not prove stock activated and
        # bound it.  Commit the cache only after the engine-owned filter has
        # accepted the #1513 native write; otherwise the same feed must be
        # allowed to retry instead of becoming a permanent false success.
        if native_updated:
            self._track_feed = feed
        self.track_written = (left, right)
        self.track_outcome = ('hidden and settling' if hidden else
                              ('engine and python' if native_updated
                               else 'python only'))
        return bool(native_updated)

    def track_feed_state(self):
        """Report what the last belt update actually wrote, and why.

        ``_update_bot_tracks`` logs the authoritative feed it computed, which
        is not what reaches the controller on a hide edge or a deduplicated
        sample.  Publishing the effective write and its outcome keeps a zero
        readback attributable instead of looking like a native failure.
        """
        return (self.track_written, self.track_outcome,
                bool(self._track_feed_hidden),
                self.presentation_capabilities.get(
                    'engine_owned_track_motion'))

    def track_scroll_readback(self):
        if self.track_scroll is None:
            return None
        result = []
        for name in ('leftScroll', 'rightScroll', 'leftContact',
                     'rightContact'):
            reader = getattr(self.track_scroll, name, None)
            result.append(reader() if callable(reader) else reader)
        return tuple(result)

    def detach(self):
        entity = self.entity
        engine_owned = self._engine_owns_entity()
        appearance = None
        if entity is None:
            return False
        if engine_owned:
            appearance = getattr(entity, 'appearance', None)
            changed = getattr(appearance, 'onModelChanged', None)
            if changed is not None and self.model_changed is not None:
                try:
                    changed -= self.model_changed
                except Exception:
                    pass
        self._compatibility.clear_vehicle_pose_overlay(entity)
        # The overlay clear is the last native-facing operation.  Preserve the
        # entity and callback owners if it raises so factory teardown can retry
        # rather than forgetting a still-linked presentation.
        clear_ground_decal_visibility_state(appearance)
        if appearance is not None:
            from gui.mods.offline_lan_0922 import engine_audio
            engine_audio.release(appearance)
            appearance._offlineLANMutedEngine = None
        self.model_changed = None
        self.entity = None
        return True


class NativeRemoteVehicleFactory(object):
    """Create only real #1513 Vehicle entities; never synthetic compounds."""

    def __init__(self, bigworld, math_module, model_assembler, space_id,
                 binding, compatibility, data_links):
        self._space_id = int(space_id)
        self._bigworld = bigworld
        self._math = math_module
        self._binding = binding
        self._compatibility = compatibility
        self._data_links = data_links
        self._states = {}
        self._vehicles = {}
        self._failed_creates = set()
        self._descriptors = {}
        self._reported_capabilities = set()
        self._shot_presenter = _RemoteShotPresenter(
            bigworld, math_module, model_assembler, self._space_id)

    def report_capabilities(self, state):
        """Log each distinct stock presentation binding result once a round.

        ``_bind_stock_motion`` records whether the stock engine audition,
        swinging animator, LOD position, wheels animator and suspension were
        rebound to the copied LAN pose, and ``update_tracks`` adds the
        engine-owned belt write.  Nothing consumed those records, so a real
        battle could not show which stock components were live.  One line per
        distinct outcome keeps a full lineup readable.
        """
        capabilities = state.presentation_capabilities
        signature = tuple(sorted(capabilities.items()))
        if not signature or signature in self._reported_capabilities:
            return False
        self._reported_capabilities.add(signature)
        errors = dict(state.presentation_errors)
        sys.stdout.write(
            '[Offline LAN 0.9.22] PRESENTATION %s%s\n' % (
                ' '.join('%s=%s' % (name, value) for name, value in signature),
                '' if not errors else ' errors=%r' % (errors,)))
        return True

    def prepare_descriptor(self, descriptor):
        # Stock Vehicle.prerequisites/CompoundAppearance own BSP references.
        self._descriptors[id(descriptor)] = descriptor
        return descriptor

    def create(self, descriptor, properties, position, rotation):
        self._retire_failed_creates()
        self.prepare_descriptor(descriptor)
        entity_id = self._binding.create_vehicle(
            properties, position, rotation)
        if entity_id is None:
            raise RuntimeError('native remote createEntity returned no id')
        # Exact #1513 enters client-created Vehicles asynchronously.  A
        # re-entrant entry would let stock startVisual consume a roster entry
        # which cannot yet exist, so reject rather than complete half a tank.
        if self._bigworld.entity(entity_id) is not None:
            self._binding.destroy_entity(entity_id)
            raise RuntimeError(
                'native remote Vehicle entered before createEntity returned')
        self._states[int(entity_id)] = _NativeRemoteState(
            self._bigworld, self._math, self._compatibility,
            self._data_links, position, rotation,
            capability_report=self.report_capabilities)
        self._vehicles[int(entity_id)] = None
        try:
            self._binding.arena_vehicle_added(entity_id, {
                'properties': properties, 'team_killer': False})
        except Exception as error:
            # The caller never receives this id, so remove it from the ordinary
            # factory registries immediately.  A client-created Vehicle enters
            # asynchronously in #1513 and destroyEntity is unsafe until the id
            # becomes visible; retain a tombstone and retire it exactly once at
            # the next safe lifecycle poll.
            self._states.pop(int(entity_id), None)
            self._vehicles.pop(int(entity_id), None)
            self._failed_creates.add(int(entity_id))
            try:
                self._retire_failed_creates()
            except Exception as cleanup_error:
                raise RuntimeError(
                    'native remote arena registration failed: %s; '
                    'entity cleanup failed: %s' % (_error_text(error), _error_text(cleanup_error)))
            raise
        return int(entity_id)

    def get(self, entity_id):
        entity_id = int(entity_id)
        entity = self._vehicles.get(entity_id)
        if entity is not None:
            return entity
        return self._bigworld.entity(entity_id)

    def is_ready(self, entity_id):
        entity_id = int(entity_id)
        entity = self._bigworld.entity(entity_id)
        if not (entity is not None and
                bool(getattr(entity, 'inWorld', False)) and
                bool(getattr(entity, 'isStarted', False)) and
                getattr(entity, 'model', None) is not None and
                getattr(entity, 'appearance', None) is not None and
                getattr(entity, 'typeDescriptor', None) is not None):
            return False
        if self._vehicles.get(entity_id) is None:
            state = self._states.get(entity_id)
            if state is None:
                return False
            state.attach(entity)
            self._vehicles[entity_id] = entity
        return True

    def error(self, unused_entity_id):
        return None

    def present_hit_impulse(self, entity_id, direction, impulse):
        state = self._states.get(int(entity_id))
        if state is None or state.entity is None:
            return False
        return state.present_hit_impulse(direction, impulse)

    def request_wreck(self, unused_entity_id):
        # Vehicle.onHealthChanged owns stock damaged-model replacement.
        return False

    def play_projectile_tracer(self, descriptor, shell_index, origin,
                               velocity, gravity, max_distance, attacker_id,
                               projectile_id=None, reference_position=None,
                               reference_velocity=None,
                               is_ricochet=False, visual_start=None):
        return self._shot_presenter.play_canonical(
            descriptor, shell_index, origin, velocity, gravity,
            max_distance, attacker_id, projectile_id,
            reference_position, reference_velocity, is_ricochet,
            visual_start)

    def admit_projectile_visual(self, attacker_id, projectile_id, now=None):
        """Reserve one bounded cosmetic slot for a canonical projectile."""
        return self._shot_presenter.admit_visual(
            attacker_id, projectile_id, now)

    def stop_projectile_tracer(self, projectile_id, end_position,
                               explosion=None, missed=False):
        return self._shot_presenter.stop_canonical(
            projectile_id, end_position, explosion, missed)

    def reset_projectile_visuals(self):
        """Release the old epoch's visuals while keeping the factory live."""
        return self._shot_presenter.reset_canonical()

    def engine_owns(self, entity_id):
        entities = getattr(self._bigworld, 'entities', None)
        lookup = getattr(entities, 'get', None)
        return bool(callable(lookup) and lookup(int(entity_id)) is not None)

    def engine_active(self):
        return (any(self.engine_owns(entity_id)
                    for entity_id in self._states) or
                any(self.engine_owns(entity_id)
                    for entity_id in self._failed_creates))

    def _retire_failed_creates(self):
        """Destroy failed create requests only after BigWorld owns their ids."""
        first_error = None
        for entity_id in tuple(self._failed_creates):
            if not self.engine_owns(entity_id):
                continue
            try:
                self._binding.destroy_entity(entity_id)
            except Exception as error:
                if first_error is None:
                    first_error = error
                continue
            self._failed_creates.discard(entity_id)
        if first_error is not None:
            raise first_error
        return not self._failed_creates

    def destroy(self, entity_id):
        entity_id = int(entity_id)
        state = self._states.get(entity_id)
        if state is None:
            return False
        state.detach()
        if self.engine_owns(entity_id):
            self._binding.destroy_entity(entity_id)
        # Native entity destruction is the ownership commit boundary.  A
        # failure above leaves both registries intact for an exact retry.
        self._states.pop(entity_id, None)
        self._vehicles.pop(entity_id, None)
        return True

    def destroy_all(self):
        first_error = None
        try:
            self._retire_failed_creates()
        except Exception as error:
            first_error = error
        for entity_id in tuple(self._states):
            try:
                self.destroy(entity_id)
            except Exception as error:
                if first_error is None:
                    first_error = error
        if first_error is not None:
            raise first_error
        self._descriptors = {}
        try:
            self._shot_presenter.destroy()
        except Exception as error:
            if first_error is None:
                first_error = error
        if first_error is not None:
            raise first_error
