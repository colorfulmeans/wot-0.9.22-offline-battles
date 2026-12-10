"""Load the matching native extension: geometry, simulation and workers.

There is no Python implementation of a native operation. A rejected input or
a failed operation returns None (or raises NativeOperationError through
``require_result``) and the caller applies its own basic rule.
"""
from __future__ import print_function

import os
import sys
from gui.mods.offline_lan_0922.error_text import _error_text

# Standalone native conformance tools also load this adapter by filename.
# Observation is optional outside the client package, never a new dependency
# for loading an otherwise usable numeric backend.
try:
    from gui.mods.offline_lan_0922 import native_input_diagnostics as _input_diagnostics
except ImportError:
    _input_diagnostics = None


MODULE_NAME = 'offline_math_batch_native'
# The reviewed method table of the matching extension (native/*.cpp, *.inc).
# A module without any of these is missing or older than this client.
REQUIRED_METHODS = (
    'contact_ground', 'contact_materialize', 'contact_roster',
    'control_observation_rows', 'control_pose', 'destr_box_geometry',
    'destr_close', 'destr_open', 'destr_query', 'destr_required_chunks',
    'destr_update', 'driver_aim', 'driver_geometry', 'engine_query_filter',
    'nav_answer', 'nav_cancel', 'nav_close', 'nav_open', 'nav_poll',
    'nav_query_filter', 'nav_query_run', 'nav_submit', 'parking_distances',
    'projectile_math', 'projectile_spatial', 'release_drive',
    'release_suspension_step', 'rotation_current', 'rotation_departure',
    'rotation_envelope', 'rotation_fraction', 'sim_close',
    'sim_control_begin', 'sim_control_configure', 'sim_control_contacts',
    'sim_control_contacts_materialized', 'sim_control_finish',
    'sim_control_forget', 'sim_control_humans', 'sim_control_observations',
    'sim_control_radio', 'sim_control_radio_actors',
    'sim_control_radio_summaries', 'sim_control_snapshot',
    'sim_control_source_still',
    'sim_control_update', 'sim_diag_begin', 'sim_diag_end', 'sim_lifetime',
    'sim_open', 'sim_weapon_ack', 'sim_weapon_aim', 'sim_weapon_ballistic',
    'sim_weapon_command', 'sim_weapon_commit', 'sim_weapon_install',
    'sim_weapon_pending', 'sim_weapon_remove', 'sim_weapon_snapshot',
    'slide_translation', 'thread_cpu_seconds', 'translation_contacts',
    'translation_fraction', 'vis_close', 'vis_frontier_actor',
    'vis_frontier_frame', 'vis_frontier_snapshot', 'vis_open',
    'vis_update', 'window_state', 'world_run',
    'world_run_native')
_backend = None
_attempted = sys.platform != 'win32'
_calls = {'destr_box_geometry': 0, 'destr_required_chunks': 0, 'driver_aim': 0, 'driver_geometry': 0, 'projectile_math': 0, 'projectile_spatial': 0, 'translation_fraction': 0, 'translation_contacts': 0, 'slide_translation': 0,
          'rotation_fraction': 0, 'contact_roster': 0, 'world_run': 0, 'world_run_native': 0, 'rotation_current': 0, 'rotation_envelope': 0, 'rotation_departure': 0, 'release_suspension_step': 0}
_failures = 0
_reported_failure = False
_world_failures = 0
_reported_world_failure = False


class NativeOperationError(RuntimeError):
    """A native operation rejected its input or failed; nothing replays it."""


def require():
    """Return the matching extension, or raise the installation fault.

    A round needs every reviewed native operation. A missing or older module
    is an installation fault, not a reason to run any other implementation.
    """
    backend = _load()
    if backend is None:
        raise RuntimeError('Installation fault: the matching native module '
                           '%s.pyd is unavailable' % MODULE_NAME)
    missing = [name for name in REQUIRED_METHODS
               if not callable(getattr(backend, name, None))]
    if missing:
        raise RuntimeError('Installation fault: the native module %s is older '
                           'than this client; missing %s' %
                           (MODULE_NAME, ', '.join(missing)))
    return backend


def _load():
    global _backend, _attempted
    if _backend is not None or _attempted:
        return _backend
    _attempted = True
    path = os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                        'mods', '0.9.22.0.1', MODULE_NAME + '.pyd')
    try:
        import imp
        _backend = imp.load_dynamic(MODULE_NAME, path)
        sys.modules[MODULE_NAME] = _backend
    except Exception as error:
        _report_failure(error)
    return _backend


