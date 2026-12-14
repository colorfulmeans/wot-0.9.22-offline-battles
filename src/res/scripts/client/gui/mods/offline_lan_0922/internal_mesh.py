"""Indexed Console surfaces in component-local metres (CPython 2.7).

Bounds are acceleration only. Faces define every ray, distance and cone hit.
Disconnected edge components remain separate; open surfaces have surface hits
but no invented interior. No vertex clustering, hull construction or fitting
is performed. The compact payload preserves decoded doubles losslessly and
is expanded only for the vehicle whose layout is being built.

Every query runs in the matching native extension. A rejected input raises
native_math.NativeOperationError; the shot owner settles that hit.
"""
import base64
import struct
import zlib

from gui.mods.offline_lan_0922 import native_math as _native_math


_EPS = 1.0e-8
_LEAF_SIZE = 8


def _sub(a, b):
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def encode(vertices, triangles):
    """Stable lossless payload, independent of Python object serialization."""
    parts = [struct.pack('<4sII', b'IM01', len(vertices), len(triangles))]
    parts.extend(struct.pack('<3d', *v) for v in vertices)
    parts.extend(struct.pack('<3I', *t) for t in triangles)
    return base64.b64encode(zlib.compress(b''.join(parts), 9)).decode('ascii')


def decode(payload):
    blob = zlib.decompress(base64.b64decode(payload))
    magic, nv, nt = struct.unpack_from('<4sII', blob)
    if magic != b'IM01' or len(blob) != 12 + nv * 24 + nt * 12:
        raise ValueError('invalid indexed interior mesh payload')
    vertices = tuple(struct.unpack_from('<3d', blob, 12 + i * 24)
                     for i in range(nv))
    triangles = tuple(struct.unpack_from('<3I', blob, 12 + nv * 24 + i * 12)
                      for i in range(nt))
    return vertices, triangles


def _bounds(points):
    return (tuple(min(p[a] for p in points) for a in range(3)),
            tuple(max(p[a] for p in points) for a in range(3)))


def _tree(vertices, faces, indices):
    low, high = _bounds([vertices[i] for j in indices for i in faces[j]])
    if len(indices) <= _LEAF_SIZE:
        return low, high, None, None, tuple(indices)
    axis = max(range(3), key=lambda a: high[a] - low[a])
    ordered = sorted(indices, key=lambda j: sum(vertices[i][axis]
                                                for i in faces[j]))
    mid = len(ordered) // 2
    return (low, high, _tree(vertices, faces, ordered[:mid]),
            _tree(vertices, faces, ordered[mid:]), ())


def _orientations(faces):
    """Orient a closed manifold for inside tests without changing its faces."""
    edges = {}
    for j, face in enumerate(faces):
        for k in range(3):
            a, b = face[k], face[(k + 1) % 3]
            edges.setdefault(tuple(sorted((a, b))), []).append((j, a < b))
    if any(len(owners) != 2 for owners in edges.values()):
        return None
    links = [[] for unused in faces]
    for (a, da), (b, db) in edges.values():
        relation = -1 if da == db else 1
        links[a].append((b, relation))
        links[b].append((a, relation))
    signs, stack = {0: 1}, [0]
    while stack:
        j = stack.pop()
        for neighbor, relation in links[j]:
            expected = signs[j] * relation
            if neighbor in signs:
                if signs[neighbor] != expected:
                    return None
            else:
                signs[neighbor] = expected
                stack.append(neighbor)
    return tuple(signs[j] for j in range(len(faces)))


