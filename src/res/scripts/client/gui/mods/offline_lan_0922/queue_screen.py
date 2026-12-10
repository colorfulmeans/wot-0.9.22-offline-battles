from __future__ import print_function

"""Stock #1513 battle-queue screen kept under the LAN waiting room.

Exact #1513 evidence (scripts.pkg members):

- ``gui/prb_control/dispatcher.pyc``: ``g_prbLoader.getDispatcher()`` is None
  outside the lobby; ``doAction`` checks only ``g_currentVehicle.isPresent()``
  and delegates to the current entity.
- ``gui/prb_control/factories/PreQueueFactory.pyc``: the default lobby entity
  is ``RandomEntity``.
- ``gui/prb_control/entities/base/pre_queue/entity.pyc`` and
  ``entities/random/pre_queue/entity.pyc``: ``doAction`` toggles by
  ``isInQueue()``; the queue screen's exit control calls ``exitFromQueue()``
  through the same toggle. ``onEnqueued`` loads ``VIEW_ALIAS.BATTLE_QUEUE``
  and ``onDequeued`` loads the hangar.
- ``Account.pyc``: ``enqueueRandom``/``dequeueRandom`` send
  ``base.doCmdInt3(REQUEST_ID_NO_RESPONSE, CMD_ENQUEUE_RANDOM/_DEQUEUE_RANDOM,
  ...)``; ``onEnqueued/onDequeued(QUEUE_TYPE.RANDOMS)`` toggle
  ``player.isInRandomQueue`` and fire ``g_playerEvents.onEnqueuedRandom`` /
  ``onDequeuedRandom``. The offline answers live in ``account_rpc``.
"""

import sys
from gui.mods.offline_lan_0922.error_text import _error_text

# constants.pyc QUEUE_TYPE.RANDOMS.
QUEUE_TYPE_RANDOMS = 1


def _log(message):
    sys.stdout.write('[Offline LAN 0.9.22] %s\n' % message)


def _load_runtime():
    import BigWorld
    from PlayerEvents import g_playerEvents
    from gui.prb_control.dispatcher import g_prbLoader
    from gui.prb_control.entities.base.ctx import PrbAction

    class Runtime(object):
        pass

    runtime = Runtime()
    runtime.bigworld = BigWorld
    runtime.player_events = g_playerEvents
    runtime.prb_loader = g_prbLoader
    runtime.prb_action_type = PrbAction
    from gui.app_loader import g_appLoader
    from gui.Scaleform.framework import ViewTypes
    from gui.Scaleform.daapi.settings.views import VIEW_ALIAS
    from gui.Scaleform.framework.managers.containers import VIEW_SEARCH_CRITERIA

    def queue_view_ready():
        app = g_appLoader.getDefLobbyApp()
        if app is None:
            return False
        view = app.containerManager.getView(ViewTypes.LOBBY_SUB,
            {VIEW_SEARCH_CRITERIA.VIEW_ALIAS: VIEW_ALIAS.BATTLE_QUEUE})
        return view is not None and view._isDAAPIInited()

    runtime.queue_view_ready = queue_view_ready
    return runtime


