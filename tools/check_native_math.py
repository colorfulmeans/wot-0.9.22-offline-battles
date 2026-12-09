"""Python 2 host conformance for the direct native geometry extension.

Usage: python2.7 tools/check_native_math.py EXTENSION [CLIENT_SCRIPTS]

Native outputs are compared with fixed vectors recorded from the reviewed
extension (tools/native_vectors/check_native_math.json). The client keeps no
Python sweep, so a rejected sweep must block (0.0 / no slide).
"""
from __future__ import print_function
import copy
import gc
import imp
import math
import os
import sys
import types
client_scripts = (sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'src', 'res', 'scripts', 'client'))
sys.path.insert(0, client_scripts)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Retail supplies these package parents; the source tree omits their stock
# __init__.py files. Supply only the package paths for this offline import.
for name in ('gui', 'gui.mods'):
    package = types.ModuleType(name)
    package.__path__ = [os.path.join(client_scripts, *name.split('.'))]
    sys.modules[name] = package
from gui.mods.offline_lan_0922 import tank_collision as contact
from gui.mods.offline_lan_0922 import native_math
from native_fixed_vectors import Vectors
backend = imp.load_dynamic('offline_math_batch_native', sys.argv[1])
native_math._backend, native_math._attempted = backend, True
vectors = Vectors('check_native_math')

def body(identity, x=0., z=0., **changes):
    result = dict(id=identity, x=x, y=0., z=z, yaw=0., shape=(1.5, 3.5, -.8, 2.))
    result.update(changes)
    return result

owner = body(1)
scenes = [
    (owner, (8., 8.), [body(2, 3.), body(3, z=12.)]),
    (owner, (0., 20.), [body(2, z=10.)]),
    (owner, (3., 2.), [body(2, z=10., y=20.)]),
    (body(1, yaw=.4, pitch=.15, roll=-.2, shape=[1.5, 3.5, -.8, 2.]),
     [6., -3.], [body(2, 4., -4., yaw=-.3)]),
    (owner, (0., 0.), []),
]
count = 0
retained = []
for index, (own, move, peers) in enumerate(scenes):
    before = copy.deepcopy((own, move, peers))
    first = backend.translation_fraction(own, move, peers)
    slide = backend.slide_translation(own, move, peers)
    vectors.check('scene%d.translation' % index, first)
    vectors.check('scene%d.slide' % index, slide)
    vectors.check('scene%d.slide_first' % index,
                  backend.slide_translation(own, move, peers, first))
    retained.append(backend.slide_translation(own, move, peers))
    assert (own, move, peers) == before
    # The client wrappers add no law of their own around the native sweep.
    assert contact.translation_fraction(own, move, peers) == first
    if first < 1.:
        assert contact.slide_translation(own, move, peers) == slide
    count += 5

# 0.10.0 human ram settlement needs ordered swept contacts as well as the
# accepted translation fraction. Retain caller-owned append and ID filtering.
for index, (own, move, peers) in enumerate(
        scenes + [(owner, (0., 20.), [body(4, z=10.), body(2, z=8.)])]):
    for identities in (None, set((2,))):
        hits = [(99, .75)]
        fraction = contact.translation_fraction(own, move, peers, hits, identities)
        vectors.check('contacts%d.%s' % (index, identities is None),
                      [fraction, [list(hit) for hit in hits]])
        assert hits[0] == (99, .75)
        count += 1

for index, (peers, pivot, movement) in enumerate([
        ([body(2, 3.)], 0., (0., 0.)),
        ([body(2, 5., 3., yaw=.3)], 1.2, (2., 1.)),
        ([body(2, 3., y=20.)], 0., (0., 0.))]):
    args = ((0., 0., 0.), 0., .75, owner['shape'], peers, pivot, movement)
    expected = backend.rotation_fraction(*args)
    vectors.check('rotation%d' % index, expected)
    assert contact.rotation_fraction(*args) == expected
    count += 2

class Conversion(object):
    def __float__(self): raise AssertionError('must not call custom conversion')
key_hash = next(value for value in range(100) if value not in map(hash, owner))
class Key(object):
    def __hash__(self): return key_hash
    def __eq__(self, other): raise AssertionError('must not call custom equality')
