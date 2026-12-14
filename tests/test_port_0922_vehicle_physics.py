from pathlib import Path
import math
import sys
import types
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLIENT_SCRIPTS = (
    ROOT / 'src' / 'res' / 'scripts' / 'client')
sys.path.insert(0, str(CLIENT_SCRIPTS))

from gui.mods.offline_lan_0922 import vehicle_physics
import bot_descriptor_resolvers


class _Strict1513Component(object):
    """Attribute-only stand-in for #1513's ``NoLegacyStuff`` mixin."""

    def __init__(self, **values):
        self.__dict__.update(values)

    def _forbidden(self, *unused_args, **unused_kwargs):
        raise AssertionError('Operation is not allowed')

    get = _forbidden
    __contains__ = _forbidden
    __getitem__ = _forbidden
    __iter__ = _forbidden
    items = _forbidden
    keys = _forbidden
    values = _forbidden


class TrackScrollTests(unittest.TestCase):
    def test_belt_speeds_follow_the_motion_of_their_chassis_sides(self):
        # Measure the longitudinal velocity of points on each chassis side
        # under the same yaw transform as the hull. This independently checks
        # the turn sign instead of repeating the track-scroll equation.
        step = 1.0e-5
        for half_gauge in (0.8, 1.5, 2.2):
            params = {'trackCenter': half_gauge, 'speedFwd': 30.0}
            for yaw in (0.0, 1.1, math.pi - 0.001):
                for speed in (-5.0, 0.0, 5.0):
                    for omega in (-0.7, 0.7):
                        with self.subTest(gauge=half_gauge, yaw=yaw,
                                          speed=speed, omega=omega):
                            forward = (math.sin(yaw), math.cos(yaw))
                            expected = []
                            for side in (-half_gauge, half_gauge):
                                before = (side * math.cos(yaw),
                                          -side * math.sin(yaw))
                                after = (
                                    speed * forward[0] * step +
                                    side * math.cos(yaw + omega * step),
                                    speed * forward[1] * step -
                                    side * math.sin(yaw + omega * step))
                                expected.append(sum(
                                    (end - start) * direction / step
                                    for start, end, direction in
                                    zip(before, after, forward)))
                            actual = vehicle_physics.track_scroll(
                                params, speed, omega)
                            for observed, required in zip(actual, expected):
                                self.assertAlmostEqual(required, observed,
                                                       places=6)

    def test_straight_travel_and_existing_animation_caps_are_preserved(self):
        params = {'trackCenter': 1.5, 'speedFwd': 20.0}
        for speed in (-10.0, 0.0, 10.0):
            self.assertEqual((speed, speed),
                             vehicle_physics.track_scroll(params, speed, 0))
        cap = params['speedFwd'] * vehicle_physics.SCROLL_CAP
        self.assertEqual((cap, -cap),
                         vehicle_physics.track_scroll(params, 0, 100))
        self.assertEqual((-cap, cap),
                         vehicle_physics.track_scroll(params, 0, -100))


class ChassisSupportGeometryTests(unittest.TestCase):
    def test_uneven_ledge_support_contains_com_and_never_penetrates_samples(self):
        for yaw in (0.0, 1.1, -2.0):
            for heights in ((3.2, 3.2, 9.93, 3.2, 3.2),
                            (9.93, 9.93, 9.93, 3.2, 3.2),
                            (10.0, 10.0, 7.0, 7.0, 7.0)):
                with self.subTest(yaw=yaw, heights=heights):
                    plane = vehicle_physics.sampled_chassis_support(
                        *(heights + (yaw, 7.0, 3.0)))
                    self.assertIsNotNone(plane)
                    offsets = ((0, 3.5), (0, -3.5), (1.5, 0), (-1.5, 0), (0, 0))
                    for (right, front), height in zip(offsets, heights):
                        x = right * math.cos(yaw) + front * math.sin(yaw)
                        z = -right * math.sin(yaw) + front * math.cos(yaw)
                        support = plane['center_y'] + plane['gradient_x'] * x + plane['gradient_z'] * z
                        self.assertGreaterEqual(support + 1e-7, height)
                    self.assertLessEqual(plane['center_y'], max(heights))

    def test_true_cliff_floor_remains_far_below_com(self):
        plane = vehicle_physics.sampled_chassis_support(
            10, -20, -20, -20, -20, 0, 7, 3)
        self.assertLess(plane['center_y'], 0.0)
        self.assertIsNone(vehicle_physics.sampled_chassis_support(
            10, None, -20, -20, -20, 0, 7, 3))


