"""Re-measure the tracked navigation graphs under the current obstacle law.

A hull stops on collision from its lowest probe ray up to its height above its
ground: navigation_grid.OBSTACLE_FLOOR_HEIGHT to VEHICLE_CLEARANCE_HEIGHT.
Every impassable wreck in a map's destructible catalog
(``impassable_wreck_instances``) is such collision, intact and destroyed, so a
Bot plans around it from the start. A graph records the floor it was measured
with (``obstacle_floor_height``); every original destructible surface was
transparent to it.

This tool tests every lattice of a graph again, local meshes included, with
the node and link tests that built it. It removes what the current law adds to
the law the graph records: every node and link an impassable wreck blocks,
whatever else blocks it too, and every one the current law blocks and the
recorded law did not. As in the baker, a link stands only while its reverse
does, so a link goes with its reverse. Then it removes the main-lattice nodes
this cuts off from the first base: those a hull could drive to from it, or
back to it, and no longer can. The Himmelsdorf seasons publish only the local
mesh nodes and links both of them prove (build_local_navigation_meshes), so
they are re-measured together and what one loses there the other loses too.
Every other node, link, hazard bit and gameplay field stays as it is. The
graph's validation summary is refreshed and its bake record names the current
floor.

Then every spawn slot is audited with the graph's own published vehicle
envelope. A slot an impassable wreck blocks, one the current law adds another
clearance failure to, or one cut off from its team's spawn anchor moves to the
nearest fully verified node inside the original projection envelope; each move
is recorded.

The client is only read. The graphs and the updated manifest are written to a
staging directory; diff them before they replace navgraphs/:

    python tools/remeasure_navigation_obstacles_0922.py --client CLIENT --output STAGING
"""
import argparse
import collections
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'src/res/scripts/client')]
import bake_navigation_0922 as baker  # noqa: E402
import build_local_navigation_meshes as local_meshes  # noqa: E402
from rebake_local_mesh_hazards import patch_region  # noqa: E402
from gui.mods.offline_lan_0922 import navigation_graph_schema  # noqa: E402

navgrid = baker.navgrid
RECEIPT = 'obstacle_remeasure'
SPAWN_RECEIPT = 'spawn_obstacle_revalidation'
# A slot's own clearance failures; a 'vehicle_obb' failure pairs two slots.
SLOT_FAILURES = ('compiled_bsp', 'soft_destructible_obb')

# ``recorded``: the graph's own floor, no impassable wreck. ``current``: the
# bake's field. ``wrecks``: the impassable wrecks alone under the current law.
Fields = collections.namedtuple('Fields', 'terrain recorded current wrecks')


class RecordedLaw(object):
    """navigation_grid with the obstacle floor a graph was measured with."""

    def __init__(self, floor):
        self.OBSTACLE_FLOOR_HEIGHT = float(floor)

    def __getattr__(self, name):
        return getattr(navgrid, name)


class OverDecks(object):
    """``obstacles``, or no collision at all, over ``ground``'s bridge decks.

    The node and link tests take a hull's ground and margin from the bridge
    decks, which a field of the impassable wrecks alone does not have.
    """

    def __init__(self, ground, obstacles=None):
        self._ground = ground
        self._obstacles = obstacles

    def surface_height(self, x, z):
        return self._ground.surface_height(x, z)

    def blocked(self, x, z, ground_y, margin=navgrid.VEHICLE_HALF_WIDTH):
        return (self._obstacles is not None and
                self._obstacles.blocked(x, z, ground_y, margin=margin))

    def __getattr__(self, name):
        obstacles = self.__dict__.get('_obstacles')
        if obstacles is None:
            raise AttributeError(name)
        return getattr(obstacles, name)


