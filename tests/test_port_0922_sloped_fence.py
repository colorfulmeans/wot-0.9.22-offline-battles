"""Replay the tilted native fence faces from the 20260920-102444 report."""
import json
import types
import unittest
from unittest import mock

from test_port_0922_destructibles import ROOT, _Vector as V
from gui.mods.offline_lan_0922 import destructibles_sensor as sensor


class SlopedFenceTests(unittest.TestCase):
    # The Malinovka fence fixture of the retired baseline replay module.
    def setUp(self):
        self.contacts = json.loads((ROOT /
            'tests/fixtures/malinovka_202347_contacts.json').read_text())
        self.broken = set()
        self.addCleanup(sensor.set_catalog, None)
        sensor.set_catalog(json.loads(
            (ROOT / 'destructibles/02_malinovka.json').read_text()))
        state = mock.patch.dict(sensor.__dict__, {
            'xrange': range, 'g_offh_destr_instances': {},
            'g_offh_destr_contact_bins': {},
            'g_offh_destr_speculative': set(),
            'g_offh_destr_isolated_chunks': set(),
            'g_offh_destr_isolated_slots': set()})
        state.start()
        self.addCleanup(state.stop)
        authority = types.SimpleNamespace(
            is_destroyed=lambda *key: key in self.broken)
        patch = mock.patch.object(sensor, '_get_destr_authority',
                                  return_value=authority)
        patch.start()
        self.addCleanup(patch.stop)

    def install(self, contact):
        sensor.g_offh_destr_instances.clear()
        sensor.g_offh_destr_contact_bins.clear()
        self.broken.clear()
        for owner in contact['native_contact_evidence']['nearby_owners']:
            identity = tuple(owner['identity'])
            instance = dict(filename=owner['filename'], kind=owner['kind'],
                boxes=[(b['center'], b['axes'], b['material'])
                       for b in owner['boxes']])
            sensor.g_offh_destr_instances[identity] = instance
            sensor._index_catalog_instance_1513(
                sensor.g_offh_destr_contact_bins, identity, instance)
            self.broken.update(identity + (b['material'],)
                               for b in owner['boxes'] if b['broken'])
        witness = contact['native_contact_evidence']['surface_witnesses'][0]
        return (V(contact['ray_start']), V(contact['ray_end']),
                V(witness['hit']), tuple(witness['key']))

    def latest_contacts(self):
        return json.loads((ROOT /
            'tests/fixtures/malinovka_102444_contacts.json').read_text())

    @staticmethod
    def query(start, end, surfaces, pruned=False):
        calls = []
        def collide(space, a, b, flags, keep):
            calls.append((a, b))
            direction = b - a
            length = direction.length
            direction.normalise()
            found = []
            for point, normal, key in reversed(surfaces):
                delta = point - a
                distance = sum(getattr(delta, axis) * getattr(direction, axis)
                               for axis in ('x', 'y', 'z'))
                if -1e-7 <= distance <= length + 1e-7:
                    found.append((distance, point, normal, key))
            if pruned:
                # Match a native traversal that first prunes to the nearest
                # distance and reveals a backing face only after a recast.
                found.sort(key=lambda row: row[0])
                for unused, point, normal, key in found:
                    if keep(*key):
                        return point, normal
                return None
            accepted = [row for row in found if keep(*row[3])]
            if accepted:
                row = min(accepted, key=lambda value: value[0])
                return row[1], row[2]
            return None
        result = sensor.collide_motion_segment(
            1, start, end, lambda *key: True, collide)
        return result, len(calls)

    def witnesses(self, contact):
        start, end, unused, unused_key = self.install(contact)
        surfaces = [(V(row['hit']), V(row['normal']), tuple(row['key']))
            for row in contact['native_contact_evidence']['surface_witnesses']]
        return start, end, surfaces

    def test_projection_requires_an_authored_side_face(self):
        for contact in self.latest_contacts():
            a, b, surfaces = self.witnesses(contact)
            # A sloping terrain/top face is not a local vertical original.
            surfaces = [(p, V(0, 1, 0), key) for p, n, key in surfaces]
            result, unused = self.query(a, b, surfaces)
            self.assertIsNotNone(result)

    def test_stacked_live_unregistered_and_isolated_owners_still_block(self):
        contact = self.latest_contacts()[0]
        for state in ('live', 'unregistered', 'isolated'):
            with self.subTest(state=state):
                a, b, surfaces = self.witnesses(contact)
                source = sensor.g_offh_destr_instances[(31871, 2)]
                identity = (31871, 900)
                extra = dict(source)
                # Move along the tilted authored up, preserving the footprint.
                extra['boxes'] = [(tuple(center[i] + 20 * axes[1][i]
                    for i in range(3)), axes, material)
                    for center, axes, material in source['boxes']]
                if state == 'unregistered':
                    catalog = sensor._destructible_catalog
                    catalog['baked_instances'][identity] = extra
                    point = surfaces[0][0]
                    keys = list(sensor._baked_bin_keys_for_bounds_1513(
                        point.x, point.x, point.z, point.z))
                    for key in keys:
                        catalog['baked_shot_bins'].setdefault(key, set()).add(identity)
                else:
                    sensor.g_offh_destr_instances[identity] = extra
                    # The native model may be registered in this contact bin
                    # even when its damage modules are vertically displaced.
                    point = surfaces[0][0]
                    key = sensor._destructible_bin_key(point.x, point.z)
                    sensor.g_offh_destr_contact_bins[key].add(identity)
                    if state == 'isolated':
                        sensor.g_offh_destr_isolated_slots.add(identity)
                        self.broken.update(identity + (box[2],)
                                           for box in extra['boxes'])
                result, unused = self.query(a, b, surfaces)
                self.assertIsNotNone(result)
                if state == 'unregistered':
                    del catalog['baked_instances'][identity]
                    for key in keys:
                        catalog['baked_shot_bins'][key].discard(identity)
