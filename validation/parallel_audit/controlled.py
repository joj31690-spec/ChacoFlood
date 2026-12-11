"""Analytical MPI boundary cases, four modes; store measurements, not rasters."""
import csv
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT/'engine/build'
TEMP = Path('/tmp/opencode')
MODES = {'seq': ('simulate',1,1), 'omp': ('simulate-omp',1,2),
         'mpi': ('simulate-mpi',3,1), 'hybrid': ('simulate-mpi',2,2)}


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def space(need=8*2**20):
    assert shutil.disk_usage(TEMP).free >= 2*2**30+need, 'reserva de 2 GiB + presupuesto experimental'


def run(path, out, mode, *, shape=(3,2), dt=.25, total=.25, initial=0., rain=0., save=0, flags=(), split=None, build=BUILD, capture=False):
    exe, ranks, threads = MODES[mode]
    # Reserve room for all exported fields plus temporaries; the audit stays outside the catalog.
    space(max(8*2**20, 128*shape[0]*shape[1]*(1 if not save else 2+int(total/save))))
    cmd = [] if ranks==1 else ['mpirun','--mca','plm','isolated','--nooversubscribe','--bind-to','none','-np',ranks]
    cmd += [build/exe,path/'z',out,*shape,30,rain,total if rain else 0,total,0,initial,1,dt,save,'closed',threads]
    if ranks>1 and split:
        cmd.append(split)
    cmd += [*flags]
    env = {k:v for k,v in os.environ.items() if not k.startswith(('OMP_','GOMP_','KMP_','CHACOFLOOD_BIND_'))}
    subprocess.run(list(map(str,cmd)),env=env,check=True,timeout=40,capture_output=capture,text=capture)
    return out


def matrices(a,b):
    d = {}
    files = lambda p: {x.name for x in p.iterdir() if x.suffix in ('.f32','.f64')}
    assert files(a)==files(b)
    for f in sorted(files(a)):
        dtype = '<f8' if f.endswith('.f64') else '<f4'
        u,v = [np.fromfile(p/f,dtype).astype('f8') for p in (a,b)]
        np.testing.assert_allclose(u,v,atol=1e-12,rtol=1e-12)
        ok = np.isfinite(u)
        d[f] = float(np.max(np.abs(u[ok]-v[ok]),initial=0))
    return d


