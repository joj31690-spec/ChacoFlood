"""Controlled and ANADEM drainage checks. All outputs use fresh temporary paths."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
from rasterio import Affine, open as open_raster

from backend.drainage import Proposal, categories, discretize, extent_categories, write_contract
from backend.simulations import configuration, polygon_mask, rain_mask, to_geographic, DATA
from scripts.check_analysis import execute, read, rows, MODES
from scripts.export_simulation_dem import export_dem


def contract(root, name, capacity, outlet, capture, discharge='internal'):
    path = root/f'{name}.txt'
    write_contract(path,dict(capacity_m3_s=capacity,outlet_cell=outlet,capture_cells=capture,discharge=discharge))
    return path


def valid(out, shape, frames, limit):
    series = rows(out/'drainage.csv')
    for step in series:
        assert 0 <= step['captured_m3'] <= limit*(step['to_s']-step['from_s'])+1e-9
        np.testing.assert_allclose(sum(step[f'source{s}_m3'] for s in range(4)),step['captured_m3'],rtol=1e-9,atol=1e-9)
    last = frames[-1]
    source_budget = rows(out/'sources.csv')
    assert abs(last['residual_m3']) <= 1e-8*max(1,last['rain_m3']+last['initial_m3'])
    for j,frame in enumerate(frames):
        depth = read(out, 'final.f64' if j==len(frames)-1 else f'depth-{j}.f32',shape)
        volumes = [read(out,f'source{s}-{j}.f32',shape) for s in range(4)]
        for src,budget in zip(volumes,source_budget[j*4:j*4+4]):
            assert np.nanmin(src) >= 0
            assert abs(budget['residual_m3']) <= 1e-8*max(1,budget['rain_m3']+budget['initial_m3'])
        # Compare to stored global volume without depending on the case resolution.
        np.testing.assert_allclose(sum(np.nansum(v,dtype='f8') for v in volumes),frame['stored_m3'],rtol=2e-7,atol=1e-9)
        assert np.nanmin(depth) >= 0
    return series,source_budget


def equivalent(a,b,shape):
    for path in a.glob('*.f*'):
        np.testing.assert_allclose(read(a,path.name,shape),read(b,path.name,shape),rtol=2e-7,atol=2e-7)
    for name in ('frames.csv','sources.csv','drainage.csv'):
        for x,y in zip(rows(a/name),rows(b/name),strict=True):
            for key in x.keys()-{'mpi_crossing_m3','max_cell_error_bound_m3','residual_m3'}:
                np.testing.assert_allclose(x[key],y[key],rtol=1e-9,atol=1e-8)
    assert (a/'simultaneous.json').read_bytes() == (b/'simultaneous.json').read_bytes()


def controlled(root):
    shape = (4,5)
    z = np.zeros(shape,'<f4'); z[1,4] = np.nan
    dem = root/'terrain.f32'; z.tofile(dem)
    region = root/'mask.u8'; (np.indices(shape).sum(0)%3).astype('u1').tofile(region)
    aoi = root/'aoi.u8'; np.ones(shape,'u1').tofile(aoi)
    opts = dict(dx=10, rain=0,rain_s=0,total=1,dt=1,save=0,edge='closed',mask=region,aoi=aoi)
    capture = [0,5,10]; outlet = 19
    for name,initial,capacity,expected,discharge in [('zero',.07,0,0,'internal'),('dry',0,5,0,'internal'),
            ('limited-water',.02,5,2,'internal'),('limited-capacity',.20,5,5,'internal'),
            ('shared',.20,5,5,'internal'),('external',.20,5,5,'external')]:
        ids = capture if name in ('shared','external') else capture[:1]
        out = root/name
        config = contract(root,name,capacity,outlet,ids,discharge)
        frames = execute(dem,out,shape,initial=initial,drainage=config,**opts)
        series,_ = valid(out,shape,frames,capacity)
        assert abs((series[-1]['cumulative_m3'] if series else 0)-expected) < 1e-10
        depth = read(out,'final.f64',shape)
        np.testing.assert_allclose(depth.flat[ids],initial-expected/len(ids)/100,atol=1e-12)
        assert abs(depth.flat[outlet]-(initial+expected/100*(discharge=='internal'))) < 1e-12
        assert frames[-1]['external_m3'] == (expected if discharge=='external' else 0)
        if name == 'zero':
            bare = root/'zero-baseline'; execute(dem,bare,shape,initial=initial,**opts)
            for path in out.glob('*.f*'):
                np.testing.assert_array_equal(read(out,path.name,shape),read(bare,path.name,shape))
    a = np.array([.07,.04,.06,.01]); b = np.array([.01,.19,.07,.01]);
    np.testing.assert_array_equal(extent_categories(a>=.05,b>=.05),[2,3,1,0])
    np.testing.assert_array_equal(categories(a,b,'peak',.011),[2,5,0,0])
    # Isolated cells: rain raises only the donor to .06 m in the reference.
    # Transfer moves that water to the receiver, reversing which cell floods.
    isolated = root/'isolated.f32'; iz = np.full(shape,np.nan,dtype='<f4'); iz.flat[[0,outlet]]=0; iz.tofile(isolated)
    local_mask = root/'isolated-mask.u8'; labels = np.ones(shape,dtype='u1'); labels.flat[0]=0; labels.tofile(local_mask)
    opts_iso = {**opts,'rain':3600,'rain_s':20,'total':20,'dt':20,'initial':.04,'mask':local_mask,'region':'highlands'}
    unaffected, shifted = root/'isolated-base',root/'isolated-drain'
    execute(isolated,unaffected,shape,**opts_iso)
    execute(isolated,shifted,shape,drainage=contract(root,'isolated',.1,outlet,[0]),**opts_iso)
    before,after = [read(out,'peak.f32',shape) for out in (unaffected,shifted)]
    assert categories(before,after,'peak',.001).flat[0] in (1,2,3)
    assert categories(before,after,'peak',.001).flat[outlet] in (4,5,6)
    before,after = [np.isfinite(read(out,'arrival.f32',shape)) for out in (unaffected,shifted)]
    np.testing.assert_array_equal(extent_categories(before,after).flat[[0,outlet]],[2,3])
    config = contract(root,'distributed',5,outlet,capture)
    opts.update(rain=3600,rain_s=4,total=6,save=2,initial=.055,drainage=config)
    bare = root/'bare'
    execute(dem,bare,shape,**{k:v for k,v in opts.items() if k!='drainage'})
    for mode in MODES:
        out = root/mode
        frames = execute(dem,out,shape,mode=mode,blocks='1,2,1' if mode=='mpi' else None,**opts)
        series,_ = valid(out,shape,frames,5)
        assert all(sum(step[f'source{s}_m3'] for step in series)>0 for s in range(4))
        if mode!='sequential': equivalent(root/'sequential',out,shape)
    delta = read(root/'sequential','final.f64',shape)-read(bare,'final.f64',shape)
    assert delta.flat[outlet] > 0 and np.nanmin(delta) < 0
    out = root/'final-only'; execute(dem,out,shape,**{**opts,'save':0})
    np.testing.assert_array_equal(read(out,'final.f64',shape),read(root/'sequential','final.f64',shape))
    assert (out/'drainage.csv').read_bytes()==(root/'sequential'/'drainage.csv').read_bytes()
    changes = []
    prev = read(out,'final.f64',shape)
    for dt in (.5,.25):
        out = root/f'dt-{dt}'; execute(dem,out,shape,**{**opts,'dt':dt})
        depth = read(out,'final.f64',shape); changes.append(float(np.nanmax(np.abs(depth-prev)))); prev=depth
    assert changes[1] < changes[0] < .01
    print('Sintéticos: capacidad, balances, mezcla de cuatro fuentes, MPI entre bloques, descarga adversa, guardado y paso temporal:',changes,flush=True)
    for name,text in [('nan','nan internal 19 1\n0'),('bounds','5 internal 19 1\n20'),('nodata','5 internal 19 1\n9'),
                      ('same','5 internal 19 1\n19'),('duplicate','5 internal 19 2\n0 0'),('interior','5 external 12 1\n0')]:
        path = root/f'bad-{name}.txt'; path.write_text(f'CHACO-DRAIN-1\n{text}\n')
        command = [*MODES['sequential'][0],dem,root/f'bad-{name}',*shape,10,0,0,1,0,0,1,1,0,'closed',1,'--drainage',path]
        assert subprocess.run(list(map(str,command)),capture_output=True).returncode != 0
    grid = dict(affine=[10,0,425000,0,-10,7580000],crs='EPSG:32720')
    xy = Affine(*grid['affine']); geographic = to_geographic(grid['crs'])
    p = lambda c,r: geographic.transform(*(xy*(c,r)))
    points = [p(.5,.5),p(2.5,2.5),p(2.5,2.5),p(.5,.5),p(2.5,2.5),p(4.5,3.5)]
    geometry = discretize(Proposal(vertices=points,capacity_m3_s=0,discharge='external'),grid,z)
    assert geometry['capture_cells']==[0,6,12,13,18] and geometry['outlet_cell']==19
    for points in ([p(-1,1),p(1,1)],[p(1,1),p(1,1)],[p(.1,.1),p(.9,.9)],[p(.5,1.5),p(4.5,1.5)]):
        try: discretize(Proposal(vertices=points,capacity_m3_s=1),grid,z)
        except ValueError: pass
        else: raise AssertionError('invalid geometry accepted')


def real(root):
    terrain = root/'terrain.f32'; grid = export_dem(DATA/'processed/elevation.tif',terrain)
    shape = grid['rows'],grid['cols']
    z = np.memmap(terrain,mode='r',dtype='<f4',shape=shape)
    region = root/'regions.u8'; rain_mask(grid,z,configuration()['rain_regions']).tofile(region)
    ring = json.loads((DATA/'metadata/terrain.json').read_text())['aoi_ring']
    mask = polygon_mask(ring,grid)
    aoi = root/'aoi.u8'; mask.astype('u1').tofile(aoi)
    # Start at the highest D8 accumulation within the area of interest. Follow
    # that corridor for 24 cells and place an exploratory discharge east of it.
    with open_raster(DATA/'processed/contributing_cells.tif') as src:
        accum = src.read(1)
    with open_raster(DATA/'processed/d8.tif') as src:
        direction = src.read(1)
    r,c = np.unravel_index(np.argmax(np.where(mask,accum,-1)),shape)
    coords = [(int(r),int(c))]; offsets = [(0,1),(1,1),(1,0),(1,-1),(0,-1),(-1,-1),(-1,0),(-1,1)]
    for _ in range(23):
        code = int(direction[r,c]);
        if not 1 <= code <= 8: break
        dr,dc = offsets[code-1]; r,c = r+dr,c+dc; coords.append((int(r),int(c)))
    coords.append((int(r),int(c)+15))
    xy = Affine(*grid['affine']); inv = to_geographic(grid['crs'])
    drain = discretize(Proposal(vertices=[inv.transform(*(xy*(c+.5,r+.5))) for r,c in coords],
                                 capacity_m3_s=20,idealized_ascent=True),grid,z)
    path = root/'drain.txt'; write_contract(path,drain)
    opts = dict(dt=15,rain_s=600,total=900,save=300,initial=0,mask=region,aoi=aoi)
    bare = root/'base'; execute(terrain,bare,shape,**opts)
    for mode in MODES:
        out = root/mode
        frames = execute(terrain,out,shape,mode=mode,drainage=path,**opts)
        series,source = valid(out,shape,frames,20)
        if mode!='sequential': equivalent(root/'sequential',out,shape)
        print(f'ANADEM {shape} {mode}: captación={series[-1]["cumulative_m3"]:.9g} m³; residuo={frames[-1]["residual_m3"]:.5g} m³; '
              f'máx. residuo por fuente={max(abs(s["residual_m3"]) for s in source):.5g} m³',flush=True)
    candidate = root/'sequential'
    a,b = [read(out,'peak.f32',shape) for out in (bare,candidate)]
    delta = b-a
    changes = extent_categories(*(np.isfinite(read(out,'arrival.f32',shape)) for out in (bare,candidate)))
    assert np.nanmin(delta)<0<np.nanmax(delta) and series[-1]['cumulative_m3']>0
    print(f'Ruta: {coords[0]} a {coords[-1]}, {len(drain["capture_cells"])} celdas, {drain["length_m"]:.1f} m; '
          f'Δ máximo de evento [{np.nanmin(delta):.5g}, {np.nanmax(delta):.5g}] m; '
          f'{np.count_nonzero(changes==3)} nuevas celdas y {np.count_nonzero(changes==2)} que dejan de inundarse.',flush=True)
    print(candidate.with_suffix('.time').read_text().strip(),flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--full',action='store_true')
    with TemporaryDirectory(prefix='chacoflood-drainage-') as tmp:
        root = Path(tmp)
        controlled(root)
        if parser.parse_args().full:
            full = root/'full'; full.mkdir(); real(full)
