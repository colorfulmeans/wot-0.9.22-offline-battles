"""CPython 2.7 host-bridge conformance of the destructible box geometry.

Every operation is compared with the outputs recorded in
tools/native_vectors/native_box_geometry.json; the shipping sensor adapter
must return exactly what the raw extension returns.
"""
from __future__ import print_function
import imp
import math
import random
import sys
import os
import time
import types

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(root, 'src', 'res', 'scripts', 'client'))
sys.path.insert(0, os.path.join(root, 'tools'))
for name in ('gui', 'gui.mods', 'gui.mods.offline_lan_0922'):
    module = types.ModuleType(name)
    module.__path__ = [os.path.join(root, 'src', 'res', 'scripts', 'client', *name.split('.'))]
    sys.modules[name] = module
from gui.mods.offline_lan_0922 import destructibles_sensor as sensor
from gui.mods.offline_lan_0922 import native_math
from native_fixed_vectors import Vectors
b = imp.load_dynamic('offline_math_batch_native', sys.argv[1])
native_math._backend, native_math._attempted = b, True
vectors = Vectors('native_box_geometry')

# Exact union/order of the integer collision grid, including overlapping
# rectangles and Python int truncation. Out-of-domain inputs are rejected.
cell_cases = [(), ((-2, 2, -3, 4),), ((0, 1, 0, 1), (1, 2, -1, 2)),
              ((4, 2, 0, 2),), ((-2.9, 2.9, -1.8, 1.8),)]
cell_random = random.Random(287)
for unused in range(40):
    cell_cases.append(tuple(tuple(cell_random.randint(-6, 6) for axis in range(4))
                            for rectangle in range(4)))
for index, rectangles in enumerate(cell_cases):
    vectors.check('cells-%d' % index, b.destr_box_geometry(3, rectangles))
assert b.destr_box_geometry(3, ((0, 1000000, 0, 1000000),)) is None
class CustomCell(object):
    def __int__(self):
        raise AssertionError('Native grid must not invoke custom conversion')
assert b.destr_box_geometry(3, ((CustomCell(), 2, 0, 2),)) is None
sample = ((-8, 8, -8, 8), (-4, 12, -4, 12))
stamp = time.clock()
for unused in range(3000):
    b.destr_box_geometry(3, sample)
native_cells_ms = (time.clock()-stamp)*1000.
print('Spatial cell union: native %.3f ms; excludes engine work' % native_cells_ms)


class Vector(object):
    def __init__(self, values):
        self.x, self.y, self.z = values


def close(actual, expected):
    if expected is None:
        assert actual is None, (actual, expected)
    elif isinstance(expected, (tuple, list)):
        assert len(actual) == len(expected), (actual, expected)
        for a, e in zip(actual, expected):
            close(a, e)
    elif isinstance(expected, bool):
        assert bool(actual) == expected, (actual, expected)
    else:
        assert abs(actual - expected) <= 2.e-10 * (1. + abs(expected)), (actual, expected)


rng = random.Random(132223)
epsilon = sensor._CATALOG_POINT_EPSILON
cases = []
for index in range(200):
    center = tuple(rng.uniform(-50., 50.) for unused in range(3))
    scale = [rng.uniform(.1, 8.) for unused in range(3)]
    yaw = rng.uniform(-math.pi, math.pi)
    cy, sy = math.cos(yaw), math.sin(yaw)
    local = ((scale[0], 0., 0.),
             (rng.uniform(-.7, .7) * scale[0], scale[1], 0.),
             (rng.uniform(-.7, .7) * scale[0], rng.uniform(-.7, .7) * scale[1], scale[2]))
    axes = tuple((cy*x + sy*z, y, -sy*x + cy*z) for x, y, z in local)
    if index % 11 == 0:
        axes += ((.1, .2, .3),)
    box = center, axes, None
    point = tuple(center[i] + rng.uniform(-10., 10.) for i in range(3))
    start = tuple(center[i] + rng.uniform(-20., 20.) for i in range(3))
    end = tuple(center[i] + rng.uniform(-20., 20.) for i in range(3))
    cases.append((box, point, start, end))