def study(path):
    results = {}
    opts = ('--vectors','--sources','--temporal','--transit')
    for case in ('A','B','C','D','E','F','F-return','drain','drain-external'):
        (path/'mask').write_bytes(bytes([0,1,0,0,1,1]))
        flags = opts
        dt,total,initial,rain,save = .25,.25,0.,0.,0
        z = [[1.,1.],[1.,1.],[1.,1.]]
        if case=='B':
            z = [[2.,1.],[np.nan,np.nan],[1.,1.]]
            rain=360.; flags += ('--mask',path/'mask','--region','highlands')
        if case=='C':
            z = [[np.nan,np.nan],[2.,np.nan],[1.,np.nan]]; initial=.1
        if case in ('D','E','F','F-return'):
            flags += ('--urban-network',path/'net','--urban-no-faces')
            initial=.001 if case.startswith('F') else .1
            if case=='D':
                net='2 2 1 2 0 3 2\n2 2 2 10\n4 1 1 10\n0 1 1\n0 2 90 1\n1 4 90 1\n'
            elif case=='E':
                net='1 1 0 1 0 3 2\n2 0 0 10\n0 4 90 0\n'
            elif case=='F':
                net='4 4 0 4 0 3 2\n0 1 1 10\n1 1 1 10\n2 1 1 10\n3 1 1 10\n0 0 100 1\n1 1 100 1\n2 2 50 1\n3 3 50 1\n'
                (path/'collector').write_text('CHACO-STORMWATER-1\n4 .8 6\n6 8 0\n6 8 0\n7 .1 0\n8 8 0\n9 8 0\n9 8 .002\n')
                flags += ('--stormwater',path/'collector','--mask',path/'mask'); rain=360.; dt=1.
            else:
                net='1 1 0 1 0 3 2\n2 1 1 10\n0 4 100 0\n'
                (path/'collector').write_text('CHACO-STORMWATER-1\n4 2 1\n6 2 0\n')
                flags += ('--stormwater',path/'collector'); total=.5; save=.25
            (path/'net').write_text('CHACO-URBAN-1 '+net)
        if case.startswith('drain'):
            initial=.01
            mode='external' if case.endswith('external') else 'internal'
            (path/'drain').write_text(f'CHACO-DRAIN-1\n1 {mode} 4 2\n0\n2\n')
            flags += ('--drainage',path/'drain')
        np.array(z,dtype='<f4').tofile(path/'z')
        results[case] = {}
        for mode,(exe,ranks,threads) in MODES.items():
            out = run(path,path/(case+'-'+mode),mode,dt=dt,total=total,initial=initial,rain=rain,save=save,flags=flags,
                      split='1,2' if case=='F' and mode=='hybrid' else None)
            rank = read(out/'ranks.csv'); cross = [float(r['crossing_m3']) for r in rank]
            infrastructure = [float(r['infrastructure_crossing_m3']) for r in rank]
            assert all(0<=float(r['flow_exchange_s'])<=float(r['halo_s'])+1e-9 for r in rank)
            frames = read(out/'frames.csv'); last=frames[-1]
            expect = {'C':.25,'D':.125,'E':.05}.get(case,0.) if ranks>1 else 0.
            assert [int(r['threads']) for r in rank]==[threads]*ranks
            assert np.isclose(sum(cross),expect,atol=1e-14) if case!='F-return' else True
            assert np.isclose(float(last['mpi_crossing_m3']),sum(cross),atol=1e-14)
            if case in ('C','D','E') and ranks>1:
                sender = (2 if case=='E' else 1) if ranks==3 else (1 if case=='E' else 0)
                assert np.isclose(cross[sender],expect,atol=1e-14)
            errors = [abs(float(f['residual_m3'])) for f in frames]
            source = read(out/'sources.csv')
            src_error = [max(abs(float(x['residual_m3'])) for x in source if int(x['source'])==i) for i in range(4)]
            assert max(errors+src_error)<1e-11
            final = np.fromfile(out/'final.f64','<f8')
            info = dict(frames=frames, source_error_m3=src_error, max_mass_abs_m3=max(errors), ranks=rank,
                        placement=read(out/'placement.csv'), timing=read(out/'timing.csv')[0],
                        final_m=[float(v) if np.isfinite(v) else None for v in final])
            if case=='A': assert not final.any()
            if case=='B': assert np.isclose(final[1]*900,.0225)
            if case=='C': np.testing.assert_allclose(final[[2,4]]*900,[89.75,90.25],rtol=0,atol=1e-13)
            if (out/'road-frames.csv').exists():
                road=np.fromfile(out/f'road-volume-{len(frames)-1}.f64','<f8')
                info['road_m3']=road.tolist(); info['road_frames']=read(out/'road-frames.csv')
                if case=='D': np.testing.assert_allclose(road,[8.875,9.125],rtol=0,atol=1e-13)
                if case=='E': np.testing.assert_allclose([road[0],final[4]*810],[9.05,80.95],rtol=0,atol=1e-13)
            if (out/'stormwater.json').exists():
                m=json.loads((out/'stormwater.json').read_text()); info['collector']=m
                assert max(map(abs,m['transfer_residual_by_source_m3']))<1e-14
                assert abs(m['residual_m3'])<1e-14
                if case=='F':
                    before=np.array([.1025,.1025,.05125,.05125]); demand=before.copy(); demand[1]=.025
                    share=.2/demand.sum()
                    np.testing.assert_allclose(road,before-demand*share,rtol=0,atol=1e-14)
                    np.testing.assert_allclose(final[4]*900, .9225+.2,rtol=0,atol=1e-14)
                    np.testing.assert_allclose([x['captured_m3'] for x in m['inlets']],np.r_[demand[0]/2,demand[0]/2,demand[1:],0]*share,rtol=0,atol=1e-14)
                    assert np.isclose(m['captured_m3'],.2)
                    assert m['receiver_rank']==ranks-1
                    wanted = [0.] if ranks==1 else [sum(demand[:2])*share,sum(demand[2:])*share,0.] if ranks==3 else [sum(demand[:2])*share,0.]
                    np.testing.assert_allclose(infrastructure,wanted,atol=1e-14,rtol=0)
                else:
                    assert m['captured_m3']>.1 and road[0]==0
                    if ranks>1:
                        assert sum(cross)>0
                        assert np.isclose(sum(infrastructure),m['captured_m3'],atol=1e-14,rtol=0)
            if (out/'drainage.csv').exists():
                d=read(out/'drainage.csv')[0]; info['drainage']=d
                assert abs(float(d['captured_m3'])-.25)<1e-14
                assert np.isclose(final[4]*900,9+(0 if case=='drain-external' else .25))
                expected_remote = .25 if ranks>1 else 0.
                assert np.isclose(sum(infrastructure),expected_remote if case=='drain' else 0.,atol=1e-14,rtol=0)
            if case not in ('F','F-return','drain','drain-external'):
                assert not any(infrastructure)
            if mode!='seq': info['max_field_diff_vs_seq']=matrices(path/(case+'-seq'),out)
            results[case][mode]=info
    return results


if __name__=='__main__':
    assert len(os.sched_getaffinity(0))>=4
    with TemporaryDirectory(prefix='chaco-audit-cases-',dir=TEMP) as tmp:
        print(json.dumps(study(Path(tmp)),indent=2,allow_nan=False))