class VehiclePhysicsDescriptorTests(unittest.TestCase):

    @staticmethod
    def _native_descriptor(power_hp, native_power):
        engine_name = 'selected-engine'
        return types.SimpleNamespace(
            physics=bot_descriptor_resolvers.physics(
                enginePower=power_hp * 735.5),
            engine=_Strict1513Component(name=engine_name),
            type=_Strict1513Component(xphysics={
                'detailed': {'engines': {
                    engine_name: {'smplEnginePower': native_power}}}}),
            chassis=_Strict1513Component(
                rotationSpeed=0.75, rotationIsAroundCenter=True))

    def test_contact_drive_limits_match_full_derivation_and_read_live_changes(self):
        descriptor=types.SimpleNamespace(physics=bot_descriptor_resolvers.physics(
            speedLimits=(17.,8.),weight=21000.),
            chassis=_Strict1513Component(rotationSpeed=0.75, rotationIsAroundCenter=True))
        for limits in ((17.,8.),(25.,3.),(0.,0.)):
            descriptor.physics['speedLimits']=limits
            full=vehicle_physics.derive_params(descriptor)
            self.assertEqual({k:full[k] for k in ('speedFwd','speedBwd')},
                             vehicle_physics.descriptor_drive_limits(descriptor))
        # Both refuse an empty physics row with the same error.
        descriptor.physics={}
        for read in (vehicle_physics.derive_params,
                     vehicle_physics.descriptor_drive_limits):
            with self.assertRaisesRegex(
                    RuntimeError, '#1513 vehicle physics is unavailable'):
                read(descriptor)

    def test_rotation_speed_reads_native_1513_chassis_attribute(self):
        descriptor = types.SimpleNamespace(
            physics=bot_descriptor_resolvers.physics(),
            chassis=_Strict1513Component(
                rotationSpeed=0.75, rotationIsAroundCenter=True))

        params = vehicle_physics.derive_params(descriptor)

        self.assertEqual(0.75, params['rotSpd'])

    def test_contact_mass_matches_drive_mass_without_reading_drive_fields(self):
        class MassDescriptor(object):
            physics = {'weight': 21000.0}

            @property
            def chassis(self):
                raise AssertionError('mass read the traverse descriptor')

            @property
            def engine(self):
                raise AssertionError('mass read the engine descriptor')

        self.assertEqual(21000.0, vehicle_physics.descriptor_mass(MassDescriptor()))
        row = bot_descriptor_resolvers.physics
        for physics in (row(weight=21000.0), row(weight='35000')):
            descriptor = types.SimpleNamespace(
                physics=physics,
                chassis=_Strict1513Component(
                    rotationSpeed=0.75, rotationIsAroundCenter=True))
            with self.subTest(physics=physics):
                self.assertEqual(vehicle_physics.derive_params(descriptor)['mass'],
                                 vehicle_physics.descriptor_mass(descriptor))
        # Both refuse a missing or unreadable weight; no mass is invented.
        for physics in ({}, row(weight=None), row(weight='invalid')):
            descriptor = types.SimpleNamespace(
                physics=physics,
                chassis=_Strict1513Component(
                    rotationSpeed=0.75, rotationIsAroundCenter=True))
            for name, read in (('derive_params', vehicle_physics.derive_params),
                               ('descriptor_mass', vehicle_physics.descriptor_mass)):
                with self.subTest(physics=physics, read=name):
                    with self.assertRaises(RuntimeError):
                        read(descriptor)

    def test_zero_native_brake_force_keeps_track_grip_fallback(self):
        descriptor = types.SimpleNamespace(
            physics=bot_descriptor_resolvers.physics(
                weight=21000.0, brakeForce=0.0),
            chassis=_Strict1513Component(
                rotationSpeed=0.75, rotationIsAroundCenter=True))

        params = vehicle_physics.derive_params(descriptor)

        self.assertEqual(
            vehicle_physics.COHESION * vehicle_physics.GRAVITY,
            params['brakeDecel'])

    def test_selected_1513_xphysics_engine_power_replaces_generic_scaling(self):
        # Exact pinned-client values: Type 62's 430 hp descriptor engine is
        # overridden by physics/detailed/engines/.../smplEnginePower.
        descriptor = self._native_descriptor(430.0, 454.6309)

        params = vehicle_physics.derive_params(descriptor)
        effective_power = (params['powerW'] * vehicle_physics.POWER_FACTOR *
                           params['nativePowerRatio'])

        self.assertAlmostEqual(1.15, params['nativePowerRatio'], places=6)
        self.assertAlmostEqual(454630.9, effective_power, places=3)

    def test_missing_detailed_engine_power_keeps_generic_fallback(self):
        descriptor = types.SimpleNamespace(
            physics=bot_descriptor_resolvers.physics(
                enginePower=430.0 * 735.5),
            chassis=_Strict1513Component(
                rotationSpeed=0.75, rotationIsAroundCenter=True))

        params = vehicle_physics.derive_params(descriptor)

        self.assertEqual(1.0, params['nativePowerRatio'])

    def test_server_projection_keeps_donated_native_power_ratio(self):
        descriptor = types.SimpleNamespace(
            physics=bot_descriptor_resolvers.physics(
                enginePower=430.0 * 735.5,
                nativePowerRatio=1.15,
            ),
            chassis=_Strict1513Component(
                rotationSpeed=0.75, rotationIsAroundCenter=True))

        params = vehicle_physics.derive_params(descriptor)

        self.assertEqual(1.15, params['nativePowerRatio'])


