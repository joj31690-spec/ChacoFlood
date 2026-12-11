#!/usr/bin/env python3
"""Analytical and cross-rank checks on the production urban executable."""
import argparse
import csv
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
BUILD=ROOT/'engine/build'


def run(path, name, shape, *, mode='', threads=1, blocks=None, rain=0, rain_s=0,
        time=1, dt=1, save=0, initial=0, boundary='closed', network='net', region='all',
        flags=('--sources','--temporal','--vectors'), k=1):
    cmd=[BUILD/('simulate'+mode),path/'terrain.f32',path/name,*shape,30,rain,rain_s,time,0,initial,k,dt,save,boundary,threads]
    if blocks:
        cmd=[*['mpirun','-np',str(len(blocks)),'--nooversubscribe','--bind-to','none'],*cmd,','.join(map(str,blocks))]
    cmd+=['--urban-network',path/network,'--mask',path/'labels','--region',region,*flags]
    subprocess.run(list(map(str,cmd)),check=True,timeout=180)
    return path/name


def csvrows(path,name):
    with (path/name).open() as f:
        return list(csv.DictReader(f))


def audit(p):
    for name in ('frames.csv','sources.csv'):
        if not (p/name).exists():
            continue
        for f in csvrows(p,name):
            scale=max(1,float(f['rain_m3'])+float(f['initial_m3']))
            assert abs(float(f['residual_m3'])) < 2e-9*scale, f


def equal(p,q):
    for file in p.glob('*.f64'):
        if (q/file.name).exists():
            np.testing.assert_allclose(np.fromfile(file,'<f8'),np.fromfile(q/file.name,'<f8'),rtol=1e-12,atol=1e-12)


def synthetic(path):
    shape=(3,2)
    np.array([[10,9],[8,np.nan],[7,7]],dtype='<f4').tofile(path/'terrain.f32')
    np.array([0,0,1,2,1,2],dtype='u1').tofile(path/'labels')
    (path/'net').write_text('CHACO-URBAN-1 2 3 2 4 0 3 2\n0 9 9 12\n4 7 7 6\n2 8 8 0\n'
                            '0 2 1\n1 2 1\n0 2 100 0\n1 4 880 0\n2 2 150 0\n2 4 10 0\n')
    def case(name, **params):
        p=run(path,name,shape,**params);audit(p);return p
    dry=case('dry'); assert not np.nansum(np.fromfile(dry/'final.f64','<f8'))
    # At the first synchronous step a serranía cell feeds residual terrain,
    # but cannot re-export the received water to the road before the next step.
    rain=case('rain',rain=360,rain_s=1,time=1,region='highlands')
    row=csvrows(rain,'frames.csv')[-1]; assert abs(float(row['rain_m3'])-.18)<1e-12
    assert not np.any(np.fromfile(rain/'road-volume-0.f64','<f8'))
    flow=case('flow',rain=360,rain_s=1,time=10,region='highlands')
    assert np.sum(np.fromfile(flow/'road-source0-0.f64','<f8'))>0
    assert not np.sum(np.fromfile(flow/'road-source1-0.f64','<f8'))
    assert np.fromfile(flow/'residual-area.f64','<f8')[4]==10  # low-area control
    # A fully assigned cell is removed from the active residual graph.
    (path/'zero').write_text((path/'net').read_text().replace('1 4 880 0','1 4 890 0'))
    zero=case('zero-output',network='zero',rain=360,rain_s=1,time=3)
    assert np.fromfile(zero/'residual-area.f64','<f8')[4]<1e-10
    # Local resource budgets are respected: hybrid uses two ranks and two threads.
    for name,mode,threads,blocks in [('omp','-omp',2,None),('mpi','-mpi',1,[1,1,1]),('hybrid','-mpi',2,[1,2])]:
        p=case(name,mode=mode,threads=threads,blocks=blocks,rain=360,rain_s=1,time=10,region='highlands')
        equal(flow,p)
        if blocks:
            assert any(int(r['cross_rank_arcs']) for r in csvrows(p,'ranks.csv'))
    saves=case('saves',rain=360,rain_s=1,time=10,region='highlands',save=3)
    np.testing.assert_array_equal(np.fromfile(flow/'final.f64','<f8'),np.fromfile(saves/'final.f64','<f8'))
    np.testing.assert_array_equal(np.fromfile(flow/'road-depth-0.f64','<f8'),np.fromfile(saves/'road-depth-4.f64','<f8'))
    profile=case('profile',rain=360,rain_s=1,time=10,region='highlands',flags=())
    equal(flow,profile)
    free=case('free',initial=.1,boundary='free',time=3)
    assert float(csvrows(free,'frames.csv')[-1]['boundary_m3'])>0
    # Closed exchange with a lower road and then a higher road. No water may
    # appear twice, and the same contact must support the opposite direction.
    q=path/'analytical'; q.mkdir()
    np.array([1.,1.],'<f4').tofile(q/'terrain.f32')
    np.array([2,2],'u1').tofile(q/'labels')
    for z, name, road_h, to_road, to_terrain in [(0,'down',.2+.0011111111111111111,.1111111111111111,0),
                                               (1,'level',.2,0,0),
                                               (2,'return',.2-.0011111111111111111,0,.1111111111111111)]:
        (q/'net').write_text(f'CHACO-URBAN-1 1 1 0 1 0 2 1\n0 {z} {z} 2\n0 0 100 0\n')
        p=run(q,name,(2,1),initial=.2,dt=.5,time=.5)
        audit(p)
        np.testing.assert_allclose(np.fromfile(p/'road-depth-0.f64','<f8'),[road_h],atol=1e-14,rtol=0)
        row=csvrows(p,'road-frames.csv')[-1]
        np.testing.assert_allclose([float(row['to_road_m3']),float(row['to_terrain_m3'])],[to_road,to_terrain],atol=1e-14,rtol=0)
    print('Production synthetic: partition/rain, initial-dry, indirect inlet, source conservation, zero area, open boundary, profiles, storage cadence and four modes')


