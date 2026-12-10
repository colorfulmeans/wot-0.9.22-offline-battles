# -*- coding: utf-8 -*-
"""Engine-side frontier of the native horizontal world-collision stage."""

from gui.mods.offline_lan_0922.worker_diagnostics import observed

from gui.mods.offline_lan_0922.destructibles_sensor import (
	_catalog_soft_static_path, _try_destroy_solid_hit, _vehicle_hull_bbox, _descriptor_value,
	ground_collision_filter, horizontal_collision_filter,
	prepare_horizontal_collision_filter, collide_motion_segment)
from gui.mods.offline_lan_0922.error_text import _error_text


_MAX_DRIVABLE_GRADIENT = 1.28
_GROUND_HIT_EPSILON = 1.0e-3
_WORLD_SOFT_RECAST_BUDGET = 4
_UNPREPARED_COLLISION_FILTER = object()


class PreparedBodySweep(dict):
	"""Private, synchronous snapshot of an analytically enclosed body.

	Only synthetic rotation envelopes use this type. Live vehicle descriptors
	still read their current hull/chassis and mount on every call.
	"""

	def __init__(self, descriptor):
		dict.__init__(self, descriptor)
		self.motion_geometry = _read_vehicle_motion_geometry(self)


@observed('motion.geometry_prepare')
def _vehicle_motion_geometry(descriptor):
	"""Read the live hull/chassis once for both horizontal and vertical bounds.

	This shares descriptor preparation, never a collision or support answer.
	Live descriptors read current bbox and mount, including Siege transitions;
	synthetic rotation snapshots already own the complete fixed geometry.
	"""
	if isinstance(descriptor, PreparedBodySweep):
		return descriptor.motion_geometry
	return _read_vehicle_motion_geometry(descriptor)


def _read_vehicle_motion_geometry(descriptor):
	hull = _vehicle_hull_bbox(descriptor)
	if hull is None:
		raise RuntimeError('#1513 vehicle descriptor is unavailable')
	chassis = _descriptor_value(descriptor, 'chassis')
	tester = _descriptor_value(chassis, 'hitTester')
	box = getattr(tester, 'bbox', None)
	mount = _descriptor_value(chassis, 'hullPosition')
	if box is None or mount is None:
		raise RuntimeError('#1513 chassis collision descriptor is unavailable')
	# Share each live mount conversion across the lower/upper calculation.
	# No descriptor or collision result survives this call (Siege can mutate
	# these values in place). Avoid two generator traversals on every sweep.
	lower, upper = [], []
	for i in (0, 1, 2):
		offset = float(mount[i])
		lower.append(min(float(box[0][i]), float(hull[0][i]) + offset))
		upper.append(max(float(box[1][i]), float(hull[1][i]) + offset))
	return (lower[0], upper[0], -lower[2], upper[2]), (lower[1], upper[1])


def _trace_collision_filter(collision_filter, trace):
    """Observe bounded native callback candidates without another query.

    Candidates are not asserted to be the nearest returned hit: the native
    callback supplies identity but no position or ordering guarantee.
    """
    from . import native_input_diagnostics
    if (collision_filter is None or trace is None or
            not native_input_diagnostics.detailed_enabled()):
        return collision_filter
    candidates = []
    trace['native_surface_candidates'] = candidates
    trace['native_surface_columns'] = 'material,flags,item,chunk,keep'

    def observed_filter(*hit):
        keep = collision_filter(*hit)
        if len(hit) == 4:
            candidate = tuple(hit) + (bool(keep),)
            if len(candidates) < 16 and candidate not in candidates:
                candidates.append(candidate)
        return keep
    return observed_filter


