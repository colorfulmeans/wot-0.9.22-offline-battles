"""Test double for the native extension (offline_math_batch_native).

Tests call the real extension through tests/native_host.py. This double is
for the tests about a rejection: FakeNativeBackend exposes the reviewed
method table (native_math.REQUIRED_METHODS) and computes nothing, so every
method rejects its input (returns None) unless a test scripted it with
``script`` or ``script_op``.
"""
import collections
import unittest

from gui.mods.offline_lan_0922 import native_math


class FakeNativeBackend(object):
    """Reviewed method table; unscripted operations reject their input."""

    def __init__(self):
        self.calls = collections.Counter()
        self._methods = {}
        self._operations = {}

    def script(self, name, operation):
        """Answer every call of ``name`` with ``operation(*args)``."""
        if name not in native_math.REQUIRED_METHODS:
            raise KeyError(name)
        self._methods[name] = operation
        return operation

    def script_op(self, name, opcode, operation):
        """Answer ``name(opcode, *rest)`` with ``operation(*rest)``."""
        if name not in native_math.REQUIRED_METHODS:
            raise KeyError(name)
        self._operations[(name, opcode)] = operation
        return operation

    def _call(self, name, args):
        self.calls[name] += 1
        method = self._methods.get(name)
        if method is not None:
            return method(*args)
        if args and type(args[0]) is int:
            operation = self._operations.get((name, args[0]))
            if operation is not None:
                return operation(*args[1:])
        return None


def _method(name):
    def method(self, *args):
        return self._call(name, args)
    method.__name__ = name
    return method


for _name in native_math.REQUIRED_METHODS:
    setattr(FakeNativeBackend, _name, _method(_name))
del _name


def _swap(module, backend):
    previous = module._backend, module._attempted
    module._backend, module._attempted = backend, True

    def restore():
        module._backend, module._attempted = previous

    return restore


def install(test_case, backend=None, module=native_math):
    """Install ``backend`` (a new fake by default) for one test."""
    backend = FakeNativeBackend() if backend is None else backend
    test_case.addCleanup(_swap(module, backend))
    return backend


def install_module(backend=None, module=native_math):
    """Install a fake for every test of the calling module (setUpModule).

    The whole suite also runs in one process, so the fake is retired after the
    module's last test instead of leaking into another module.
    """
    backend = FakeNativeBackend() if backend is None else backend
    unittest.addModuleCleanup(_swap(module, backend))
    return backend


class FakeNavigationOracle(object):
    """Stand-in for native_navigation_query.Oracle, the worker's only
    corridor proof. ``answer(start, end, slope_limit)`` is the test's fixed
    receipt for each corridor: (1, ...) clear, (0, ...) blocked, (-1, ...)
    unknown, None unsupported before dispatch."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []
        self.last_receipt = {}

    def run(self, start, end, cell_size, max_grade_up, max_grade_down,
            slope_limit=None):
        self.calls.append((tuple(start), tuple(end), slope_limit))
        receipt = self.answer(tuple(start), tuple(end), slope_limit)
        self.last_receipt = {'reason': 'scripted', 'result': receipt}
        return receipt


def clear_corridor(*unused):
    """A fixed clear receipt for every corridor a test does not care about."""
    return (1, 0, 0)