custom_keys = body(1)
custom_keys[Key()] = 1
unsupported = [body(1, x=Conversion()), body(1, id=long(1)),
               body(1, shape=[1.]), custom_keys]
for own in unsupported:
    assert backend.translation_fraction(own, (2., 1.), []) is None
for method, args in [(backend.translation_fraction, ()),
                     (backend.slide_translation, (owner, [1.], [])),
                     (backend.rotation_fraction, ((0.,), 0., 1., owner['shape'], []))]:
    assert method(*args) is None

# A rejected sweep is not proved: the client blocks it and appends nothing.
failures = native_math.snapshot()['failures']
rejected = body(1, shape=[1.])
hits = []
assert contact.translation_fraction(rejected, (2., 1.), [body(2, z=9.)]) == 0.
assert contact.translation_fraction(rejected, (2., 1.), [body(2, z=9.)], hits) == 0.
assert hits == []
assert contact.slide_translation(rejected, (2., 1.), [body(2, z=9.)]) == (0., 0.)
assert contact.rotation_fraction((0.,), 0., 1., owner['shape'], []) == 0.
assert native_math.snapshot()['failures'] == failures + 4
count += 4

# Large clear travel does not impose a separate native physics work cap.
assert backend.rotation_fraction((0., 0., 0.), 0., 0., owner['shape'],
                                 [], 0., (60000., 0.)) == 1.
count += 1

# Named contract cases moved from tests/test_port_0922_contact_motion.py
# (TranslationSweepTests): the same inputs and assertions, now evaluated
# against the native sweeps.
def tank(identity, x, z, y=0., yaw=0.):
    return dict(id=identity, x=x, y=y, z=z, yaw=yaw, mass=25000., vx=0., vz=0.,
                shape=(1.5, 3.5, -.8, 2.), contact_armor=100., alive=True,
                ram_profile=dict(spall_coefficient=1., ramming_bonus=0.))

def near(actual, expected, places=7):
    assert round(abs(actual - expected), places) == 0, (actual, expected, places)

# test_zero_first_fraction_still_sweeps_the_projected_tangent
for second_obstacle in (False, True):
    others = [tank(2, 2.99, 0.)] + ([tank(3, 0., 7.2)] if second_obstacle else [])
    moving, movement = tank(1, 0., 0.), (.2, 1.)
    fraction = contact.translation_fraction(moving, movement, others)
    expected = contact.slide_translation(moving, movement, others)
    actual = contact.slide_translation(moving, movement, others, first_fraction=fraction)
    vectors.check('tangent.%s' % second_obstacle, [fraction, expected, actual])
    assert fraction == 0. and expected == actual and actual[0] == 0.
    near(.21 if second_obstacle else 1., actual[1])
    count += 1
# test_slide_geometry_expires_before_the_next_live_roster
side, ahead = tank(2, 2.99, 0.), tank(3, 0., 7.2)
for ahead_z, ahead_y, expected in ((7.2, 0., .21), (30., 0., 1.), (7.2, 20., 1.),
                                   (7.2, 0., .21)):
    ahead.update(z=ahead_z, y=ahead_y)
    accepted = contact.slide_translation(tank(1, 0., 0.), (.2, 1.), [side, ahead])
    vectors.check('expiry.%s.%s' % (ahead_z, ahead_y), accepted)
    assert accepted[0] == 0.
    near(expected, accepted[1])
    count += 1
# test_slide_far_peers_do_not_hide_a_later_tangent_blocker
side, ahead = tank(2, 3., 0.), tank(3, 0., 12.)
far = [tank(i, 100. + i, -100.) for i in range(4, 31)]
for order, others in enumerate(([side] + far + [ahead], [ahead] + far + [side])):
    moving = tank(1, 0., 0.)
    fraction = contact.translation_fraction(moving, (8., 8.), others)
    accepted = contact.slide_translation(moving, (8., 8.), others, first_fraction=fraction)
    vectors.check('far_peers%d' % order, [fraction, accepted])
    near(.01, accepted[0])
    near(5.01, accepted[1])
    count += 1
