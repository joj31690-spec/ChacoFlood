import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
import numpy as np
from pydantic import BaseModel
from pyproj import Transformer
import rasterio
from rasterio.windows import Window
from rasterio.warp import transform_bounds

from .simulations import classify, encode_categories, lifespan, router as simulation_router

DATA = Path(os.environ.get('CHACOFLOOD_DATA', Path(__file__).resolve().parents[1]/'data'))
Layer = Literal['elevation', 'slope']
DIAGNOSTIC = {
    'd8': ([0,1,2,3,4,5,6,7,8], ['#c9cdd2','#a23529','#ec963d','#b9a02d','#5f8d3c','#21a687','#429ac7','#3653a4','#8e4f9d']),
    'contributing_cells': ([1,10,100,1000], ['#e7f4df','#9ad2bb','#348a8f','#173e62']),
}
app = FastAPI(title='ChacoFlood', lifespan=lifespan)
app.include_router(simulation_router)


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    # Do not echo invalid inputs such as non-finite floats into a JSON response.
    return JSONResponse(status_code=422, content={'detail': [
        {key: e[key] for key in ('loc', 'msg', 'type')} for e in exc.errors()
    ]})


class Sample(BaseModel):
    lat: float
    lon: float
    elevation_m: float
    slope_deg: float | None


@app.get('/api/health')
def health():
    files = ['metadata/terrain.json', 'processed/elevation.tif', 'processed/slope.tif',
             'processed/elevation.png', 'processed/slope.png']
    return {'status': 'ok', 'terrain_ready': all((DATA/f).is_file() for f in files)}


@app.get('/api/terrain')
def terrain():
    path = DATA/'metadata/terrain.json'
    if not health()['terrain_ready']:
        raise HTTPException(503, 'Ejecute scripts/prepare_terrain.py para preparar el terreno.')
    metadata = json.loads(path.read_text())
    for name,(breaks,palette) in DIAGNOSTIC.items():
        if (DATA/f'processed/{name}.tif').is_file():
            metadata['layers'][name] = dict(bounds=metadata['layers']['elevation']['bounds'],
                                            breaks=breaks,palette=palette,min=breaks[0],max=breaks[-1])
    return metadata


@app.get('/api/layers/{layer}.png')
def layer_image(layer: Literal['elevation','slope','d8','contributing_cells']):
    if layer in DIAGNOSTIC:
        path = DATA/f'processed/{layer}.tif'
        if not path.is_file():
            raise HTTPException(404,'Capa no disponible')
        return Response(diagnostic_png(path, path.stat().st_mtime_ns, layer), media_type='image/png')
    path = DATA/f'processed/{layer}.png'
    if not path.is_file():
        raise HTTPException(404, 'Capa no disponible')
    return FileResponse(path, media_type='image/png')


@lru_cache(maxsize=4)
def diagnostic_png(path, revision, name):
    with rasterio.open(path) as src:
        values = src.read(1,masked=True)
        breaks,palette = DIAGNOSTIC[name]
        category = classify(values.data,breaks)
        category[np.ma.getmaskarray(values)] = 0
        # D8 uses 255 for NoData and 0 for no descent.
        if name == 'd8':
            category[values.data > 8] = 0
        return encode_categories(category,list(src.transform)[:6],src.crs,
                                 transform_bounds(src.crs,'EPSG:3857',*src.bounds),palette)


@lru_cache(maxsize=4)
def from_wgs84(target: str):
    return Transformer.from_crs('EPSG:4326', target, always_xy=True)


def pixel(layer: Layer, lat: float, lon: float):
    with rasterio.open(DATA/f'processed/{layer}.tif') as src:
        x, y = from_wgs84(src.crs.to_string()).transform(lon, lat)
        if not (src.bounds.left <= x < src.bounds.right and src.bounds.bottom < y <= src.bounds.top):
            return None
        row, col = src.index(x, y)
        entry = src.read(1, window=Window(col, row, 1, 1), masked=True)[0, 0]
        return None if np.ma.is_masked(entry) or not np.isfinite(entry) else float(entry)


@app.get('/api/sample', response_model=Sample)
def sample(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180)):
    if not health()['terrain_ready']:
        raise HTTPException(503, 'Terreno no disponible')
    z = pixel('elevation', lat, lon)
    if z is None:
        raise HTTPException(404, 'Punto fuera del dominio o sin datos')
    return Sample(lat=lat, lon=lon, elevation_m=z, slope_deg=pixel('slope', lat, lon))