def law_fields(client, map_name, floor, regions=()):
    """Return the bake's terrain and the map's Fields.

    The recorded field has the graph's obstacle ``floor``. Inside ``regions``
    every field tests a hull's disk against clipped triangles instead of the
    raster, as the local meshes do.
    """
    built = []
    original_obstacles = baker.compiled_navigation_obstacles
    original_refine = baker.refine_terrain_edges

    def obstacles(compiled, vfs, law, **options):
        field = original_obstacles(compiled, vfs, law,
                                   precise_regions=regions, **options)
        if 'impassable_wrecks' in options:
            listed = options['impassable_wrecks']
            wrecks = original_obstacles(
                compiled, vfs, law, precise_regions=regions,
                impassable_wrecks=listed, impassable_wrecks_only=True)
            if not (field.impassable_wreck_instance_count ==
                    wrecks.impassable_wreck_instance_count == len(listed)):
                raise ValueError('%s: not every impassable wreck reached the '
                                 'raster' % map_name)
            built.append((original_obstacles(
                compiled, vfs, RecordedLaw(floor), precise_regions=regions),
                wrecks))
        return field

    baker.compiled_navigation_obstacles = obstacles
    baker.refine_terrain_edges = (
        lambda graph, terrain, field, law: (terrain, field))
    try:
        terrain, current = baker.bake_map_graph(
            client, map_name, existing_graph={'map': map_name})
    finally:
        baker.compiled_navigation_obstacles = original_obstacles
        baker.refine_terrain_edges = original_refine
    ((recorded, wrecks),) = built
    return Fields(terrain, recorded, current, OverDecks(current, wrecks))


def near_collision(layer, field):
    """Return the nodes from which a link can pass within a hull's half width
    of a raster cell the field occupies; no test blocks anywhere else."""
    width, height = int(layer['width']), int(layer['height'])
    size = float(layer['cell_size'])
    origin_x, origin_z = (float(value) for value in layer['origin'])
    raster = float(field.raster_size)
    reach = navgrid.VEHICLE_HALF_WIDTH + size * math.sqrt(2.0) + raster
    near = set()
    for cell_x, cell_z in field.height_intervals:
        centre_x = (cell_x + 0.5) * raster
        centre_z = (cell_z + 0.5) * raster
        first_x = max(0, int(math.floor((centre_x - reach - origin_x) / size)))
        last_x = min(width - 1,
                     int(math.ceil((centre_x + reach - origin_x) / size)))
        first_z = max(0, int(math.floor((centre_z - reach - origin_z) / size)))
        last_z = min(height - 1,
                     int(math.ceil((centre_z + reach - origin_z) / size)))
        for z_index in range(first_z, last_z + 1):
            near.update(range(z_index * width + first_x,
                              z_index * width + last_x + 1))
    return near


