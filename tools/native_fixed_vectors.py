"""Fixed vectors for the host-extension checks (Python 2.7 compatible).

The client keeps no Python implementation of a native operation, so the
checks compare the current extension with outputs recorded from the reviewed
native build. Each check regenerates its own seeded inputs and compares the
outputs in order. Floats compare within a relative tolerance: CI's Linux libm
and a Windows MinGW build differ in the last digits of transcendental
functions. Integers, booleans, strings and None compare exactly.

Recording replaces the stored outputs with the current extension's results:
set WOT_RECORD_NATIVE_VECTORS=1 only for a reviewed change of a native rule.
"""
from __future__ import print_function

import json
import math
import os

DIRECTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         'native_vectors')
TOLERANCE = 1e-9


def recording():
    return os.environ.get('WOT_RECORD_NATIVE_VECTORS') == '1'


def _path(name):
    return os.path.join(DIRECTORY, name + '.json')


def _plain(value):
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return dict((str(key), _plain(item)) for key, item in value.items())
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return {'float': repr(value)}
    return value


def _restore(value):
    if isinstance(value, list):
        return [_restore(item) for item in value]
    if isinstance(value, dict):
        if list(value) == ['float']:
            return float(value['float'])
        return dict((key, _restore(item)) for key, item in value.items())
    return value


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def close(actual, expected, tolerance=TOLERANCE, where='value'):
    """Raise AssertionError naming the first difference."""
    if isinstance(expected, float) or (
            isinstance(actual, float) and _number(expected)):
        if not _number(actual):
            raise AssertionError('%s: %r is not a number (%r)' %
                                 (where, actual, expected))
        actual, expected = float(actual), float(expected)
        if math.isnan(expected) or math.isnan(actual):
            if not (math.isnan(expected) and math.isnan(actual)):
                raise AssertionError('%s: %r != %r' % (where, actual, expected))
            return
        if math.isinf(expected) or math.isinf(actual):
            if actual != expected:
                raise AssertionError('%s: %r != %r' % (where, actual, expected))
            return
        scale = max(1.0, abs(actual), abs(expected))
        if abs(actual - expected) > tolerance * scale:
            raise AssertionError('%s: %r != %r' % (where, actual, expected))
        return
    if isinstance(expected, list):
        if (not isinstance(actual, (list, tuple)) or
                len(actual) != len(expected)):
            raise AssertionError('%s: %r != %r' % (where, actual, expected))
        for index, (left, right) in enumerate(zip(actual, expected)):
            close(left, right, tolerance, '%s[%d]' % (where, index))
        return
    if isinstance(expected, dict):
        if not isinstance(actual, dict) or sorted(
                str(key) for key in actual) != sorted(expected):
            raise AssertionError('%s: %r != %r' % (where, actual, expected))
        for key, item in actual.items():
            close(item, expected[str(key)], tolerance,
                  '%s[%r]' % (where, key))
        return
    if actual != expected or isinstance(actual, bool) != isinstance(
            expected, bool):
        raise AssertionError('%s: %r != %r' % (where, actual, expected))


class Vectors(object):
    """Compare (or, when recording, collect) one check's ordered outputs."""

    def __init__(self, name, tolerance=TOLERANCE):
        self.name = name
        self.tolerance = tolerance
        self.recording = recording()
        self.rows = []
        self.expected = None
        if not self.recording:
            with open(_path(name)) as stream:
                self.expected = _restore(json.load(stream))

    def check(self, label, actual, tolerance=None):
        index = len(self.rows)
        self.rows.append(_plain(actual))
        if self.recording:
            return
        if index >= len(self.expected):
            raise AssertionError('%s: more outputs than recorded (%d)' %
                                 (self.name, len(self.expected)))
        close(actual, self.expected[index],
              self.tolerance if tolerance is None else tolerance,
              '%s #%d %s' % (self.name, index, label))

    def finish(self):
        """Store a recording, or require that every output was compared."""
        if self.recording:
            if not os.path.isdir(DIRECTORY):
                os.makedirs(DIRECTORY)
            with open(_path(self.name), 'w') as stream:
                json.dump(self.rows, stream, separators=(',', ':'))
                stream.write('\n')
            return len(self.rows)
        if len(self.rows) != len(self.expected):
            raise AssertionError('%s: compared %d of %d recorded outputs' %
                                 (self.name, len(self.rows),
                                  len(self.expected)))
        return len(self.rows)
