"""Compare aligned real grids and screen boundary crossings without conditioning ANADEM."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rasterio as rio
from affine import Affine
from rasterio.features import geometry_mask
from rasterio.warp import reproject, Resampling, transform_geom

from check_simulation import run
from prepare_terrain import DIRECTIONS, NODATA, ROOT, terrain_d8


def reaches_aoi(dr, dc, direction, aoi, r, c):
    while 0 <= r < aoi.shape[0] and 0 <= c < aoi.shape[1]:
        if aoi[r,c]:
            return True
        code = direction[r,c]
        if code <= 0:
            break
        r += dr[code-1]; c += dc[code-1]
    return False


def review(directory, padding):
    terrain = ROOT/'data/processed/elevation.tif'
    native = ROOT/'data/raw/anadem_yacuiba_native.tif'
    meta = json.loads((ROOT/'data/metadata/terrain.json').read_text())
    with rio.open(terrain) as src:
        z = src.read(1)
        rows, cols = src.shape
        crs, affine = src.crs, src.transform
    ring = meta['aoi_ring']
    region = transform_geom('EPSG:4326', crs, {'type':'Polygon', 'coordinates':[ring]})
    aoi = geometry_mask([region], z.shape, affine, invert=True)
    with rio.open(ROOT/'data/processed/d8.tif') as src:
        d8 = src.read(1)
    with rio.open(ROOT/'data/processed/contributing_cells.tif') as src:
        acc = src.read(1)
    pad = np.full((rows+padding*2, cols+padding*2), NODATA, np.float32)
    with rio.open(native) as src:
        reproject(rio.band(src, 1), pad, dst_transform=affine*Affine.translation(-padding,-padding),
                  dst_crs=crs, dst_nodata=NODATA, resampling=Resampling.bilinear)
    inner = (slice(padding,-padding), slice(padding,-padding))
    pad[inner] = z  # Preserve the exact operational elevations throughout the overlap.
    extended_aoi = np.zeros(pad.shape, bool); extended_aoi[inner] = aoi
    extended_d8, _, _ = terrain_d8(pad, 30)
    core = np.zeros(pad.shape, bool); core[inner] = True
    dr, dc = zip(*DIRECTIONS)
    border = {}
    for side, offsets in {
        'N': [(padding, c) for c in range(padding, cols+padding)],
        'S': [(rows+padding-1, c) for c in range(padding,cols+padding)],
        'W': [(r, padding) for r in range(padding, rows+padding)],
        'E': [(r, cols+padding-1) for r in range(padding, rows+padding)],
    }.items():
        inward = set()
        outward, acc_side, covered = [], [], 0
        for r, c in offsets:
            ar, ac = r-padding, c-padding
            acc_side.append(int(acc[ar, ac]))
            neighbors = [(r+dy,c+dx) for dy,dx in DIRECTIONS if not core[r+dy,c+dx] and pad[r+dy,c+dx] != NODATA]
            covered += bool(neighbors)
            code = extended_d8[r,c]
            if code > 0 and not core[r+dr[code-1],c+dc[code-1]]:
                outward.append((int(acc[ar,ac]), ar, ac))
            for rr, cc in neighbors:
                code = extended_d8[rr,cc]
                if code > 0 and (rr+dr[code-1],cc+dc[code-1]) == (r,c):
                    inward.add((r,c))
        border[side] = dict(cells=len(offsets), with_exterior=covered, incoming_targets=len(inward),
                            outgoing_cells=len(outward), max_edge_acc=max(acc_side),
                            outlet_max_acc_row_col=max(outward, default=None),
                            incoming_targets_reaching_aoi=sum(reaches_aoi(dr,dc,extended_d8,extended_aoi,r,c) for r,c in inward))
    ar, ac = np.where(aoi)
    sl = (slice(max(0,ar.min()-60),min(rows,ar.max()+61)), slice(max(0,ac.min()-60),min(cols,ac.max()+61)))
    data = [('operational', z, aoi, 'free'), ('extended', pad, extended_aoi, 'free'),
            ('inset', z[sl], aoi[sl], 'free'), ('closed', z, aoi, 'closed')]
    reference = None
    runs = {}
    for name, elevation, mask, boundary in data:
        raw = directory/f'{name}.f32'
        np.where(elevation == NODATA, np.nan, elevation).astype('<f4').tofile(raw)
        frames, depths = run(raw, directory/name, elevation.shape, rain=60, rain_s=600,
                             total=1800, dt=15, loss=20, initial=0, boundary=boundary, save=0)
        d = depths[-1][mask]
        if reference is None:
            reference = d
        runs[name] = dict(shape=elevation.shape, valid_cells=int((elevation != NODATA).sum()),
                          aoi_max_m=float(np.max(d)), aoi_flood_m2=int((d >= .05).sum()*900),
                          aoi_stored_m3=float(d.sum()*900), aoi_max_difference_m=float(np.max(np.abs(d-reference))),
                          aoi_rmse_m=float(np.sqrt(np.mean((d-reference)**2))), domain_outflow_m3=frames[-1]['boundary_m3'])
    return dict(apron_cells=padding, edge=border, aoi_cells=int(aoi.sum()),
                d8_interior_upslope_cells_reaching_aoi_or_inside=int(aoi.sum())+upstream(d8,z,aoi), runs=runs)


def upstream(direction, z, aoi):
    # Trace reachability from low to high so the downstream answer is known first.
    reached = aoi.copy().ravel()
    cols = z.shape[1]
    offsets = [0]+[dr*cols+dc for dr,dc in DIRECTIONS]
    codes = direction.ravel()
    for i in np.argsort(z.ravel(), kind='stable'):
        if codes[i] > 0 and reached[i+offsets[codes[i]]]:
            reached[i] = True
    return int(reached.sum()-aoi.sum())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, help='New JSON report')
    opts = parser.parse_args()
    with TemporaryDirectory(prefix='chacoflood-domain-') as tmp:
        text = json.dumps(review(Path(tmp), 8), indent=2)
    if opts.out:
        with opts.out.open('x') as file:
            file.write(text+'\n')
    print(text)
