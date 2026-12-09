"""Export a small city window for the C++ test, not a flood scenario."""
import json
from pathlib import Path

import numpy as np
from pyproj import Transformer
import rasterio
from rasterio.windows import Window

root = Path(__file__).resolve().parents[1]
cfg = json.loads((root/'config/domain.json').read_text())
size = 64
lat, lon = cfg['center_latlon']
out = root/'results'
out.mkdir(exist_ok=True)
with rasterio.open(root/'data/processed/elevation.tif') as grid:
    x, y = Transformer.from_crs(4326, grid.crs, always_xy=True).transform(lon, lat)
    row, col = grid.index(x, y)
    window = Window(col-size//2, row-size//2, size, size)
    z = grid.read(1, window=window, masked=True)
    if z.shape != (size, size) or z.mask.any():
        raise ValueError('Recorte de prueba incompleto')
    # 1 m²/s test conductance, 5 s, 120 steps, 30 mm/h (hypothetical).
    with (out/'terrain_probe.txt').open('w') as f:
        f.write(f'{size} {size} {grid.res[0]} 1 5 120 {30/3_600_000:.17g}\n')
        np.savetxt(f, z.data, fmt='%.9g')
    (out/'terrain_probe.json').write_text(json.dumps({
        'window_col_row_width_height': list(window.flatten()),
        'crs': grid.crs.to_string(), 'affine': list(grid.window_transform(window))[:6],
        'duration_s': 600, 'rain_mm_h': 30, 'rain_kind': 'hypothetical'
    }, indent=2)+'\n')