class QueueScreenUI(object):
    """Presents the stock random pre-queue view below the LAN room."""

    def __init__(self, on_exit, runtime=None):
        self._on_exit = on_exit
        self._runtime = runtime
        self._installed = False
        self._engaged = False
        self._pending_account = None

    def install(self):
        if self._installed:
            return True
        if self._runtime is None:
            self._runtime = _load_runtime()
        self._runtime.player_events.onDequeuedRandom += \
            self._on_dequeued_random
        self._installed = True
        return True

    def _dispatcher(self):
        return self._runtime.prb_loader.getDispatcher()

    def _in_queue(self):
        player = self._runtime.bigworld.player()
        return bool(getattr(player, 'isInRandomQueue', False))

    def open(self):
        """Enter the stock random queue so its screen loads under the room."""
        if not self._installed:
            return False
        try:
            account = self._runtime.bigworld.player()
            if self._in_queue():
                self._engaged = True
                self._pending_account = None
                return True
            if self._pending_account is account:
                return True
            self._pending_account = None
            dispatcher = self._dispatcher()
            if dispatcher is None:
                _log('LAN queue screen unavailable: no prebattle dispatcher')
                return False
            queue_type = getattr(dispatcher.getEntity(), 'getQueueType', None)
            if not callable(queue_type) or queue_type() != QUEUE_TYPE_RANDOMS:
                _log('LAN queue screen unavailable: the lobby is not in the '
                     'random pre-queue')
                return False
            # Install the pending owner before a possibly synchronous callback.
            self._pending_account = account
            entity = dispatcher.getEntity()
            original_queue = entity.queue
            token = object()
            self._pending_token = token

            def tracked_queue(ctx=None, callback=None):
                def completed(success):
                    cancelled = False
                    if (self._installed and self._pending_account is account and
                            self._pending_token is token):
                        self._pending_account = None
                        self._engaged = bool(success and self._in_queue())
                        cancelled = not success
                        _log('LAN queue request completed: accepted=%s' % bool(success))
                    if callback is not None:
                        callback(success)
                    # The LAN waiting-state tick retries an absent background.
                    # Cancel the room intent too, or it immediately opens the
                    # same native warning again after the user dismisses it.
                    if cancelled and callable(self._on_exit):
                        self._on_exit()
                return original_queue(ctx, callback=completed)

            # Native doAction always returns True after starting validation.
            # Only queue's completion callback reports a cancelled warning.
            # Intercept this invocation, never retain a hook on the entity.
            had_queue = 'queue' in getattr(entity, '__dict__', {})
            entity.queue = tracked_queue
            try:
                accepted = dispatcher.doAction(
                    self._runtime.prb_action_type('', mapID=0))
            finally:
                if had_queue:
                    entity.queue = original_queue
                else:
                    del entity.queue
            if not accepted:
                self._pending_account = None
                _log('LAN queue screen unavailable: the queue action was '
                     'refused')
                return False
            self._engaged = self._pending_account is account or self._in_queue()
            return True
        except Exception as error:
            self._pending_account = None
            _log('LAN queue screen could not open: %s' % _error_text(error))
            return False

    def is_ready(self):
        """Require the current Account's populated stock BattleQueue view."""
        try:
            ready = self._in_queue() and self._runtime.queue_view_ready()
            state = (id(self._runtime.bigworld.player()), bool(ready))
            if state != getattr(self, '_last_ready_state', None):
                _log('LAN queue view ready=%s account=%s' % (int(bool(ready)), state[0]))
                self._last_ready_state = state
            return bool(ready)
        except Exception as error:
            _log('LAN queue view readiness failed: %s' % _error_text(error))
            return False

    def leave(self):
        """Leave the stock queue; its screen unloads back to the hangar."""
        if not self._installed:
            return False
        self._engaged = False
        self._pending_account = None
        try:
            # exitFromQueue toggles by queue state, so it must never run
            # while the player is not queued.
            if not self._in_queue():
                return False
            dispatcher = self._dispatcher()
            if dispatcher is None:
                return False
            exit_from_queue = getattr(
                dispatcher.getEntity(), 'exitFromQueue', None)
            if not callable(exit_from_queue):
                return False
            exit_from_queue()
            return True
        except Exception as error:
            _log('LAN queue screen could not leave the queue: %s' % _error_text(error))
            return False

    def _on_dequeued_random(self):
        if not self._engaged:
            return
        self._engaged = False
        self._pending_account = None
        if callable(self._on_exit):
            self._on_exit()

    def uninstall(self):
        if not self._installed:
            return True
        self.leave()
        self._runtime.player_events.onDequeuedRandom -= \
            self._on_dequeued_random
        self._installed = False
        self._engaged = False
        self._pending_account = None
        return True