class VehiclePhysicsSuspensionTrialTests(unittest.TestCase):

    def test_drive_pitch_projects_terrain_and_rejects_missing_support(self):
        plane = {'gradient_x': 0.2, 'gradient_z': -0.3}
        for yaw, tangent in ((0.0, -0.3), (math.pi, 0.3),
                             (math.pi / 2.0, 0.2)):
            self.assertAlmostEqual(-math.atan(tangent),
                vehicle_physics.suspension_drive_pitch(plane, yaw))
        for invalid in (None, {}, {'gradient_x': float('nan'), 'gradient_z': 0}):
            self.assertIsNone(vehicle_physics.suspension_drive_pitch(invalid, 0.0))
        self.assertIsNone(vehicle_physics.suspension_drive_pitch(plane, float('inf')))

    def test_suspension_contacts_share_the_collision_ypr_transform(self):
        from gui.mods.offline_lan_0922 import tank_collision
        point = {'x': 1.2, 'y': 0.4, 'z': -2.0}
        for pitch, roll in ((0.5, 0.3), (1.2, -0.8), (-0.9, 2.0)):
            axes = tank_collision.pose_axes(0.0, pitch, roll)
            expected = tuple(sum(point[key] * axes[i][j]
                                 for i, key in enumerate(('x', 'y', 'z')))
                             for j in range(3))
            actual = vehicle_physics.suspension_point_offset(point, pitch, roll)
            for left, right in zip(expected, actual):
                self.assertAlmostEqual(left, right, places=12)
            state = {'height': 3.0, 'pitch': pitch, 'roll': roll}
            self.assertAlmostEqual(
                3.0 + actual[1],
                vehicle_physics._rigid_point_height(state, point), places=12)


    @staticmethod
    def _descriptor():
        chassis_name = 'trial-chassis'
        detailed_chassis = {
            'roadWheelPositions': (-2.0, -1.0, 0.0, 1.0, 2.0),
            'stiffnessFactors': (1.0, 1.0, 1.0, 1.0, 1.0),
            'stiffness0': 1.0,
            'stiffness1': 1.0,
            'damping': 0.2,
            'bodyHeight': 0.95,
            'hullInertiaFactors': (1.0, 1.0, 1.8),
            'wheelRadius': 0.35,
        }
        return types.SimpleNamespace(
            physics=bot_descriptor_resolvers.physics(
                weight=21000.0,
                enginePower=430.0 * 735.5,
                trackCenterOffset=1.2,
            ),
            type=_Strict1513Component(xphysics={
                'detailed': {'chassis': {
                    chassis_name: detailed_chassis,
                }},
            }),
            chassis=_Strict1513Component(
                name=chassis_name,
                rotationSpeed=0.75,
                rotationIsAroundCenter=True,
                hullPosition=(0.0, 1.0, 0.0),
                hitTester=_Strict1513Component(bbox=(
                    (-1.4, -0.5, -2.6), (1.4, 0.7, 2.6)))),
            hull=_Strict1513Component(
                hitTester=_Strict1513Component(bbox=(
                    (-1.2, -0.65, -2.2), (1.2, 0.65, 2.2)))))

    @staticmethod
    def _state(**overrides):
        state = {
            'height': 0.0,
            'vertical_velocity': 0.0,
            'pitch': 0.0,
            'pitch_velocity': 0.0,
            'roll': 0.0,
            'roll_velocity': 0.0,
        }
        state.update(overrides)
        return state

    @staticmethod
    def _plane_samples(params, x_gradient=0.0, z_gradient=0.0):
        ground = tuple(
            x_gradient * spring['x'] + z_gradient * spring['z']
            for spring in params['springs'])
        pseudo_ground = tuple(
            x_gradient * contact['x'] + z_gradient * contact['z']
            for contact in params['pseudo_contacts'])
        return ground, pseudo_ground

    def setUp(self):
        self.params = vehicle_physics.derive_suspension_params(
            self._descriptor())

    def test_parameter_projection_uses_ten_springs_and_twelve_contacts(self):
        self.assertEqual(10, len(self.params['springs']))
        self.assertEqual(12, len(self.params['pseudo_contacts']))
        # Exact #1513 initVehiclePhysicsClient mounts the pairs at
        # +/-0.45 * chassis bbox width (2.8 m here), not at the visual
        # trackCenterOffset.
        self.assertEqual(
            {-1.26, 1.26},
            {spring['x'] for spring in self.params['springs']})
        self.assertEqual(
            8,
            sum(contact['kind'] == 'track'
                for contact in self.params['pseudo_contacts']))
        self.assertEqual(
            4,
            sum(contact['kind'] == 'body'
                for contact in self.params['pseudo_contacts']))

        points = vehicle_physics.suspension_world_points(
            self.params, (10.0, 99.0, 20.0), math.pi * 0.5)
        self.assertAlmostEqual(8.0, points[0][0])
        self.assertAlmostEqual(21.26, points[0][1])
        self.assertEqual(
            12,
            len(vehicle_physics.suspension_pseudo_world_points(
                self.params, (10.0, 99.0, 20.0), math.pi * 0.5)))

    @staticmethod
    def _exact_client_descriptor():
        """Shape the descriptor the way a real #1513 client process gets it.

        ``vehicles._readXPhysicsClient`` returns a flat
        ``{'engines': ..., 'chassis': ...}`` mapping with no ``detailed``
        level, and ``_xphysicsParseChassisClient`` fills each chassis entry
        with ``grounds`` alone. The visible client and the hidden worker are
        both ``IS_CLIENT`` processes, so this is production's real shape.
        """
        descriptor = VehiclePhysicsSuspensionTrialTests._descriptor()
        descriptor.type = _Strict1513Component(xphysics={
            'engines': {'trial-engine': {}},
            'chassis': {'trial-chassis': {'grounds': {}}},
        })
        return descriptor

    def test_the_exact_client_descriptor_still_activates_the_trial(self):
        params = vehicle_physics.derive_suspension_params(
            self._exact_client_descriptor())

        self.assertEqual(10, len(params['springs']))
        self.assertEqual(12, len(params['pseudo_contacts']))
        # clearance = clamp(0.55 * 1.2, (1.0 - 0.65) * 1.75, 0.60 * 1.2)
        self.assertAlmostEqual(0.66, params['clearance'])
        # _computeTrackLength(0.66, 5.2) saturates at TRACK_LENGTH_MIN.
        track_length = 0.60 * 5.2
        step = track_length / 4.0
        self.assertEqual(
            [-track_length * 0.5 + step * index for index in range(5)],
            sorted({spring['z'] for spring in params['springs']}))
        self.assertEqual(
            {-1.26, 1.26},
            {spring['x'] for spring in params['springs']})
        self.assertTrue(all(
            spring['stiffness'] > 0.0 and spring['damping'] > 0.0
            for spring in params['springs']))
        self.assertGreater(params['pitch_inertia'], 0.0)
        self.assertGreater(params['roll_inertia'], 0.0)

    def test_exact_pitch_hull_aiming_descriptor_is_outside_the_trial(self):
        descriptor = self._exact_client_descriptor()
        descriptor.isPitchHullAimingAvailable = True

        with self.assertRaisesRegex(
                ValueError, '#1513 hydraulic suspension'):
            vehicle_physics.derive_suspension_params(descriptor)

    def test_an_unrefined_descriptor_keeps_a_bounded_contact_memory(self):
        descriptor = self._exact_client_descriptor()
        descriptor.chassis = _Strict1513Component(
            name='trial-chassis',
            rotationSpeed=0.75,
            rotationIsAroundCenter=True,
            hullPosition=(0.0, 1.0, 0.0),
            hitTester=_Strict1513Component(bbox=(
                (-1.4, -0.5, -2.6), (1.4, 0.7, 2.6))))

        params = vehicle_physics.derive_suspension_params(descriptor)

        # No wheel groups and no wheelRadius refinement: one spring spacing
        # is exactly the rail or sleeper gap the memory has to bridge.
        self.assertAlmostEqual(
            0.78, params['contact_memory_distance'])

    def test_missing_client_geometry_or_detailed_values_are_rejected(self):
        cases = []
        # The drive derivation the trial starts from refuses a missing weight.
        descriptor = self._descriptor()
        descriptor.physics.pop('weight')
        cases.append(('weight', RuntimeError, descriptor))
        descriptor = self._descriptor()
        descriptor.hull = _Strict1513Component()
        cases.append(('hitTester', ValueError, descriptor))
        # A present refinement is still validated; only absence is admitted.
        descriptor = self._descriptor()
        descriptor.type.xphysics['detailed']['chassis'][
            'trial-chassis']['roadWheelPositions'] = (-1.0, 0.0, 1.0)
        cases.append(('road-wheel positions', ValueError, descriptor))
        descriptor = self._descriptor()
        descriptor.type.xphysics['detailed']['chassis'][
            'trial-chassis']['stiffness0'] = 0.0
        cases.append(('stiffness', ValueError, descriptor))

        for expected, error, descriptor in cases:
            with self.subTest(field=expected):
                with self.assertRaisesRegex(error, expected):
                    vehicle_physics.derive_suspension_params(descriptor)

    def test_support_velocity_comes_only_from_plane_and_horizontal_motion(
            self):
        plane = {'gradient_x': -0.2, 'gradient_z': 0.35}

        speed = vehicle_physics.suspension_support_vertical_velocity(
            plane, 4.0, 10.0)

        self.assertAlmostEqual(2.7, speed)
        self.assertIsNone(
            vehicle_physics.suspension_support_vertical_velocity(
                None, 4.0, 10.0))
        self.assertIsNone(
            vehicle_physics.suspension_support_vertical_velocity(
                plane, float('nan'), 10.0))

    def test_support_filter_and_contact_memory_are_bounded(self):
        self.assertTrue(vehicle_physics.suspension_support_allowed(
            1.0, 1.0, 1.0))
        self.assertFalse(vehicle_physics.suspension_support_allowed(
            1.2, 1.0, 1.0))
        self.assertTrue(vehicle_physics.suspension_support_allowed(
            1.2, 0.9, 1.0))
        self.assertFalse(vehicle_physics.suspension_support_allowed(
            1.0, 0.5, 1.0))

        ground, memory = vehicle_physics.retained_ground_contact(
            (1.0, 2.0), 3.0, None, 0.5)
        self.assertEqual(3.0, ground)
        retained, stationary_miss = vehicle_physics.retained_ground_contact(
            (1.0, 2.0), None, memory, 0.5, (0.0, 0.0))
        self.assertEqual(3.0, retained)
        self.assertEqual(
            (None, None),
            vehicle_physics.retained_ground_contact(
                (1.0, 2.0), None, stationary_miss, 0.5, (0.0, 0.0)))
        retained, moved_memory = vehicle_physics.retained_ground_contact(
            (1.2, 2.2), None, memory, 0.5, (0.0, 0.0))
        self.assertEqual(3.0, retained)
        self.assertNotEqual(memory, moved_memory)
        sloped, unused_sloped_memory = \
            vehicle_physics.retained_ground_contact(
                (1.2, 2.2), None, memory, 0.5,
                support_gradient=(0.5, -0.25))
        self.assertAlmostEqual(3.05, sloped)
        self.assertEqual(
            (None, None),
            vehicle_physics.retained_ground_contact(
                (1.2, 2.2), None, moved_memory, 0.5, (0.0, 0.0)))
        self.assertEqual(
            (None, None),
            vehicle_physics.retained_ground_contact(
                (1.6, 2.0), None, memory, 0.5, (0.0, 0.0)))

        unused_ground, memory = vehicle_physics.retained_ground_contact(
            (0.0, 0.0), 4.0, None, 0.5)
        for point in ((0.1, 0.0), (0.1, 0.1), (0.0, 0.1),
                      (0.0, 0.0), (-0.1, 0.0)):
            retained, memory = vehicle_physics.retained_ground_contact(
                point, None, memory, 0.5, (0.0, 0.0))
            self.assertEqual(4.0, retained)
        self.assertEqual(
            (None, None),
            vehicle_physics.retained_ground_contact(
                (-0.1, -0.1), None, memory, 0.5, (0.0, 0.0)))

    def test_ground_plane_uses_contacts_and_rejects_a_discontinuity(self):
        gradient_x = 0.12
        gradient_z = -0.08
        ground = tuple(
            2.5 + gradient_x * spring['x'] +
            gradient_z * spring['z']
            for spring in self.params['springs'])

        plane = vehicle_physics.suspension_ground_plane(
            self.params, ground, maximum_residual=0.01)

        self.assertAlmostEqual(2.5, plane['center_y'])
        self.assertAlmostEqual(gradient_x, plane['x_gradient'])
        self.assertAlmostEqual(gradient_z, plane['z_gradient'])
        self.assertEqual(10, plane['contact_count'])
        broken = list(ground)
        broken[0] += 1.0
        self.assertIsNone(vehicle_physics.suspension_ground_plane(
            self.params, broken, maximum_residual=0.35))

    def test_world_ground_plane_projects_height_and_checks_continuity(self):
        gradient_x = 0.12
        gradient_z = -0.08
        ground = tuple(
            2.5 + gradient_x * spring['x'] +
            gradient_z * spring['z']
            for spring in self.params['springs'])
        start = (10.0, 99.0, 20.0)
        end = (12.0, 99.0, 21.0)

        plane = vehicle_physics.suspension_world_ground_plane(
            self.params, ground, start, math.pi * 0.5,
            maximum_residual=0.01)

        self.assertEqual((10.0, 20.0),
                         (plane['center_x'], plane['center_z']))
        self.assertAlmostEqual(2.5, plane['center_y'])
        self.assertAlmostEqual(-0.08, plane['gradient_x'])
        self.assertAlmostEqual(-0.12, plane['gradient_z'])
        expected_normal = vehicle_physics.ground_normal(-0.08, -0.12)
        for actual, expected_component in zip(
                plane['normal'], expected_normal):
            self.assertAlmostEqual(expected_component, actual)
        expected = 2.5 - 0.08 * 2.0 - 0.12
        self.assertAlmostEqual(
            expected,
            vehicle_physics.suspension_plane_height(plane, 12.0, 21.0))

        current = dict(plane)
        current.update(center_x=12.0, center_z=21.0, center_y=expected)
        self.assertTrue(vehicle_physics.suspension_ground_planes_continuous(
            plane, current, start, end, 0.01, 0.01))
        raised = dict(current, center_y=expected + 0.2)
        self.assertFalse(vehicle_physics.suspension_ground_planes_continuous(
            plane, raised, start, end, 0.05, 0.01))
        tilted = dict(current, gradient_x=current['gradient_x'] + 0.1)
        self.assertFalse(vehicle_physics.suspension_ground_planes_continuous(
            plane, tilted, start, end, 0.5, 0.05))

        self.assertIsNone(vehicle_physics.suspension_plane_height(
            {'center_x': float('nan')}, 0.0, 0.0))
        self.assertFalse(vehicle_physics.suspension_ground_planes_continuous(
            plane, {}, start, end, 0.1, 0.1))

    def test_five_point_ground_plane_uses_actual_lateral_samples(self):
        plane = vehicle_physics.sampled_ground_plane(
            0.0, 0.0, 1.5, -1.5, 0.0,
            0.0, 6.0, 3.0, 0.35)

        self.assertEqual(
            vehicle_physics.ground_normal(1.0, 0.0), plane['normal'])
        self.assertAlmostEqual(1.0, plane['gradient_x'])
        self.assertAlmostEqual(0.0, plane['gradient_z'])
        self.assertGreater(plane['normal'][1], 0.0)

    def test_ground_plane_rejects_invalid_geometry_and_normalises_safely(self):
        self.assertIsNone(vehicle_physics.ground_normal(
            float('nan'), 0.0))
        self.assertIsNone(vehicle_physics.ground_normal(
            float('inf'), 0.0))
        huge = vehicle_physics.ground_normal(1.0e308, -1.0e308)
        self.assertIsNotNone(huge)
        self.assertGreater(huge[1], 0.0)
        self.assertAlmostEqual(
            1.0, math.sqrt(sum(value * value for value in huge)))
        self.assertIsNone(vehicle_physics.sampled_ground_plane(
            0.0, 0.0, 0.0, 0.0, float('nan'),
            0.0, 6.0, 3.0, 0.35))
        self.assertIsNone(vehicle_physics.sampled_ground_plane(
            0.0, 0.0, 0.0, 0.0, 0.0,
            0.0, 0.0, 3.0, 0.35))

    def test_landing_impact_uses_complete_world_velocity_and_normal(self):
        normal = vehicle_physics.ground_normal(1.0, 0.0)

        self.assertAlmostEqual(
            10.0 / math.sqrt(2.0),
            vehicle_physics.landing_impact_speed(
                (0.0, -10.0, 0.0), normal))
        self.assertEqual(
            0.0,
            vehicle_physics.landing_impact_speed(
                (10.0, 10.0, 0.0), normal))
        self.assertAlmostEqual(
            20.0 / math.sqrt(2.0),
            vehicle_physics.landing_impact_speed(
                (10.0, -10.0, 0.0), normal))

    def test_landing_impact_falls_back_to_vertical_without_valid_plane(self):
        velocity = (20.0, -13.0, -5.0)

        for normal in (
                None, (0.0, 0.0, 0.0), (0.0, -1.0, 0.0),
                (float('nan'), 1.0, 0.0),
                (float('inf'), 1.0, 0.0)):
            self.assertEqual(
                13.0,
                vehicle_physics.landing_impact_speed(velocity, normal))
        self.assertEqual(
            13.0,
            vehicle_physics.landing_impact_speed(
                (float('nan'), -13.0, 0.0), (0.0, 1.0, 0.0)))
        self.assertEqual(
            13.0,
            vehicle_physics.landing_impact_speed(
                (None, -13.0, 0.0), (0.0, 1.0, 0.0)))

    def test_tangent_landing_is_frame_rate_independent(self):
        normal = vehicle_physics.ground_normal(-0.5, 0.25)

        for frame_rate in (120.0, 60.0, 30.0, 20.0, 10.0):
            dt = 1.0 / frame_rate
            displacement = (8.0 * dt, -3.0 * dt, 4.0 * dt)
            measured_velocity = tuple(value / dt for value in displacement)
            self.assertAlmostEqual(
                0.0,
                vehicle_physics.landing_impact_speed(
                    measured_velocity, normal), places=12)

    def test_contact_correction_uses_bounded_interior_path_probes(self):
        self.assertEqual(
            (), vehicle_physics.suspension_path_probe_fractions(0.2))
        fractions = vehicle_physics.suspension_path_probe_fractions(5.0)
        self.assertEqual(3, len(fractions))
        self.assertTrue(all(0.0 < value < 1.0 for value in fractions))
        self.assertTrue(all(
            fractions[index] > fractions[index - 1]
            for index in range(1, len(fractions))))
        self.assertEqual(
            vehicle_physics.SUSPENSION_PATH_MAX_PROBES,
            len(vehicle_physics.suspension_path_probe_fractions(100.0)))

    def test_side_grip_curve_releases_a_cross_slope_progressively(self):
        self.assertEqual(1.0, vehicle_physics.lateral_slope_grip(1.0))
        self.assertAlmostEqual(
            0.1,
            vehicle_physics.lateral_slope_grip(
                vehicle_physics.SLOPE_GRIP_SDW_MIN_Y))
        midpoint_y = (
            vehicle_physics.SLOPE_GRIP_SDW_FULL_Y +
            vehicle_physics.SLOPE_GRIP_SDW_MIN_Y) * 0.5
        self.assertAlmostEqual(
            0.55, vehicle_physics.lateral_slope_grip(midpoint_y))
        self.assertEqual(
            0.0,
            vehicle_physics.suspension_slope_slide_speed(
                0.0, math.tan(math.radians(24.0)), 0.1))
        self.assertGreater(
            vehicle_physics.suspension_slope_slide_speed(
                0.0, math.tan(math.radians(25.0)), 0.1),
            0.0)

    def test_contrib_side_grip_does_not_change_the_legacy_fallback(self):
        tangent = math.tan(math.radians(25.0))

        self.assertEqual(
            0.0, vehicle_physics.slope_slide_speed(0.0, tangent, 0.1))
        self.assertGreater(
            vehicle_physics.suspension_slope_slide_speed(
                0.0, tangent, 0.1),
            0.0)