def _record_hard_contact(trace, reason, start, end, collision,
        ground_ahead=None, heights=()):
    """Copy existing query evidence; diagnostics must never change the verdict."""
    if trace is None:
        return
    try:
        def vector(value):
            return tuple(float(getattr(value, axis)) for axis in ('x', 'y', 'z'))
        trace.update(reason=reason, ray_start=vector(start), ray_end=vector(end),
                     hit=vector(collision[0]), normal=vector(collision[1]),
                     ground_ahead=ground_ahead, profile=list(heights))
        if 'position' in trace and 'yaw' in trace:
            import math
            from .tank_collision import pose_axes
            axes = pose_axes(trace['yaw'], trace.get('pitch', 0.), trace.get('roll', 0.))
            delta = tuple(trace['hit'][i] - trace['position'][i] for i in range(3))
            local = tuple(sum(axis[i]*delta[i] for i in range(3)) for axis in axes)
            travel = trace.get('motion_yaw')
            if travel is None:
                travel = trace['yaw'] + (math.pi if trace.get('speed', 0.) < 0. else 0.)
            distance = abs(trace.get('speed', 0.))*trace.get('dt', 0.)
            outward = distance*(math.sin(travel)*trace['normal'][0] +
                                math.cos(travel)*trace['normal'][2])
            trace['contact_geometry'] = dict(local_hit=local,
                signed_normal_displacement=outward,
                relation='inward' if outward < -1.e-8 else
                         'outward' if outward > 1.e-8 else 'tangent',
                lateral_bounds=trace.get('lateral_bounds'),
                extents=trace.get('extents'), distance=distance, observed_only=True)
    except Exception:
        trace['reason'] = reason


def _collide_horizontal(spaceID, start, end,
		collision_filter=_UNPREPARED_COLLISION_FILTER, departing_contact=None):
	"""Raycast while hiding only exact destructibles already marked broken."""
	import BigWorld
	broken_filter = collision_filter
	if broken_filter is _UNPREPARED_COLLISION_FILTER:
		broken_filter = horizontal_collision_filter(start, end)
	current = start
	for unused in range(_WORLD_SOFT_RECAST_BUDGET + 1):
		hit = collide_motion_segment(spaceID, current, end, broken_filter,
			BigWorld.wg_collideSegment)
		if hit is None or departing_contact is None or not departing_contact(hit):
			return hit
		remaining = end - hit[0]
		if remaining.length <= _GROUND_HIT_EPSILON:
			return None
		current = hit[0] + remaining.scale(_GROUND_HIT_EPSILON / remaining.length)
	# A bounded depenetration must still inspect every later surface.
	return hit


def _drivable_surface(collision, maximum_gradient=_MAX_DRIVABLE_GRADIENT):
	"""Require the actual horizontal hit, not just nearby ground, to be a slope."""
	try:
		normal = collision[1]
		length = (normal.x * normal.x + normal.y * normal.y +
			normal.z * normal.z) ** 0.5
		if length <= 0.0:
			return False
		minimum_normal_y = 1.0 / (1.0 +
			float(maximum_gradient) ** 2) ** 0.5
		return normal.y / length >= minimum_normal_y
	except (AttributeError, IndexError, TypeError, ZeroDivisionError):
		return False


def _vehicle_motion_bounds(descriptor):
	"""Cover the chassis and mounted hull instead of only the narrow armour."""
	hull_box = _vehicle_hull_bbox(descriptor)
	if hull_box is None:
		return None
	chassis = _descriptor_value(descriptor, 'chassis')
	tester = _descriptor_value(chassis, 'hitTester')
	chassis_box = getattr(tester, 'bbox', None)
	hull_position = _descriptor_value(chassis, 'hullPosition')
	if chassis_box is None or hull_position is None:
		raise RuntimeError('#1513 chassis collision descriptor is unavailable')
	lower = tuple(min(float(chassis_box[0][i]),
		float(hull_box[0][i]) + float(hull_position[i])) for i in (0, 2))
	upper = tuple(max(float(chassis_box[1][i]),
		float(hull_box[1][i]) + float(hull_position[i])) for i in (0, 2))
	return lower[0], upper[0], -lower[1], upper[1]


