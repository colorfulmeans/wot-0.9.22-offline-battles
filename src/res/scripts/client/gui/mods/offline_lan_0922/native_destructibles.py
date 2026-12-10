"""Persistent pure geometry for the streamed #1513 destructible sensor.

The sensor retains every native identity proof and effect/publication ledger.
Only validated numeric geometry is copied here; calls never invoke BigWorld.
A query answers None while the index is disabled or when the extension gives
no answer. The sensor then identifies, crushes and hides nothing that query
concerns, so those destructibles stay solid through the native world
collision; no Python implementation replaces the query.
"""
from __future__ import print_function

import sys
from gui.mods.offline_lan_0922.error_text import _error_text

_owner = None
_disabled = False
_reported_queries = set()


def point(value):
    try:
        return float(value.x), float(value.y), float(value.z)
    except AttributeError:
        return tuple(float(value[index]) for index in range(3))


def spatial_cells(rectangles):
    """Union exact collision-grid rectangles without Python sets/sorting."""
    from . import native_math
    return native_math.call('destr_box_geometry', 3, rectangles)


def pose(position, yaw, bbox, travel=0., motion_yaw=None, pitch=0., roll=0.):
    return (point(position), float(yaw), float(pitch), float(roll), float(travel),
            None if motion_yaw is None else float(motion_yaw),
            point(bbox[0]), point(bbox[1]))


def wire_key(value):
    return float(value[0]), int(value[1])


class Geometry(object):
    def __init__(self, backend, sensor):
        self.backend = backend
        self.handle = backend.destr_open()
        self.chunks = {}
        if self.handle is None:
            raise RuntimeError('Native destructible index was not created')
        try:
            catalog = sensor._destructible_catalog or {}
            bins = catalog.get('baked_shot_bins', {})
            self.update(4, tuple((cell, tuple(wire_key(key) for key in members))
                                for cell, members in bins.items()))
            for key, instance in sensor.__dict__.get(
                    'g_offh_destr_instances', {}).items():
                self.instance(sensor, key, instance)
        except Exception:
            self.close()
            raise

    def close(self):
        handle, self.handle = self.handle, None
        if handle is not None:
            self.backend.destr_close(handle)
        self.chunks.clear()

    def update(self, opcode, payload):
        if self.backend.destr_update(self.handle, opcode, payload) != 1:
            raise RuntimeError('Native destructible index mutation was rejected')

    def query(self, opcode, payload):
        try:
            result = self.backend.destr_query(self.handle, opcode, payload)
        except Exception as error:
            if opcode == 8:
                self._report_prepare_rejection(payload, error)
            raise
        if result is None:
            if opcode == 8:
                self._report_prepare_rejection(payload)
            _report_unanswered(opcode)
        return result

    @staticmethod
    def _report_prepare_rejection(payload, error=None):
        try:
            from gui.mods.offline_lan_0922 import native_input_diagnostics
            native_input_diagnostics.record('destr_prepare', (payload,),
                'exception' if error is not None else 'unsupported_input', error)
        except Exception:
            pass

    def instance(self, sensor, key, instance):
        kind = {'fragile': 0, 'structure': 1, 'falling': 2}[instance['kind']]
        if sensor._destructible_isolated_1513(*key):
            self.remove(*key)
            return
        bins = instance.get('bin_keys')
        if bins is None:
            bins = tuple(cell for cell, members in sensor.__dict__.get(
                'g_offh_destr_contact_bins', {}).items() if key in members)
        self.update(0, (wire_key(key), kind, instance['boxes'], bins))

    def remove(self, chunk_id, item_index=None):
        if item_index is None:
            self.update(3, float(chunk_id))
            self.chunks.pop(int(chunk_id), None)
        else:
            self.update(1, (float(chunk_id), int(item_index)))

    def chunk(self, sensor, chunk_id, registry, tree_type=None):
        """Prepare and register a complete fresh chunk in one native call.

        A chunk the extension does not prepare leaves the Store unchanged and
        answers None; the next query of that chunk prepares it again.
        """
        current = self.chunks.get(int(chunk_id))
        if current is not None and current[0] is registry:
            return current[1]
        import AreaDestructibles
        tree = AreaDestructibles.DESTR_TYPE_TREE if tree_type is None else tree_type
        labels = (tree, AreaDestructibles.DESTR_TYPE_FRAGILE,
                  getattr(AreaDestructibles, 'DESTR_TYPE_STRUCTURE', None),
                  AreaDestructibles.DESTR_TYPE_FALLING_ATOM)
        prepared = self.query(8, (
            float(chunk_id), tuple(registry.get('bins', {}).items()),
            tuple(registry.get('extended_bins', {}).items()), labels))
        if prepared is None:
            return None
        items = dict(prepared)
        self.chunks[int(chunk_id)] = registry, items
        return items


