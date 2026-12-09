# -*- coding: utf-8 -*-
"""Engine-free swept-motion frontier for in-flight projectiles.

All vectors are plain three-component sequences. The live adapter remains
responsible for clocks, BigWorld collision queries, and vehicle matrices.
Every numeric rule runs in the matching native extension. A rejected input
raises native_math.NativeOperationError; the projectile owner settles that
shot as a local terminal failure and nothing replays it.
"""

from gui.mods.offline_lan_0922 import native_math as _native_math

PROJECTILE_CALLBACK_SECONDS = 0.01
PROJECTILE_MAX_SUBSTEP_SECONDS = 0.05
PROJECTILE_MAX_CHORD_ERROR_METERS = 0.05
PROJECTILE_BROADPHASE_RADIUS = 15.0


def _spatial(operation, vectors, scalars=()):
    return _native_math.require_result(
        'projectile_spatial', operation, vectors, scalars)


def ideal_reflection_velocity(incoming_velocity, surface_normal):
    """Reflect a finite 3-D velocity around a surface normal.

    Returns ``None`` when the normal is numerically degenerate. The returned
    vector follows ``v - 2 * dot(v, n) * n`` and preserves the incoming speed.
    """
    result = _spatial(2, (incoming_velocity, surface_normal))
    return None if result == 0 else result


def ricochet_departure_origin(impact, reflected_velocity, surface_normal):
    """Keep the existing 2 mm clearance perpendicular to the struck plate.

    A flight-direction offset loses its normal clearance at grazing angles.
    The normal is oriented onto the reflected side; its stored winding may be
    either sign. This does not skip a vehicle or any of its other surfaces.
    """
    return _spatial(3, (impact, reflected_velocity, surface_normal))


def point_segment_distance_sq(point, start, end):
    """Return squared 3-D distance from a point to a finite segment."""
    return _spatial(0, (point, start, end))


def point_in_expanded_segment_bounds(point, start, end, radius):
    """Return whether ``point`` is inside a segment's expanded AABB.

    This is a conservative broad phase: a point within ``radius`` of the
    finite segment must pass it, while distant records avoid the more costly
    point-to-segment projection and native entity lookup.
    """
    return bool(_spatial(1, (point, start, end), (radius,)))


def curvature_limited_substep(
        gravity, maximum_step=PROJECTILE_MAX_SUBSTEP_SECONDS,
        maximum_error=PROJECTILE_MAX_CHORD_ERROR_METERS):
    """Choose the longest chord that keeps parabolic sagitta bounded."""
    return _spatial(5, (gravity,), (maximum_step, maximum_error,
                                    PROJECTILE_MAX_SUBSTEP_SECONDS,
                                    PROJECTILE_MAX_CHORD_ERROR_METERS))


def prepare_chord(origin, velocity, gravity, launch_time, absolute_start,
                  absolute_end, max_distance, distance):
    """Return the entire numeric chord with one synchronous native operation.

    The manager still owns the real collision callback, immutable launch,
    projectile/round ledger, clock and terminal settlement.
    """
    result = _native_math.require_result(
        'projectile_math', 0, (origin, velocity, gravity),
        (launch_time, absolute_start, absolute_end, max_distance, distance))
    return result[0], result[1], result[2], bool(result[3])


def projectile_range_distance(state, point):
    """Measure range from the frozen range origin, never the travelled path."""
    payload = state.get('payload') or {}
    origin = (payload['range_origin']
              if 'range_origin' in payload else state['start'])
    return _native_math.projectile_math(32, (origin, point), ())


def trajectory_position(start, velocity, gravity, elapsed):
    """Return ``r0 + v0*t + 1/2*g*t^2`` as a plain three-tuple."""
    return _native_math.projectile_math(33, (start, velocity, gravity),
                                        (elapsed,))


def lerp3(first, second, fraction):
    """Linearly interpolate two plain three-component positions."""
    return _native_math.projectile_math(34, (first, second), (fraction,))


def substep_boundaries(start_time, end_time,
                       maximum_step=PROJECTILE_MAX_SUBSTEP_SECONDS):
    """Yield bounded absolute-time chords without dropping a slow frame."""
    start_time = max(0.0, float(start_time or 0.0))
    end_time = max(start_time, float(end_time or 0.0))
    maximum_step = max(
        0.001, float(maximum_step or PROJECTILE_MAX_SUBSTEP_SECONDS))
    cursor = start_time
    while cursor + 1e-9 < end_time:
        result = _native_math.projectile_math(
            35, (), (cursor, end_time, maximum_step))
        for boundary in result:
            yield boundary
        cursor = result[-1][1]