def _report_failure(error):
    global _reported_failure
    if not _reported_failure:
        _reported_failure = True
        # Frozen windowed launchers have no stdio. A diagnostic must not turn
        # the caller's own failure rule into a different exception.
        stream = getattr(sys, 'stdout', None) or getattr(sys, 'stderr', None)
        if stream is not None:
            try:
                stream.write('[Offline LAN 0.9.22] native operation unavailable '
                             'or rejected; the caller fails closed: %s\n' % _error_text(error))
            except Exception:
                pass


def _rejected(method, args, error=None):
    global _failures
    _failures += 1
    _report_failure('unsupported %s input' % method if error is None else error)
    if _input_diagnostics is not None:
        if error is None:
            _input_diagnostics.record(method, args, 'unsupported_input')
        else:
            _input_diagnostics.record(method, args, 'exception', error)


def call(method, *args):
    """Read borrowed inputs under the GIL, with no serialization or queues.

    Returns None when the module is absent or the operation rejected its
    input; the caller owns the basic rule for that outcome.
    """
    backend = _load()
    if backend is None:
        return None
    try:
        result = getattr(backend, method)(*args)
    except Exception as error:
        _rejected(method, args, error)
        return None
    if result is None:
        _rejected(method, args)
        return None
    calls = _calls.get(method, 0)
    if not calls:
        sys.stdout.write('[Offline LAN 0.9.22] native geometry '
                         'active: %s\n' % method)
    _calls[method] = calls + 1
    return result


def require_result(method, *args):
    """Call an operation whose failure the caller contains as an exception."""
    result = call(method, *args)
    if result is None:
        raise NativeOperationError('native %s rejected its input' % method)
    return result


def projectile_math(operation, vectors, scalars):
    """Fixed-arity hot frontier without generic dispatch or repeated loading.

    Raises NativeOperationError; the projectile owner settles that shot.
    """
    backend = _backend
    if backend is None:
        backend = _load()
    if backend is None:
        raise NativeOperationError('native projectile_math is unavailable')
    try:
        result = backend.projectile_math(operation, vectors, scalars)
    except Exception as error:
        _rejected('projectile_math', (operation, vectors, scalars), error)
        raise NativeOperationError('native projectile_math %s failed: %s' %
                                   (operation, _error_text(error)))
    if result is None:
        _rejected('projectile_math', (operation, vectors, scalars))
        raise NativeOperationError('native projectile_math %s rejected its '
                                   'input' % operation)
    calls = _calls['projectile_math']
    if not calls:
        sys.stdout.write('[Offline LAN 0.9.22] native computation '
                         'active: projectile_math\n')
    _calls['projectile_math'] = calls + 1
    return result


def snapshot():
    """Return cumulative counters for diagnostics and caller benchmarks."""
    result = dict(_calls)
    result.update(loaded=_backend is not None, failures=_failures,
                  world_failures=_world_failures)
    return result


def thread_cpu_seconds():
    """Read this thread's CPU clock without affecting native availability."""
    operation = getattr(_load(), 'thread_cpu_seconds', None)
    if not callable(operation):
        return None
    try:
        return operation()
    except Exception:
        return None


def window_state():
    """Passive focus/minimized/known tuple, or unknown on other hosts."""
    operation = getattr(_load(), 'window_state', None)
    if not callable(operation):
        return None
    try:
        return operation()
    except Exception:
        return None


def report_world_failure(error):
    """Count rejected motion operations without disabling or replaying them."""
    global _world_failures, _reported_world_failure
    _world_failures += 1
    if not _reported_world_failure:
        _reported_world_failure = True
        try:
            sys.stdout.write('[Offline LAN 0.9.22] native world operation '
                             'failed; blocking this motion without replay: '
                             '%s\n' % _error_text(error))
        except Exception:
            pass


def contact_roster(tanks, owner_ids, dt, previous_ram_contacts, stacked_pairs):
    """Synchronously compute frozen roster geometry; never call the engine."""
    return call('contact_roster', tanks, owner_ids, dt,
                list(previous_ram_contacts or ()), list(stacked_pairs))


def world_run(snapshot, dispatcher, query=None, tuning=None):
    """Never replay a world operation after an engine callback has started."""
    global _failures
    backend = _load()
    # Callback exceptions propagate unchanged. The extension returns None only
    # for an unsupported snapshot before invoking the dispatcher at all.
    result = (backend.world_run_native(snapshot, dispatcher, query.capabilities, tuning)
              if query is not None else backend.world_run(snapshot, dispatcher))
    if query is not None:
        query.raise_failure()
    if result is None:
        _failures += 1
        _report_failure('unsupported world input before engine dispatch')
        return None
    if result not in (0, 1, 2):
        raise RuntimeError('Native world stage failed after engine dispatch')
    if not _calls['world_run']:
        sys.stdout.write('[Offline LAN 0.9.22] native computation '
                         'active: world_run\n')
    _calls['world_run'] += 1
    if query is not None:
        _calls['world_run_native'] += 1
    return result