# test_a_clear_endpoint_cannot_skip_an_intervening_hull
for yaw in (0., .7, math.pi / 2, -2.1):
    for distance in (10., 100.):
        moving, blocker = tank(1, 0., 0.), tank(2, 0., 8., yaw=yaw)
        fraction = contact.translation_fraction(moving, (0., distance), [blocker])
        vectors.check('endpoint.%s.%s' % (yaw, distance), fraction)
        assert 0. < fraction < 1.
        hit = contact.obb_contact(0., distance * fraction, 0., moving['shape'],
                                  0., 8., yaw, blocker['shape'])
        near(contact.POSITION_SLOP, hit[2], 8)
        count += 1
# test_overlap_can_escape_or_slide_but_cannot_deepen
a, b = tank(1, 0., 0.), tank(2, 0., 6.)
assert contact.translation_fraction(a, (0., -100.), [b]) == 1.
assert contact.translation_fraction(a, (10., 0.), [b]) == 1.
assert contact.translation_fraction(a, (0., 100.), [b]) == 0.
b['y'] = 20.
assert contact.translation_fraction(a, (0., 100.), [b]) == 1.
count += 4

# Named contract cases moved from tests/test_port_0922_contact_dynamics.py and
# tests/test_port_0922_track_pivot.py: rotation sweeps against the native law.
shape = (1.5, 3.5, -.8, 2.)
# test_clear_recovery_arc_is_pruned_without_losing_an_interior_contact
peer = tank(2, 0., 7.6)
assert contact.rotation_fraction((0., 0., 0.), 0., .85, shape, [peer]) == 1.
peer['x'], peer['z'] = 5., 0.
interior = contact.rotation_fraction((0., 0., 0.), 0., math.pi / 2, shape, [peer])
vectors.check('rotation.interior_contact', interior)
assert interior < 1.
# test_side_hug_cannot_be_bypassed_by_repeated_traverse
for actor in (1, 1000001):
    for direction in (-1., 1.):
        peer, yaw = tank(actor, 3., 0.), 0.
        for unused in range(120):
            delta = direction * .02
            yaw += delta * contact.rotation_fraction((0., 0., 0.), yaw, yaw + delta, shape, [peer])
        vectors.check('rotation.side_hug.%d.%s' % (actor, direction), yaw)
        assert abs(yaw) < .003 and peer['x'] == 3.
        peer['x'] = 10.
        assert contact.rotation_fraction((0., 0., 0.), yaw, yaw + .02, shape, [peer]) == 1.
# test_turn_can_leave_an_existing_corner_contact
peer = tank(2, 2.99, 5.)
assert contact.rotation_fraction((0., 0., 0.), 0., -.2, shape, [peer]) == 1.
deeper = contact.rotation_fraction((0., 0., 0.), 0., .2, shape, [peer])
vectors.check('rotation.corner_deeper', deeper)
assert deeper < .02
peer['y'] = 8.
assert contact.rotation_fraction((0., 0., 0.), 0., .2, shape, [peer]) == 1.
# test_turn_sweep_checks_between_clear_endpoint_poses
peer = tank(2, 5., 0.)
for yaw in (0., math.pi / 2):
    assert contact.obb_contact(0., 0., yaw, shape, 5., 0., 0., shape) is None
between = contact.rotation_fraction((0., 0., 0.), 0., math.pi / 2, shape, [peer])
vectors.check('rotation.between_endpoints', between)
assert between < 1.
# test_tank_contact_checks_arc_translation_not_only_final_heading (track pivot)
small = (.3, .3, -.5, .5)
others = [dict(id=2, x=.5, y=0., z=1., yaw=0., shape=small)]
assert contact.rotation_fraction((0., 0., 0.), 0., math.pi, small, others) == 1.
arc = contact.rotation_fraction((0., 0., 0.), 0., math.pi - .001, small, others,
                                pivot_offset=1.5)
vectors.check('rotation.pivot_arc', arc)
assert 0. < arc < .5
count += 13

# Repeated native calls neither retain borrowed inputs nor overwrite old results.
def borrowed_counts():
    return [sys.getrefcount(item) for item in (owner, scenes[0][2], owner['shape'])]
gc.collect()
references = borrowed_counts()
saved = copy.deepcopy(retained)
for unused in range(200): backend.slide_translation(owner, (8., 8.), scenes[0][2])
gc.collect()
assert references == borrowed_counts(), (references, borrowed_counts())
assert retained == saved
recorded = vectors.finish()
print('Direct native representative conformance passed: %d comparisons, '
      '%d fixed vectors' % (count, recorded))