class VehiclePhysicsHardContactTests(unittest.TestCase):

    def test_candidate_yaws_keep_the_shared_glancing_order(self):
        candidates = vehicle_physics.hard_contact_candidate_yaws(0.2)

        for expected, actual in zip((0.75, -0.35, 1.2, -0.8), candidates):
            self.assertAlmostEqual(expected, actual)

    def test_first_glancing_contact_damps_and_advances_on_selected_yaw(self):
        speed, delta_x, delta_z = vehicle_physics.hard_contact_step(
            6.0, 0.04, grinding=False, slide_yaw=-0.55)
        expected = (6.0 * vehicle_physics.HARD_CONTACT_ENTRY_FACTOR *
                    vehicle_physics.HARD_CONTACT_SLIDE_DECAY ** 2.4)

        self.assertAlmostEqual(expected, speed)
        self.assertAlmostEqual(math.sin(-0.55) * expected * 0.04, delta_x)
        self.assertAlmostEqual(math.cos(-0.55) * expected * 0.04, delta_z)

    def test_continuing_glance_skips_the_first_contact_loss(self):
        speed = vehicle_physics.hard_contact_step(
            6.0, 0.04, grinding=True, slide_yaw=0.55)[0]

        self.assertAlmostEqual(
            6.0 * vehicle_physics.HARD_CONTACT_SLIDE_DECAY ** 2.4,
            speed)

    def test_fully_blocked_contact_uses_shared_brake_and_stop_threshold(self):
        speed, delta_x, delta_z = vehicle_physics.hard_contact_step(
            6.0, 0.04)

        self.assertAlmostEqual(
            6.0 * vehicle_physics.HARD_CONTACT_BRAKE_DECAY ** 2.4,
            speed)
        self.assertEqual((0.0, 0.0), (delta_x, delta_z))
        self.assertEqual(
            0.0, vehicle_physics.hard_contact_step(6.0, 0.1)[0])


