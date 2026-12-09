"""Export a GeoTIFF (or aligned window) for the independent C++ simulator."""
import argparse
import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window


def export_dem(source, output, window=None):
    with rasterio.open(source) as src:
        transform = src.transform if window is None else src.window_transform(window)
        if (not src.crs or not src.crs.is_projected or src.crs.linear_units_factor[1] != 1
                or transform.b or transform.d or transform.a <= 0 or transform.a != -transform.e):
            raise ValueError('Se requiere un GeoTIFF proyectado en metros y celdas cuadradas sin rotación')
        z = src.read(1, window=window, masked=True).astype('<f4').filled(np.nan)
        z[~np.isfinite(z)] = np.nan
        meta = dict(crs=src.crs.to_string(), affine=list(transform)[:6], rows=z.shape[0],
                    cols=z.shape[1], cell_m=transform.a, valid_cells=int(np.isfinite(z).sum()),
                    source=src.tags().get('source'), terrain_dtype='<f4', nodata='NaN', depth_unit='m')
    with output.open('xb') as file:
        z.tofile(file)
    with output.with_suffix('.json').open('x') as file:
        json.dump(meta, file, indent=2)
    return meta


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('geotiff', type=Path)
    parser.add_argument('binary', type=Path)
    parser.add_argument('--window', type=int, nargs=4, metavar=('COL', 'ROW', 'WIDTH', 'HEIGHT'))
    args = parser.parse_args()
    print(json.dumps(export_dem(args.geotiff, args.binary, Window(*args.window) if args.window else None)))
