"""Give three chokepoints the exact local-mesh test the 1 m raster misjudges.

The main lattice tests a node or link with the 1 m height raster of the
obstacle field: a raster cell any part of which lies within the hull's half
width counts as collision. After tools/remeasure_navigation_obstacles_0922.py
this cut three passages that the exact #1513 geometry leaves open:

* 59_asia_great_wall: node (80, -10) carries the only way into a dead end of
  about 48 x 28 m to its north-west, which the re-measure then pruned;
* 19_monastery: node (18, -386), the first base and the first waypoint of
  team 1's Default routes, so route admission rejected those routes;
* 29_el_hallouf: the links through (-378, -202) on the north_ridge route.

As on Stalingrad and Siegfried, a two metre local mesh over each place tests
every sample and link against the triangles clipped into the hull disk
(build_local_navigation_meshes.bake_patch). The main lattice, its hazards and
every gameplay field stay as they are. Unsupported samples get the main
baker's water and cliff-edge bits (rebake_local_mesh_hazards). The meshes are
measured under the current obstacle law, so the obstacle re-measure has
nothing to remove from them: its receipt gains one empty layer per mesh,
which lets the re-measure run again on these graphs.

Each graph is published only if every reviewed passage completes in both
directions without a remote detour, every reviewed anchor has its own
supported sample, and route admission accepts every Default route of the map.

The client is only read. The graphs and the updated manifest are written to a
staging directory; diff them before they replace navgraphs/, then run
tools/build_bot_editor_maps.py:

    python tools/build_chokepoint_local_meshes.py --client CLIENT --output STAGING
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'src/res/scripts/client')]
import build_local_navigation_meshes as meshes  # noqa: E402
from rebake_local_mesh_hazards import patch_region, rebake_graph  # noqa: E402
from remeasure_navigation_obstacles_0922 import RECEIPT, serialise  # noqa: E402

CELL_SIZE = 2.
# Per map: the mesh rectangles (sample centres, on the main lattice phase),
# passages that must complete both ways, and authored points that must keep
# their own supported sample.
CHOKEPOINTS = {
    '59_asia_great_wall': dict(
        regions=((28, -22, 96, 30),),
        passages=(((56., 6.), (88., -26.)), ((76., -2.), (84., -18.))),
        anchors=()),
    '19_monastery': dict(
        regions=((-6, -410, 42, -362),),
        passages=(((18., -386.), (20.7959, -327.0997)),),
        anchors=((18., -386.),)),
    '29_el_hallouf': dict(
        regions=((-402, -226, -354, -178),),
        passages=(((-386., -194.), (-370., -210.)),
                  ((-382., -198.), (-374., -206.))),
        anchors=()),
}
# Fields a local mesh must leave as they are.
MAIN_FIELDS = ('origin', 'width', 'height', 'cell_size', 'heights_mm', 'links',
               'hazards', 'bases', 'spawn_formations', 'spawn_anchors',
               'objective_bases', 'objective_base_radii', 'validation')


def _grid(graph):
    from gui.mods.offline_lan_0922 import prebaked_navigation
    from gui.mods.offline_lan_0922.ai.navigation import TerrainGrid
    return TerrainGrid(lambda *unused: None,
                       baked_graph=prebaked_navigation.with_shore_hazards(graph))


def prove_passages(graph, passages):
    """Plan every passage both ways; return the rows, or raise."""
    grid = _grid(graph)
    rows = []
    for number, (first, last) in enumerate(passages):
        for start, end in ((first, last), (last, first)):
            path = grid.plan((start[0], 0., start[1]), (end[0], 0., end[1]),
                             max_expansions=len(grid._baked_heights) + 1)
            target = grid._nearest_baked_cell(
                grid.cell_for((end[0], 0., end[1])), 3)
            reached = None if target is None else grid.point_for(
                target, grid._baked_cell_height(target))
            if (not path or reached is None or
                    math.hypot(path[-1][0] - reached[0],
                               path[-1][2] - reached[2]) > 4.):
                raise ValueError('%s passage %d has no complete path' %
                                 (graph['map'], number + 1))
            length = sum(math.hypot(b[0] - a[0], b[2] - a[2])
                         for a, b in zip(path, path[1:]))
            if length > math.dist(start, end) * 1.8 + 12.:
                raise ValueError('%s passage %d still detours: %.1f m' %
                                 (graph['map'], number + 1, length))
            rows.append(dict(passage=number + 1, start=list(start),
                             end=list(end), length=round(length, 4)))
    return rows


def prove_anchors(graph, anchors):
    """Each anchor must be a supported local sample at exactly its point."""
    grid = _grid(graph)
    for x, z in anchors:
        cell = grid._local_meshes.cell((x, 0., z))
        index = None if cell is None else grid._baked_index(cell)
        point = None if cell is None else grid.point_for(cell, 0.)
        if (index is None or grid._baked_hazards[index] or
                (point[0], point[2]) != (x, z)):
            raise ValueError('%s anchor %r has no supported sample' %
                             (graph['map'], (x, z)))


def prove_admission(graph):
    """Route admission must accept every Default route of the map."""
    from gui.mods.offline_lan_0922 import bot_tactics, bot_tactics_runtime
    from gui.mods.offline_lan_0922 import prebaked_navigation
    unused, outcomes = bot_tactics_runtime.default_routes(
        bot_tactics.default_profile(), graph['map'],
        prebaked_navigation.with_shore_hazards(graph))
    rejected = sorted(key for key, value in outcomes.items()
                      if value != 'baked_route_connected')
    if rejected:
        raise ValueError('%s: route admission still rejects %r' %
                         (graph['map'], rejected))
    return len(outcomes)


def build(client, name, graph):
    """Add the map's meshes to ``graph`` in place; return its summary."""
    from gui.mods.offline_lan_0922 import navigation_graph_schema
    entry = CHOKEPOINTS[name]
    if graph.get('local_meshes') or 'local_meshes' in graph['bake']:
        raise ValueError('%s: expected the coarse re-measured graph' % name)
    receipt = graph['bake'][RECEIPT]
    if len(receipt['layers']) != 1:
        raise ValueError('%s: the re-measure receipt is not the main '
                         'lattice alone' % name)
    original = json.loads(serialise(graph))
    meshes.EXTRA_REGIONS = entry['regions']
    terrain, obstacles, navgrid = meshes.geometry(client, name)
    patches = [meshes.bake_patch(region, terrain, obstacles, navgrid,
                                 cell_size=CELL_SIZE)
               for region in entry['regions']]
    if [patch_region(patch) for patch in patches] != list(entry['regions']):
        raise ValueError('%s: a region is not a whole number of cells' % name)
    graph['local_meshes'] = patches
    hazards = rebake_graph(name, graph, client)
    for unused in patches:
        receipt['layers'].append({'removed_nodes': 0,
                                  'removed_node_indices': [],
                                  'removed_directed_links': 0})
    graph['bake']['local_meshes'] = dict(
        regions=[list(region) for region in entry['regions']],
        base_cell_size=float(graph['cell_size']), local_cell_size=CELL_SIZE,
        base_geometry_unchanged=True,
        node_half_width=navgrid.VEHICLE_HALF_WIDTH,
        collision_edge_sample_metres=.25,
        water_depth_limit=navgrid.WATER_DEPTH_LIMIT,
        obstacle_floor_height=navgrid.OBSTACLE_FLOOR_HEIGHT,
        measured_local_cells=sum(len(patch['heights_mm'])
                                 for patch in patches),
        source='exact_0922_client_compiled_geometry',
        local_collision_policy=(
            'body_height_clipped_triangles_against_original_2.15m_disk'),
        anchors=[list(point) for point in entry['anchors']],
        passage_validation=prove_passages(graph, entry['passages']))
    prove_anchors(graph, entry['anchors'])
    routes = prove_admission(graph)
    for field in MAIN_FIELDS:
        if graph[field] != original[field]:
            raise ValueError('%s: the local mesh changed %s' % (name, field))
    navigation_graph_schema.validate_graph(graph, name)
    return {
        'map': name,
        'supported_samples': [sum(height is not None
                                  for height in patch['heights_mm'])
                              for patch in patches],
        'samples': [len(patch['heights_mm']) for patch in patches],
        'directed_links': [sum(bin(mask).count('1') for mask in patch['links'])
                           for patch in patches],
        'hazards': dict(hazards),
        'admitted_default_routes': routes,
        'passages': graph['bake']['local_meshes']['passage_validation'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', required=True,
                        help='exact #1513 client root; only read')
    parser.add_argument('--output', required=True, type=Path,
                        help='staging directory for the graphs and manifest')
    parser.add_argument('--source', type=Path, default=ROOT / 'navgraphs',
                        help='graphs and manifest to refine; default '
                             'navgraphs/')
    args = parser.parse_args()
    manifest = json.loads((args.source / 'manifest.json').read_bytes())
    args.output.mkdir(parents=True, exist_ok=True)
    digests = {}
    for row in manifest['maps']:
        if row['map'] not in CHOKEPOINTS:
            continue
        graph = json.loads((args.source / row['file']).read_bytes())
        summary = build(args.client, row['map'], graph)
        data = serialise(graph)
        (args.output / row['file']).write_bytes(data)
        digests[row['file']] = hashlib.sha256(data).hexdigest()
        print(json.dumps(summary, sort_keys=True), flush=True)
    if len(digests) != len(CHOKEPOINTS):
        parser.error('the manifest does not list every chokepoint map')
    for row in manifest['maps']:
        if row['file'] in digests:
            row['sha256'] = digests[row['file']]
    (args.output / 'manifest.json').write_bytes(
        (json.dumps(manifest, indent=2) + '\n').encode())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
