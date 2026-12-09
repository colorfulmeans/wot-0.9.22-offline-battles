"""unittest-style assertions for named native scenario checks (Python 2.7).

The host-extension checks run under CPython 2.7 without the Python 3 test
harness. A scenario class keeps its original test bodies and expectations;
run_scenarios() calls every ``test_*`` method on a fresh instance.
"""
from __future__ import print_function


class _Context(object):
    def __enter__(self):
        return self

    def __exit__(self, *unused):
        return False


class Scenarios(object):
    """The assertion subset the ported scenarios use."""

    def subTest(self, **unused):
        return _Context()

    def fail(self, message=None):
        raise AssertionError(message)

    def assertEqual(self, first, second, message=None):
        if not first == second:
            raise AssertionError(message or '%r != %r' % (first, second))

    def assertNotEqual(self, first, second, message=None):
        if first == second:
            raise AssertionError(message or '%r == %r' % (first, second))

    def assertAlmostEqual(self, first, second, places=7, message=None, delta=None):
        if delta is not None:
            if abs(first - second) > delta:
                raise AssertionError(message or '%r != %r within %r' % (first, second, delta))
        elif round(abs(first - second), places) != 0:
            raise AssertionError(message or '%r != %r to %d places' % (first, second, places))

    def assertTrue(self, value, message=None):
        if not value:
            raise AssertionError(message or '%r is not true' % (value,))

    def assertFalse(self, value, message=None):
        if value:
            raise AssertionError(message or '%r is not false' % (value,))

    def assertIs(self, first, second, message=None):
        if first is not second:
            raise AssertionError(message or '%r is not %r' % (first, second))

    def assertIsNone(self, value, message=None):
        if value is not None:
            raise AssertionError(message or '%r is not None' % (value,))

    def assertIsNotNone(self, value, message=None):
        if value is None:
            raise AssertionError(message or 'unexpectedly None')

    def assertIn(self, member, container, message=None):
        if member not in container:
            raise AssertionError(message or '%r not in %r' % (member, container))

    def assertNotIn(self, member, container, message=None):
        if member in container:
            raise AssertionError(message or '%r in %r' % (member, container))

    def assertGreater(self, first, second, message=None):
        if not first > second:
            raise AssertionError(message or '%r <= %r' % (first, second))

    def assertGreaterEqual(self, first, second, message=None):
        if not first >= second:
            raise AssertionError(message or '%r < %r' % (first, second))

    def assertLess(self, first, second, message=None):
        if not first < second:
            raise AssertionError(message or '%r >= %r' % (first, second))

    def assertLessEqual(self, first, second, message=None):
        if not first <= second:
            raise AssertionError(message or '%r > %r' % (first, second))


def run_scenarios(*classes):
    """Run every scenario method; return the count per class."""
    counts = {}
    for cls in classes:
        names = sorted(name for name in dir(cls) if name.startswith('test_'))
        for name in names:
            case = cls()
            setup = getattr(case, 'setUp', None)
            if setup is not None:
                setup()
            try:
                getattr(case, name)()
            except Exception:
                print('Native scenario failed: %s.%s' % (cls.__name__, name))
                raise
        counts[cls.__name__] = len(names)
    return counts