class VehiclePhysicsPinnedClimbTests(unittest.TestCase):

    def test_exact_1513_longitudinal_grip_curve_boundaries(self):
        self.assertAlmostEqual(
            1.0, vehicle_physics.longitudinal_slope_grip(0.0), places=12)
        self.assertAlmostEqual(
            1.0,
            vehicle_physics.longitudinal_slope_grip(math.radians(27.5)),
            places=12)
        self.assertAlmostEqual(
            0.1,
            vehicle_physics.longitudinal_slope_grip(math.radians(32.0)),
            places=12)
        self.assertAlmostEqual(
            0.1,
            vehicle_physics.longitudinal_slope_grip(math.radians(45.0)),
            places=12)

        # The executable interpolates the two curve points by normal.y, not
        # directly by the slope angle. The midpoint in normal.y is grip 0.55.
        midpoint_y = (
            vehicle_physics.SLOPE_GRIP_LNG_FULL_Y +
            vehicle_physics.SLOPE_GRIP_LNG_MIN_Y) / 2.0
        midpoint_angle = math.acos(midpoint_y)
        self.assertAlmostEqual(
            0.55,
            vehicle_physics.longitudinal_slope_grip(midpoint_angle),
            places=12)


class VehiclePhysicsCoastTests(unittest.TestCase):

    def test_held_input_pushed_back_does_not_latch_service_brakes(self):
        for command in (-1., 1.):
            self.assertFalse(vehicle_physics.direction_brake(command, False, command, -command*4.))
            self.assertFalse(vehicle_physics.direction_brake(command, True, 0, -command*4.))
            # Changing mind back to the travel direction cancels braking.
            self.assertFalse(vehicle_physics.direction_brake(-command, True, command, command*4.))