unit = ((0., 0., 0.), ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.)), None)
for point in ((0., 0., 0.), (1. + epsilon, 0., 0.), (1. + epsilon + 1.e-7, 0., 0.)):
    cases.append((unit, point, (-2., 0., 0.), (2., 0., 0.)))
cases.append((((0., 0., 0.), ((0., 0., 0.),) * 3, None), (0.,) * 3, (0.,) * 3, (1.,) * 3))

for index, (box, point, start, end) in enumerate(cases):
    rows = []
    for flags in range(1, 8):
        output = b.destr_box_geometry(0, ((box,), point, start, end, epsilon, flags))
        assert output is not None
        rows.append(output[0])
    for padding in (0., -.01, .1):
        rows.append(b.destr_box_geometry(0, ((box,), None, start, end, padding, 2))[0][1])
    vectors.check('probe-%d' % index, rows)
    # The shipping sensor adapter converts engine vectors and boxes without
    # changing the extension's answer.
    close((sensor._point_in_world_box(Vector(point), box),
           sensor._segment_world_box_interval(Vector(start), Vector(end), box)),
          (rows[0][0], rows[1][1]))

for index, (box, point, start, end) in enumerate(cases):
    rows = [b.destr_box_geometry(2, ((box,), point, start, end, epsilon, normal))[0]
            for normal in (None, (1., 0., 0.), (.1, 1.e-6, .3), (0., 0., 0.))]
    vectors.check('witness-%d' % index, rows)

for index in range(0, len(cases), 3):
    boxes = tuple(row[0] for row in cases[index:index+3])
    result = b.destr_box_geometry(1, boxes)
    vectors.check('envelope-%d' % index, result)
    expected = None if result[0] is None else tuple(result[0]) + (None,)
    close(sensor._instance_motion_envelope_1513({'boxes': boxes}), expected)
assert b.destr_box_geometry(1, ()) == (None,)
assert b.destr_box_geometry(0, ((unit,), (0.,) * 3, None, None, epsilon, 0)) is None
assert b.destr_box_geometry(0, ((unit,), ('wrong', 0., 0.), None, None, epsilon, 1)) is None

boxes = tuple(row[0] for row in cases[:16])
point, start, end = cases[0][1:]
stamp = time.clock()
for unused in range(1000):
    b.destr_box_geometry(0, (boxes, point, start, end, epsilon, 3))
native_ms = (time.clock() - stamp) * 1000.
print('Box conformance passed: %d probes, %d envelopes, degeneracy and rejection' %
      (len(cases) * 10, (len(cases) + 2) // 3))
print('16-box batch only: native %.3f ms; excludes engine/adapter work' % native_ms)

print('Motion witness conformance passed: %d complete rows' % (len(cases)*4))

assert b.destr_box_geometry(2, ((unit,), (0.,)*3, (0.,)*3, (1.,)*3, epsilon, ('wrong', 0., 0.))) is None
normal = (1., 0., 0.)
stamp = time.clock()
for unused in range(1000):
    b.destr_box_geometry(2, (boxes, point, start, end, epsilon, normal))
witness_native_ms = (time.clock() - stamp) * 1000.
print('Complete 16-box witness batch: native %.3f ms; excludes engine/adapter work' % witness_native_ms)

# Exercise the shipping adapter as well as the raw extension: bookkeeping
# must never discard a successful operation or count it as a failure.
dispatch = imp.load_source('box_geometry_dispatch_check', os.path.join(root,
    'src', 'res', 'scripts', 'client', 'gui', 'mods', 'offline_lan_0922', 'native_math.py'))
dispatch._backend = b
for op, payload in ((0, ((unit,), None, (-2.,0.,0.), (2.,0.,0.), 0., 2)),
                    (1, (unit,)),
                    (2, ((unit,), (0.,0.,0.), (-2.,0.,0.), (2.,0.,0.), epsilon, None)),
                    (3, ((-2, 2, -3, 3),))):
    close(dispatch.call('destr_box_geometry', op, payload), b.destr_box_geometry(op, payload))
assert dispatch._calls['destr_box_geometry'] == 4 and dispatch._failures == 0
recorded = vectors.finish()
print('Actual adapter passed opcodes 0/1/2/3 without failure; %d fixed vectors' % recorded)
