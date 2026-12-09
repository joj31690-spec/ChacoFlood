"""Verify the extended fields and source budgets across execution modes."""
import argparse
import csv
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

from backend.simulations import configuration, rain_mask
from scripts.check_simulation import MODES, ROOT
from scripts.export_simulation_dem import export_dem


def rows(path):
    with path.open() as file:
        return [{k:float(v) for k,v in row.items()} for row in csv.DictReader(file)]


def execute(z, out, shape, *, mode='sequential', mask=None, region='all', options=True,
            dx=30, rain=60, rain_s=37, total=90, dt=5, save=30, loss=20, initial=.02, edge='free', blocks=None,
            drainage=None, aoi=None, k=1):
    launcher, threads = MODES[mode]
    args = [z,out,*shape,dx,rain,rain_s,total,loss,initial,k,dt,save,edge,threads]
    if blocks:
        args += [blocks]
    if mask:
        args += ['--mask',mask,'--region',region]
    if options:
        args += ['--vectors','--transit','--temporal','--sources']
    if drainage:
        args += ['--drainage',drainage]
    if aoi:
        args += ['--aoi-mask',aoi]
    timing = out.with_suffix('.time')
    prefix = ['/usr/bin/time','-o',str(timing),'-f','%M KiB RSS; %e s elapsed'] if mode == 'sequential' else []
    subprocess.run(prefix+launcher+list(map(str,args)),check=True)
    return rows(out/'frames.csv')


def read(out, name, shape):
    path = out/name
    return np.memmap(path, dtype='<f8' if path.suffix == '.f64' else '<f4',mode='r',shape=shape)


def directions(root):
    for name, direction, axis, sign in [('east',-1,1,1),('west',1,1,-1),('north',1,0,1),('south',-1,0,-1),('flat',0,0,0)]:
        z = np.indices((3,3))[axis].astype('<f4')*direction
        dem = root/f'{name}.f32'; z.tofile(dem)
        out = root/name
        execute(dem,out,z.shape,initial=.1,dx=1,dt=.25,total=.25,rain_s=0,save=0,edge='closed')
        dim = 'east' if axis else 'north'
        other = 'north' if axis else 'east'
        np.testing.assert_allclose(read(out,f'{dim}-0.f32',z.shape)[1,1],.4*sign,atol=1e-8)
        np.testing.assert_array_equal(read(out,f'{other}-0.f32',z.shape),0)
        np.testing.assert_allclose(read(out,'activity-0.f32',z.shape)[1,1],.4*abs(sign),atol=1e-8)
    z = np.zeros((3,2),dtype='<f4'); dem = root/'rain.f32'; z.tofile(dem)
    labels = np.array([[0,1],[2,0],[1,0]],dtype='u1'); mask = root/'rain.u8'; labels.tofile(mask)
    out = root/'rain'
    frame, = execute(dem,out,z.shape,mask=mask,region='urban',dx=1,rain=3600,rain_s=.25,total=.25,
                     dt=.25,save=0,initial=0,loss=20,edge='closed')
    np.testing.assert_allclose(frame['rain_m3'],.0005,rtol=1e-12)
    np.testing.assert_array_equal(read(out,'source0-0.f32',z.shape),0)
    np.testing.assert_array_equal(read(out,'source2-0.f32',z.shape),0)
    depth = read(out,'final.f64',z.shape)
    src = read(out,'source1-0.f32',z.shape)
    np.testing.assert_allclose(src,depth,rtol=2e-7)
    np.testing.assert_array_equal(src[depth>0]/depth[depth>0] > .999999,True)
    # The first-step tracer input is checked through its regional ledger; water may
    # reach dry cells of other regions during the same hydraulic step.
    assert np.isnan(read(out,'arrival.f32',z.shape)).all()
    print('Directions E/W/N/S, flat equilibrium, regional forcing and single source passed.',flush=True)


