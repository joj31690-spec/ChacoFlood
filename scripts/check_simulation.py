"""Compare complete states across four modes on synthetic and real terrain."""
import argparse
import csv
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
from rasterio.windows import Window

if __package__:
    from .export_simulation_dem import export_dem
else:
    from export_simulation_dem import export_dem

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT/'engine/build'
MODES = {
    'sequential': ([BUILD/'simulate'], 1),
    'openmp': ([BUILD/'simulate-omp'], 2),
    'mpi': (['mpirun', '-np', '3', BUILD/'simulate-mpi'], 1),
    'hybrid': (['mpirun', '-np', '2', '--bind-to', 'none', BUILD/'simulate-mpi'], 2),
}


def records(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def run(terrain, directory, shape, mode='sequential', dt=5, k=1, rain=60, rain_s=37,
        total=90, loss=20, initial=.02, boundary='free,closed,free,closed', save=30,
        timing=False, blocks=None):
    directory = Path(directory)
    launcher, threads = MODES[mode]
    prefix = ['/usr/bin/time', '-o', str(directory.with_suffix('.time')), '-f', '%M KiB RSS; %e s elapsed'] if timing else []
    cmd = prefix + launcher + list(map(str, (terrain, directory, *shape, 30, rain, rain_s,
                                              total, loss, initial, k, dt, save, boundary, threads)))
    subprocess.run(cmd + ([blocks] if blocks is not None else []), check=True)
    frames = [{k: float(v) for k, v in row.items()} for row in records(directory/'frames.csv')]
    depths = [np.fromfile(directory/f'depth-{i}.f32', '<f4').reshape(shape) for i in range(len(frames)-1)]
    depths.append(np.fromfile(directory/'final.f64', '<f8').reshape(shape))
    for f, d in zip(frames, depths):
        assert np.nanmin(d) >= 0
        np.testing.assert_allclose(f['rain_m3'], min(f['time_s'],rain_s)*rain/3600000*900*np.isfinite(d).sum(), rtol=1e-9)
        np.testing.assert_allclose(f['infiltration_m3'], f['rain_m3']*loss/100, rtol=1e-9)
        assert abs(f['residual_m3']) <= 1e-9*max(1.,f['initial_m3']+f['rain_m3'])
    return frames, depths


def compare(terrain, parent, shape, tag, **params):
    reference = None
    for mode in MODES:
        name = parent/f'{tag}-{mode}'
        frames, depth = run(terrain, name, shape, mode, **params)
        ranks = records(name/'ranks.csv')
        assert [int(r['rank']) for r in ranks] == list(range({'mpi':3,'hybrid':2}.get(mode, 1)))
        assert sum(int(r['cells']) for r in ranks) == np.prod(shape)
        assert [int(r['rows']) for r in ranks] == [shape[0]//len(ranks)+(i<shape[0]%len(ranks)) for i in range(len(ranks))]
        for rank in ranks:
            assert int(rank['steps']) > 0 and float(rank['compute_s']) > 0 and int(rank['threads']) == MODES[mode][1]
        if reference is None:
            reference = frames, depth
        else:
            assert len(frames) == len(reference[0])
            for f, g, a, b in zip(frames, reference[0], depth, reference[1]):
                np.testing.assert_array_equal(a, b)  # Per-cell order is identical, even across halos.
                np.testing.assert_array_equal(a.astype('f8')*900, b.astype('f8')*900)
                for key in f:
                    if key != 'mpi_crossing_m3':
                        np.testing.assert_allclose(f[key], g[key], rtol=1e-9, atol=1e-9*max(1,f['rain_m3']+f['initial_m3']) if key == 'residual_m3' else 1e-9)
        cross = frames[-1]['mpi_crossing_m3']
        assert (cross > 0) == (mode in ('mpi','hybrid'))
        np.testing.assert_allclose(cross, sum(float(r['crossing_m3']) for r in ranks), rtol=1e-12)
        print(f'{tag} {mode} {shape}: cross={cross:.10g} m³; residual={frames[-1]["residual_m3"]:.5g} m³; '
              f'max={frames[-1]["max_m"]:.10g} m; flooded={frames[-1]["flood_m2"]:.0f} m²', flush=True)


def checks(parent, full):
    # Uneven blocks (including a one-row block), steep downhill transport, NoData on a rank edge.
    slope = np.repeat(np.linspace(100.04,100,4,dtype='<f4')[:,None], 5, axis=1)
    slope[2, 2] = np.nan
    terrain = parent/'slope.f32'
    slope.tofile(terrain)
    compare(terrain, parent, slope.shape, 'slope')
    frames, depth = run(terrain, parent/'custom-blocks', slope.shape, mode='mpi', blocks='1,2,1')
    assert frames[-1]['mpi_crossing_m3'] > 0
    assert [int(x['rows']) for x in records(parent/'custom-blocks/ranks.csv')] == [1,2,1]
    np.testing.assert_array_equal(depth[-1].ravel(), np.fromfile(parent/'slope-sequential/final.f64','<f8'))
    common = dict(save=0, rain=0, rain_s=0, boundary='closed')
    finals = {}
    for name, args in [('base', {}), ('shorter_dt', {'dt': 2.5}), ('shortest_dt', {'dt':1.25}),
                       ('higher_k', {'k': 2}), ('open', {'boundary':'free'}), ('stage', {'boundary':'110'}),
                       ('single', {'total':5})]:
        frames, depths = run(terrain, parent/name, slope.shape, **(common | args))
        finals[name] = depths[-1]
        f = frames[-1]
        print(f'{name}: max={f["max_m"]:.10g} m; outlet={f["boundary_m3"]:.10g} m³; stored={f["stored_m3"]:.10g} m³')
        assert (f['boundary_m3'] > 0) == (name == 'open')
    assert np.nanmean(finals['single'][-1]) > .02 > np.nanmean(finals['single'][0])
    delta = lambda a, b: np.nanmax(np.abs(finals[a]-finals[b]))
    assert 0 < delta('shorter_dt','shortest_dt') < delta('base','shorter_dt')
    assert delta('base','higher_k') > 0
    print(f'dt changes: {delta("base","shorter_dt"):.6g}, {delta("shorter_dt","shortest_dt"):.6g} m; k change: {delta("base","higher_k"):.6g} m')
    pit = parent/'pit.f32'
    z = np.full((3,3), 3., dtype='<f4'); z[1,1] = 2; z.tofile(pit)
    _, depth = run(pit, parent/'pit', z.shape, **common)
    assert depth[-1][1,1] > .02 and depth[-1][1,1] == np.max(depth[-1])
    _, sampled = run(terrain, parent/'non-aligned-saves', slope.shape, **(common | {'save':7}))
    np.testing.assert_array_equal(sampled[-1], finals['base'])
    for mode, rows, dt in [('mpi', 2, 5), ('sequential', 4, 226)]:
        try:
            run(terrain, parent/'invalid', (rows, 5), mode, dt=dt, save=0)
        except subprocess.CalledProcessError:
            pass
        else:
            raise AssertionError('Accepted an invalid partition or time step')

    src = ROOT/'data/processed/elevation.tif'
    real = parent/'real.f32'
    export_dem(src, real, Window(850, 590, 64, 65))
    compare(real, parent, (65,64), 'crop')
    if full:
        terrain = parent/'territory.f32'
        grid = export_dem(src, terrain)
        compare(terrain, parent, (grid['rows'], grid['cols']), 'territory', rain=60, rain_s=600,
                total=900, dt=15, save=0, initial=0, boundary='free')
        run(terrain, parent/'rss', (grid['rows'],grid['cols']), rain=60, rain_s=600,
            total=900, dt=15, save=0, initial=0, timing=True, boundary='free')
        print((parent/'rss.time').read_text().strip())


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--full', action='store_true')
    p.add_argument('--keep', type=Path, help='New directory to retain all artifacts')
    args = p.parse_args()
    if args.keep:
        args.keep.mkdir()
        checks(args.keep.resolve(), args.full)
    else:
        with TemporaryDirectory(prefix='chacoflood-check-') as temporary:
            checks(Path(temporary), args.full)
