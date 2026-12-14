"""Python 2.7 stand-ins for the unittest helpers the contract cases use.

The native CI image has only the standard library. These helpers implement
the small part of ``unittest.mock`` and ``types.SimpleNamespace`` that the
contract cases need, so each case keeps its original arrangement and
assertions while it runs against the shipping native extension.
"""
from __future__ import print_function

import contextlib
import io
import os
import sys
import unittest


class SimpleNamespace(object):
    def __init__(self, **values):
        self.__dict__.update(values)

    def __repr__(self):
        return 'SimpleNamespace(%s)' % ', '.join(
            '%s=%r' % item for item in sorted(self.__dict__.items()))


class _Call(tuple):
    """``(args, kwargs)`` with the attribute names of ``unittest.mock.call``."""

    def __new__(cls, args, kwargs):
        return tuple.__new__(cls, (tuple(args), dict(kwargs)))

    @property
    def args(self):
        return self[0]

    @property
    def kwargs(self):
        return self[1]


_DEFAULT = object()


class Mock(object):
    def __init__(self, return_value=_DEFAULT, side_effect=None, wraps=None):
        self.return_value = None if return_value is _DEFAULT else return_value
        self.side_effect = side_effect
        self.wraps = wraps
        self.call_args_list = []

    @property
    def call_count(self):
        return len(self.call_args_list)

    @property
    def call_args(self):
        return self.call_args_list[-1] if self.call_args_list else None

    @property
    def called(self):
        return bool(self.call_args_list)

    def __call__(self, *args, **kwargs):
        self.call_args_list.append(_Call(args, kwargs))
        effect = self.side_effect
        if effect is not None:
            if isinstance(effect, BaseException) or (
                    isinstance(effect, type) and issubclass(effect, BaseException)):
                raise effect
            if callable(effect):
                return effect(*args, **kwargs)
            return next(effect)
        if self.wraps is not None:
            return self.wraps(*args, **kwargs)
        return self.return_value

    def reset_mock(self):
        del self.call_args_list[:]

    def assert_called_once(self):
        assert self.call_count == 1, 'Expected one call, got %d' % self.call_count

    def assert_called_once_with(self, *args, **kwargs):
        self.assert_called_once()
        assert self.call_args == _Call(args, kwargs), (self.call_args, args, kwargs)

    def assert_called_with(self, *args, **kwargs):
        assert self.call_args == _Call(args, kwargs), (self.call_args, args, kwargs)

    def assert_not_called(self):
        assert not self.call_args_list, 'Expected no calls, got %d' % self.call_count


class _Patch(object):
    def object(self, target, name, new=_DEFAULT, return_value=_DEFAULT,
               side_effect=None, wraps=None, create=False):
        return _patched(target, name, new, return_value, side_effect, wraps)

    def dict(self, mapping, values=(), clear=False):
        return _patched_dict(mapping, dict(values), clear)

    def __call__(self, target, new=_DEFAULT, return_value=_DEFAULT,
                 side_effect=None, wraps=None):
        module_name, name = target.rsplit('.', 1)
        __import__(module_name)
        return _patched(sys.modules[module_name], name, new, return_value,
                        side_effect, wraps)


class _patched(object):
    """Replace one attribute; usable as a context manager or start/stop."""

    def __init__(self, target, name, new, return_value, side_effect, wraps):
        if new is _DEFAULT:
            new = Mock(return_value=return_value, side_effect=side_effect,
                       wraps=wraps)
        self.target, self.name, self.new = target, name, new
        self.previous = None

    def start(self):
        missing = object()
        self.previous = getattr(self.target, self.name, missing)
        self.missing = missing
        setattr(self.target, self.name, self.new)
        return self.new

    def stop(self):
        if self.previous is self.missing:
            delattr(self.target, self.name)
        else:
            setattr(self.target, self.name, self.previous)

    def __enter__(self):
        return self.start()

    def __exit__(self, *unused):
        self.stop()
        return False


class _patched_dict(object):
    """Update one mapping; usable as a context manager or start/stop."""

    def __init__(self, mapping, values, clear):
        self.mapping, self.values, self.clear = mapping, values, clear
        self.saved = None

    def start(self):
        self.saved = dict(self.mapping)
        if self.clear:
            self.mapping.clear()
        self.mapping.update(self.values)
        return self.mapping

    def stop(self):
        self.mapping.clear()
        self.mapping.update(self.saved)

    def __enter__(self):
        return self.start()

    def __exit__(self, *unused):
        self.stop()
        return False


def call(*args, **kwargs):
    return _Call(args, kwargs)


class _MockModule(object):
    Mock = Mock
    MagicMock = Mock
    patch = _Patch()
    DEFAULT = _DEFAULT
    call = staticmethod(call)


class Path(object):
    """The ``pathlib`` operations the contract cases use."""

    def __init__(self, path):
        self.path = path

    def __truediv__(self, other):
        return Path(os.path.join(self.path, other))

    __div__ = __truediv__

    def read_text(self, encoding='utf-8'):
        with io.open(self.path, encoding=encoding) as stream:
            return stream.read()

    def __str__(self):
        return self.path


mock = _MockModule()


class ContractCase(unittest.TestCase):
    """unittest.TestCase with the Python 3 names the cases use."""

    @contextlib.contextmanager
    def subTest(self, **unused_labels):
        yield

    def assertRaisesRegex(self, *args, **kwargs):
        return self.assertRaisesRegexp(*args, **kwargs)


def run(case_class):
    """Run every case; raise AssertionError naming each failed contract."""
    suite = unittest.TestLoader().loadTestsFromTestCase(case_class)
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=1).run(suite)
    if not result.wasSuccessful():
        raise AssertionError('%d native contract cases failed' %
                             (len(result.failures) + len(result.errors)))
    return result.testsRun