def compare(root, terrain, shape, mask, *, region='highlands', full=False):
    opts = dict(mask=mask,region=region)
    if full:
        opts.update(dt=15,rain_s=600,total=900,save=300,initial=0)
    else:
        opts.update(save=13, edge='free,closed,free,closed')
    bare = root/'base'
    execute(terrain,bare,shape,options=False,**opts)
    baseline = None
    valid = np.isfinite(np.memmap(terrain,mode='r',dtype='<f4',shape=shape))
    labels = np.memmap(mask,mode='r',dtype='u1',shape=shape)
    exposed = valid & (labels == 0) if region == 'highlands' else valid
    for mode in MODES:
        out = root/mode
        frames = execute(terrain,out,shape,mode=mode,blocks='1,2,1' if mode == 'mpi' and not full else None,**opts)
        sources = rows(out/'sources.csv')
        for i,frame in enumerate(frames):
            depth = read(out,'final.f64' if i==len(frames)-1 else f'depth-{i}.f32',shape)
            summed = np.zeros(shape,dtype=np.float64)
            for s,record in enumerate(sources[i*4:i*4+4]):
                vs = read(out,f'source{s}-{i}.f32',shape)
                assert np.nanmin(vs) >= 0
                summed += vs
                assert abs(record['residual_m3']) <= 1e-9*max(1,record['rain_m3']+record['initial_m3'])
                assert record['max_cell_error_bound_m3'] < 1e-8
            np.testing.assert_allclose(summed,depth.astype('f8')*900,rtol=2e-7,atol=1e-8)
            expected = min(frame['time_s'],opts.get('rain_s',37))*60/3600000*900*exposed.sum()
            np.testing.assert_allclose(frame['rain_m3'],expected,rtol=1e-9,atol=1e-12)
            for key in ('rain_m3','stored_m3','boundary_m3','initial_m3'):
                np.testing.assert_allclose(sum(x[key] for x in sources[i*4:i*4+4]),frame[key],rtol=1e-9,atol=1e-8)
        for f in out.glob('*.f*'):
            if (bare/f.name).exists():
                np.testing.assert_array_equal(read(out,f.name,shape),read(bare,f.name,shape))
            if baseline:
                np.testing.assert_array_equal(read(out,f.name,shape),read(baseline,f.name,shape))
        if not baseline:
            baseline = out
        cross = frames[-1]['mpi_crossing_m3']
        assert (cross > 0) == (mode in ('mpi','hybrid'))
        assert len(rows(out/'sources.csv')) == 4*len(frames)
        rank_steps = [int(r['steps']) for r in csv.DictReader((out/'ranks.csv').read_text().splitlines())]
        assert all(rank_steps) and len(rank_steps) == {'sequential':1,'openmp':1,'mpi':3,'hybrid':2}[mode]
        largest = max(abs(row['residual_m3']) for row in sources)
        cell = max(row['max_cell_error_bound_m3'] for row in sources)
        size = sum(p.stat().st_size for p in out.iterdir())/1024**2
        print(f'{shape} {mode} {rank_steps}: cross={cross:.9g} m³; hydraulic residual={frames[-1]["residual_m3"]:.4g} m³; '
              f'max source residual={largest:.4g} m³; cell error bound={cell:.4g} m³; outputs={size:.1f} MiB',flush=True)
        if mode == 'sequential':
            print(out.with_suffix('.time').read_text().strip(),flush=True)
    if not full:
        # Northern highlands rain reaches rows south of the first rank; the ramp guarantees this.
        assert np.nanmax(read(baseline,'source0-3.f32',shape)[1:]) > 0
    else:
        print(f'Exposed cells: {exposed.sum()}; gross rain: {frames[-1]["rain_m3"]:.9g} m³',flush=True)


def main(root, full):
    directions(root)
    small = root/'small'; small.mkdir()
    z = np.repeat(np.arange(100.4,100.,-.1,dtype='<f4')[:4,None],5,axis=1).copy()
    z[2,2] = np.nan
    terrain = small/'terrain.f32'; z.tofile(terrain)
    mask = small/'regions.u8'; labels = np.full(z.shape,2,'u1'); labels[0]=0; labels[-1]=1; labels.tofile(mask)
    compare(small,terrain,z.shape,mask)
    if full:
        real = root/'full'; real.mkdir()
        terrain = real/'terrain.f32'
        grid = export_dem(ROOT/'data/processed/elevation.tif',terrain)
        shape = grid['rows'],grid['cols']
        mask = real/'regions.u8'
        rain_mask(grid,np.memmap(terrain,mode='r',dtype='<f4',shape=shape),configuration()['rain_regions']).tofile(mask)
        compare(real,terrain,shape,mask,full=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--full',action='store_true')
    with TemporaryDirectory(prefix='chacoflood-analysis-') as tmp:
        main(Path(tmp),parser.parse_args().full)