def pilot(path):
    """Replay the validated pilot without lateral terrain faces or exterior cells."""
    base=ROOT/'validation/urban_runoff/local'
    rows=(base/'pilot_base.txt').read_text().splitlines()
    n,e=map(int,rows[0].split())
    controls=[x.split() for x in rows[1:n+1]]
    road_count=next(i for i,x in enumerate(controls) if x[0].startswith('residual:'))
    segments=sum(x[3]=='1' for x in controls)
    road,fragments=[],[]
    for line in rows[1+n:]:
        a,b,f,kind=line.split()
        if kind=='road': road.append(f'{a} {b} {f}')
        else: fragments.append(f'{a} {int(b)-road_count} {float(f)*900:.17g} 0')
    terrain=[float(x[2]) for x in controls[road_count:]]
    core=[f'0 {x[2]} {x[2]} {1 if x[3]=="1" else 0}' for x in controls[:road_count]]
    (path/'net').write_text(f'CHACO-URBAN-1 {segments} {road_count} {len(road)} {len(fragments)} 0 {len(terrain)} 1\n'+
                             '\n'.join(core+road+fragments)+'\n')
    np.array(terrain,dtype='<f4').tofile(path/'terrain.f32')
    np.ones(len(terrain),dtype='u1').tofile(path/'labels')
    # The research prototype uses 20% losses. Equivalent effective forcing
    # here verifies hydraulics while the synthetic test verifies gross rain.
    p=run(path,'pilot',(len(terrain),1),rain=24,rain_s=600,time=900,dt=.125,
          flags=('--urban-no-faces','--urban-open-contacts','--temporal','--sources'))
    table=csvrows(base,'run_depths.csv')
    expect=[float(x['final_depth_m']) for x in table if x['case']=='pilot_base_dt_0.125000'][:road_count]
    actual=np.fromfile(p/'road-depth-0.f64','<f8')
    np.testing.assert_allclose(expect,actual,atol=5e-10,rtol=0)
    audit(p)
    print('Pilot 100 segments: max error against validation:',max(abs(actual-expect)))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pilot',action='store_true')
    args=parser.parse_args()
    with TemporaryDirectory(prefix='chaco-urban-') as d:
        synthetic(Path(d))
    if args.pilot:
        with TemporaryDirectory(prefix='chaco-pilot-') as d:
            pilot(Path(d))
