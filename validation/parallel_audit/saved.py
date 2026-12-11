"""Read-only inventory and streamed numerical differences for the six saved runs."""
import csv
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.performance import allocation_problem, compare, identity, relative


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def tables(path):
    with path.open() as f:
        return [{k: float(v) for k, v in r.items()} for r in csv.DictReader(f)]


def diff(a, b):
    groups = {}
    files = {p.name for p in a.iterdir() if p.suffix in ('.f32', '.f64')}
    others = {p.name for p in b.iterdir() if p.suffix in ('.f32', '.f64')}
    for name in sorted(files & others):
        dtype = '<f8' if name.endswith('.f64') else '<f4'
        x, y = [np.memmap(p / name, mode='r', dtype=dtype) for p in (a, b)]
        assert x.shape == y.shape, name
        key = name.rsplit('.', 1)[0]
        if key.endswith(tuple('-'+str(i) for i in range(100))):
            key = key.rsplit('-', 1)[0] + '-frames'
        g = groups.setdefault(key, dict(files=0, different=0, mask_mismatch=0, abs_max=0., rel_max_above_1e_6=0., abs_sum=0., signed_sum=0.))
        g['files'] += 1
        for i in range(0, x.size, 100000):
            u, v = x[i:i+100000], y[i:i+100000]
            if np.array_equal(u.view('u1'),v.view('u1')):
                continue
            valid = np.isfinite(u) & np.isfinite(v)
            g['mask_mismatch'] += int(np.count_nonzero(~valid & ~(np.isnan(u) & np.isnan(v))))
            u, v = u[valid].astype('f8'), v[valid].astype('f8')
            d = v-u
            s = np.abs(u)>1e-6
            g['different'] += int(np.count_nonzero(d))
            g['abs_max'] = max(g['abs_max'], float(np.abs(d).max(initial=0)))
            g['rel_max_above_1e_6'] = max(g['rel_max_above_1e_6'], float(np.max(np.abs(d[s]/u[s]), initial=0)))
            g['abs_sum'] += float(np.abs(d).sum())
            g['signed_sum'] += float(d.sum())
    return dict(groups=groups, missing=sorted(files-others), extra=sorted(others-files))


def main():
    runs = {}
    for prefix in ('d627b6','099286','8cdd44','0021a7','81e55c','5f0c3b'):
        p, = (ROOT/'results/simulations').glob(prefix+'*')
        r = json.loads((p/'result.json').read_text())
        s = json.loads((p/'status.json').read_text())
        f = r['frames']
        sources = tables(p/'output/sources.csv')
        runs[prefix] = dict(id=p.name, created_at=s['created_at'], application_s=s['application_s'],
            scenario=r['scenario'], grid=r['grid'], performance=r['performance'], ranks=r['ranks'],
            urban={k:v for k,v in r.get('urban',{}).items() if k!='frames'}, simultaneous=r['simultaneous'],
            last={k:v for k,v in f[-1].items() if k!='aoi'}, max_mass_error=max(abs(j['residual_m3']) for j in f),
            max_mass_rel=max(abs(j['residual_m3'])/max(1,j['rain_m3']+j['initial_m3']) for j in f),
            max_source_error=[max(abs(j['residual_m3']) for j in sources if j['source']==i) for i in range(4)],
            final_sources=[j for j in sources if j['frame']==len(f)-1],
            work_hash_matches=r['performance']['scenario_hash']==identity(r['performance']['work']),
            output_inputs={n:sha(p/'output'/n) for n in ('terrain.f32','regions.u8')})
    comps = {}
    for ref,tgt in [('d627b6','099286'),('d627b6','8cdd44'),('0021a7','81e55c'),('0021a7','5f0c3b'),('81e55c','5f0c3b')]:
        a,b = runs[ref],runs[tgt]
        args = [a['performance'],b['performance']]
        problems = [allocation_problem(r['performance'],r['scenario'],r['ranks']) for r in (a,b)]
        paths = [ROOT/'results/simulations'/r['id']/'output' for r in (a,b)]
        comps[ref+'-'+tgt] = {metric:compare(*args,metric,base_problem=problems[0],target_problem=problems[1]) for metric in ('kernel_s','engine_s')} if a['scenario']['mode']=='sequential' else {}
        comps[ref+'-'+tgt]['fields'] = diff(*paths)
        comps[ref+'-'+tgt]['source_storage_delta_m3'] = [y['stored_m3']-x['stored_m3'] for x,y in zip(a['final_sources'],b['final_sources'],strict=True)]
    r = runs['8cdd44']; p = ROOT/'results/simulations'/r['id']/'output'
    shape = (r['grid']['rows'],r['grid']['cols'])
    z = np.memmap(p/'terrain.f32',mode='r',dtype='<f4',shape=shape)
    labels = np.memmap(p/'regions.u8',mode='r',dtype='u1',shape=shape)
    rain_rows = np.where(np.any((labels==1)&np.isfinite(z),axis=1))[0]
    cuts = [int(k['start_row']) for k in r['ranks'][1:]]
    boundary = dict(cuts=cuts, rain_rows=[int(rain_rows[0]),int(rain_rows[-1])], snapshots=[])
    frames = tables(p/'frames.csv')
    for i,row in enumerate(frames):
        h = np.memmap(p/(f'depth-{i}.f32' if i<len(frames)-1 else 'final.f64'),mode='r',dtype='<f4' if i<len(frames)-1 else '<f8',shape=shape)
        boundary['snapshots'].append(dict(t=row['time_s'], crossing_m3=row['mpi_crossing_m3'], wet_border_cells=[[int(np.count_nonzero(h[x]>0)) for x in (c-1,c)] for c in cuts]))
    axes = [relative(1,2,2),relative(3,1,2),relative(1,0,2),relative(float('nan'),1,2)]
    assert axes == [dict(speedup=.5,efficiency_pct=25.,reduction_pct=-100.),dict(speedup=3.,efficiency_pct=150.,reduction_pct=100*(1-1/3)),None,None]
    print(json.dumps(dict(runs=runs,comparisons=comps,boundaries=boundary,formula_probes=axes),indent=2,allow_nan=False))


if __name__ == '__main__':
    main()
