from __future__ import print_function

"""#1513 yaw-dependent gun-pitch interpolation without BigWorld."""

import math
import struct

from gui.mods.offline_lan_0922 import native_math as _native_math


def _float32(value):
    """Round one finite Python number exactly as an x86 ``float``."""
    try:
        result = struct.unpack('<f', struct.pack('<f', float(value)))[0]
    except (TypeError, ValueError, OverflowError, struct.error):
        raise ValueError('gun pitch limit value is not float32')
    if math.isnan(result) or math.isinf(result):
        raise ValueError('gun pitch limit value is not finite')
    return result


# The yaw wrap is the only arithmetic done here; the curves are native.
def _add(left, right):
    return _float32(left + right)


_TWO_PI = _float32(2.0 * math.pi)


def calc_pitch_limits(turret_yaw, pitch_limits):
    """Mirror #1513 ``wg_calcGunPitchLimits`` for one local turret yaw.

    The native wrapper consumes only ``minPitch`` and ``maxPitch``.  The
    descriptor's ``absolute`` pair belongs to gun-angle serialization and is
    deliberately not a mechanical fallback here.  Curves the native operation
    rejects raise ValueError like every other unusable envelope; callers
    then have no pitch envelope and do not fire.
    """
    yaw = _float32(turret_yaw)
    if yaw < 0.0:
        yaw = _add(yaw, _TWO_PI)
    try:
        minimum_curve = pitch_limits['minPitch']
        maximum_curve = pitch_limits['maxPitch']
    except (KeyError, TypeError):
        raise ValueError('gun pitch limits have no yaw curves')
    result = _native_math.call(
        'driver_aim', 4, (yaw, minimum_curve, maximum_curve), ())
    if result is None:
        raise ValueError('gun pitch limit curves were rejected')
    return result