def _translation_departing_contact(pos, yaw, bounds, pose_y, dx, dz,
		height_bounds, dy=0.0, pose_axes=None):
	"""Release only an existing wall plane whose penetration is decreasing.

	The hit must prove an occupied material point leaving the face. Its centre
	need not have crossed the face: a partly overhanging track already overlaps a
	bridge side while the centre is still above the deck. Each later native
	surface is recast; a new wall or an inward step cannot use this exception.
	"""
	import math
	left, right, back, front = bounds
	sine, cosine = math.sin(yaw), math.cos(yaw)
	planes = []

	def departing(collision):
		point, normal = collision[:2]
		if normal.y < -0.2:
			return False
		outward = dx * normal.x + dy * normal.y + dz * normal.z
		# Existing upward support may be crossed tangentially without deeper
		# penetration. Its finite edge must not become a horizontal wall as
		# suspension tips the hull. New terrain and every later wall still
		# have to pass the ordinary sweep.
		if (outward < -1.0e-8 or
				(outward <= 1.0e-8 and not _drivable_surface(collision))):
			return False
		px, py, pz = point.x - pos.x, point.y - pos.y, point.z - pos.z
		if pose_axes is not None:
			x, y, z = [axis[0]*px + axis[1]*py + axis[2]*pz
				for axis in pose_axes]
		else:
			if abs(pose_y[1]) < 0.1:
				return False
			x, z = px * cosine - pz * sine, px * sine + pz * cosine
			y = (py - x * pose_y[0] - z * pose_y[2]) / pose_y[1]
		inside = (left - 0.001 <= x <= right + 0.001 and
			-back - 0.001 <= z <= front + 0.001 and
			height_bounds[0] - 0.001 <= y <= height_bounds[1] + 0.001)
		if not inside and pose_axes is not None and outward > 1.0e-8:
			# A corner trajectory can meet the face halfway through this
			# translation. Back-project that exact hit along the swept interval
			# into the old box. An outward material point then proves existing
			# penetration; a new inward wall cannot use this exception.
			local_delta = [axis[0]*dx + axis[1]*dy + axis[2]*dz for axis in pose_axes]
			lo, hi = 0.0, 1.0
			for value, delta, lower, upper in zip((x, y, z), local_delta,
					(left, height_bounds[0], -back), (right, height_bounds[1], front)):
				if abs(delta) < 1.0e-12:
					if not lower-0.001 <= value <= upper+0.001:
						hi = -1.0
						break
				else:
					a, b = (value-upper-0.001)/delta, (value-lower+0.001)/delta
					lo, hi = max(lo, min(a, b)), min(hi, max(a, b))
			inside = lo <= hi
		if inside:
			planes.append((point, normal))
			return True
		# A destination perimeter can cross the same finite face just beyond
		# the old footprint. Only a prior native hit inside that footprint
		# proves this is the already occupied plane, rather than a new wall.
		for old_point, old_normal in planes:
			alignment = (normal.x*old_normal.x + normal.y*old_normal.y + normal.z*old_normal.z)
			distance = ((point.x-old_point.x)*normal.x +
				(point.y-old_point.y)*normal.y + (point.z-old_point.z)*normal.z)
			if alignment >= 0.9999 and abs(distance) <= 0.001:
				return True
		return False
	return departing


def _hull_pose_y(pitch, roll):
	"""Return local right/up/forward contributions to world height."""
	import math
	pitch = float(pitch)
	roll = float(roll)
	if pitch == 0.0 and roll == 0.0:
		return 0.0, 1.0, 0.0
	pitch_cos = math.cos(pitch)
	return (
		pitch_cos * math.sin(roll),
		pitch_cos * math.cos(roll),
		-math.sin(pitch))


@observed('motion.solid_recast')
def _solid_contact_cleared(spaceID, segment_start, segment_end, vel, td,
		collision_filter=_UNPREPARED_COLLISION_FILTER):
	"""Admit only a clear ray or a bounded chain of proved light props.

	#1513 keeps a destroyed fragile/module skin solid until its hide callback.
	After native authority has accepted the first contact, filter that exact
	original native key and query the complete ray, including its box interior.  The same read-only helper
	may classify following light props so the swept catalog commit can destroy
	them later in this tick.  Unknown geometry, a backing wall, an ambiguous OBB
	or an over-budget chain remains solid.
	"""
	recast = _collide_horizontal(
		spaceID, segment_start, segment_end, collision_filter)
	if recast is None:
		return True
	return _catalog_soft_static_path(
		spaceID, segment_start, segment_end, recast, vel, td,
		[_WORLD_SOFT_RECAST_BUDGET])