def prepare(vertices, triangles, primitive_id='mesh'):
    """One accelerated mesh per actual edge-connected piece, never a hull."""
    if not vertices or not triangles:
        raise ValueError('empty interior mesh')
    vertices = tuple(tuple(float(c) for c in v) for v in vertices)
    if any(len(v) != 3 or any(not -60.0 <= c <= 60.0 for c in v)
           for v in vertices):
        raise ValueError('invalid interior mesh coordinate')
    # Exactly identical seam vertices can share topology without moving them.
    # Nearby vertices are deliberately NOT welded: a narrow gap is geometry.
    unique, remap, canonical = [], [], {}
    for v in vertices:
        if v not in canonical:
            canonical[v] = len(unique)
            unique.append(v)
        remap.append(canonical[v])
    faces = []
    for f in triangles:
        if len(f) != 3 or any(i < 0 or i >= len(vertices) for i in f):
            raise ValueError('invalid interior triangle index')
        face = tuple(remap[i] for i in f)
        a, b, c = (unique[i] for i in face)
        normal = _cross(_sub(b, a), _sub(c, a))
        if _dot(normal, normal) == 0.0:
            continue
        faces.append(face)
    if not faces:
        raise ValueError('interior mesh has no nondegenerate triangle')
    edges = {}
    for j, f in enumerate(faces):
        for k in range(3):
            edge = tuple(sorted((f[k], f[(k + 1) % 3])))
            edges.setdefault(edge, []).append(j)
    adjacency = [set() for unused in faces]
    for linked in edges.values():
        for j in linked:
            adjacency[j].update(linked)
    remaining = set(range(len(faces)))
    result = []
    while remaining:
        seed = min(remaining)
        stack, component = [seed], set()
        while stack:
            j = stack.pop()
            if j in component:
                continue
            component.add(j)
            stack.extend(adjacency[j] - component)
        remaining.difference_update(component)
        source_faces = [faces[j] for j in sorted(component)]
        vertex_ids = sorted(set(i for f in source_faces for i in f))
        mapping = dict((v, i) for i, v in enumerate(vertex_ids))
        piece_vertices = tuple(unique[i] for i in vertex_ids)
        piece_faces = tuple(tuple(mapping[i] for i in f) for f in source_faces)
        orientations = _orientations(piece_faces)
        closed = orientations is not None
        tree = _tree(piece_vertices, piece_faces, list(range(len(piece_faces))))
        low, high = tree[:2]
        signed_volume = sum(_dot(piece_vertices[f[0]], _cross(
            piece_vertices[f[1]], piece_vertices[f[2]])) * (orientations[j] if closed else 1)
            for j, f in enumerate(piece_faces)) / 6.0
        result.append({
            'shape': 'mesh', 'primitive_id': '%s:%d' % (primitive_id, len(result)),
            'vertices': piece_vertices, 'triangles': piece_faces, 'bvh': tree,
            'minimum': low, 'maximum': high,
            'center': tuple((low[a] + high[a]) * 0.5 for a in range(3)),
            'half_extents': tuple((high[a] - low[a]) * 0.5 for a in range(3)),
            'closed': closed, 'orientations': orientations,
            'volume_m3': abs(signed_volume) if closed else 0.0,
            'volume_status': 'closed_surface' if closed else 'open_surface_only',
        })
    return tuple(result)


def _surface(mesh):
    return mesh['vertices'], mesh['triangles'], mesh['bvh']


def _volume(mesh):
    return (mesh['vertices'], mesh['triangles'], mesh['bvh'],
            mesh['orientations'], mesh['closed'], mesh['minimum'],
            mesh['maximum'])


def _count(stats, tested):
    if stats is not None and tested:
        stats['triangles'] = stats.get('triangles', 0) + tested


def contains(point, mesh):
    """Whether a closed piece contains ``point``; open surfaces never do."""
    return bool(_native_math.require_result(
        'projectile_math', 5, _volume(mesh), (point, _EPS)))


def intervals(start, end, mesh, stats=None):
    """All disjoint occupied intervals, clipped to the finite input segment."""
    values, tested = _native_math.require_result(
        'projectile_math', 6, _volume(mesh), (start, end, _EPS))
    _count(stats, tested)
    return values


def distance(point, mesh, stats=None):
    """Exact surface distance and closest point; zero inside a closed piece."""
    value, closest, vertex, tested, inside = _native_math.require_result(
        'projectile_math', 7, _volume(mesh), (point, _EPS))
    _count(stats, tested)
    if inside:
        return 0.0, tuple(point)
    # A vertex region returns the original vertex object of this piece.
    return value, mesh['vertices'][vertex] if vertex >= 0 else closest


def intersects_cone(mesh, apex, axis, depth, tangent, stats=None,
                    apex_inside=None):
    """Run the complete surface query without per-triangle callbacks."""
    if apex_inside is None:
        apex_inside = contains(apex, mesh)
    if apex_inside:
        return True
    hit, tested = _native_math.require_result(
        'projectile_math', 2, _surface(mesh),
        (apex, axis, depth, tangent, _EPS))
    _count(stats, tested)
    return bool(hit)


def cone_entry_depth(mesh, apex, axis, depth, tangent):
    """Complete 14-step depth search; the caller proved the apex is outside.

    Returns ``(hit, depth)``.
    """
    return _native_math.require_result(
        'projectile_math', 8, _surface(mesh),
        (apex, axis, depth, tangent, _EPS))
