"""Current swept-hull chunk planning through the complete CPython 2.7 host.

The tiny separately loaded Vector3 model provides only the reviewed float32
constructor/index contract. Plans are compared with
tools/native_vectors/native_destructible_chunks.json; the sensor adapter must
return exactly the extension's plan. This cannot establish #1513 in-game
admission.
"""
from __future__ import print_function
import gc
import math
import os
import random
import struct
import sys
import types


def load_extension(name, path):
    if sys.version_info[0] < 3:
        import imp
        return imp.load_dynamic(name, path)
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ensure_client_packages():
    """CPython 2.7 needs explicit packages for the engine-owned gui namespace."""
    if 'gui.mods.offline_lan_0922' in sys.modules:
        return
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    client = os.path.join(root, 'src/res/scripts/client')
    for name in ('gui', 'gui.mods', 'gui.mods.offline_lan_0922'):
        if name not in sys.modules:
            package = types.ModuleType(name)
            package.__path__ = [os.path.join(client, *name.split('.'))]
            sys.modules[name] = package


def box(x, z, length=3.5, width=1.7, yaw=0., y=0., fourth=None):
    sy, cy = math.sin(yaw), math.cos(yaw)
    axes = [(cy * width, 0., -sy * width), (0., 1.3, 0.),
            (sy * length, 0., cy * length)]
    if fourth is not None:
        axes.append(fourth)
    return ((x, y, z), tuple(axes))


def run(backend):
    ensure_client_packages()
    from gui.mods.offline_lan_0922 import native_math
    from gui.mods.offline_lan_0922 import destructibles_sensor as sensor
    from native_fixed_vectors import Vectors
    vectors = Vectors('native_destructible_chunks')
    previous_backend, previous_attempted = native_math._backend, native_math._attempted
    previous_radius = sensor._SOLID_CONTACT_RADIUS_1513
    previous_chunk = sensor._DESTRUCTIBLE_CHUNK_METRES_1513
    counters = dict(queries=0, unanswered=0, rejections=0)
    native_math._backend, native_math._attempted = backend, True
    rng = random.Random(151310112)
    try:
        def compare(values, label, answered=True):
            before = native_math.snapshot()['destr_required_chunks']
            raw = backend.destr_required_chunks(values, (
                sensor._SOLID_CONTACT_RADIUS_1513, sensor._DESTRUCTIBLE_CHUNK_METRES_1513))
            actual = sensor._tree_motion_required_chunks_1513(values)
            if answered:
                assert raw is not None, ('rejected plan', label)
                assert actual == (('ready', 'pending', 'hard')[raw[0]], raw[1]), (label, actual, raw)
                assert native_math.snapshot()['destr_required_chunks'] == before + 1
                vectors.check(label, actual)
                counters['queries'] += 1
            else:
                # An unanswered plan names no chunk.
                assert raw is None and actual is None, (label, raw, actual)
                assert native_math.snapshot()['destr_required_chunks'] == before
                counters['unanswered'] += 1
            return actual

        for case in range(300):
            values = []
            x, z = rng.uniform(-1900., 1900.), rng.uniform(-1900., 1900.)
            for i in range(rng.randrange(1, 9)):
                values.append(box(x + i * .9, z + i * .7,
                    rng.uniform(.1, 15.), rng.uniform(.1, 8.),
                    rng.uniform(-math.pi, math.pi), rng.uniform(-50., 50.),
                    (rng.uniform(-4., 4.), rng.uniform(-2., 2.), rng.uniform(-4., 4.))))
            compare(values, 'random-%d' % case)
            if case < 100:
                values[0] = box(100., -100., rng.uniform(1., 15.), 4.)
                compare(values, 'corner-%d' % case)
        for boundary in (-1200., -200., -100., 0., 100., 200., 1200.):
            bits = struct.unpack('<I', struct.pack('<f', boundary))[0]
            around = [boundary - 1.e-5, boundary, boundary + 1.e-5]
            if boundary:
                around += [struct.unpack('<f', struct.pack('<I', bits + d))[0]
                           for d in (-1, 1)]
            for x in around:
                for z in around:
                    for yaw in (0., .3, -1.2):
                        compare([box(x, z, .5, .5, yaw)],
                                'boundary-%r-%r-%r' % (x, z, yaw))
        compare([], 'empty')
        for length in (799.499999, 799.5, 799.500001, 1600.):
            compare([box(0., 0., length, .5)], 'length-%r' % length)
        for radius in (-.1, 0., .5, 1.25):
            for chunk_size in (25., 100., 150., -100.):
                sensor._SOLID_CONTACT_RADIUS_1513 = radius
                sensor._DESTRUCTIBLE_CHUNK_METRES_1513 = chunk_size
                compare([box(99.5, -100.5, 9., 3., .12)],
                        'tuning-%r-%r' % (radius, chunk_size))
        sensor._SOLID_CONTACT_RADIUS_1513 = previous_radius
        sensor._DESTRUCTIBLE_CHUNK_METRES_1513 = previous_chunk
        probe = [box(0., 0., 4., 2.)]
        for x in (-13000., 13000.):
            compare([box(x, 0.)], 'outside-%r' % x, answered=False)

        class Trap(object):
            def __float__(self): raise AssertionError('native called conversion')
            def __abs__(self): raise AssertionError('native called absolute value')
            def __iter__(self): raise AssertionError('native called iteration')
        class SequenceTrap(list):
            def __iter__(self): raise AssertionError('native iterated custom sequence')
            def __len__(self): raise AssertionError('native measured custom sequence')
        bad = [Trap(), SequenceTrap(probe), [((Trap(), 0., 0.), ())],
               [((0., 0., 0.), ((0., 0., Trap()),))]]
        for value in bad:
            assert backend.destr_required_chunks(value, (.5, 100.)) is None
            counters['rejections'] += 1
        for tuning in ((.5, 0.), (float('nan'), 100.), (.5, float('inf')),
                       (.5, Trap())):
            assert backend.destr_required_chunks(probe, tuning) is None
            counters['rejections'] += 1
        # Over-budget geometry does not read a later malformed entry.
        assert backend.destr_required_chunks([box(0., 0., 1700.), Trap()], (.5,100.)) == (2,())
        # A generator is not a sequence: the plan is unanswered, nothing read.
        seen = []
        def generated():
            seen.append(1)
            yield probe[0]
        assert sensor._tree_motion_required_chunks_1513(generated()) is None
        assert seen == []
        counters['unanswered'] += 1
        references = sys.getrefcount(probe[0])
        saved = repr(probe)
        for unused in range(1000):
            assert backend.destr_required_chunks(probe, (.5,100.))[0] == 0
        gc.collect()
        assert sys.getrefcount(probe[0]) == references and repr(probe) == saved
        counters['fixed_vectors'] = vectors.finish()
        print('Destructible required-chunk conformance:', counters)
        return counters
    finally:
        native_math._backend, native_math._attempted = previous_backend, previous_attempted
        sensor._SOLID_CONTACT_RADIUS_1513 = previous_radius
        sensor._DESTRUCTIBLE_CHUNK_METRES_1513 = previous_chunk


if __name__ == '__main__':
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:0] = [os.path.join(root, 'tools'), os.path.join(root, 'src/res/scripts/client')]
    if len(sys.argv) != 2:
        raise SystemExit('usage: check_native_destructible_chunks.py FULL_HOST_EXTENSION')
    run(load_extension('offline_math_batch_native', sys.argv[1]))
