#!/usr/bin/env python3
"""Analytical transfer, partition and production planning checks."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys

import numpy as np
from check_urban import ROOT, run, audit, equal, csvrows

sys.path.insert(0,str(ROOT))
from backend.stormwater import Planner, Settings, shortest, underground, write_contract
from backend.urban import geometry


def hydraulic(p):
    shape=(3,2)
    np.ones(shape,dtype='<f4').tofile(p/'terrain.f32')
    np.array([0,0,1,1,2,2],dtype='u1').tofile(p/'labels')
    (p/'net').write_text('CHACO-URBAN-1 4 4 0 4 0 3 2\n0 1 1 10\n1 1 1 10\n2 1 1 10\n3 1 1 10\n0 0 100 1\n1 1 100 1\n2 2 50 1\n3 3 50 1\n')
    base=('--sources','--temporal','--vectors','--urban-no-faces')
    def case(name, rows=None, q=1, receiver=4, flags=base, **kw):
        if rows:
            f=p/(name+'.txt'); f.write_text(f'CHACO-STORMWATER-1\n{receiver} {q} {len(rows)}\n'+'\n'.join(' '.join(map(str,r)) for r in rows)+'\n')
            flags+=('--stormwater',str(f))
        out=run(p,name,shape,time=.25,dt=1,flags=flags,**kw); audit(out)
        volumes=np.fromfile(out/'road-volume-0.f64','<f8'); assert (volumes>=0).all()
        return out,volumes,json.loads((out/'stormwater.json').read_text()) if rows else None
    baseline,_,_=case('baseline',initial=.001)
    zero,_,z=case('zero',[(6,8,0)],q=0,initial=.001); equal(zero,baseline); assert z['captured_m3']==0
    assert case('dry',[(6,8,0)])[2]['captured_m3']==0
    assert case('threshold',[(6,8,.002)],initial=.001)[2]['captured_m3']==0
    assert case('limited',[(6,.1,.001)],initial=.001)[2]['captured_m3']==.025
    assert case('available',[(6,8,0)],initial=.001)[2]['captured_m3']==.1
    rows=[(6,8,0),(6,8,0),(7,.1,0),(8,8,0),(9,8,0)]
    oracle,v,t=case('oracle',rows,initial=.001,rain=360,rain_s=.25)
    volumes=np.array([.1025,.1025,.05125,.05125]); demands=np.array([.1025,.025,.05125,.05125]); scale=min(1,.25/demands.sum())
    np.testing.assert_allclose(v,volumes-demands*scale,rtol=0,atol=1e-14)
    np.testing.assert_allclose(t['captured_by_source_m3'],[sum(demands[:2])*scale/41,sum(demands[2:])*scale/41,0,sum(demands)*scale*40/41],atol=1e-14,rtol=0)
    np.testing.assert_allclose(t['transfer_residual_by_source_m3'],0,atol=1e-14,rtol=0)
    np.testing.assert_allclose([x['captured_m3'] for x in t['inlets']],np.r_[demands[0]/2,demands[0]/2,demands[1:]]*scale,atol=1e-14,rtol=0)
    assert abs(t['residual_m3'])<1e-14
    for name,mode,threads,blocks in [('omp','-omp',2,None),('mpi','-mpi',1,[1,1,1]),('hybrid','-mpi',2,[1,2])]:
        out,_,m=case(name,rows,initial=.001,rain=360,rain_s=.25,mode=mode,threads=threads,blocks=blocks)
        equal(oracle,out)
        if blocks: assert m['receiver_rank']==len(blocks)-1 and [int(x['road_controls']) for x in csvrows(out,'ranks.csv')]==([2,2,0] if len(blocks)==3 else [2,2])
        np.testing.assert_allclose(t['captured_by_source_m3'],m['captured_by_source_m3'],atol=1e-14,rtol=0)
        np.testing.assert_allclose(m['transfer_residual_by_source_m3'],0,atol=1e-14,rtol=0)
    light,_,_=case('light',rows,initial=.001,rain=360,rain_s=.25,flags=('--sources','--temporal','--urban-no-faces'))
    equal(oracle,light)
    for receiver,inlets in [(6,rows),(4,[(4,1,0)])]:
        try: case(f'invalid-{receiver}',inlets,receiver=receiver)
        except subprocess.CalledProcessError: pass
        else: raise AssertionError('invalid receiver/donor accepted')
    # Road and receptor connected through a contact. At t=.25 the deposited
    # water is in the recipient. At the next step some returns and is recaptured.
    (p/'net').write_text('CHACO-URBAN-1 1 1 0 1 0 3 2\n0 1 1 10\n0 4 100 0\n')
    f=p/'return.txt'; f.write_text('CHACO-STORMWATER-1\n4 2 1\n6 2 0\n')
    out=run(p,'return',shape,initial=.001,time=.5,dt=.25,save=.25,flags=(*base,'--stormwater',str(f)))
    audit(out); m=json.loads((out/'stormwater.json').read_text())
    assert m['captured_m3']>.1 and np.fromfile(out/'road-volume-1.f64','<f8')[0]==0
    print('Analytical and four local modes passed; donor ranks 0/1, receiver rank 2.')


def planning():
    adj={'a':[('b','ab',1)],'b':[('a','ab',1),('c','bc',2)]}
    assert shortest(adj,'a',3)[0]['c']==3 and 'c' not in shortest(adj,'a',2)[0]
    assert 'c' not in shortest(adj,'a',3,blocked='bc')[0]
    grid={'affine':[10,0,0,0,-10,10]}; line=[(1,5),(29,5)]
    z=np.array([[1.,2.,2.]])
    assert underground(grid,z,line,Settings())['buried_compatible']
    assert underground(grid,z-[[0,0,8]],line,Settings())['status']=='incompatible'
    d=ROOT/'results/simulations/0021a7288628486ca860fabb8d9da286'
    if not d.is_dir(): print('Real reference unavailable; skipped'); return
    r=json.loads((d/'result.json').read_text()); digest=r['urban']['geometry']
    p=Planner(d/'output',r,geometry(d.parent/'.urban'/(digest+'.geojson'),digest))
    adj,allowed=p.graph(60); assert len(allowed)==3668
    assert not p.plan(Settings())['proposals']
    options=Settings(explore_review=True)
    a=p.plan(options); b=p.plan(options); assert a==b
    assert a['proposals'] and a['counts']['generated']<=20
    assert all(set(q['edges'])<=allowed and q['receiver']['status']=='review' for q in a['proposals'])
    sample=a['proposals'][0]; ids=[x['id'] for x in sample['captures']]
    manual=p.plan(Settings(receiver=sample['receiver']['id'],captures=ids))
    assert manual['proposals']
    adopted=p.plan(Settings(receiver=sample['receiver']['id'],captures=ids,path_edges=sample['edges']))
    assert adopted['proposals'][0]['edges']==sample['edges']
    rect=p.plan(Settings(explore_review=True,bounds=(-63.705,-22.020,-63.650,-21.989)))
    selected=p.plan(Settings(explore_review=True,streets=list(sample['edges'])))
    print('Real planning:',a['counts'],a['rejected'],'sector:',rect['counts'],'streets:',selected['counts'],'manual:',manual['counts'])


def short_domain(p,result_path):
    """Exercise a real route across three local row partitions with a short event."""
    r=json.loads((result_path/'result.json').read_text()); c=r['stormwater']; g=r['grid']
    (p/'terrain.f32').symlink_to(result_path/'output/terrain.f32')
    (p/'labels').symlink_to(result_path/'output/regions.u8')
    net=result_path.parent/'.urban'/(c['network']+'.txt')
    (p/'net').symlink_to(net)
    write_contract(p/'collector',c)
    shape=(g['rows'],g['cols']); entries=net.read_text().splitlines()
    donor_rows=sorted({int(entries[x['gid']-c['grid_cells']+1].split()[0])//shape[1] for x in c['captures']})
    receiver_row=c['receiver']['cell']//shape[1]
    assert donor_rows[0]<receiver_row<donor_rows[-1], 'Choose a route with donor rows on both sides of the receptor.'
    # Choose cuts between distinct anchor rows, leaving the recipient alone on a rank
    # for this contract, while avoiding an unnecessarily small partition if possible.
    cuts=[receiver_row,(receiver_row+donor_rows[-1]+1)//2]
    blocks=[cuts[0],cuts[1]-cuts[0],shape[0]-cuts[1]]
    def case(name,mode,threads,b):
        out=run(p,name,shape,mode=mode,threads=threads,blocks=b,time=1.25,initial=.015,rain=60,rain_s=.9,
                dt=15,flags=('--sources','--temporal','--stormwater',str(p/'collector')))
        audit(out); m=json.loads((out/'stormwater.json').read_text()); assert m['captured_m3']>0
        assert abs(m['residual_m3'])<1e-12 and max(map(abs,m['transfer_residual_by_source_m3']))<1e-12
        if b: assert m['receiver_rank']==1
        return out,m
    seq,a=case('seq','',1,None)
    for name,mode,threads,b in [('omp','-omp',2,None),('mpi','-mpi',1,blocks),('hybrid','-mpi',2,blocks)]:
        out,m=case(name,mode,threads,b); equal(seq,out)
        np.testing.assert_allclose([a['captured_m3'],*a['captured_by_source_m3']],[m['captured_m3'],*m['captured_by_source_m3']],atol=1e-12,rtol=1e-12)
    flags=('--sources','--temporal','--stormwater',str(p/'collector'))
    light=run(p,'light-profile',shape,time=1.25,initial=.015,rain=60,rain_s=.9,dt=1,flags=flags)
    full=run(p,'full-profile',shape,time=1.25,initial=.015,rain=60,rain_s=.9,dt=1,save=1,
             flags=(*flags,'--vectors','--transit'))
    audit(light); audit(full)
    last=len(csvrows(full,'frames.csv'))-1
    for name in ('final','road-peak','road-duration','road-arrival','road-depth-0','road-volume-0',*(f'road-source{i}-0' for i in range(4))):
        final=name[:-1]+str(last) if name.endswith('-0') else name
        np.testing.assert_allclose(np.fromfile(light/(name+'.f64'),'<f8'),np.fromfile(full/(final+'.f64'),'<f8'),atol=1e-12,rtol=1e-12)
    keys=('captured_m3','deposited_m3','protected_simultaneous_m','receiver_simultaneous_m2')
    vals=[json.loads((x/'stormwater.json').read_text()) for x in (light,full)]
    np.testing.assert_allclose(*([v[k] for k in keys] for v in vals),atol=1e-12,rtol=1e-12)
    print('Short full-domain case passed:',shape,'donor rows',donor_rows,'receiver row',receiver_row,'blocks',blocks,'local only')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--short-domain',type=Path); args=parser.parse_args()
    with TemporaryDirectory(prefix='chaco-stormwater-') as d:
        hydraulic(Path(d))
    planning()
    if args.short_domain:
        with TemporaryDirectory(prefix='chaco-stormwater-domain-') as d:
            short_domain(Path(d),args.short_domain.resolve())
