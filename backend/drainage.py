"""Input geometry and grid-aligned comparison for the exploratory drain."""
import math
from .performance import identity
from typing import Literal

import numpy as np
from pyproj import Transformer
from pydantic import BaseModel, ConfigDict, Field
from rasterio import Affine


class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    vertices: list[tuple[float, float]] = Field(min_length=2, max_length=256)
    capacity_m3_s: float = Field(ge=0, le=1e6)
    discharge: Literal['internal', 'external'] = 'internal'
    idealized_ascent: bool = False
    ascent_geometry: str | None = Field(None, max_length=64)
    capture_end: int | None = Field(None, ge=1, le=254)
    evacuation_s: float = Field(300, ge=1, le=86400)


class Execution(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['sequential', 'openmp', 'mpi', 'hybrid']
    ranks: int = Field(ge=1, le=128)
    threads: int = Field(ge=1, le=128)


class Evaluation(Proposal):
    execution: Execution | None = None
    profile: Literal['complete','alternatives'] = 'alternatives'
    sources: bool = False


def crossings(a, b, intervals=False):
    """Cells with positive segment length; half-open cells resolve edge ties."""
    knots = [0., 1.]
    for x, y in zip(a,b):
        if x != y:
            for edge in range(math.floor(min(x,y))+1, math.ceil(max(x,y))):
                knots.append((edge-x)/(y-x))
    knots.sort()
    for left,right in zip(knots,knots[1:]):
        if right-left > 1e-12:
            t = (left+right)/2
            cell = tuple(math.floor(x+t*(y-x)) for x,y in zip(a,b))
            yield (*cell,left,right) if intervals else cell


def discretize(proposal, grid, terrain):
    affine = Affine(*grid['affine'])
    forward = Transformer.from_crs('EPSG:4326',grid['crs'],always_xy=True)
    inverse = Transformer.from_crs(grid['crs'],'EPSG:4326',always_xy=True)
    vertices, metric, pixels = [], [], []
    rows, cols = terrain.shape
    split = None
    for index,(lon,lat) in enumerate(proposal.vertices):
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError('Usa vértices WGS84 válidos: longitud y latitud.')
        x,y = forward.transform(lon,lat)
        c,r = (round(v,8) for v in (~affine*(x,y)))  # Submicrometre tie handling after CRS round-trips.
        if not (0 <= r < rows and 0 <= c < cols):
            raise ValueError('Todos los vértices y la descarga deben estar dentro del dominio.')
        if not np.isfinite(terrain[int(r),int(c)]):
            raise ValueError('Algún vértice se encuentra sobre terreno sin datos.')
        if not metric or math.dist((x,y),metric[-1]) > 1e-6:
            vertices.append((lon,lat)); metric.append((x,y)); pixels.append((c,r))
        if index == proposal.capture_end:
            split = len(metric)-1
    if proposal.capture_end is not None and (split is None or not 0 < split < len(metric)-1):
        raise ValueError('Marca un vértice intermedio como final de captación.')
    length = sum(math.dist(a,b) for a,b in zip(metric,metric[1:]))
    if not length:
        raise ValueError('El recorrido necesita dos vértices distintos.')
    c,r = map(int,pixels[-1])
    outlet = r*cols+c
    if proposal.discharge == 'external' and r not in (0,rows-1) and c not in (0,cols-1):
        raise ValueError('Para descargar fuera, selecciona una celda del perímetro del dominio.')
    ordered = {}
    profile = []
    station = capture_length = 0.
    for k,(a,b) in enumerate(zip(pixels,pixels[1:])):
        segment = math.dist(metric[k],metric[k+1])
        capture = split is None or k < split
        for j,i,left,right in crossings(a,b,intervals=True):
            value = float(terrain[i,j])
            if not math.isfinite(value):
                raise ValueError('El trazado atraviesa celdas sin datos.')
            idx = i*cols+j
            profile.append(dict(cell=idx, from_m=station+left*segment, to_m=station+right*segment,
                                elevation_m=value, capture=capture and idx != outlet))
            if capture and idx != outlet:
                ordered[idx] = None
        station += segment
        if capture:
            capture_length = station
    if not ordered:
        raise ValueError('El trazado no tiene celdas de captación distintas de la descarga.')
    def center(idx):
        i,j = divmod(idx,cols)
        return inverse.transform(*(affine*(j+.5,i+.5)))
    def height(p):
        j,i = map(int,p)
        return float(terrain[i,j])
    z0,z1 = height(pixels[0]),height(pixels[-1])
    elevations = [z0,*(x['elevation_m'] for x in profile),z1]
    rises = [b-a for a,b in zip(elevations,elevations[1:]) if b > a]
    key = identity(dict(grid=grid, vertices=proposal.vertices, capture_end=proposal.capture_end, discharge=proposal.discharge))
    return dict(version=2, **proposal.model_dump(), geometry_key=key, vertices_m=metric, crs=grid['crs'],
                capture_cells=list(ordered), outlet_cell=outlet, outlet_center=center(outlet),
                capture_centers=[center(i) for i in ordered], length_m=length,
                capture_length_m=capture_length, conveyance_length_m=length-capture_length,
                capture_vertices=vertices if split is None else vertices[:split+1],
                conveyance_vertices=[] if split is None else vertices[split:],
                profile=[dict(cell=int(pixels[0][1])*cols+int(pixels[0][0]), from_m=0., to_m=0., elevation_m=z0, capture=True),
                         *profile, dict(cell=outlet, from_m=length, to_m=length, elevation_m=z1, capture=False)],
                start_m=z0, end_m=z1, drop_m=z0-z1, ascending_segments=len(rises),
                cumulative_rise_m=sum(rises), max_step_rise_m=max(rises,default=0.))


def capacity_suggestion(samples, cells, area, seconds):
    indices = np.asarray(cells, dtype=np.intp)
    maximum = None
    count = 0
    for time_s, depth in samples:
        values = depth.reshape(-1)[indices]
        if not np.all(np.isfinite(values)):
            continue
        count += 1
        volume = float(values.sum(dtype='f8') * area)
        if maximum is None or volume > maximum[0]:
            maximum = volume,time_s
    return dict(samples=count, evacuation_s=seconds, max_m3=maximum[0] if maximum else None,
                time_s=maximum[1] if maximum else None,
                capacity_m3_s=maximum[0]/seconds if maximum and maximum[0]>0 else None)


def write_contract(path, drain):
    cells = drain['capture_cells']
    path.write_text(f"CHACO-DRAIN-1\n{drain['capacity_m3_s']} {drain['discharge']} {drain['outlet_cell']} {len(cells)}\n"
                    + '\n'.join(map(str,cells))+'\n')


DIFFERENCE_COLORS = ['#89dfd3','#2aa79e','#08716a','#ffd0a3','#ef844c','#b93627']
EXTENT_COLORS = ['#687c9e','#208e79','#dc5936']


def extent_categories(x,y):
    return np.select([x & y, x & ~y, ~x & y], [1,2,3], default=0).astype('u1')


def categories(a,b,kind,cutoff):
    delta = b.astype('f8')-a
    # Fixed magnitude bands keep the scale stable across instants and alternatives.
    mid, high = (60., 300.) if kind == 'duration' else (.05, .20)
    visible = (np.abs(delta) >= cutoff) & (delta != 0)
    weight = 1+(np.abs(delta) >= mid).astype('u1')+(np.abs(delta) >= high).astype('u1')
    return np.where(visible, weight+3*(delta > 0), 0).astype('u1')


def change(a,b):
    return dict(reference=a, intervention=b, delta=b-a,
                reduction_pct=100*(a-b)/a if a > 0 else None)
