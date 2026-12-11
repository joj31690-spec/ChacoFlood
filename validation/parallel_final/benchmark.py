"""Paired native benchmark on the archived road crop; no persistent rasters."""
import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'parallel_audit'))
from bench import recrop
from controlled import BUILD, MODES, ROOT, TEMP, matrices, read, run, space


def build_experiment(path):
    """Build both sides with the real Makefile, from only the scientific files."""
    from backend.deployment import SCIENTIFIC_FILES
    original = ROOT/'engine'
    old, new = path/'baseline', path/'dry'
    for build in (old,new):
        for name in (*SCIENTIFIC_FILES,'Makefile'):
            target = build/name
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(original/name,target)
    name=new/'include/urban.hpp'
    text=name.read_text()
    proposals='            double total=0, left=wet[i];'
    observe='            const double h=next[i]/area[i], old=v[i]/area[i];'
    assert text.count(proposals)==text.count(observe)==1
    text=text.replace(proposals, '''            if(wet[i]==0) {
                std::fill(flows.begin()+offsets[i],flows.begin()+offsets[i+1],0.);
                continue;
            }
'''+proposals).replace(observe, '            if(next[i]==0 && v[i]==0) return 0.;\n'+observe)
    name.write_text(text)
    for build in (old,new):
        subprocess.run(['make','-C',build,'-j3','simulators'],check=True,stdout=sys.stderr)
    return [old/'build',new/'build']


def experiment(path, builds, repetitions):
    shape, crop = recrop(path)
    flags = ('--vectors','--transit','--sources','--temporal','--mask',path/'mask','--region','urban','--urban-network',path/'net')
    ref = path/'ref'
    run(path,ref,'seq',shape=shape,dt=15,total=90,rain=60,flags=flags,build=builds[0],capture=True)
    runs = []
    for rep in range(repetitions):
        for mode in MODES:
            for i in (range(len(builds)) if rep%2==0 else reversed(range(len(builds)))):
                with TemporaryDirectory(dir=path) as tmp:
                    out = run(path,Path(tmp)/'out',mode,shape=shape,dt=15,total=90,rain=60,flags=flags,build=builds[i],capture=True)
                    diffs = matrices(ref,out)
                    frames, source = read(out/'frames.csv'), read(out/'sources.csv')
                    assert max(abs(float(row['residual_m3'])) for row in frames+source)<1e-8
                    runs.append(dict(build=i,mode=mode,repetition=rep+1,timing=read(out/'timing.csv')[0],
                        ranks=read(out/'ranks.csv'),placement=read(out/'placement.csv'),urban=json.loads((out/'urban.json').read_text()),
                        max_field_difference=max(diffs.values()),max_residual_m3=max(abs(float(r['residual_m3'])) for r in frames+source)))
    summary = {}
    for i in range(len(builds)):
        m = summary[i] = {}
        for mode, (_,ranks,threads) in MODES.items():
            trials = [r for r in runs if r['build']==i and r['mode']==mode]
            phases = {key:[float(r['timing'][key]) for r in trials] for key in ('kernel_s','engine_s')}
            m[mode] = {k:dict(median=statistics.median(v),min=min(v),max=max(v)) for k,v in phases.items()}
            m[mode]['rss_max_rank_kib'] = max(int(r['rss_kib']) for trial in trials for r in trial['placement'])
            for key in phases:
                seq, par = m['seq'][key]['median'],m[mode][key]['median']
                m[mode][key].update(speedup=seq/par,efficiency_pct=100*seq/par/(ranks*threads),reduction_pct=100*(1-par/seq))
    return dict(crop=crop, shape=shape, runs=runs, summary=summary, scope='CLI final-only; normal engine',
                dt_s=15,rain_mm_h=60,rain_s=90,total_s=90,initial_m=0,loss_pct=0,save_s=0,boundary='closed',
                options=[x.name if isinstance(x,Path) else x for x in flags],host=platform.node(),affinity=sorted(os.sched_getaffinity(0)),
                local_cpu_policy=os.environ.get('CHACOFLOOD_LOCAL_CPUS'),
                mpi=subprocess.check_output(['mpirun','--version'],text=True).splitlines()[0])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--build',type=Path,action='append')
    cli.add_argument('--repetitions',type=int,default=3)
    cli.add_argument('--dry-experiment',action='store_true')
    args = cli.parse_args()
    space(128*2**20)
    with TemporaryDirectory(dir=TEMP,prefix='chaco-final-bench-') as tmp:
        builds = build_experiment(Path(tmp)) if args.dry_experiment else args.build or [BUILD]
        print(json.dumps(experiment(Path(tmp),builds,args.repetitions),indent=2))
