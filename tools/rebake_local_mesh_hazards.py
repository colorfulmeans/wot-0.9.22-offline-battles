"""Write main-baker hazard bits on the unsupported samples of local meshes.

The additive local meshes of five shipped graphs left many samples with no
height and no hazard bit, so a reader could not tell a cliff edge from a wall.
Re-measure every such sample on the exact #1513 client geometry with
navigation_grid.bake_graph, the main baker's cell rules, run on the patch's
own sample lattice: deep water gains HAZARD_WATER and a cliff edge gains
HAZARD_EDGE. A sample with no ground, a sample blocked by an obstacle, and a
sample this geometry supports but the graph does not publish (withheld by the
Himmelsdorf seasonal intersection, an older source grid or the obstacle
re-measure) keeps no height and no hazard bit, which means impassable. Heights,
links, samples that already carry hazard bits and everything outside
local_meshes stay unchanged.

The client is only read. The five graphs and the updated manifest are written
to a staging directory; diff them before they replace navgraphs/:

    python tools/rebake_local_mesh_hazards.py --client CLIENT --output STAGING
"""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'src/res/scripts/client')]
import build_local_navigation_meshes as meshes  # noqa: E402

MAPS = ('04_himmelsdorf', '86_himmelsdorf_winter', '14_siegfried_line',
        '92_stalingrad', '84_winter')


def patch_region(patch):
    """Return the rectangle spanned by the patch's sample centres."""
    left, bottom = patch['origin']
    size = float(patch['cell_size'])
    return (left, bottom, left + (patch['width'] - 1) * size,
            bottom + (patch['height'] - 1) * size)


def rebake_graph(name, graph, client):
    """Write hazard bits into ``graph``'s local meshes and count each class."""
    patches = graph['local_meshes']
    # Test obstacles at every patch sample with the local meshes' clipped-
    # triangle disk rather than the coarse raster. Only the split between
    # blocked and supported samples depends on it; neither gains a bit.
    meshes.EXTRA_REGIONS = tuple(patch_region(patch) for patch in patches)
    terrain, obstacles, navgrid = meshes.geometry(client, name)
    counts = collections.Counter()
    for patch in patches:
        size = float(patch['cell_size'])
        left, bottom = patch['origin']
        # Sampling bounds whose cell centres are exactly the patch samples.
        bounds = (left - size * .5, bottom - size * .5,
                  left + (patch['width'] - .5) * size,
                  bottom + (patch['height'] - .5) * size)
        # Links are not rebaked, so every segment proof is skipped.
        measured = navgrid.bake_graph(name, bounds, (), terrain, obstacles,
                                      cell_size=size,
                                      segment_clear=lambda *unused: False)
        if ([measured['width'], measured['height'], measured['origin']] !=
                [patch['width'], patch['height'], patch['origin']]):
            raise ValueError('%s: the measured lattice is not the patch' % name)
        for index, height in enumerate(patch['heights_mm']):
            x = left + index % patch['width'] * size
            z = bottom + index // patch['width'] * size
            ground = navgrid._ground_height(terrain, obstacles, x, z)
            if height is not None:
                # Evidence must come from the geometry that baked the patch.
                if ground is None or int(round(ground * 1000.0)) != height:
                    raise ValueError('%s: the client does not reproduce the '
                                     'published height at %r' % (name, (x, z)))
                continue
            if patch['hazards'][index]:
                counts['kept_hazard'] += 1
                continue
            bits = measured['hazards'][index]
            if bits:
                patch['hazards'][index] = bits
                counts['water' if bits & navgrid.HAZARD_WATER else 'edge'] += 1
            elif measured['heights_mm'][index] is not None:
                counts['supported_unpublished'] += 1
            else:
                counts['no_ground' if ground is None else 'blocked'] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', required=True,
                        help='exact #1513 client root; only read')
    parser.add_argument('--output', required=True, type=Path,
                        help='staging directory for the graphs and manifest')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((ROOT / 'navgraphs' / 'manifest.json').read_bytes())
    digests = {}
    for name in MAPS:
        graph = json.loads((ROOT / 'navgraphs' / (name + '.json')).read_bytes())
        counts = rebake_graph(name, graph, args.client)
        # The shipped graphs use exactly this serialisation.
        data = (json.dumps(graph, separators=(',', ':')) + '\n').encode()
        (args.output / (name + '.json')).write_bytes(data)
        digests[name + '.json'] = hashlib.sha256(data).hexdigest()
        print(json.dumps(dict(counts, map=name), sort_keys=True), flush=True)
    for row in manifest['maps']:
        if row['file'] in digests:
            row['sha256'] = digests[row['file']]
    (args.output / 'manifest.json').write_bytes(
        (json.dumps(manifest, indent=2) + '\n').encode())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
