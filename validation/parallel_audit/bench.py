"""Preliminary, sequentially launched recrop of saved inputs; separate timer builds."""
import hashlib
import json
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from controlled import BUILD, ROOT, TEMP, MODES, matrices, read, run, space


def recrop(p):
    base=ROOT/'results/simulations'; old,=base.glob('5f0c3b*')
    r=json.loads((old/'result.json').read_text())
    net=(base/'.urban'/(r['urban']['network']+'.txt')).read_text().splitlines()
    ns,n,nl,nc,nf,rows,cols=map(int,net[0].split()[1:])
    shape=(400,500); r0,c0=426,680
    for name,dtype,target in [('terrain.f32','<f4','z'),('regions.u8','u1','mask')]:
        a=np.memmap(old/'output'/name,mode='r',dtype=dtype,shape=(rows,cols))
        a[r0:r0+shape[0],c0:c0+shape[1]].tofile(p/target)
    def cell(x):
        a,b=divmod(int(x),cols); a-=r0; b-=c0
        return a*shape[1]+b if 0<=a<shape[0] and 0<=b<shape[1] else None
    roads=[]; anchors=[]
    for line in net[1:1+n]:
        gid,*tail=line.split(); x=cell(gid); assert x is not None
        anchors.append(x//shape[1]); roads.append(' '.join([str(x),*tail]))
    links=net[1+n:1+n+nl]
    contacts=[]
    for line in net[1+n+nl:1+n+nl+nc]:
        j,gid,*tail=line.split(); x=cell(gid); assert x is not None
        contacts.append(' '.join([j,str(x),*tail]))
    faces=[]
    for line in net[1+n+nl+nc:]:
        u,v,f=line.split(); a,b=cell(u),cell(v)
        if a is not None and b is not None: faces.append(f'{a} {b} {f}')
    (p/'net').write_text(f'CHACO-URBAN-1 {ns} {n} {nl} {nc} {len(faces)} {shape[0]} {shape[1]}\n'+'\n'.join(roads+links+contacts+faces)+'\n')
    a=np.array(anchors)
    return shape,dict(origin=[r0,c0], original_shape=[rows,cols], segments=ns, intersections=n-ns,
        contacts=nc, links=nl, original_faces=nf, retained_faces=len(faces),
        complete_uniform_roads=[int(np.count_nonzero((a+r0>=x)&(a+r0<y))) for x,y in ((0,409),(409,818),(818,rows))],
        complete_road_quantiles=[int(x+r0) for x in sorted(a)[n//3:2*n//3+1:n//3]])


def instrument(p):
    src=ROOT/'engine'
    header=(src/'include/urban.hpp').read_text()
    # Timer boundaries outside OMP regions; no changes to numerical statements.
    start=header.index('    void step('); end=header.index('    std::vector<double> ordered(',start)
    body=header[start:end].replace('        double p[3]', '        double audit_t=now();\n        double p[3]',1)
    points=[('        exchange(false);','wet_mix'),('#ifdef _OPENMP\n#pragma omp parallel for schedule(static)\n#endif\n        for(int i=0;i<n;++i) {\n            double total=0','state_exchange'),('        exchange(true);','flows'),('        double out=0','flow_exchange'),('        if(collector) {','apply_observe'),('        if(vectors) for(int j=0;j<ne;', 'collector'),('        if(temporal) {\n#ifdef CHACO_MPI','links_serial'),('        if(invalid || error','simultaneous_reduce')]
    for i,(anchor,label) in enumerate(points):
        assert body.count(anchor)==1,(label,body.count(anchor))
        body=body.replace(anchor,f'        audit_phase[{i}]+=now()-audit_t; audit_t=now(); // {label}\n'+anchor,1)
    header=header[:start]+'    std::array<double,8> audit_phase{};\n'+body+header[end:]
    (p/'urban.hpp').write_text(header)
    code=(src/'src/simulate.cpp').read_text()
    anchor='    const auto reports = rt.reports(report);'
    assert code.count(anchor)==1
    code=code.replace(anchor,'''    if(vial) {
        std::ostringstream audit;
        audit << "AUDIT " << rt.rank;
        for(double v:streets->audit_phase) audit << ' ' << v;
        std::cerr << audit.str()+'\\n';
    }
'''+anchor)
    (p/'sim.cpp').write_text(code)
    rev=hashlib.sha256((header+code).encode()).hexdigest()
    for exe,compiler,extra in [('simulate','g++',[]),('simulate-omp','g++',['-fopenmp']),('simulate-mpi','mpic++',['-DCHACO_MPI','-DOMPI_SKIP_MPICXX','-fopenmp'])]:
        subprocess.run([compiler,'-std=c++17','-O2',f'-I{src}/include',f'-DCHACO_SOURCE_REV="audit-{rev}"','-DCHACO_BUILD_FLAGS="timer-audit"',*extra,p/'sim.cpp','-o',p/exe],check=True)
    return [label for _,label in points]


def experiment(p):
    shape,geo=recrop(p)
    experiment_build=p/'timer'; experiment_build.mkdir()
    labels=instrument(experiment_build)
    # run() inherits stderr; collect phases separately in the companion log.
    result=dict(crop=geo, shape=shape, rows=[], timer_fields=labels,
                scenario=dict(rain_mm_h=60,rain_s=90,total_s=90,loss_pct=0,initial_m=0,save_s=0,requested_dt_s=15,
                              boundary='closed',rain_region='urban',profile='CLI final only, vectors/transit/temporal/sources enabled'))
    for scenario in ('terrain','urban'):
        options=('--vectors','--transit','--sources','--temporal','--mask',p/'mask','--region','urban')
        if scenario=='urban': options+=('--urban-network',p/'net')
        ref=p/(scenario+'-ref')
        series=[(i,mode,None,BUILD) for i in (1,2,3) for mode in MODES]
        if scenario=='urban':
            series += [(i,'mpi','161,66,173',BUILD) for i in (1,2,3)]
            series += [(1,mode,None,experiment_build) for mode in MODES]
        for i,mode,partition,build in series:
            timer=build==experiment_build
            tag=f'{scenario}-{i}-{mode}-{partition or "uniform"}-{int(timer)}'
            print(tag,flush=True,file=__import__('sys').stderr)
            t=time.perf_counter()
            if i==1 and mode=='seq' and not timer: out=ref; temp=None
            else: temp=TemporaryDirectory(dir=p,prefix='run-'); out=Path(temp.name)/'out'
            run(p,out,mode,shape=shape,dt=15,total=90,rain=60,flags=options,split=partition,build=build)
            wall=time.perf_counter()-t
            # Different partitions can change summation order. Allow f32 export rounding when applicable.
            try:
                diffs=matrices(ref,out)
            except AssertionError:
                from saved import diff
                diffs=diff(ref,out)
            uri=out/'urban.json'
            result['rows'].append(dict(tag=tag,scenario=scenario,mode=mode,rep=i,partition=partition,timer=timer,
                timing=read(out/'timing.csv')[0],wall_s=wall,placement=read(out/'placement.csv'),ranks=read(out/'ranks.csv'),
                urban=json.loads(uri.read_text()) if uri.exists() else None,final_balance=read(out/'frames.csv')[-1],differences=diffs))
            if temp: temp.cleanup()
    return result


if __name__=='__main__':
    space(128*2**20)
    with TemporaryDirectory(dir=TEMP,prefix='chaco-audit-bench-') as tmp:
        print(json.dumps(experiment(Path(tmp)),indent=2,allow_nan=False))