def remeasure_layer(layer, directions, fields, segment_clear, deck_diagonals):
    """Remove one lattice's nodes and links that the current law adds.

    A node or link goes when an impassable wreck blocks it, or when the
    current law blocks it and the recorded law does not; a link takes its
    reverse with it. ``segment_clear`` is the link test that built the
    lattice. Like navigation_grid.bake_graph, ``deck_diagonals`` keeps a
    diagonal across a removed side node when bridge decks carry both of its
    ends.
    """
    terrain, recorded, current, wrecks = fields
    open_ground = OverDecks(current)
    width, height = int(layer['width']), int(layer['height'])
    size = float(layer['cell_size'])
    origin_x, origin_z = (float(value) for value in layer['origin'])
    heights, links = layer['heights_mm'], layer['links']
    near = near_collision(layer, current)

    def point(index):
        return (origin_x + index % width * size, heights[index] / 1000.0,
                origin_z + index // width * size)

    def blocked(field, index):
        x, y, z = point(index)
        margin = (navgrid.BRIDGE_OBSTACLE_MARGIN
                  if field.surface_height(x, z) is not None
                  else navgrid.VEHICLE_HALF_WIDTH)
        return field.blocked(x, z, y, margin=margin)

    def on_deck(index):
        x, unused_y, z = point(index)
        return current.surface_height(x, z) is not None

    removed, kept = set(), collections.Counter()
    for index in near:
        if heights[index] is not None and blocked(current, index):
            if blocked(wrecks, index) or not blocked(recorded, index):
                removed.add(index)
            else:
                kept['blocked_nodes'] += 1
    before = list(links)
    for index, mask in enumerate(before):
        if not mask or heights[index] is None or index in removed:
            continue
        x_index, z_index = index % width, index // width
        for bit, (dx, dz) in enumerate(directions):
            if not mask & (1 << bit):
                continue
            x_other, z_other = x_index + dx, z_index + dz
            if not (0 <= x_other < width and 0 <= z_other < height):
                raise ValueError('a link leaves its lattice at node %d' % index)
            other = z_other * width + x_other
            if heights[other] is None:
                raise ValueError('a link reaches a missing node at %d' % index)
            cut = other in removed
            if (not cut and dx and dz and
                    (z_index * width + x_other in removed or
                     z_other * width + x_index in removed)):
                cut = not (deck_diagonals and on_deck(index) and
                           on_deck(other))
            if not cut and index in near:
                start, end = point(index), point(other)
                if not segment_clear(terrain, current, start, end):
                    # Where the link stands without any collision, only a
                    # wreck can fail it under the wrecks alone.
                    cut = (segment_clear(terrain, recorded, start, end) or
                           (not segment_clear(terrain, wrecks, start, end) and
                            segment_clear(terrain, open_ground, start, end)))
                    if not cut:
                        kept['failing_links'] += 1
            if cut:
                links[index] &= ~(1 << bit)
    for index in removed:
        heights[index] = None
        links[index] = 0
    # Like navigation_grid.bake_graph, an edge stands only while its reverse
    # traversal does: every edge whose reverse this pass cut goes too.
    reverse = dict((tuple(direction), bit)
                   for bit, direction in enumerate(directions))
    for index, mask in enumerate(links):
        for bit, (dx, dz) in enumerate(directions):
            if mask & (1 << bit):
                other = index + dz * width + dx
                back = 1 << reverse[(-dx, -dz)]
                if before[other] & back and not links[other] & back:
                    links[index] &= ~(1 << bit)
    return {
        'removed_nodes': len(removed),
        'removed_node_indices': sorted(removed),
        'removed_directed_links': sum(
            bin(old).count('1') - bin(new).count('1')
            for old, new in zip(before, links)),
    }, dict(kept)


def _reach(graph, start, backward=False):
    """Main-lattice nodes a hull can drive to from ``start`` or, ``backward``,
    those from which it can drive to ``start``."""
    width, height = graph['width'], graph['height']
    links = graph['links']
    sign = -1 if backward else 1
    reached = {start}
    queue = collections.deque(reached)
    while queue:
        index = queue.popleft()
        x_index, z_index = index % width, index // width
        for bit, (dx, dz) in enumerate(graph['directions']):
            x_other, z_other = x_index + sign * dx, z_index + sign * dz
            if not (0 <= x_other < width and 0 <= z_other < height):
                continue
            other = z_other * width + x_other
            if (other not in reached and
                    links[other if backward else index] & (1 << bit)):
                reached.add(other)
                queue.append(other)
    return reached


def base_reach(graph):
    """Return the main-lattice nodes a hull can drive to from the first base,
    and those from which it can drive to that base."""
    start, unused_offset = navgrid._nearest_node(graph, graph['bases'][0])
    if start is None:
        raise ValueError('%s: the first base has no node' % graph['map'])
    return _reach(graph, start), _reach(graph, start, backward=True)


def prune_new_pockets(graph, before):
    """Drop the nodes the removals cut off from the first base.

    ``before`` is base_reach() before the removals. A node goes when a hull
    could drive to it from the base, or from it to the base, and no longer
    can. A one-way spawn ramp still leads to the base, and nodes already
    apart from it are outside this pass.
    """
    after = base_reach(graph)
    heights = graph['heights_mm']
    pocket = set(index for old, new in zip(before, after)
                 for index in old - new if heights[index] is not None)
    width, height = graph['width'], graph['height']
    for index in pocket:
        heights[index] = None
        graph['links'][index] = 0
    for index in pocket:
        x_index, z_index = index % width, index // width
        for bit, (dx, dz) in enumerate(graph['directions']):
            x_from, z_from = x_index - dx, z_index - dz
            if 0 <= x_from < width and 0 <= z_from < height:
                graph['links'][z_from * width + x_from] &= ~(1 << bit)
    return pocket


def _lattice_index(graph, pose):
    size = float(graph['cell_size'])
    x_index = int(round((float(pose[0]) - graph['origin'][0]) / size))
    z_index = int(round((float(pose[2]) - graph['origin'][1]) / size))
    if not (0 <= x_index < graph['width'] and 0 <= z_index < graph['height']):
        return None
    return z_index * graph['width'] + x_index


def home_reach(graph, team):
    """Main-lattice nodes from which a hull can drive to its spawn anchor."""
    anchor, unused_distance = navgrid._nearest_node(
        graph, graph['spawn_anchors'][team - 1])
    if anchor is None:
        raise ValueError('%s: team %d spawn anchor has no node' %
                         (graph['map'], team))
    return _reach(graph, anchor, backward=True)


def vehicle_envelope(graph):
    """The spawn chassis envelope the graph publishes."""
    validation = graph['validation']
    return {
        'half_width': float(validation['spawn_vehicle_half_width_metres']),
        'half_length': float(validation['spawn_vehicle_half_length_metres'])}


def spawn_state(graph, field, law):
    """Return the slots joined to their anchors and the clearance failures."""
    reach = dict((team, home_reach(graph, team)) for team in (1, 2))
    reachable = set()
    for team_name, poses in graph['spawn_formations'].items():
        for slot, pose in enumerate(poses):
            if _lattice_index(graph, pose) in reach[int(team_name)]:
                reachable.add((int(team_name), slot))
    return {'reachable': reachable, 'failures': set(
        baker.spawn_clearance_failures(graph['spawn_formations'], field,
                                       vehicle_envelope(graph), law))}


def recheck_spawns(graph, before, fields):
    """Move only the slots the current law adds a failure to or cuts off.

    ``before`` is spawn_state() of the graph under its recorded law. A slot
    moves when an impassable wreck blocks it, when the current law adds one
    of its own clearance failures, or when it lost its way to its spawn
    anchor. Any other failure was there before this pass: it is recorded,
    never moved.
    """
    current = fields.current
    envelope = vehicle_envelope(graph)
    half_width, half_length = envelope['half_width'], envelope['half_length']
    reach = dict((team, home_reach(graph, team)) for team in (1, 2))
    formations = graph['spawn_formations']
    slots = [(int(team), slot) for team in sorted(formations)
             for slot in range(len(formations[team]))]
    added = set(baker.spawn_clearance_failures(
        formations, current, envelope, navgrid)) - before['failures']
    wrecked = set(failure for failure in baker.spawn_clearance_failures(
        formations, fields.wrecks, envelope, navgrid)
        if failure[0] == 'compiled_bsp')
    blocked = set(failure[1:] for failure in added | wrecked
                  if failure[0] in SLOT_FAILURES)

    def pose_of(team, slot):
        return formations[str(team)][slot]

    def connected(team, pose):
        index = _lattice_index(graph, pose)
        return index is not None and index in reach[team]

    def fits(team, slot, pose):
        return (connected(team, pose) and
                not baker.spawn_pose_blocked(current, pose, half_width,
                                             half_length, navgrid) and
                all(math.hypot(pose[0] - other[0], pose[2] - other[2]) >=
                    baker.SPAWN_MINIMUM_SPACING and
                    not baker.spawn_obbs_overlap(pose, other, half_width,
                                                 half_length)
                    for other in (pose_of(*key) for key in slots
                                  if key != (team, slot))))

    width, size = graph['width'], float(graph['cell_size'])
    nodes = [[graph['origin'][0] + index % width * size, value / 1000.0,
              graph['origin'][1] + index // width * size]
             for index, value in enumerate(graph['heights_mm'])
             if value is not None and not graph['hazards'][index] and
             bin(graph['links'][index]).count('1') >= 3]
    changes = []
    for team, slot in slots:
        pose = pose_of(team, slot)
        cut_off = (team, slot) in before['reachable'] and not connected(
            team, pose)
        if not cut_off and (team, slot) not in blocked:
            continue
        candidates = sorted(
            (math.hypot(node[0] - pose[0], node[2] - pose[2]), node)
            for node in nodes)
        chosen = next((node + [pose[3]] for distance, node in candidates
                       if distance <= baker.SPAWN_MAXIMUM_PROJECTION and
                       fits(team, slot, node + [pose[3]])), None)
        if chosen is None:
            raise ValueError('%s team %d slot %d: no verified replacement' %
                             (graph['map'], team, slot))
        formations[str(team)][slot] = chosen
        changes.append({'team': str(team), 'slot': slot, 'before': pose,
                        'after': chosen})
    failures = set(baker.spawn_clearance_failures(
        formations, current, envelope, navgrid))
    if not failures <= before['failures']:
        raise ValueError('%s: new spawn failures %r' %
                         (graph['map'], sorted(failures - before['failures'])))
    if not all(connected(team, pose_of(team, slot))
               for team, slot in before['reachable']):
        raise ValueError('%s: a spawn slot lost its anchor' % graph['map'])
    return changes, {
        'slots_checked': len(slots),
        'vehicle_envelope': envelope,
        # Outside this pass: already failing before it, and left as they are.
        'preexisting_clearance_failures': [list(failure)
                                           for failure in sorted(failures)],
        'preexisting_unreachable_slots': [
            [str(team), slot] for team, slot in slots
            if (team, slot) not in before['reachable']],
    }


def local_segment_clear(terrain, field, start, end):
    """The link test of the local meshes."""
    return baker._resolution_segment_clear(terrain, field, start, end,
                                           navgrid, navgrid._segment_clear)


def remeasure_graph(graph, fields, local_fields, catalog_sha256):
    """Re-measure ``graph`` in place; return its receipts and diagnostics.

    ``fields`` is law_fields() for the main lattice and ``local_fields`` is
    law_fields() over the local meshes' rectangles.
    """
    floor = float(graph['bake']['obstacle_floor_height'])
    before = spawn_state(graph, fields.recorded, RecordedLaw(floor))
    reach = base_reach(graph)
    links = list(graph['links'])
    directions = [tuple(direction) for direction in graph['directions']]
    measured = [remeasure_layer(graph, directions, fields,
                                navgrid._segment_clear, True)]
    for patch in graph.get('local_meshes', ()):
        measured.append(remeasure_layer(patch, directions, local_fields,
                                        local_segment_clear, False))
    layers = [layer for layer, unused_kept in measured]
    pocket = prune_new_pockets(graph, reach)
    layers[0]['removed_node_indices'] = sorted(
        set(layers[0]['removed_node_indices']) | pocket)
    layers[0]['removed_nodes'] = len(layers[0]['removed_node_indices'])
    layers[0]['pocket_nodes'] = len(pocket)
    layers[0]['removed_directed_links'] = sum(
        bin(old).count('1') - bin(new).count('1')
        for old, new in zip(links, graph['links']))
    changes, spawn_receipt = recheck_spawns(graph, before, fields)
    previous = graph['bake'].get(RECEIPT) or {}
    if previous:
        # A rerun adds its removals to the earlier receipt.
        if len(previous['layers']) != len(layers):
            raise ValueError('%s: the graph layer layout changed' % graph['map'])
        for layer, earlier in zip(layers, previous['layers']):
            layer['removed_node_indices'] = sorted(
                set(layer['removed_node_indices']) |
                set(earlier['removed_node_indices']))
            layer['removed_nodes'] = len(layer['removed_node_indices'])
            layer['removed_directed_links'] += earlier['removed_directed_links']
            if 'pocket_nodes' in earlier:
                layer['pocket_nodes'] += earlier['pocket_nodes']
    # The graph's own summary must describe the re-measured graph.
    graph['validation'].update(
        navgrid.validate_graph(graph, {'bases': graph['bases']}))
    graph['bake']['navigation_collision_policy'] = (
        baker.NAVIGATION_COLLISION_POLICY)
    graph['bake']['obstacle_floor_height'] = navgrid.OBSTACLE_FLOOR_HEIGHT
    graph['bake'][RECEIPT] = {
        'policy': baker.NAVIGATION_COLLISION_POLICY,
        'recorded_obstacle_floor_height': previous.get(
            'recorded_obstacle_floor_height', floor),
        'destructible_catalog_sha256': catalog_sha256,
        'impassable_wreck_instances':
            fields.current.impassable_wreck_instance_count,
        'layers': layers,
    }
    earlier = graph['validation'].get(SPAWN_RECEIPT)
    spawn_receipt['changes'] = (earlier['changes'] if earlier else []) + changes
    graph['validation'][SPAWN_RECEIPT] = spawn_receipt
    return layers, changes, [kept for unused_layer, kept in measured]


def serialise(graph):
    """The shipped graphs use exactly this serialisation."""
    return (json.dumps(graph, separators=(',', ':')) + '\n').encode()


def intersect_seasons(graphs):
    """Apply the local meshes' seasonal law to the re-measured seasons.

    build_local_navigation_meshes publishes a local node or link of the
    Himmelsdorf seasons only where both prove it. What one season's re-measure
    removes goes from the other too, and that graph's receipt records it.
    Return the local nodes each graph lost this way.
    """
    before = [[(list(patch['heights_mm']), list(patch['links']))
               for patch in graph['local_meshes']] for graph in graphs]
    local_meshes.intersect_seasons(graphs)
    lost = []
    for graph, patches in zip(graphs, before):
        receipt = graph['bake'][RECEIPT]['layers'][1:]
        count = 0
        for layer, patch, (heights, links) in zip(
                receipt, graph['local_meshes'], patches):
            gone = set(index for index, (old, new) in enumerate(
                zip(heights, patch['heights_mm']))
                if old is not None and new is None)
            count += len(gone)
            layer['removed_node_indices'] = sorted(
                set(layer['removed_node_indices']) | gone)
            layer['removed_nodes'] = len(layer['removed_node_indices'])
            layer['removed_directed_links'] += sum(
                bin(old).count('1') - bin(new).count('1')
                for old, new in zip(links, patch['links']))
        lost.append(count)
    return lost


def remeasure_map(client, source, row):
    """Re-measure one graph of ``source``; return its file, bytes and summary."""
    started = time.time()
    name = row['map']
    catalog = (ROOT / 'destructibles' / (name + '.json')).read_bytes()
    graph = json.loads((source / row['file']).read_bytes())
    floor = float(graph['bake']['obstacle_floor_height'])
    fields = law_fields(client, name, floor)
    patches = graph.get('local_meshes', ())
    local_fields = (law_fields(client, name, floor, tuple(
        patch_region(patch) for patch in patches)) if patches else None)
    layers, changes, kept = remeasure_graph(
        graph, fields, local_fields, hashlib.sha256(catalog).hexdigest())
    navigation_graph_schema.validate_graph(graph, name)
    spawn = graph['validation'][SPAWN_RECEIPT]
    return row['file'], serialise(graph), {
        'map': name,
        'impassable_wreck_instances':
            fields.current.impassable_wreck_instance_count,
        'layers': [[layer['removed_nodes'], layer['removed_directed_links']]
                   for layer in layers],
        'pocket_nodes': layers[0]['pocket_nodes'],
        # Blocked under both laws, by no impassable wreck: outside this pass.
        'kept': kept,
        'spawn_changes': changes,
        'preexisting_spawn_failures': spawn['preexisting_clearance_failures'],
        'preexisting_unreachable_slots': spawn['preexisting_unreachable_slots'],
        'validation': dict((key, graph['validation'][key]) for key in (
            'components', 'largest_component', 'largest_fraction',
            'base_offsets', 'base_path_metres')),
        'seconds': round(time.time() - started, 1),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', required=True,
                        help='exact #1513 client root; only read')
    parser.add_argument('--output', required=True, type=Path,
                        help='staging directory for the graphs and manifest')
    parser.add_argument('--source', type=Path, default=ROOT / 'navgraphs',
                        help='graphs and manifest to re-measure; default '
                             'navgraphs/')
    parser.add_argument('--map', action='append',
                        help='limit the run to this map; repeatable')
    parser.add_argument('--jobs', type=int, default=1,
                        help='maps measured at once')
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error('--jobs must be positive')
    manifest = json.loads((args.source / 'manifest.json').read_bytes())
    rows = [row for row in manifest['maps']
            if not args.map or row['map'] in args.map]
    seasons = [row['map'] for row in rows if row['map'] in local_meshes.MAPS]
    if seasons and len(seasons) != len(local_meshes.MAPS):
        parser.error('the Himmelsdorf seasons share their local meshes; '
                     're-measure both together')
    args.output.mkdir(parents=True, exist_ok=True)
    digests, held = {}, {}

    def write(name, data, summary):
        (args.output / name).write_bytes(data)
        digests[name] = hashlib.sha256(data).hexdigest()
        print(json.dumps(summary, sort_keys=True), flush=True)

    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(remeasure_map, args.client, args.source, row)
                   for row in rows]
        for future in futures:
            name, data, summary = future.result()
            if summary['map'] in local_meshes.MAPS:
                held[summary['map']] = (name, data, summary)
            else:
                write(name, data, summary)
    if held:
        order = [held[season] for season in local_meshes.MAPS]
        graphs = [json.loads(data) for unused_name, data, unused in order]
        lost = intersect_seasons(graphs)
        for (name, unused_data, summary), graph, count in zip(order, graphs,
                                                              lost):
            navigation_graph_schema.validate_graph(graph, summary['map'])
            summary['layers'] = [
                [layer['removed_nodes'], layer['removed_directed_links']]
                for layer in graph['bake'][RECEIPT]['layers']]
            summary['seasonal_intersection_nodes'] = count
            write(name, serialise(graph), summary)
    for row in manifest['maps']:
        if row['file'] in digests:
            row['sha256'] = digests[row['file']]
    (args.output / 'manifest.json').write_bytes(
        (json.dumps(manifest, indent=2) + '\n').encode())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