@observed('motion.destroy_recast')
def _destroy_and_recast(spaceID, segment_start, segment_end, collision,
		yaw, vel, td, crush_state=None, allow_kinetic=False,
		kinetic_speed=None, commit_enabled=True,
		collision_filter=_UNPREPARED_COLLISION_FILTER):
	if crush_state is not None and crush_state[0]:
		# Another hull lane already obtained native authority for this copied-pose
		# step.  Classify this lane read-only so the delayed skin cannot cause a
		# second destroy attempt, while every unrelated solid still fails closed.
		cleared = _catalog_soft_static_path(
			spaceID, segment_start, segment_end, collision, vel, td,
			[_WORLD_SOFT_RECAST_BUDGET],
			allow_kinetic_first=allow_kinetic, kinetic_speed=kinetic_speed)
		# Another lane may meet a different live house module. Keep that
		# exact kinetic candidate for the hull/catalog commit seam instead of
		# turning it into a hard wall after the first lane succeeded. Unknown
		# solids still fail closed; this read-only branch never destroys them.
		return 'kinetic' if cleared == 'kinetic' else cleared is True
	# Revisit an already accepted hide skin before probing material again. This
	# keeps the 0.2 s native callback window out of the hot path and still
	# requires the exact accepted identity and a filtered query of the whole ray.
	cleared = _catalog_soft_static_path(
		spaceID, segment_start, segment_end, collision, vel, td,
		[_WORLD_SOFT_RECAST_BUDGET], require_pending_first=True,
		allow_kinetic_first=allow_kinetic,
		kinetic_speed=kinetic_speed)
	if cleared is True:
		if crush_state is not None:
			crush_state[0] = True
		return True
	if cleared in ('deferred', 'pending_hard'):
		return False
	if cleared == 'kinetic':
		# This is planning evidence only.  The catalog commit seam still requires
		# the exact current hull plus this frame's physical travel before it may
		# use the directional speed cap.
		return 'kinetic'
	if not commit_enabled:
		# A visible player may classify its native ray and submit a hull-sweep
		# proposal, but only the hidden worker may mutate native map state.
		return False
	if not _try_destroy_solid_hit(
			spaceID, segment_start, collision[0], collision[1], yaw, vel, td):
		# A previously accepted fragile/module may remain in the native static
		# skin until #1513's hide callback.  Only that exact pending identity may
		# be filtered here; the complete ray still checks every other surface.
		# Active kinetic rejects, expired skins, falling bodies and unknown solids
		# remain authoritative.
		cleared = _catalog_soft_static_path(
			spaceID, segment_start, segment_end, collision, vel, td,
			[_WORLD_SOFT_RECAST_BUDGET], require_pending_first=True,
			allow_kinetic_first=allow_kinetic,
			kinetic_speed=kinetic_speed)
		return cleared if cleared == 'kinetic' else cleared is True
	if crush_state is not None:
		crush_state[0] = True
	cleared = _solid_contact_cleared(
		spaceID, segment_start, segment_end, vel, td,
		collision_filter)
	return cleared is True


def check_horizontal_collision(bigworld, math_module, *args, **kwargs):
	"""Supply the engine modules formerly captured by the 0.8.2 closure."""
	import sys
	missing = object()
	old_bigworld = sys.modules.get('BigWorld', missing)
	old_math = sys.modules.get('Math', missing)
	sys.modules['BigWorld'] = bigworld
	sys.modules['Math'] = math_module
	try:
		return _check_horizontal_collision(*args, **kwargs)
	finally:
		if old_bigworld is missing:
			sys.modules.pop('BigWorld', None)
		else:
			sys.modules['BigWorld'] = old_bigworld
		if old_math is missing:
			sys.modules.pop('Math', None)
		else:
			sys.modules['Math'] = old_math


@observed('motion.world')
def _check_horizontal_collision(spaceID, pos, yaw, vel, td=None,
		airborne=False, dt=0.04, return_status=False,
		allow_kinetic=False, kinetic_speed=None, commit_enabled=True,
		motion_yaw=None, pitch=0.0, roll=0.0, trace=None,
		exact_footprint=False, departing_contact=None, query_owner=None):
	"""Run the native world stage; a failed or rejected stage blocks this motion."""
	import sys
	from . import native_world
	try:
		result = native_world.run(sys.modules[__name__], spaceID, pos, yaw, vel,
			td, airborne, dt, return_status, allow_kinetic, kinetic_speed,
			commit_enabled, motion_yaw, pitch, roll, trace, exact_footprint,
			departing_contact, query_owner)
	except Exception as error:
		# Earlier live effects remain committed. Reject only this motion;
		# nothing replays the stage, so destruction is never repeated.
		return _reject_world_motion(error, trace, return_status)
	if result is None:
		# The extension rejected this snapshot before any engine dispatch.
		return _reject_world_motion('native world_run rejected its input',
			trace, return_status)
	return result


def _reject_world_motion(error, trace, return_status):
	"""Count the failure and block this motion; never report a clear sweep."""
	from . import native_math
	native_math.report_world_failure(error)
	if trace is not None:
		trace.update(reason='native_world_error', error=_error_text(error))
	return 'hard' if return_status else True