def reset():
    global _owner, _disabled
    owner, _owner = _owner, None
    _disabled = False
    if owner is not None:
        try:
            owner.close()
        except Exception:
            pass


def _fail(error):
    """Disable the index until the next registry reset, which retries it."""
    global _disabled
    reset()
    _disabled = True
    try:
        sys.stdout.write('[Offline LAN 0.9.22] native destructible index '
                         'disabled until the registry resets; it identifies, '
                         'crushes and hides nothing, so every destructible '
                         'stays solid: %s\n' % _error_text(error))
    except Exception:
        pass


def available():
    """Whether the index may identify, crush or hide destructibles now.

    False from a failed creation or mutation until the next registry reset.
    """
    return not _disabled


def _report_unanswered(opcode):
    """Name each query kind that gave no answer once per process."""
    if opcode in _reported_queries:
        return
    _reported_queries.add(opcode)
    try:
        sys.stdout.write('[Offline LAN 0.9.22] native destructible query %s '
                         'gave no answer; the destructibles it concerns stay '
                         'solid\n' % opcode)
    except Exception:
        pass


def _get(sensor):
    global _owner
    if _disabled:
        return None
    if _owner is None:
        from gui.mods.offline_lan_0922 import native_math
        try:
            _owner = Geometry(native_math._load(), sensor)
        except Exception as error:
            _fail(error)
    return _owner


def put_instance(sensor, key, instance):
    if _owner is not None:
        try:
            _owner.instance(sensor, key, instance)
        except Exception as error:
            _fail(error)


def drop(chunk_id, item_index=None):
    if _owner is not None:
        try:
            _owner.remove(chunk_id, item_index)
        except Exception as error:
            _fail(error)


def contact_members(sensor, bounds):
    """Use the current contact-bin index without rebuilding geometry."""
    owner = _get(sensor)
    if owner is None:
        return None
    result = owner.query(13, tuple(bounds))
    if result is None:
        return None
    rows, cache_hit = result
    if cache_hit:
        sensor.combat_count('destructible_contact_member_index_cache_hits')
    else:
        sensor.combat_count('destructible_contact_member_index_cache_misses')
    return rows


def _box_rows(boxes):
    return tuple((box[0], box[1]) for box in boxes)


def box_probe(sensor, boxes, point_value=None, start=None, end=None,
              padding=0., flags=1):
    """Probe numeric boxes: containment (1), ray interval (2), footprint (4)."""
    rows = _box_rows(boxes)
    from . import native_math
    result = native_math.call('destr_box_geometry', 0, (
        rows, point(point_value) if flags & 1 else None,
        point(start) if flags & 6 else None,
        point(end) if flags & 6 else None, padding, flags))
    if result is not None:
        sensor.combat_count('destructible_box_geometry_native', len(rows))
    return result


def motion_witnesses(sensor, boxes, point_value, start, end, normal=None):
    rows = _box_rows(boxes)
    from . import native_math
    result = native_math.call('destr_box_geometry', 2, (
        rows, point(point_value), point(start), point(end),
        sensor._CATALOG_POINT_EPSILON, None if normal is None else point(normal)))
    if result is not None:
        sensor.combat_count('destructible_motion_witness_native', len(rows))
    return result


def box_envelope(sensor, boxes):
    rows = _box_rows(boxes)
    from . import native_math
    result = native_math.call('destr_box_geometry', 1, rows)
    if result is not None:
        sensor.combat_count('destructible_box_envelope_native')
    return result


def vehicle_box(sensor, position, yaw, bbox, travel, motion_yaw, pitch, roll):
    owner = _get(sensor)
    if owner is None:
        return None
    return owner.query(4, pose(position, yaw, bbox, travel, motion_yaw, pitch, roll))


def tree_sweep(sensor, start, start_yaw, end, end_yaw, minimum, maximum, pivot):
    owner = _get(sensor)
    if owner is None:
        return None
    return owner.query(5, (start, start_yaw, end, end_yaw, minimum, maximum, pivot))


def intersections(sensor, boxes, vehicle):
    owner = _get(sensor)
    if owner is None:
        return None
    indexes = owner.query(6, (vehicle, boxes))
    return None if indexes is None else [boxes[index] for index in indexes]


