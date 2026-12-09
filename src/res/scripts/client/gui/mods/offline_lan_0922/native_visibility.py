"""Main-thread ownership of asynchronous native spotting computation."""
from __future__ import print_function

import sys

from gui.mods.offline_lan_0922 import native_math, shot_geometry, spotting


def _volume(row):
    if isinstance(row, dict):
        return (1, tuple(row['center']), tuple(tuple(axis) for axis in row['half_axes']),
                float(row['strength']), float(row['radius']))
    return (0, tuple(row))


def _pose(state):
    position = state.get('position') or (
        state.get('x', 0.0), state.get('y', 0.0), state.get('z', 0.0))
    yaw = float(state.get('yaw', 0.0))
    turret_yaw = state.get('turret_yaw', state.get('aim_yaw', yaw) - yaw)
    return (tuple(position), yaw, float(state.get('pitch', 0.0)),
            float(state.get('roll', 0.0)), float(turret_yaw))


class NativeVisibility(object):
    """The native foliage map and descriptor checkpoints of the sight frontier."""

    def __init__(self, backend, foliage, enabled):
        self.backend = backend
        self.foliage = foliage
        self.enabled = bool(enabled and foliage is not None)
        self.revision = getattr(foliage, 'native_revision', 0)
        self.context = backend.vis_open(self._map_inputs())
        if self.context is None:
            raise RuntimeError('native visibility map could not be opened')
        self.descriptors = {}
        self.closed = False
        self._clear_foliage_changes()
        sys.stdout.write('[Offline LAN 0.9.22] native asynchronous visibility active\n')

    @classmethod
    def create(cls, foliage, enabled):
        backend = native_math._load()
        if backend is None or not callable(getattr(backend, 'vis_open', None)):
            return None
        try:
            return cls(backend, foliage, enabled)
        except Exception as error:
            native_math._report_failure(error)
            return None

    def _map_inputs(self):
        if not self.enabled:
            return (False, 32.0, (), (), ())
        return (True, float(self.foliage.cell_size),
                tuple(_volume(row) for row in self.foliage.instances),
                tuple((cell[0], cell[1], tuple(indices))
                      for cell, indices in self.foliage.cells.items()),
                tuple(self.foliage.inactive_instances))

    def _clear_foliage_changes(self):
        if self.foliage is not None:
            self.foliage.native_dirty_instances.clear()
            self.foliage.native_dirty_cells.clear()

    def _sync_foliage(self):
        if not self.enabled:
            return
        revision = self.foliage.native_revision
        if revision == self.revision:
            return
        rows = tuple((index, _volume(self.foliage.instances[index]))
                     for index in sorted(self.foliage.native_dirty_instances))
        cells = tuple((cell[0], cell[1], tuple(self.foliage.cells.get(cell, ())))
                      for cell in self.foliage.native_dirty_cells)
        if not self.backend.vis_update(self.context, rows, cells,
                                       tuple(self.foliage.inactive_instances)):
            raise RuntimeError('native foliage update was not accepted')
        self.revision = revision
        self._clear_foliage_changes()

    def _checkpoints(self, descriptor):
        field = shot_geometry._field
        chassis = field(descriptor, 'chassis', {})
        hull = field(descriptor, 'hull', {})
        turret = field(descriptor, 'turret', {})
        ready = (field(field(hull, 'hitTester'), 'bbox') is not None,
                 field(field(turret, 'hitTester'), 'bbox') is not None)
        cached = self.descriptors.get(id(descriptor))
        if cached is not None and cached[0] is descriptor and cached[1] == ready:
            return cached[2]
        points = tuple(shot_geometry._box_point(point)
                       for point in spotting.descriptor_check_points(descriptor))
        mount = None
        try:
            hp = shot_geometry._box_point(field(chassis, 'hullPosition'))
            tp = shot_geometry._box_point(field(hull, 'turretPositions')[0])
            mount = tuple(hp[index] + tp[index] for index in range(3))
        except (TypeError, ValueError, IndexError, KeyError):
            pass
        static_yaw = field(field(descriptor, 'gun', {}), 'staticTurretYaw')
        result = (points, mount, None if static_yaw is None else float(static_yaw))
        self.descriptors[id(descriptor)] = (descriptor, ready, result)
        return result

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.descriptors.clear()
        self.backend.vis_close(self.context)
