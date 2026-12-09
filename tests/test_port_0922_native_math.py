"""Direct native dispatch, fail-closed rejections, and optional host conformance."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import types
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
CLIENT_SCRIPTS = ROOT / 'src' / 'res' / 'scripts' / 'client'
sys.path.insert(0, str(CLIENT_SCRIPTS))
from gui.mods.offline_lan_0922 import tank_collision

MODULE_PATH = CLIENT_SCRIPTS / 'gui' / 'mods' / 'offline_lan_0922' / 'native_math.py'
METHODS = ('translation_fraction', 'slide_translation', 'rotation_fraction')


def _fresh_dispatch():
    spec = importlib.util.spec_from_file_location('_native_math_test', MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, 'platform', 'linux'):
        spec.loader.exec_module(module)
    return module


def _body(identity, x=0.0, z=0.0, **changes):
    result = dict(id=identity, x=x, y=0.0, z=z, yaw=0.0,
                  shape=(1.5, 3.5, -0.8, 2.0))
    result.update(changes)
    return result


class NativeMathDispatchTests(unittest.TestCase):
    def test_windowed_optional_load_failure_survives_missing_stdio(self):
        self.native._attempted=False
        loader=mock.Mock(side_effect=ImportError('no compatible optional backend'))
        with mock.patch.dict(sys.modules,{'imp':types.SimpleNamespace(load_dynamic=loader)}),mock.patch.object(sys,'stdout',None),mock.patch.object(sys,'stderr',None):
            self.assertIsNone(self.native.call('translation_fraction',{},(),[]))
            self.assertIsNone(self.native.call('translation_fraction',{},(),[]))
        loader.assert_called_once()
        self.assertTrue(self.native._reported_failure)

    def test_closed_stdio_cannot_override_the_optional_load_failure(self):
        stream=io.StringIO();stream.close()
        with mock.patch.object(sys,'stdout',stream),mock.patch.object(sys,'stderr',None):
            self.native._report_failure(ImportError('optional backend'))
        self.assertTrue(self.native._reported_failure)

    def test_projectile_rejection_raises_and_never_inspects_custom_inputs(self):
        native = self.native
        class Trap(object):
            def __repr__(self): raise AssertionError('user repr')
            def __len__(self): raise AssertionError('user len')
            def __iter__(self): raise AssertionError('user iter')
            def __getitem__(self, index): raise AssertionError('user indexing')
        native._backend = types.SimpleNamespace(projectile_math=lambda *args: None)
        recorder = mock.Mock()
        with mock.patch.object(native, '_input_diagnostics', recorder):
            for i in range(100):
                with self.assertRaises(native.NativeOperationError):
                    native.projectile_math(32, ((float(i), 0., 0.), Trap()), ())
        self.assertEqual(100, native.snapshot()['failures'])
        self.assertEqual(0, native.snapshot()['projectile_math'])
        self.assertEqual(100, recorder.record.call_count)
        method, args, reason = recorder.record.call_args.args
        self.assertEqual(('projectile_math', 32, 'unsupported_input'),
                         (method, args[0], reason))
        self.assertEqual(1, self.output.getvalue().count('fails closed'))

    def test_projectile_math_without_a_module_raises(self):
        with self.assertRaises(self.native.NativeOperationError):
            self.native.projectile_math(34, ((0., 0., 0.), (1., 1., 1.)), (.5,))

    def test_require_result_raises_on_rejection(self):
        self.native._backend = types.SimpleNamespace(
            projectile_spatial=mock.Mock(side_effect=[None, ValueError('bad'), 4.0]))
        for unused in range(2):
            with self.assertRaises(self.native.NativeOperationError):
                self.native.require_result('projectile_spatial', 0, (), ())
        self.assertEqual(4.0, self.native.require_result('projectile_spatial', 0, (), ()))
        self.assertEqual(2, self.native.snapshot()['failures'])

    def test_require_refuses_a_missing_or_older_module(self):
        with self.assertRaisesRegex(RuntimeError, 'Installation fault.*unavailable'):
            self.native.require()
        complete = dict((name, mock.Mock()) for name in self.native.REQUIRED_METHODS)
        self.native._backend = types.SimpleNamespace(**complete)
        self.assertIs(self.native._backend, self.native.require())
        older = dict(complete)
        del older['world_run_native'], older['sim_open']
        self.native._backend = types.SimpleNamespace(**older)
        with self.assertRaises(RuntimeError) as raised:
            self.native.require()
        self.assertIn('older than this client', str(raised.exception))
        self.assertIn('sim_open, world_run_native', str(raised.exception))

    def test_required_methods_are_the_reviewed_native_method_table(self):
        names = set()
        for path in sorted((ROOT / 'native').glob('*')):
            if path.suffix in ('.cpp', '.inc'):
                names.update(re.findall(
                    r'\{"([a-z_0-9]+)",\s*[a-z_0-9]+,\s*(?:0x0001|1)',
                    path.read_text(encoding='utf-8')))
        self.assertEqual(sorted(names), list(self.native.REQUIRED_METHODS))

    def setUp(self):
        self.native = _fresh_dispatch()
        self.output = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.output)
        self.redirect.__enter__()
        self.addCleanup(self.redirect.__exit__, None, None, None)

    def test_non_windows_does_not_attempt_loading(self):
        loader = mock.Mock()
        with mock.patch.dict(sys.modules, {'imp': types.SimpleNamespace(load_dynamic=loader)}):
            self.assertIsNone(self.native.call('translation_fraction', {}, (), []))
        loader.assert_not_called()
        self.assertEqual(self.native.snapshot(), dict(
            destr_box_geometry=0, destr_required_chunks=0, driver_aim=0, driver_geometry=0,
            projectile_math=0, projectile_spatial=0,
            translation_fraction=0, translation_contacts=0,
            slide_translation=0, rotation_fraction=0,
            contact_roster=0, world_run=0, world_failures=0,
            world_run_native=0, rotation_current=0, rotation_envelope=0,
            rotation_departure=0, release_suspension_step=0,
            loaded=False, failures=0))

    def test_new_box_operations_keep_native_results_and_account_once(self):
        native = self.native
        for op, result in ((0, ((0, (.25, .75), None),)), (1, (None,)),
                           (2, ((1, (.2, .8), None, 0, 1),))):
            native._backend = types.SimpleNamespace(destr_box_geometry=mock.Mock(return_value=result))
            self.assertIs(result, native.call('destr_box_geometry', op, ()))
        self.assertEqual(3, native.snapshot()['destr_box_geometry'])
        self.assertEqual(0, native.snapshot()['failures'])
        self.assertEqual(1, self.output.getvalue().count('active: destr_box_geometry'))

    def test_statistics_cannot_discard_a_valid_new_backend_method(self):
        native = self.native
        result = ()
        native._backend = types.SimpleNamespace(new_numeric_frontier=mock.Mock(side_effect=[None, result]))
        self.assertIsNone(native.call('new_numeric_frontier'))
        self.assertIs(result, native.call('new_numeric_frontier'))
        self.assertEqual(1, native.snapshot()['new_numeric_frontier'])
        self.assertEqual(1, native.snapshot()['failures'])

    def test_windows_loads_once_from_the_client_executable_directory(self):
        backend = types.SimpleNamespace(translation_fraction=mock.Mock(return_value=0.0))
        loader = mock.Mock(return_value=backend)
        self.native._attempted = False
        with mock.patch.object(sys, 'executable', os.path.join('client', 'WorldOfTanks.exe')), \
                mock.patch.dict(sys.modules, {'imp': types.SimpleNamespace(load_dynamic=loader)}):
            self.assertEqual(self.native.call('translation_fraction', {}, (), []), 0.0)
            self.assertEqual(self.native.call('translation_fraction', {}, (), []), 0.0)
            self.assertIs(sys.modules[self.native.MODULE_NAME], backend)
        loader.assert_called_once_with(self.native.MODULE_NAME, os.path.join(
            os.path.abspath('client'), 'mods', '0.9.22.0.1', self.native.MODULE_NAME + '.pyd'))
        self.assertEqual(self.native.snapshot()['translation_fraction'], 2)
        self.assertEqual(self.output.getvalue().count('active:'), 1)

    def test_failed_load_is_contained_and_not_retried(self):
        loader = mock.Mock(side_effect=ImportError('not available'))
        self.native._attempted = False
        with mock.patch.dict(sys.modules, {'imp': types.SimpleNamespace(load_dynamic=loader)}):
            for method in METHODS:
                self.assertIsNone(self.native.call(method))
        loader.assert_called_once()
        self.assertEqual(self.output.getvalue().count('unavailable'), 1)
        self.assertFalse(self.native.snapshot()['loaded'])

    def test_passes_live_objects_and_returns_the_owned_result_unchanged(self):
        body, movement, peers = _body(1), [2.0, 3.0], [_body(2, z=20.0)]
        result = (1.25, 2.5)
        operation = mock.Mock(return_value=result)
        self.native._backend = types.SimpleNamespace(slide_translation=operation)
        self.assertIs(self.native.call('slide_translation', body, movement, peers, 0.25), result)
        args = operation.call_args.args
        self.assertIs(args[0], body)
        self.assertIs(args[1], movement)
        self.assertIs(args[2], peers)
        body['yaw'] = 0.5
        peers[0]['z'] = 4.0
        self.native.call('slide_translation', body, movement, peers, None)
        self.assertEqual(operation.call_args.args[0]['yaw'], 0.5)
        self.assertEqual(operation.call_args.args[2][0]['z'], 4.0)

    def test_none_and_exception_fail_only_the_current_operation(self):
        self.native._backend = types.SimpleNamespace(
            translation_fraction=mock.Mock(side_effect=[None, 0.75]),
            slide_translation=mock.Mock(side_effect=ValueError('unsupported')),
            rotation_fraction=mock.Mock(return_value=0.5))
        self.assertEqual(self.native.call('rotation_fraction'), 0.5)
        self.assertIsNone(self.native.call('translation_fraction'))
        self.assertIsNone(self.native.call('slide_translation'))
        self.assertEqual(self.native.call('translation_fraction'), 0.75)
        self.assertEqual(self.native.snapshot(), dict(
            destr_box_geometry=0, destr_required_chunks=0, driver_aim=0, driver_geometry=0,
            projectile_math=0, projectile_spatial=0,
            translation_fraction=1, translation_contacts=0,
            slide_translation=0, rotation_fraction=1,
            contact_roster=0, world_run=0, world_failures=0,
            world_run_native=0, rotation_current=0, rotation_envelope=0,
            rotation_departure=0, release_suspension_step=0,
            loaded=True, failures=2))
        self.assertEqual(self.output.getvalue().count('unavailable'), 1)

    def test_missing_backend_method_fails_only_that_operation(self):
        self.native._backend = types.SimpleNamespace(rotation_fraction=lambda: 1.0)
        self.assertIsNone(self.native.call('slide_translation'))
        self.assertEqual(self.native.call('rotation_fraction'), 1.0)
        self.assertEqual(self.native.snapshot()['failures'], 1)

    def test_snapshot_cannot_mutate_internal_counters(self):
        snapshot = self.native.snapshot()
        snapshot['translation_fraction'] = 999
        snapshot['loaded'] = True
        self.assertEqual(self.native.snapshot()['translation_fraction'], 0)
        self.assertFalse(self.native.snapshot()['loaded'])

    def test_public_geometry_blocks_on_none_and_exception(self):
        owner, peers = _body(1), [_body(2, 3.0), _body(3, z=12.0)]
        hits = []
        operations = (
            lambda: tank_collision.translation_fraction(owner, (8.0, 8.0), peers),
            lambda: tank_collision.translation_fraction(
                owner, (8.0, 8.0), peers, hits),
            lambda: tank_collision.slide_translation(owner, (8.0, 8.0), peers),
            lambda: tank_collision.rotation_fraction(
                (0.0, 0.0, 0.0), 0.0, 0.5, owner['shape'], peers))
        with mock.patch.object(tank_collision, 'native_math', self.native):
            for failure in (None, ValueError('operation failed')):
                backend = types.SimpleNamespace()
                for method in METHODS + ('translation_contacts',):
                    setattr(backend, method, mock.Mock(
                        side_effect=failure if isinstance(failure, Exception) else None,
                        return_value=None))
                self.native._backend = backend
                # An unproved sweep is blocked this tick, never clear.
                self.assertEqual([0.0, 0.0, (0.0, 0.0), 0.0],
                                 [operation() for operation in operations])
        self.assertEqual([], hits)
        self.assertEqual([self.native.snapshot()[method] for method in METHODS], [0, 0, 0])
        self.assertEqual(8, self.native.snapshot()['failures'])

    def test_public_fast_paths_do_not_dispatch(self):
        owner = _body(1)
        with mock.patch.object(tank_collision.native_math, 'call') as call:
            self.assertEqual(tank_collision.translation_fraction(owner, (0.0, 0.0), []), 1.0)
            self.assertEqual(tank_collision.rotation_fraction(
                (0.0, 0.0, 0.0), 0.0, 0.0, owner['shape'], []), 1.0)
            self.assertEqual(tank_collision.slide_translation(
                owner, (4.0, 5.0), [], first_fraction=1.0), (4.0, 5.0))
            self.assertEqual(tank_collision.slide_translation(owner, (0.0, 0.0), []), (0.0, 0.0))
        call.assert_not_called()


# The extension uses the supported Python 2 ABI. Run the optional conformance
# under that interpreter, rather than loading it into the Python 3 test runner.


@unittest.skipUnless(os.environ.get('WOT_NATIVE_MATH_EXTENSION'),
                     'Set WOT_NATIVE_MATH_EXTENSION for optional Python 2 host conformance')
class NativeMathHostConformanceTests(unittest.TestCase):
    def test_representative_direct_calls_and_borrowed_reference_lifetime(self):
        interpreter = os.environ.get('WOT_NATIVE_MATH_PYTHON27') or shutil.which('python2.7')
        self.assertIsNotNone(interpreter, 'Set WOT_NATIVE_MATH_PYTHON27 to the Python 2 host interpreter')
        completed = subprocess.run(
            [interpreter, str(ROOT / 'tools' / 'check_native_math.py'),
             os.environ['WOT_NATIVE_MATH_EXTENSION'],
             str(CLIENT_SCRIPTS)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'), timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertIn('conformance passed:', completed.stdout)


if __name__ == '__main__':
    unittest.main()