def baked_candidates(sensor, vehicle):
    owner = _get(sensor)
    if owner is None:
        return None
    rows = owner.query(3, vehicle)
    return None if rows is None else [(int(row[0]), int(row[1])) for row in rows]


def trees(sensor, chunk_id, registry, sweeps, tree_type, radius):
    owner = _get(sensor)
    if owner is None:
        return None
    items = owner.chunk(sensor, chunk_id, registry, tree_type)
    if items is None:
        return None
    rows = owner.query(2, (float(chunk_id), sweeps, float(radius)))
    if rows is None:
        return None
    candidates, isolated = {}, set()
    for index in rows:
        identity = int(chunk_id), int(index), None
        if sensor._destructible_isolated_1513(chunk_id, index):
            isolated.add(identity)
        else:
            candidates[identity] = items[index]
    return candidates, isolated


def body(sensor, chunk_id, registry, position, yaw, speed, bbox, vehicle,
         prepared_pose=None, retired=()):
    owner = _get(sensor)
    if owner is None:
        return None
    items = owner.chunk(sensor, chunk_id, registry)
    if items is None:
        return None
    if prepared_pose is None:
        prepared_pose = pose(position, yaw, bbox)
    payload = (float(chunk_id), prepared_pose, float(speed), vehicle)
    result = owner.query(11, payload + (retired,)) if retired else owner.query(1, payload)
    if result is None:
        return None
    return [items[index] for index in result[0]], result[1], bool(result[2])


def neighbourhood(sensor, position, sin_yaw, cos_yaw, speed, neighbours):
    """Map the exact #1513 chunk neighbourhood of one hull position."""
    owner = _get(sensor)
    if owner is None:
        return None
    from .worker_diagnostics import count as combat_count
    payload = (point(position), float(sin_yaw), float(cos_yaw),
               float(speed), int(bool(neighbours)))
    # Opcode 7 only maps exact coordinates to chunk IDs. It reads no loaded
    # registry, damage state or animation matrix. Those remain live in the
    # caller on every scan, including scans served by this bounded cache.
    scope = sensor.__dict__.get('g_offh_destr_collision_preparation_scope')
    cache = scope.setdefault('neighbourhood', {}) if isinstance(scope, dict) else None
    key = (owner, sensor.__dict__.get('g_offh_destr_runtime_space'), payload)
    if cache is not None and key in cache:
        combat_count('destructible_neighbourhood_cache_hits')
        return cache[key]
    combat_count('destructible_neighbourhood_queries')
    result = owner.query(7, payload)
    if cache is not None and result is not None:
        if len(cache) >= 128:
            cache.clear()
        cache[key] = result
    return result


def catalog(sensor, vehicle, contact=None):
    owner = _get(sensor)
    if owner is None:
        return None
    result = owner.query(0, (vehicle, contact))
    if result is None:
        return None
    instances = sensor.__dict__.get('g_offh_destr_instances', {})
    def candidate(row):
        identity = int(row[0]), int(row[1])
        instance = instances[identity]
        box = instance['boxes'][row[2]]
        return identity + (box[2] if instance['kind'] == 'structure' else None,
                           sensor._instance_descriptor_filename_1513(instance),
                           instance['kind'], instance['item_scale'], box[0])
    values = [candidate(row) for row in result[0]]
    groups = {}
    for row in result[1]:
        value = candidate(row)
        identity = value[:2]
        if identity not in groups:
            groups[identity] = [], instances[identity]['boxes']
        groups[identity][0].append((value, bool(row[3])))
    return values, groups, result[2], result[3], bool(result[4])


def refresh_baked(sensor):
    if _owner is not None:
        try:
            bins = (sensor._destructible_catalog or {}).get('baked_shot_bins', {})
            _owner.update(4, tuple((cell, tuple(wire_key(key) for key in members))
                                  for cell, members in bins.items()))
        except Exception as error:
            _fail(error)


def required_chunks(sensor, sweep_boxes):
    """Plan the chunks one swept hull may touch; None when not answered."""
    from gui.mods.offline_lan_0922 import native_math
    result = native_math.call('destr_required_chunks', sweep_boxes,
        (sensor._SOLID_CONTACT_RADIUS_1513,
         sensor._DESTRUCTIBLE_CHUNK_METRES_1513))
    if result is None:
        return None
    return ('ready', 'pending', 'hard')[result[0]], result[1]
