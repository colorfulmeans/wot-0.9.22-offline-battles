import math
import types
import unittest
from unittest import mock
from gui.mods.offline_lan_0922 import destructibles_sensor as sensor
from gui.mods.offline_lan_0922 import native_destructibles as native
from gui.mods.offline_lan_0922 import native_math
from gui.mods.offline_lan_0922 import native_input_diagnostics as diagnostics
import native_host


def setUpModule():
    native_host.install_module()


class Vector:
    def __init__(self, x, y=0., z=0.):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, other):
        return Vector(self.x-other.x, self.y-other.y, self.z-other.z)

    @property
    def length(self):
        return math.sqrt(self.x*self.x+self.y*self.y+self.z*self.z)


class NativeBoxAdapterTests(unittest.TestCase):
    def test_spatial_signature_uses_native_cells_but_reads_current_generations(self):
        generations = {(-1, 2): 7}
        with mock.patch.dict(sensor.__dict__, {
                'g_offh_destr_spatial_cell_generations': generations,
                'g_offh_destr_spatial_global_generation': 3}), \
                mock.patch.object(native_math, 'call', wraps=native_math.call) as call:
            rectangles = ((-1, 0, 2, 2),)
            self.assertEqual((3, (((-1, 2), 7), ((0, 2), 0))),
                             sensor._spatial_cell_signature_1513(rectangles))
            generations[(0, 2)] = 8
            self.assertEqual((3, (((-1, 2), 7), ((0, 2), 8))),
                             sensor._spatial_cell_signature_1513(rectangles))
            call.assert_called_with('destr_box_geometry', 3, rectangles)

    def test_box_rejection_evidence_names_the_actual_native_opcode(self):
        with mock.patch.dict(diagnostics.__dict__, {'_counts': {}, '_reported': set(), '_reports_by_method': {}}), \
                mock.patch.object(diagnostics, '_write_record') as write:
            diagnostics.record('destr_box_geometry', (0, ((), None, None, None, .05, 7)))
            self.assertEqual({'family': 'destr_box_geometry', 'opcode': 0},
                             write.call_args.args[0]['native_profile'])
            diagnostics.record('destr_box_geometry', (1, ()))
            self.assertEqual({'family': 'destr_box_geometry', 'opcode': 1},
                             write.call_args.args[0]['native_profile'])
            diagnostics.record('destr_box_geometry', (3, ((-9, -9, 14, 15),)))
            self.assertEqual({'family': 'destr_box_geometry', 'opcode': 3},
                             write.call_args.args[0]['native_profile'])

    def test_envelope_keeps_original_box_identity_cache_and_none_semantics(self):
        axes = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))
        boxes = [((0., 0., 0.), axes, 73)]
        instance = {'boxes': boxes}
        with mock.patch.object(native, 'box_envelope', wraps=native.box_envelope) as envelope:
            first = sensor._instance_motion_envelope_1513(instance)
            self.assertEqual(((0., 0., 0.), axes, None), first)
            self.assertIs(first, sensor._instance_motion_envelope_1513(instance))
            envelope.assert_called_once()
            instance['boxes'] = list(boxes)
            self.assertEqual(first, sensor._instance_motion_envelope_1513(instance))
            self.assertEqual(2, envelope.call_count)
        # The extension has no envelope for a box without extent.
        flat = [((0., 0., 0.), ((0., 0., 0.),) * 3, 73)]
        self.assertIsNone(sensor._instance_motion_envelope_1513({'boxes': flat}))

    def test_owned_broken_module_uses_one_batch_and_keeps_authority_checks(self):
        # The ray (0..10 m) hits the broken panel (74) round the witness at
        # 3 m, then the intact part (73) beyond it.
        axes = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))
        boxes = [((9., 0., 0.), axes, 73), ((3., 0., 0.), axes, 74)]
        authority = types.SimpleNamespace(is_destroyed=mock.Mock(side_effect=lambda chunk, item, material: material == 74))
        with mock.patch.dict(sensor.__dict__, {
                'g_offh_destr_instances': {(22, 7): {'kind': 'structure', 'boxes': boxes}},
                'g_offh_destr_speculative': set()}), \
                mock.patch.object(sensor, '_destructible_isolated_1513', return_value=False), \
                mock.patch.object(sensor, '_get_destr_authority', return_value=authority), \
                mock.patch.object(native, 'box_probe', wraps=native.box_probe) as probe:
            result = sensor._owned_component_skin_1513(
                Vector(3.), Vector(0.), Vector(10.), {(73, 0, 7, 22)})
        # The skin ends where the padded broken panel ends.
        self.assertAlmostEqual(4. + sensor._CATALOG_POINT_EPSILON, result[0])
        self.assertEqual({(73, 0, 7, 22)}, result[1])
        probe.assert_called_once()
        self.assertEqual(3, probe.call_args.args[-1])
        self.assertEqual([mock.call(22, 7, 74), mock.call(22, 7, 73), mock.call(22, 7, 74)],
                         authority.is_destroyed.call_args_list)

    def test_component_alias_never_excludes_an_intact_or_unowned_component(self):
        axes=((1.,0.,0.),(0.,1.,0.),(0.,0.,1.))
        boxes=[((9.,0.,0.),axes,73),((3.,0.,0.),axes,74)]
        for case in ('intact','isolated','unknown_item'):
            with self.subTest(case=case):
                authority=types.SimpleNamespace(is_destroyed=mock.Mock(return_value=False))
                surfaces={(73,0,8 if case=='unknown_item' else 7,22)}
                with mock.patch.dict(sensor.__dict__,{
                        'g_offh_destr_instances':{(22,7):{'kind':'structure','boxes':boxes}},
                        'g_offh_destr_speculative':set()}), \
                        mock.patch.object(sensor,'_destructible_isolated_1513',return_value=case=='isolated'), \
                        mock.patch.object(sensor,'_get_destr_authority',return_value=authority), \
                        mock.patch.object(native,'box_probe',wraps=native.box_probe) as probe:
                    self.assertIsNone(sensor._owned_component_skin_1513(Vector(3.),Vector(0.),Vector(10.),surfaces))
                if case=='intact':
                    probe.assert_called_once()
                    authority.is_destroyed.assert_called_with(22,7,74)
                else:
                    probe.assert_not_called()
                    authority.is_destroyed.assert_not_called()


