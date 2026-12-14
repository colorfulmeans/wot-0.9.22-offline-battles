"""Audit all refreshed water layers and compare complete shipping C++ searches."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_navigation_resolution import write_native_input


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--native-executable',type=Path)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    results=[]
    for path in sorted(Path('navgraphs').glob('*.json')):
        new=json.loads(path.read_bytes())
        if 'heights_mm' not in new:continue
        old=json.loads(subprocess.check_output(['git','show',args.baseline_ref+':'+path.as_posix()]))
        for key in ('spawn_anchors','bases','objective_bases','bounds',
                    'cell_size','origin','width','height'):
            assert old.get(key)==new.get(key),(path.stem,key)
        # tools/remeasure_navigation_obstacles_0922.py later moved the spawn
        # slots it records. Its receipt opens with the railway pass's moves,
        # which the baseline already holds.
        formations=json.loads(json.dumps(old['spawn_formations']))
        changes=new['validation']['spawn_obstacle_revalidation']['changes']
        earlier=old['validation'].get('spawn_railway_revalidation',{}).get('changes',[])
        assert changes[:len(earlier)]==earlier,(path.stem,'spawn receipt')
        for change in changes[len(earlier):]:
            slots=formations[change['team']]
            assert slots[change['slot']]==change['before'],(path.stem,'spawn receipt')
            slots[change['slot']]=change['after']
        assert formations==new['spawn_formations'],(path.stem,'spawn_formations')
        assert new['bake']['water_depth_limit']==new['bake']['shallow_water_threshold']==1.2
        receipts=new['bake']['water_policy_rebake']
        before_layers=[old]+old.get('local_meshes',[])
        after_layers=[new]+new.get('local_meshes',[])
        assert len(before_layers)<=len(after_layers)
        # Later screenshot-local meshes do not replace a water-rebaked layer.
        # Keep every original receipt comparison, then validate the additive
        # layers separately using their exact-client measurement contract.
        extra=after_layers[len(before_layers):]
        if extra:
            meta=new['bake']['local_meshes']
            assert meta['base_geometry_unchanged'] is True
            assert meta['water_depth_limit']==1.2
            assert meta['source']=='exact_0922_client_compiled_geometry'
            assert meta['collision_edge_sample_metres']==.25
            assert meta['measured_local_cells']==sum(len(p['heights_mm']) for p in new['local_meshes'])
            from gui.mods.offline_lan_0922.navigation_graph_schema import validate_graph
            validate_graph(new,path.stem)
        remeasured=new['bake']['obstacle_remeasure']['layers']
        for before,after,receipt,remeasure in zip(before_layers,after_layers,
                [receipts['base']]+receipts['local_layers'],remeasured):
            assert receipt['cells_measured']==len(after['heights_mm'])
            # tools/remeasure_navigation_obstacles_0922.py later removed the
            # nodes it lists and cut links. It added neither and changed no
            # other height and no hazard.
            removed=set(remeasure['removed_node_indices'])
            assert all(after['heights_mm'][i] is None and not after['links'][i] for i in removed)
            assert all(h is None or i in removed or h==after['heights_mm'][i]
                       for i,h in enumerate(before['heights_mm']))
            changed=[i for i in range(len(after['heights_mm'])) if any(
                before[k][i]!=after[k][i] for k in ('heights_mm','links','hazards'))]
            recorded=set(receipt['changed_indices'])

            def later(i):
                # tools/rebake_local_mesh_hazards.py later added water or edge
                # bits on local samples with neither a height nor a hazard bit.
                if (after is not new and before['heights_mm'][i] is None and
                        after['heights_mm'][i] is None and before['links'][i]==after['links'][i] and
                        not before['hazards'][i] and after['hazards'][i] in (1,2)):
                    return True
                # The re-measure removed the node or only cut its links.
                return (before['hazards'][i]==after['hazards'][i] and
                        not after['links'][i]&~before['links'][i] and
                        (i in removed or before['heights_mm'][i]==after['heights_mm'][i]))
            # Every other change is in the water receipt. The water rebake
            # only added heights and links, so a recorded node matches the
            # baseline again where the re-measure cut every link it added.
            unexplained=[i for i in changed if i not in recorded and not later(i)]
            assert not unexplained,(path.stem,'incomplete change receipt',unexplained[:8])
        cases=set()
        # Check every segment of the built-in Default rows, class rows included.
        from gui.mods.offline_lan_0922 import bot_tactics
        for route in bot_tactics.default_map(path.stem).get('default_routes',()):
            if not route.get('disabled'):
                cases.update((tuple(a[:2]),tuple(b[:2])) for a,b in zip(route['points'],route['points'][1:]))
        cases=sorted(cases)
        result=dict(map=path.stem,cases=len(cases),native_gameplay_tested=False)
        if args.native_executable:
            for name,graph in (('before',old),('after',new)):
                filename=args.output/(path.stem+'-'+name+'.txt')
                write_native_input(filename,graph,cases)
                proof=json.loads(subprocess.check_output([str(args.native_executable.resolve()),str(filename.resolve()),'--complete']))
                if proof['partial_or_empty']:
                    raise AssertionError((path.stem,name,proof['incomplete_cases']))
                result[name]=proof
        results.append(result)
        print(path.stem,len(cases),'Default route segments verified',flush=True)
    assert len(results)==41
    (args.output/'report.json').write_text(json.dumps(results,indent=2)+'\n')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
