from __future__ import print_function

"""Physical multi-projectile burst clocks for the pinned #1513 gun law.

``gun.burst`` is already decoded by the client as ``(count, interval)``.
Every element in the group is a real shell: it has its own ammunition debit,
dispersion sample, projectile ledger entry and terminal.  ``shot_seq`` remains
a strictly increasing physical-shell sequence for the existing LAN fences;
``group_seq`` plus ``burst_index`` preserves the native trigger grouping used
by presentation and server-side projectile reconstruction.
"""

import math


MAX_BURST_COUNT = 64
MAX_BURST_INTERVAL_SECONDS = 10.0
_EPSILON = 1.0e-9


def _field(value, name, default=None):
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def descriptor_burst(gun):
    """Return the validated ``(count, interval)`` for one installed gun."""
    raw = _field(gun, 'burst', (1, 0.0)) or (1, 0.0)
    try:
        count = int(raw[0])
        interval = float(raw[1]) if len(raw) > 1 else 0.0
    except (TypeError, ValueError, IndexError, OverflowError):
        raise ValueError('installed gun burst is malformed')
    if (isinstance(raw[0], bool) or count < 1 or
            count > MAX_BURST_COUNT or float(raw[0]) != count or
            math.isnan(interval) or math.isinf(interval) or
            interval < 0.0 or interval > MAX_BURST_INTERVAL_SECONDS or
            (count > 1 and interval <= 0.0)):
        raise ValueError('installed gun burst is invalid')
    return count, interval if count > 1 else 0.0


def planned_count(gun, ammunition, loaded_clip):
    """Clamp one trigger to the real carried and currently loaded rounds."""
    count, interval = descriptor_burst(gun)
    try:
        ammunition = int(ammunition)
        loaded_clip = int(loaded_clip)
    except (TypeError, ValueError, OverflowError):
        return 0, interval
    return max(0, min(count, ammunition, loaded_clip)), interval


def after_shot_factor(gun, final_round):
    """Return #1513's bloom term for this physical round in a group."""
    factors = _field(gun, 'shotDispersionFactors', {}) or {}
    name = 'afterShot' if final_round else 'afterShotInBurst'
    fallback = _field(factors, 'afterShot', 1.5)
    try:
        value = float(_field(factors, name, fallback))
    except (TypeError, ValueError, OverflowError):
        raise ValueError('installed gun burst dispersion is malformed')
    if math.isnan(value) or math.isinf(value) or value < 0.0:
        raise ValueError('installed gun burst dispersion is invalid')
    return value


class BurstClock(object):
    """Sub-frame schedule and wire state for one physical burst group."""

    WIRE_FIELDS = (
        'burst_active', 'burst_group_seq', 'burst_count',
        'burst_next_index', 'burst_interval', 'burst_time_left',
        'burst_shell_index',
    )

    def __init__(self):
        self.active = False
        self.group_seq = 0
        self.count = 0
        self.next_index = 0
        self.interval = 0.0
        self.time_left = 0.0
        self.shell_index = 0

    def publish(self, target):
        target.update({
            'burst_active': bool(self.active),
            'burst_group_seq': int(self.group_seq),
            'burst_count': int(self.count),
            'burst_next_index': int(self.next_index),
            'burst_interval': round(float(self.interval), 6),
            'burst_time_left': round(max(0.0, float(self.time_left)), 6),
            'burst_shell_index': int(self.shell_index),
        })
