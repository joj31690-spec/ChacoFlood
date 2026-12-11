"""Run with docker compose exec -T master python -B - < this file."""
import csv
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from backend.deployment import check_allocation, launch_flags


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


assert shutil.disk_usage('/tmp').free > 2**31 + 32*2**20
cases = {
    'C': (None, .1, 0, .25, .25, 0),
    'D': ('2 2 1 2 0 3 2\n2 2 2 10\n4 1 1 10\n0 1 1\n0 2 90 1\n1 4 90 1\n', .1, 0, .25, .125, 0),
    'E': ('1 1 0 1 0 3 2\n2 0 0 10\n0 4 90 0\n', .1, 0, .25, .05, 0),
    'F': ('4 4 0 4 0 3 2\n0 1 1 10\n1 1 1 10\n2 1 1 10\n3 1 1 10\n0 0 100 1\n1 1 100 1\n2 2 50 1\n3 3 50 1\n', .001, 360, 1, 0, .2),
    'drain': (None,.01,0,.25,0,.25),
}
results = {}
with TemporaryDirectory(prefix='chaco-deploy-control-') as tmp:
    p = Path(tmp)
    (p/'mask').write_bytes(bytes([0,1,0,0,1,1]))
    (p/'collector').write_text('CHACO-STORMWATER-1\n4 .8 6\n6 8 0\n6 8 0\n7 .1 0\n8 8 0\n9 8 0\n9 8 .002\n')
    (p/'drain').write_text('CHACO-DRAIN-1\n1 internal 4 2\n0\n2\n')
    for case,(net,initial,rain,dt,surface,infra) in cases.items():
        flags = ['--sources','--vectors','--temporal','--transit']
        if net:
            (p/'net').write_text('CHACO-URBAN-1 '+net)
            flags += ['--urban-network',str(p/'net'),'--urban-no-faces']
        if case=='F': flags += ['--mask',str(p/'mask'),'--stormwater',str(p/'collector')]
        if case=='drain': flags += ['--drainage',str(p/'drain')]
        z = [[np.nan,np.nan],[2.,np.nan],[1.,np.nan]] if case=='C' else np.ones((3,2))
        np.array(z,dtype='<f4').tofile(p/'z')
        results[case] = {}
        modes = [('sequential','simulate',1,1),('mpi','simulate-mpi',3,1)]
        if case in ('C','F'):
            modes += [('openmp','simulate-omp',1,2),('hybrid','simulate-mpi',2,2)]
        for mode,engine,count,threads in modes:
            launcher, hosts = [], ['master']
            if count>1:
                placement,_ = check_allocation(count,threads)
                hosts = [host for host,slots in placement for _ in range(slots)]
                launcher = ['mpirun',*launch_flags(placement),'-np',str(count),'--nooversubscribe','--bind-to','none']
            out = p/f'{case}-{mode}'
            blocks = ['1,2'] if case=='F' and mode=='hybrid' else []
            argv = [Path('/opt/chaco/engine/build')/engine,p/'z',out,3,2,30,rain,.25 if rain else 0,.25,0,initial,1,dt,0,'closed',threads,*blocks,*flags]
            subprocess.run(list(map(str,launcher+argv)),timeout=45,check=True,stdout=subprocess.DEVNULL)
            ranks = read(out/'ranks.csv')
            assert [r['host'] for r in ranks]==hosts and all(int(r['threads'])==threads and int(r['steps'])==1 for r in ranks)
            cross = sum(float(r['crossing_m3']) for r in ranks)
            remote = sum(float(r['infrastructure_crossing_m3']) for r in ranks)
            expected = (.1025+.025)*(.2/.23) if case=='F' and mode=='hybrid' else infra
            np.testing.assert_allclose([cross,remote],[surface,expected] if count>1 else [0,0],rtol=0,atol=1e-14)
            frames, sources = read(out/'frames.csv'), read(out/'sources.csv')
            err = max(abs(float(r['residual_m3'])) for r in frames+sources)
            assert err<1e-11
            ref = p/f'{case}-sequential'
            arrays = [f for f in out.iterdir() if f.suffix in ('.f32','.f64')]
            for f in arrays:
                dtype = '<f4' if f.suffix=='.f32' else '<f8'
                np.testing.assert_allclose(np.fromfile(f,dtype),np.fromfile(ref/f.name,dtype),rtol=1e-12,atol=1e-12)
            collector = json.loads((out/'stormwater.json').read_text()) if case=='F' else None
            if collector:
                np.testing.assert_allclose([collector['captured_m3'],collector['deposited_m3']],[.2,.2],rtol=0,atol=1e-14)
                assert collector['receiver_rank']==count-1
                assert max(map(abs,collector['transfer_residual_by_source_m3']))<1e-14
            results[case][mode] = dict(ranks=ranks,timing=read(out/'timing.csv')[0],placement=read(out/'placement.csv'),
                crossing_m3=cross, infrastructure_crossing_m3=remote, max_residual_m3=err,
                compared_fields=len(arrays), collector=collector)
print(json.dumps(results,indent=2))
