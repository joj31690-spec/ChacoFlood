#!/usr/bin/env python3
"""Bounded tests on ANADEM/OSM. Does not insert runs into the service catalog."""
import argparse
import json
import subprocess
import time
from pathlib import Path

import numpy as np
import rasterio

from check_urban import ROOT, BUILD, audit, csvrows, equal
from backend.simulations import configuration, rain_mask


def inputs(work, network, box, *, widest=None):
    with rasterio.open(ROOT/'data/processed/elevation.tif') as src:
        r0,r1,c0,c1=box or (0,src.height,0,src.width)
        window=rasterio.windows.Window(c0,r0,c1-c0,r1-r0)
        z=src.read(1,window=window)
        grid=dict(rows=len(z),cols=z.shape[1],affine=list(src.window_transform(window))[:6],crs=src.crs.to_string())
        rain_mask(grid,z,configuration()['rain_regions']).tofile(work/'labels')
        z.astype('<f4').tofile(work/'terrain.f32')
        cols=src.width
    bounds=lambda c:r0<=c//cols<r1 and c0<=c%cols<c1
    convert=lambda c:(c//cols-r0)*(c1-c0)+c%cols-c0
    parts=network.read_text().splitlines()
    seg,n,e,c,f,_,_=map(int,parts[0].split()[1:])
    roads=[p.split() for p in parts[1:1+n]]
    fragments=[p.split() for p in parts[n+1+e:n+1+e+c]]
    crossing={int(j) for j,k,_,_ in fragments if not bounds(int(k))}
    if widest:
        outer=widest.read_text().splitlines()
        _,on,oe,oc,_,_,_=map(int,outer[0].split()[1:])
        assert on==n
        crossing|={int(j) for j,k,_,_ in (line.split() for line in outer[1+on+oe:1+on+oe+oc]) if not bounds(int(k))}
    kept={}
    out=[]
    for i,(p,*row) in enumerate(roads):
        if i not in crossing and bounds(int(p)):
            kept[i]=len(out)
            out.append(' '.join([str(convert(int(p))),*row]))
    links=[]; contacts=[]; faces=[]
    for line in parts[n+1:n+1+e]:
        a,b,k=line.split(); a,b=int(a),int(b)
        if a in kept and b in kept: links.append(f'{kept[a]} {kept[b]} {k}')
    for j,k,a,block in fragments:
        j,k=int(j),int(k)
        if j in kept: contacts.append(f'{kept[j]} {convert(k)} {a} {block}')
    for line in parts[n+1+e+c:]:
        a,b,k=line.split(); a,b=int(a),int(b)
        if bounds(a) and bounds(b): faces.append(f'{convert(a)} {convert(b)} {k}')
    ns=sum(j<seg for j in kept)
    raw=(f'CHACO-URBAN-1 {ns} {len(out)} {len(links)} {len(contacts)} {len(faces)} {grid["rows"]} {grid["cols"]}\n'+
         '\n'.join(out+links+contacts+faces)+'\n')
    net=work/(network.stem+'.txt')
    net.write_text(raw)
    return net,(grid['rows'],grid['cols'])


def job(work,name,net,shape,*, rain=60, rain_s=90, total=120, dt=15, loss=20, region='all',
        extra=(), mode='', threads=1, blocks=None, analyses=True, initial=0):
    dest=work/name
    cmd=[BUILD/('simulate'+mode),work/'terrain.f32',dest,*shape,30,rain,rain_s,total,loss,initial,1,dt,0,'closed',threads]
    if blocks:
        cmd=['mpirun','-np',len(blocks),'--nooversubscribe','--bind-to','none',*cmd,','.join(map(str,blocks))]
    if net:
        cmd+=['--urban-network',net]
    cmd+=['--mask',work/'labels','--region',region,*extra]
    if analyses: cmd+=['--sources','--temporal','--vectors']
    t=time.perf_counter()
    subprocess.run(list(map(str,cmd)),check=True,timeout=900)
    elapsed=time.perf_counter()-t
    audit(dest)
    info=json.loads((dest/'urban.json').read_text()) if net else {}
    q=csvrows(dest,'frames.csv')[-1]
    v=csvrows(dest,'road-frames.csv')[-1] if net else {}
    if net and analyses:
        h=np.fromfile(dest/'road-peak.f64','<f8')[:info['segments']]
        source=float(np.fromfile(dest/'road-source0-0.f64','<f8').sum())
        lengths=np.asarray([float(row.split()[3]) for row in net.read_text().splitlines()[1:1+info['segments']]])
        duration=float(np.fromfile(dest/'road-duration.f64','<f8').max())
        flow=np.fromfile(dest/'road-q-0.f64','<f8')
        info.update(peak_street_m=float(h.max()), highlands_on_roads_m3=source,
                    event_street_length_m=float(lengths[h>=.05].sum()), max_duration_s=duration,
                    links_net_negative=int(np.count_nonzero(flow<0)),links_net_positive=int(np.count_nonzero(flow>0)))
    info.update(case=name,run_seconds=elapsed,configuration=list(map(str,cmd)),frame=q,street=v,
                rss_kib=[int(row['rss_kib']) for row in csvrows(dest,'placement.csv')],
                size_bytes=sum(f.stat().st_size for f in dest.iterdir() if f.is_file()),ranks=csvrows(dest,'ranks.csv'))
    print(json.dumps(info),flush=True)
    return dest


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('work',type=Path)
    p.add_argument('stage',choices=['crop','sensitivity','serrania','serrania-long','full'])
    args=p.parse_args()
    work=args.work; work.mkdir(parents=True,exist_ok=False)
    data=ROOT/'data/urban/generated'
    if args.stage=='crop':
        box=(518,569,927,979)
        base,shape=inputs(work,data/'network-70.txt',box)
        ref=job(work,'base',base,shape)
        road=csvrows(ref,'road-frames.csv')[-1]; assert float(road['to_road_m3'])>0 and float(road['to_terrain_m3'])>0
        for name,mode,threads,blocks in [('omp','-omp',2,None),('mpi','-mpi',1,[17,17,17]),('hybrid','-mpi',2,[25,26])]:
            equal(ref,job(work,name,base,shape,mode=mode,threads=threads,blocks=blocks))
        for v in ('50','90'):
            path,_=inputs(work,data/f'network-{v}.txt',box)
            job(work,'width'+v,path,shape)
        for name,flags in [('bilinear',('--urban-bilinear',)),('dv',('--urban-dv','.25')),('dx',('--urban-dx','1')),
                           ('contacts',('--urban-open-contacts',))]:
            job(work,name,base,shape,extra=flags)
        job(work,'dt-half',base,shape,dt=.15)
        job(work,'loss40',base,shape,loss=40)
    elif args.stage=='sensitivity':
        box=(518,569,927,979)
        wide=data/'network-90.txt'
        nets={v:inputs(work,data/f'network-{v}.txt',box,widest=wide)[0] for v in ('50','70','90')}
        cases=[('standard','70',.25,20,()),('narrow','50',.25,20,()),('wide','90',.25,20,()),
               ('bilinear','70',.25,20,('--urban-bilinear',)),('dv','70',.25,20,('--urban-dv','.25')),
               ('dx','70',.25,20,('--urban-dx','1')),('contacts','70',.25,20,('--urban-open-contacts',)),
               ('loss','70',.25,40,()),('step-half','70',.125,20,()),('step-quarter','70',.0625,20,())]
        for name,v,dt,loss,flags in cases:
            job(work,name,nets[v],(51,52),rain=120,dt=dt,loss=loss,extra=flags)
    elif args.stage.startswith('serrania'):
        long=args.stage=='serrania-long'
        net,shape=inputs(work,data/'network-70.txt',(475,760,590,950) if long else (510,735,605,925))
        job(work,args.stage,net,shape,rain=100,rain_s=450,total=5400 if long else 600,region='highlands',mode='-omp',threads=2)
    else:
        net,shape=inputs(work,data/'network-70.txt',None)
        job(work,'urban-full',net,shape,mode='-omp',threads=2,rain_s=15,total=30,region='urban',analyses=False)
        job(work,'territorial-full',None,shape,mode='-omp',threads=2,rain_s=15,total=30,region='urban',analyses=False)


if __name__=='__main__':
    main()
