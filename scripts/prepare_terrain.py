"""Extract a native COG window and build the metric and display grids."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image
from pyproj import CRS, Transformer
import rasterio as rio
from rasterio.transform import from_origin, array_bounds
from rasterio.warp import reproject, Resampling, transform_bounds
from rasterio.windows import Window, from_bounds

ROOT = Path(__file__).resolve().parents[1]
NODATA = -9999.0
DIRECTIONS = [(0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1)]
PALETTES = {
    'elevation': ['#354e72', '#537d90', '#91aa87', '#e2c687', '#b5684c', '#f6e3ce'],
    'slope': ['#e7f0e8', '#a0c9c1', '#65a3aa', '#48738f', '#3d4a72', '#322741'],
}


def save_tif(path, values, transform, crs, unit, source, nodata=NODATA):
    with rio.open(path, 'w', driver='GTiff', width=values.shape[1], height=values.shape[0],
                  count=1, dtype=values.dtype, crs=crs, transform=transform, nodata=nodata,
                  compress='deflate', tiled=True) as dst:
        dst.write(values, 1)
        dst.set_band_unit(1, unit)
        dst.update_tags(source=source)


def download(cfg, raw, metric_bounds):
    url = cfg['source']['url']
    with rio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_TIMEOUT='180',
                 GDAL_HTTP_MAX_RETRY='2', GDAL_HTTP_MERGE_CONSECUTIVE_RANGES='NO',
                 CPL_VSIL_CURL_USE_HEAD='YES'):
        with rio.open('/vsicurl/' + url) as src:
            l, b, r, t = transform_bounds(cfg['crs'], src.crs, *metric_bounds)
            w = from_bounds(l, b, r, t, src.transform)
            x, y = math.floor(w.col_off)-4, math.floor(w.row_off)-4
            w = Window(x, y, math.ceil(w.col_off+w.width)+4-x, math.ceil(w.row_off+w.height)+4-y)
            if w.intersection(Window(0, 0, src.width, src.height)) != w:
                raise ValueError('El dominio queda fuera del producto original')
            values = src.read(1, window=w, masked=True).astype('float32').filled(NODATA)
            info = {'remote_shape': list(src.shape), 'crs': src.crs.to_string(),
                    'resolution': list(src.res), 'remote_nodata': src.nodata,
                    'window_col_row_width_height': list(w.flatten()), 'remote_tags': src.tags()}
            native_transform, native_crs = src.window_transform(w), src.crs
    if not np.any(np.isfinite(values) & (values != NODATA)):
        raise ValueError('El recorte no contiene elevaciones válidas')
    values[~np.isfinite(values)] = NODATA
    tmp = raw.with_suffix('.part.tif')
    save_tif(tmp, values, native_transform, native_crs, 'm', url)
    tmp.replace(raw)
    raw.with_suffix('.json').write_text(json.dumps(info, indent=2) + '\n')


def stats(z, nodata=NODATA):
    v = z[np.isfinite(z) & (z != nodata)]
    if not v.size:
        raise ValueError('Ráster sin datos válidos')
    return dict(min=float(v.min()), max=float(v.max()), median=float(np.median(v)),
                p95=float(np.percentile(v, 95)), valid=int(v.size), nodata=int(z.size-v.size))


def terrain_d8(z, dx):
    """Strict descent on unfilled terrain. Accumulation includes the cell itself."""
    rows, cols = z.shape
    v = z != NODATA
    p = np.pad(z, 1, constant_values=NODATA)
    steepest = np.zeros(z.shape, np.float64)
    direction = np.zeros(z.shape, np.int16)
    for code, (dr, dc) in enumerate(DIRECTIONS, 1):
        n = p[1+dr:1+dr+rows, 1+dc:1+dc+cols]
        g = (z.astype(np.float64)-n) / (dx * math.hypot(dr, dc))
        take = v & (n != NODATA) & (g > steepest)
        steepest[take], direction[take] = g[take], code
    order = np.argsort(z.ravel(), kind='stable')[::-1][:int(v.sum())]
    acc = v.astype(np.int32).ravel()
    offsets = [0] + [dr*cols+dc for dr, dc in DIRECTIONS]
    codes = direction.ravel()
    for i in order:
        if codes[i]:
            acc[i+offsets[codes[i]]] += acc[i]
    # Strict local minima, not a depression extent or a filled drainage network.
    strict = v.copy()
    for dr, dc in DIRECTIONS:
        n = p[1+dr:1+dr+rows, 1+dc:1+dc+cols]
        strict &= (n != NODATA) & (z < n)
    assert int(acc[(direction == 0).ravel()].sum(dtype=np.int64)) == int(v.sum())
    direction[~v] = -9999
    acc[~v.ravel()] = -9999
    minima = strict.astype(np.int16)
    minima[~v] = -9999
    return direction, acc.reshape(z.shape), minima


def web_image(path, z, transform, crs, palette, lo, hi):
    bounds = transform_bounds(crs, 'EPSG:3857', *array_bounds(*z.shape, transform))
    l, b, r, t = bounds
    h, w = z.shape
    dest = np.full((h, w), NODATA, np.float32)
    reproject(z, dest, src_transform=transform, src_crs=crs, src_nodata=NODATA,
              dst_transform=from_origin(l, t, (r-l)/w, (t-b)/h), dst_crs='EPSG:3857',
              dst_nodata=NODATA, resampling=Resampling.bilinear)
    colors = np.array([tuple(bytes.fromhex(c[1:])) for c in palette])
    x = np.clip((dest-lo)/max(hi-lo, 1e-6), 0, 1)
    rgba = np.stack([np.interp(x, np.linspace(0, 1, len(colors)), channel)
                     for channel in colors.T] + [(dest != NODATA)*255], axis=-1)
    Image.fromarray(rgba.astype(np.uint8)).save(path)
    return transform_bounds('EPSG:3857', 'EPSG:4326', *bounds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT/'config/domain.json')
    parser.add_argument('--download', action='store_true', help='Read only the configured COG window')
    args = parser.parse_args()
    cfg = json.loads(args.config.read_text())
    raw = ROOT/'data/raw/anadem_yacuiba_native.tif'
    out, meta = ROOT/'data/processed', ROOT/'data/metadata'
    for path in (raw.parent, out, meta):
        path.mkdir(parents=True, exist_ok=True)
    crs, dx = cfg['crs'], cfg['cell_m']
    target = CRS(crs)
    if not target.is_projected or any(a.unit_conversion_factor != 1 for a in target.axis_info[:2]) or dx <= 0:
        raise ValueError('Se requiere un CRS proyectado en metros y celda positiva')
    l, b, r, t = transform_bounds('EPSG:4326', crs, *cfg['domain_wgs84'])
    il, ib, ir, it = math.floor(l/dx), math.floor(b/dx), math.ceil(r/dx), math.ceil(t/dx)
    transform = from_origin(il*dx, it*dx, dx, dx)
    z = np.full((it-ib, ir-il), NODATA, np.float32)
    if args.download:
        download(cfg, raw, array_bounds(*z.shape, transform))
    if not raw.is_file():
        parser.error('Falta el recorte nativo; ejecute con --download')
    native_info = json.loads(raw.with_suffix('.json').read_text())
    with rio.open(raw) as src:
        if src.tags().get('source') != cfg['source']['url']:
            raise ValueError('El recorte local no corresponde a la fuente configurada')
        native_info.update(stats=stats(src.read(1)), shape=list(src.shape), bounds=list(src.bounds),
                           sha256=hashlib.sha256(raw.read_bytes()).hexdigest())
        reproject(rio.band(src, 1), z, dst_transform=transform, dst_crs=crs, dst_nodata=NODATA,
                  resampling=Resampling.bilinear)
    if np.any(z == NODATA):
        raise ValueError('El dominio métrico no tiene cobertura completa; revise el recorte')
    gy, gx = np.gradient(z, dx)
    slope = np.degrees(np.arctan(np.hypot(gx, gy))).astype(np.float32)
    direction, acc, minima = terrain_d8(z, dx)
    for key, values, unit in [('elevation', z, 'm'), ('slope', slope, 'degree'),
                              ('d8', direction, 'code'), ('contributing_cells', acc, 'cell'),
                              ('local_minima', minima, 'boolean')]:
        save_tif(out/f'{key}.tif', values, transform, crs, unit, cfg['source']['url'])
    layers = {}
    for key, v, lo, hi in [('elevation', z, float(z.min()), float(z.max())), ('slope', slope, 0, 45)]:
        bounds = web_image(out/f'{key}.png', v, transform, crs, PALETTES[key], lo, hi)
        layers[key] = dict(palette=PALETTES[key], min=lo, max=hi, bounds=bounds, stats=stats(v))
    bounds = array_bounds(*z.shape, transform)
    l, b, r, t = bounds
    xy = Transformer.from_crs(crs, 'EPSG:4326', always_xy=True)
    ring = [xy.transform(x, y) for x, y in [(l, b), (r, b), (r, t), (l, t), (l, b)]]
    al, ab, ar, at = cfg['aoi_wgs84']
    to_utm = Transformer.from_crs('EPSG:4326', crs, always_xy=True)
    center_x, center_y = to_utm.transform(*cfg['center_latlon'][::-1])
    row, col = rio.transform.rowcol(transform, center_x, center_y)
    western = z[:, :z.shape[1]//3]
    eastern = z[:, -z.shape[1]//3:]
    payload = dict(cfg, layers=layers, native=native_info, grid=dict(rows=z.shape[0], cols=z.shape[1],
                   cells=z.size, bounds_m=bounds, affine=list(transform)[:6], area_km2=z.size*dx**2/1e6),
                   domain_ring=ring, aoi_ring=[(al, ab), (ar, ab), (ar, at), (al, at), (al, ab)],
                   diagnostics=dict(d8_max_cells=int(acc.max()), d8_no_descent=int((direction==0).sum()),
                                    strict_local_minima=int(minima.sum()), west_median_m=float(np.median(western)),
                                    east_median_m=float(np.median(eastern)), center_m=float(z[row, col])))
    (meta/'terrain.json').write_text(json.dumps(payload, indent=2, allow_nan=False) + '\n')
    print(json.dumps({k: payload[k] for k in ('grid', 'diagnostics')}, indent=2))


if __name__ == '__main__':
    main()