class MotionWitnessTests(unittest.TestCase):
    box = ((0., 0., 0.), ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.)), 73)

    def test_complete_row_is_reused_only_within_one_contact(self):
        epsilon = sensor._CATALOG_POINT_EPSILON
        with mock.patch.object(native, 'motion_witnesses', wraps=native.motion_witnesses) as call:
            # A 4 m ray through the unit box, witnessed at its centre.
            query = sensor._MotionSkinWitnesses1513(Vector(0.), Vector(-2.), Vector(2.), Vector(1.))
            query.prime((self.box,))
            query.prime((self.box,))
            self.assertTrue(query.inside(self.box))
            interval = query.interval(self.box)
            self.assertAlmostEqual((1. - epsilon) / 4., interval[0])
            self.assertAlmostEqual((3. + epsilon) / 4., interval[1])
            self.assertEqual((.25, .75), query.projected(self.box))
            self.assertTrue(query.footprint(self.box))
            self.assertTrue(query.side(self.box))
            call.assert_called_once()
            fresh = sensor._MotionSkinWitnesses1513(Vector(3.), Vector(-2.), Vector(2.), None)
            fresh.prime((self.box,))
            self.assertEqual(2, call.call_count)

    def test_motion_witness_rejection_logs_opcode_two(self):
        with mock.patch.dict(diagnostics.__dict__, {'_counts': {}, '_reported': set(), '_reports_by_method': {}}), \
                mock.patch.object(diagnostics, '_write_record') as write:
            diagnostics.record('destr_box_geometry', (2, ((), None, None, None, .05, None)))
            self.assertEqual({'family': 'destr_box_geometry', 'opcode': 2}, write.call_args.args[0]['native_profile'])