class VehiclePhysicsAirborneTests(unittest.TestCase):

    def test_fall_damage_has_safe_threshold_and_signed_speed_symmetry(self):
        self.assertEqual(0, vehicle_physics.fall_damage(1000, 10.0))
        self.assertEqual(30, vehicle_physics.fall_damage(1000, 11.0))
        self.assertEqual(30, vehicle_physics.fall_damage(1000, -11.0))

    def test_flat_ledge_follow_gap_does_not_grow_with_road_speed(self):
        slow = vehicle_physics.ground_follow_gap(4.0, 0.0, 0.1)
        fast = vehicle_physics.ground_follow_gap(15.0, 0.0, 0.1)

        self.assertEqual(slow, fast)
        self.assertEqual(vehicle_physics.GROUND_FOLLOW_MIN, fast)

    def test_continuous_downhill_tangent_extends_the_follow_gap(self):
        pitch = math.atan(0.5)

        forward = vehicle_physics.ground_follow_gap(10.0, pitch, 0.1)
        reverse = vehicle_physics.ground_follow_gap(-10.0, -pitch, 0.1)

        self.assertGreater(
            forward,
            vehicle_physics.ground_follow_gap(10.0, 0.0, 0.1))
        self.assertAlmostEqual(forward, reverse)

    def test_continuous_downhill_drop_fits_supported_frame_steps(self):
        speed = 15.0
        pitch = math.atan(0.5)

        for step in (1.0 / 60.0, 1.0 / 30.0, 0.1, 0.2):
            expected_drop = speed * math.tan(pitch) * step
            self.assertGreaterEqual(
                vehicle_physics.ground_follow_gap(speed, pitch, step),
                expected_drop)

    def test_launch_velocity_handles_forward_and_reverse_uphill_travel(self):
        pitch = math.radians(20.0)

        forward = vehicle_physics.launch_vertical_speed(12.0, -pitch)
        reverse = vehicle_physics.launch_vertical_speed(-12.0, pitch)

        self.assertGreater(forward, 0.0)
        self.assertAlmostEqual(forward, reverse)
        self.assertEqual(
            0.0, vehicle_physics.launch_vertical_speed(12.0, pitch))


if __name__ == '__main__':
    unittest.main()
