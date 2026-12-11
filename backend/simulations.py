"""One local simulation at a time, with persistent and immutable completed runs."""
import asyncio
from contextlib import asynccontextmanager
import csv
from datetime import datetime, timezone
import fcntl
import hashlib
from functools import lru_cache
from io import BytesIO
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import socket
from tempfile import NamedTemporaryFile, TemporaryDirectory
import time
from typing import Literal
from uuid import UUID, uuid4
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, FileResponse
import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from rasterio import Affine, open as open_raster
from rasterio.features import geometry_mask
from rasterio.io import MemoryFile
from rasterio.transform import array_bounds, from_bounds, rowcol
from rasterio.warp import Resampling, reproject, transform_bounds, transform_geom
from pyproj import Transformer

from scripts.export_simulation_dem import export_dem
from .drainage import (Proposal, Evaluation, Execution, discretize, write_contract, categories, capacity_suggestion,
                       change, extent_categories, DIFFERENCE_COLORS, EXTENT_COLORS)
from .resources import available_resources, local_mpi_flags, MAX_RANKS, MAX_THREADS
from .deployment import (MODE, REMOTE, check_allocation, infrastructure_snapshot, launch_flags,
                         mpi_hosts, probe, worker_probe, scientific_sources, scientific_digest, threading_environment)
from .performance import allocation_problem, compare, identity, positive, scenario_work, SCOPE
from . import alternatives as screening
from . import urban, stormwater
from .urban import UrbanOptions

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get('CHACOFLOOD_DATA', ROOT/'data')).resolve()
RESULTS = Path(os.environ.get('CHACOFLOOD_RESULTS', ROOT/'results/simulations')).resolve()
BUILD = Path(os.environ.get('CHACOFLOOD_ENGINE', ROOT/'engine/build')).resolve()
CONFIG = Path(os.environ.get('CHACOFLOOD_SIM_CONFIG', ROOT/'config/simulation.json'))
THRESHOLDS = [.05, .15, .30, .60, 1.]
COLORS = ['#99d9ea', '#54b6d8', '#268cc0', '#235dc0', '#253785']
SOURCES = ('highlands', 'urban', 'other', 'initial')
FIELDS = {
    'peak': ('m', 'Máximo de profundidades en los pasos numéricos'),
    'peak-time': ('s', 'Primer paso en alcanzar la profundidad máxima'),
    'transit': ('m³', 'Mitad de entradas más salidas, integrada durante el evento'),
    'arrival': ('s', 'Primer estado con profundidad ≥ 0,05 m; NaN si nunca se alcanza'),
    'duration': ('s', 'Tiempo con profundidad ≥ 0,05 m, interpolación lineal entre pasos'),
    'east': ('m³/s', 'Componente este de malla promediada en el intervalo'),
    'north': ('m³/s', 'Componente norte de malla promediada en el intervalo'),
    'activity': ('m³/s', 'Mitad de entradas más salidas por segundo en el intervalo'),
    'origin': ('1', 'Fracción del agua almacenada atribuida a lluvia sobre la serranía'),
    **{f'source{i}': ('m³', f'Volumen almacenado por mezcla proporcional: {name}') for i,name in enumerate(SOURCES)},
}
LAYER_STYLES = {
    'peak': (THRESHOLDS, COLORS),
    'transit': ([.1, 1, 10, 100, 1000], ['#ffe2a0','#ffb83b','#f47824','#c44729','#791a35']),
    'origin': ([0, .25, .5, .75, .9], ['#f3ef9e','#c9cf5b','#83aa40','#397839','#165443']),
    'arrival': ([0, 300, 900, 1800, 3600], ['#fee391','#fdbb84','#fc8d59','#d7301f','#7f0000']),
    'duration': ([.001, 60, 300, 900, 1800], ['#eedbf9','#ca96df','#9f59c5','#743694','#471961']),
}
MODES = {'sequential':'Secuencial', 'openmp':'OpenMP', 'mpi':'OpenMPI', 'hybrid':'Híbrida'}
router = APIRouter(prefix='/api/simulations')
task = None
child = None
active = None
stopping = False
RESERVE_BYTES = 2 * 1024**3
batch = None
batch_task = None
planning = False
RUN_ID = re.compile(r'[0-9a-f]{32}')


class Scenario(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    profile: Literal['custom','complete','performance','alternatives'] = 'custom'
    rain_mm_h: float = Field(60, ge=0, le=500)
    rain_minutes: float = Field(10, ge=0, le=180)
    total_minutes: float = Field(30, gt=0, le=180)
    loss_pct: float = Field(20, ge=0, le=100)
    initial_m: float = Field(0, ge=0, le=5)
    k: float = Field(1, ge=.000001, le=100)
    dt_s: float = Field(15, ge=.1, le=300)
    save_s: int = Field(120, ge=0, le=10800)
    boundary: Literal['free', 'closed', 'stage'] = 'free'
    stage_m: float = Field(0, ge=-10000, le=10000)
    domain: str = 'yacuiba'
    mode: Literal['sequential','openmp','mpi','hybrid'] = 'sequential'
    ranks: int = Field(1, ge=1, le=MAX_RANKS)
    threads: int = Field(1, ge=1, le=MAX_THREADS)
    rain_region: Literal['all','highlands','urban'] = 'all'
    vectors: bool = True
    transit: bool = True
    temporal: bool = True
    sources: bool = True
    images: bool = True
    urban: UrbanOptions | None = None

    @model_validator(mode='after')
    def consistent(self):
        step = self.urban.max_dt_s if self.urban else self.dt_s
        if self.profile == 'complete':
            self.vectors = self.transit = self.temporal = self.sources = self.images = True
            self.save_s = self.save_s or max(120, math.ceil(step))
        elif self.profile in ('performance','alternatives'):
            self.save_s = 0
            self.vectors = self.transit = False
            self.temporal = self.images = self.profile == 'alternatives'
            if self.profile == 'performance' or 'sources' not in self.model_fields_set:
                self.sources = False
        if self.rain_minutes > self.total_minutes:
            raise ValueError('La lluvia no puede durar más que el escenario.')
        if self.total_minutes*60 < .001 or (not self.urban and self.total_minutes*60/step > 3600):
            raise ValueError('Ajusta la duración o el paso temporal. Se permiten hasta 3.600 pasos.')
        if self.save_s and self.save_s < step:
            raise ValueError('El intervalo de guardado debe ser igual o mayor al paso temporal.')
        if self.mode == 'sequential' and (self.ranks, self.threads) != (1,1):
            raise ValueError('La modalidad secuencial usa un proceso y un hilo.')
        if self.mode == 'openmp' and (self.ranks != 1 or self.threads < 2):
            raise ValueError('OpenMP usa un proceso y al menos dos hilos.')
        if self.mode == 'mpi' and (self.ranks < 2 or self.threads != 1):
            raise ValueError('OpenMPI usa al menos dos ranks y un hilo por rank.')
        if self.mode == 'hybrid' and (self.ranks < 2 or self.threads < 2):
            raise ValueError('La modalidad híbrida usa al menos dos ranks y dos hilos por rank.')
        return self


def configuration():
    cfg = json.loads(CONFIG.read_text())
    if 'rain_regions' not in cfg and CONFIG.resolve() != ROOT/'config/simulation.json':
        cfg['rain_regions'] = json.loads((ROOT/'config/simulation.json').read_text())['rain_regions']
    return cfg


def program(mode):
    return BUILD/('simulate' + {'sequential':'', 'openmp':'-omp', 'mpi':'-mpi', 'hybrid':'-mpi'}[mode])


def ready(mode):
    return os.access(program(mode), os.X_OK) and (mode not in ('mpi','hybrid') or bool(shutil.which('mpirun')))


def save_json(path, payload):
    with NamedTemporaryFile(mode='w', dir=path.parent, suffix='.tmp', encoding='utf-8', delete=False) as file:
        tmp = Path(file.name)
        try:
            json.dump(payload, file, ensure_ascii=False, allow_nan=False)
            file.flush()
            os.fsync(file.fileno())
            file.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def load_json(path):
    return json.loads(path.read_text())


def read_csv(path, strings=()):
    with path.open() as file:
        return [{k: v if k in strings else float(v) for k,v in row.items()} for row in csv.DictReader(file)]


def raw_file(directory, frame, count):
    return (directory/'output/final.f64', '<f8') if frame == count-1 else (directory/f'output/depth-{frame}.f32', '<f4')


def raster_depth(directory, frame, count, grid):
    path, dtype = raw_file(directory, frame, count)
    return np.memmap(path, dtype=dtype, mode='r', shape=(grid['rows'], grid['cols']))


def polygon_mask(ring, grid):
    geom = transform_geom('EPSG:4326', grid['crs'], {'type':'Polygon', 'coordinates':[ring]})
    return geometry_mask([geom], (grid['rows'],grid['cols']), Affine(*grid['affine']), invert=True)


def rain_mask(grid, z, regions):
    labels = np.full(z.shape, 2, dtype=np.uint8)
    valid = np.isfinite(z)
    for i, name in enumerate(SOURCES[:2]):  # Urban takes precedence if the configured polygons overlap.
        spec = regions[name]
        mask = polygon_mask(spec['ring'], grid) & valid & (z >= spec.get('min_elevation_m', -np.inf))
        labels[mask] = i
    return labels


def finish(directory, grid, ring, threshold, measurements=None):
    result = directory/'output'
    if not (result/'complete').is_file():
        raise RuntimeError('El motor no completó la escritura de los resultados.')
    frames = read_csv(result/'frames.csv')
    ranks = read_csv(result/'ranks.csv', ('host',))
    for rank in ranks:
        i = int(rank['rank'])
        rank['role'] = ('Master' if rank['host']==ranks[0]['host'] else 'Worker') if REMOTE else (
            ('Master' if i == 0 else f'Worker {i}') if len(ranks) > 1 else 'Proceso local')
    transform = Affine(*grid['affine'])
    metric_bounds = array_bounds(grid['rows'], grid['cols'], transform)
    crs = grid['crs']
    web = transform_bounds(crs, 'EPSG:3857', *metric_bounds)
    bounds = transform_bounds('EPSG:3857', 'EPSG:4326', *web)
    l,b,r,t = metric_bounds
    xy = Transformer.from_crs(crs, 'EPSG:4326', always_xy=True)
    domain_ring = [xy.transform(x,y) for x,y in ((l,b),(r,b),(r,t),(l,t),(l,b))]
    mask = polygon_mask(ring, grid)
    analysis = load_json(result/'analysis.json')
    labels = np.memmap(result/'regions.u8', mode='r', dtype='u1', shape=mask.shape)
    area = grid['cell_m']**2
    urban_run = load_json(result/'urban.json') if (result/'urban.json').is_file() else None
    residual = np.memmap(result/'residual-area.f64',dtype='<f8',mode='r',shape=mask.shape)[mask] if urban_run else None
    valid = np.isfinite(raster_depth(directory, len(frames)-1, len(frames), grid))
    region = analysis['region']
    exposed = valid if region < 0 else valid & (labels == region)
    exposed_cells = int(exposed.sum())
    aoi_exposed = int((exposed & mask).sum())
    source_budget = read_csv(result/'sources.csv') if analysis['sources'] else []
    for i, frame in enumerate(frames):
        depth = raster_depth(directory, i, len(frames), grid)[mask]
        valid_depth = np.isfinite(depth)
        depth = depth[valid_depth]
        areas = residual[valid_depth] if urban_run else None
        frame['aoi'] = (dict(stored_m3=float(np.dot(depth.astype('f8'),areas)) if urban_run else float(depth.sum(dtype=np.float64)*area),
                             max_m=float(depth.max()), flood_m2=float(areas[depth>=threshold].sum()) if urban_run else int(np.count_nonzero(depth >= threshold))*area,
                             rain_m3=frame['rain_m3']*aoi_exposed/exposed_cells if exposed_cells else 0) if depth.size else None)
        if source_budget:
            frame['source_budget'] = source_budget[i*4:i*4+4]
            if frame['aoi'] is not None:
                frame['aoi']['source_m3'] = [float(np.nansum(field(directory, grid, f'source{s}', i)[mask], dtype=np.float64))
                                             for s in range(4)]
    scenario = state_for(directory)['scenario']
    analysis['images'] = scenario.get('images', True)
    metadata = state_for(directory)
    drainage = metadata.get('drainage')
    if drainage:
        series = read_csv(result/'drainage.csv')
        captured = series[-1]['cumulative_m3'] if series else 0.
        capacity = drainage['capacity_m3_s']
        details = dict(captured_m3=captured, internal_m3=captured if drainage['discharge']=='internal' else 0.,
                       external_m3=captured if drainage['discharge']=='external' else 0.,
                       active_s=series[-1]['active_s'] if series else 0.,
                       at_capacity_steps=sum(int(row['at_capacity']) for row in series),
                       mean_m3_s=captured/frames[-1]['time_s'],
                       utilization_pct=100*captured/(frames[-1]['time_s']*capacity) if capacity else None,
                       source_m3=[sum(row[f'source{i}_m3'] for row in series) for i in range(4)] if analysis['sources'] else None)
    else:
        details = None
    last = frames[-1]
    rain = dict(region=scenario['rain_region'], area_m2=exposed_cells*area, aoi_area_m2=aoi_exposed*area,
                intensity_mm_h=scenario['rain_mm_h'], duration_s=scenario['rain_minutes']*60,
                accumulated_mm=scenario['rain_mm_h']*scenario['rain_minutes']/60,
                gross_m3=last['rain_m3'], losses_m3=last['infiltration_m3'], effective_m3=last['rain_m3']-last['infiltration_m3'])
    layers = {name:dict(unit=FIELDS[name][0], method=FIELDS[name][1], breaks=breaks, palette=palette)
              for name,(breaks,palette) in LAYER_STYLES.items()
              if analysis[{'origin':'sources','transit':'transit'}.get(name,'temporal')]}
    payload = dict(frames=frames, ranks=ranks, grid=grid, bounds=bounds, web_bounds=web, deployment=MODE,
                                            domain_ring=domain_ring, threshold_m=threshold,
                                            palette=COLORS, breaks_m=THRESHOLDS, analysis=analysis, rain=rain,
                                           layers=layers, aoi_ring=ring, scenario=scenario,
                                            simultaneous=load_json(result/'simultaneous.json') if (result/'simultaneous.json').exists() else None,
                                            reference_id=metadata.get('reference_id'), replay_of=metadata.get('replay_of'),
                                              drainage=drainage, drainage_summary=details)
    if urban_run:
        urban_run.update(metadata['urban_network'])
        urban_run['frames'] = read_csv(result/'road-frames.csv')
        geo = urban.geometry(urban.archive(RESULTS,None,urban_run['geometry'],'geojson'),urban_run['geometry'])
        lens = np.array([f['properties']['length_m'] for f in geo['features'] if 'length_m' in f['properties']])
        urban_run['total_length_m'] = float(lens.sum())
        peak = urban.numeric(result,'road-peak',urban_run['controls'])
        duration = urban.numeric(result,'road-duration',urban_run['controls'])
        urban_run['event_length_m'] = None if peak is None else float(lens[peak[:len(lens)]>=threshold].sum())
        urban_run['event_segments'] = None if peak is None else int(np.count_nonzero(peak[:len(lens)]>=threshold))
        urban_run['max_depth_m'] = None if peak is None else float(peak.max())
        urban_run['max_duration_s'] = None if duration is None else float(duration.max())
        payload['urban'] = urban_run
    if metadata.get('stormwater'):
        payload.update(stormwater=metadata['stormwater'],stormwater_summary=load_json(result/'stormwater.json'))
    if measurements:
        payload['performance'] = performance_for(directory, payload, measurements)
    save_json(directory/'result.json', payload)


def digest_file(path):
    if path is None:
        return None
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):
            digest.update(chunk)
    return digest.hexdigest()


def performance_for(directory, result, measurement):
    output = directory/'output'
    timing = output/'timing.csv'
    if not timing.is_file():
        return None
    with timing.open() as stream:
        row = next(csv.DictReader(stream),{})
    if row.get('scope') != SCOPE:
        return None
    def seconds(key):
        try:
            value = float(row[key])
        except (KeyError, ValueError, TypeError):
            return None
        return value if positive(value) else None
    ranks = result['ranks']
    placement = output/'placement.csv'
    if placement.is_file():
        with placement.open() as stream:
            by_rank = {int(x['rank']):x for x in csv.DictReader(stream)}
        for r in ranks:
            entry = by_rank.get(int(r['rank']))
            if entry:
                r['rss_kib'] = int(entry['rss_kib']) if int(entry['rss_kib'])>=0 else None
                r['affinity'] = [int(i) for i in entry['affinity'].split(';') if i]
    scenario = result['scenario']
    hosts = sorted({r['host'] for r in ranks})
    actual = int(sum(r['threads'] for r in ranks))
    inputs = measurement['inputs']
    build = measurement['build'] | {k:row.get(k) for k in ('source','compiler','flags')}
    if any(build[k]!=measurement['build'][k] for k in ('source','compiler','flags')):
        raise RuntimeError('La identidad emitida por el motor no coincide con la construcción verificada.')
    work = scenario_work(scenario,result['grid'],result,inputs,build['source']) if build['source'] else None
    resources = measurement['resources']
    overflow = actual>resources['recommended']
    nodes = measurement.get('nodes',[])
    expected = [n['host'] for n in nodes for _ in range(n['ranks'])]
    topology_ok = (len(ranks)==scenario['ranks'] and all(r['threads']==scenario['threads'] and r.get('affinity') for r in ranks)
                   and ([r['host'] for r in ranks]==expected if nodes else len(hosts)==1) and not overflow)
    environment = dict(**measurement['context'], **measurement['infrastructure'],
                       compiler=build['compiler'], flags=build['flags'], launcher_mpi=resources['mpi_version'],
                       cpu_affinity=resources['affinity'], cpu_quota=resources['cpu_quota'],
                       cpu_logical=resources['logical_cpus'])
    gaps = measurement['infrastructure_gaps']
    if not build['compiler'] or not build['flags']:
        gaps.append('build')
    policy = 'distributed-scheduler-v1' if nodes else 'local-disjoint-ranks-v1'
    return dict(scope=SCOPE, kernel_s=seconds('kernel_s'), engine_s=seconds('engine_s'),
                resources=actual or None, requested=scenario['ranks']*scenario['threads'],
                oversubscribed=overflow, topology_verified=topology_ok, hosts=hosts, build=build,
                binary_sha256=measurement['binary'], work=work, scenario_hash=identity(work) if work else None,
                 deployment=MODE, nodes=nodes, placement_policy=policy, environment=environment,
                  environment_hash=identity(environment) if not gaps else None, infrastructure_gaps=gaps,
                  scientific_files=measurement['scientific_files'], experiment=measurement['experiment'] | dict(
                      observed_row_blocks=[[int(r['start_row']),int(r['rows'])] for r in ranks]),
                  breakdown_scope=row.get('breakdown_scope'))


async def stop_child(process):
    if process.returncode is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            await asyncio.wait_for(process.wait(), 5)
        except asyncio.TimeoutError:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()


@asynccontextmanager
async def lifespan(app):
    global stopping
    stopping = False
    RESULTS.mkdir(parents=True, exist_ok=True)
    lease = os.open(RESULTS,os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(lease,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('El catálogo ya está en uso. Detén el otro entorno de ChacoFlood.') from exc
        yield
    finally:
        try:
            stopping = True
            if child:
                await stop_child(child)
            if task:
                await task
            if batch_task:
                await batch_task
        finally:
            os.close(lease)


async def execute(directory, state, p, dem, cfg, original=None):
    global child, active
    status = directory/'status.json'
    started = time.perf_counter()
    try:
        with TemporaryDirectory(prefix='inputs-', dir=directory) as tmp:
            raw = Path(tmp)/'terrain.f32'
            mask = Path(tmp)/'regions.u8'
            if original:
                source, baseline = original
                grid, ring = baseline['grid'], baseline['aoi_ring']
                raw, mask = source/'output/terrain.f32', source/'output/regions.u8'
                regions = load_json(source/'output/regions.json') if (source/'output/regions.json').exists() else None
                # The previous engine snapshots use grid.json, not terrain.json.
            else:
                ring = load_json(DATA/'metadata/terrain.json')['aoi_ring']
                grid = await asyncio.to_thread(export_dem, dem, raw)
                regions = cfg['rain_regions']
                def prepare_inputs():
                    z = np.memmap(raw, dtype='<f4', mode='r', shape=(grid['rows'],grid['cols']))
                    rain_mask(grid, z, regions).tofile(mask)
                    grid.update(domain=p.domain, terrain_sha256=hashlib.sha256(z).hexdigest())
                    save_json(raw.with_suffix('.json'), grid)
                await asyncio.to_thread(prepare_inputs)
            if stopping:
                raise RuntimeError('Se detuvo el servicio antes de iniciar el motor.')
            args = [program(p.mode), raw, directory/'output', grid['rows'], grid['cols'], grid['cell_m'],
                    p.rain_mm_h, p.rain_minutes*60, p.total_minutes*60, p.loss_pct, p.initial_m,
                     p.k, p.urban.max_dt_s if p.urban else p.dt_s, p.save_s,
                     p.stage_m if p.boundary == 'stage' else p.boundary, p.threads]
            args += ['--mask', mask, '--region', p.rain_region]
            args += [f'--{option}' for option in ('vectors','transit','temporal','sources') if getattr(p,option)]
            aoi = contract = blocks = None
            if p.urban:
                if original:
                    manifest = original[1]['urban']
                    state['urban_network'] = {k:manifest[k] for k in ('network','geometry','terrain','osm','mask','version','graph')}
                    net = urban.archive(RESULTS,None,manifest['network'],'txt')
                    urban.archive(RESULTS,None,manifest['geometry'],'geojson')
                else:
                    manifest, files = urban.bundle(DATA,p.urban)
                    state['urban_network'] = manifest
                    net = urban.archive(RESULTS,*files['txt'],'txt')
                    urban.archive(RESULTS,*files['geojson'],'geojson')
                if grid['terrain_sha256'] != manifest['terrain']:
                    raise RuntimeError('La red vial corresponde a otro terreno. Regenera la red y verifica el DEM.')
                args += ['--urban-network',net,'--urban-dv',p.urban.dv,'--urban-dx',p.urban.dx]
                if p.urban.elevation=='bilinear': args += ['--urban-bilinear']
                if not p.urban.limited_contacts: args += ['--urban-open-contacts']
                blocks = cfg.get('urban_blocks',{}).get(str(p.ranks))
                if blocks and p.ranks > 1:
                    args.insert(16,','.join(map(str,blocks)))
                else:
                    blocks = None
            if p.temporal and not p.urban:
                aoi = Path(tmp)/'aoi.u8'
                await asyncio.to_thread(lambda: polygon_mask(ring,grid).astype('u1').tofile(aoi))
                args += ['--aoi-mask',aoi]
            if state.get('drainage'):
                contract = Path(tmp)/'drainage.txt'
                write_contract(contract,state['drainage'])
                args += ['--drainage',contract]
            collector = state.get('stormwater')
            if collector:
                contract = Path(tmp)/'stormwater.txt'
                stormwater.write_contract(contract,collector)
                args += ['--stormwater',contract]
            resources = available_resources()
            env = dict(os.environ, CHACOFLOOD_LOCAL_CPUS=','.join(map(str,resources['affinity'])))
            placement, nodes = [], []
            if REMOTE and p.ranks > 1:
                placement, nodes = await asyncio.to_thread(check_allocation,p.ranks,p.threads)
                env.pop('CHACOFLOOD_LOCAL_CPUS',None)
            drain = state.get('drainage')
            def identify_inputs():
                if p.urban and digest_file(net)!=manifest['network']:
                    raise ValueError('El contrato vial archivado no coincide con su huella.')
                engines = {mode:program(mode) for mode in ('sequential','openmp','mpi')}
                infrastructure,gaps = infrastructure_snapshot(resources,engines,nodes)
                binary = digest_file(program(p.mode))
                runtime = infrastructure['engines'].get('mpi' if p.mode=='hybrid' else p.mode)
                if not isinstance(runtime,dict) or runtime.get('binary')!=binary:
                    raise ValueError('No se pudo verificar el binario que se va a ejecutar.')
                files = scientific_sources()
                expected = scientific_digest(files)
                if not runtime.get('build') or runtime['build']['source']!=expected:
                    raise ValueError('El motor seleccionado no corresponde a las fuentes instaladas. Reconstruye la familia de ejecutables.')
                if any(not isinstance(item,dict) or not item.get('build') or
                       any(item['build'][key]!=runtime['build'][key] for key in ('source','compiler','flags'))
                       for item in (infrastructure['engines'].get(mode) for mode in engines)):
                    gaps.append('build_family')
                contract_hash = identity(contract.read_text().split()) if contract else None
                cpu = next((line.split(':',1)[1].strip() for line in Path('/proc/cpuinfo').read_text().splitlines()
                             if line.startswith('model name')),None)
                return dict(inputs=dict(terrain=digest_file(raw), rain_mask=digest_file(mask), aoi_mask=digest_file(aoi),
                                        drainage_geometry=identity(dict(vertices=drain['vertices'], cells=drain['capture_cells'])) if drain else None,
                                        drainage_capacity=drain['capacity_m3_s'] if drain else None,
                                        drainage_outlet=dict(center=drain['outlet_center'], type=drain['discharge']) if drain else None,
                                         drainage_contract=contract_hash if drain else None, stormwater=contract_hash if collector else None), resources=resources, nodes=nodes,
                               binary=binary, infrastructure=infrastructure, infrastructure_gaps=gaps,
                               build=runtime['build'] | dict(executable=program(p.mode).name, libraries=runtime['libraries']),
                               scientific_files=files, experiment=dict(partition='explicit-row-blocks-v1' if blocks else 'uniform-rows-v1',
                                   urban_blocks=blocks, affinity_policy='distributed-unbound-v1' if nodes else 'local-disjoint-ranks-v1',
                                   profile=p.profile, scope=SCOPE),
                              context=dict(service_host=socket.gethostname(),
                                 kernel=os.uname().release, machine=os.uname().machine, cpu_model=cpu,
                                 deployment=MODE, cpu_budget=resources['recommended'],
                                  threading_environment=threading_environment(env)))
            measurement = await asyncio.to_thread(identify_inputs)
            if stopping:
                raise RuntimeError('Se detuvo el servicio antes de iniciar el motor.')
            if p.ranks > 1:
                flags = [*launch_flags(placement), '--timeout', str(max(1,math.ceil(cfg['max_job_seconds'])))] if REMOTE else [
                    *local_mpi_flags(resources['mpi_version']), '-x', 'CHACOFLOOD_LOCAL_CPUS']
                args = ['mpirun', *flags, '-np', p.ranks, '--nooversubscribe', '--bind-to', 'none'] + args
            with (directory/'engine.log').open('wb') as log:
                lease = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    child = await asyncio.create_subprocess_exec(*map(str,args), stdout=log, stderr=log,
                                                                  start_new_session=True, pass_fds=(lease,), env=env)
                finally:
                    os.close(lease)
                if stopping:
                    await stop_child(child)
                try:
                    code = await asyncio.wait_for(child.wait(), cfg['max_job_seconds'] + (3 if placement else 0))
                except asyncio.TimeoutError:
                    await stop_child(child)
                    raise RuntimeError('La ejecución excedió el tiempo permitido. Reduce la duración o el dominio.')
                if code:
                    if placement and code == 110:
                        raise RuntimeError('La ejecución MPI excedió el tiempo permitido.')
                    with (directory/'engine.log').open('rb') as trace:
                        first = trace.read(4096).decode(errors='replace')
                    detail = next((line.strip() for line in first.splitlines() if line.strip('- ')), 'Sin detalles del motor.')
                    raise RuntimeError(f'El motor terminó con código {code}. {detail}')
            child = None
            snapshot_dem = directory/'output/terrain.f32'
            if original:
                try:
                    os.link(raw,snapshot_dem)  # Immutable snapshots on the same filesystem.
                except OSError:
                    await asyncio.to_thread(shutil.copyfile,raw,snapshot_dem)
                # The standalone motor always snapshots its mask. Reuse the immutable
                # original where possible, leaving that snapshot intact on failure.
                region_snapshot = directory/'output/regions.u8'
                linked = directory/'output/.regions-link.tmp'
                try:
                    os.link(mask,linked)
                    linked.replace(region_snapshot)
                except OSError:
                    linked.unlink(missing_ok=True)
                save_json(directory/'output/grid.json',grid)
            else:
                await asyncio.to_thread(shutil.copyfile, raw, snapshot_dem)
            if regions is not None:
                save_json(directory/'output/regions.json', regions)
        state['status'] = 'processing'
        save_json(status, state)
        await asyncio.to_thread(finish, directory, grid, ring, original[1]['threshold_m'] if original else THRESHOLDS[0], measurement)
        if state.get('drainage') and p.temporal:
            await asyncio.to_thread(publish_assessment, directory, state)
        if state.get('stormwater') and p.temporal:
            await asyncio.to_thread(stormwater_assessment,directory,state)
        state['status'] = 'complete'
        state['application_s'] = time.perf_counter()-started
    except Exception as error:
        state.update(status='failed', error=str(error))
    finally:
        if child:
            await stop_child(child)
        child = None
        try:
            save_json(status, state)
        finally:
            active = None


@router.get('/config')
def available():
    cfg = configuration()
    resources = available_resources()
    domains = []
    for k,v in cfg['domains'].items():
        dem = DATA/v['dem']
        rows = None
        if dem.is_file():
            with open_raster(dem) as source:
                rows = source.height
        domains.append(dict(id=k,label=v['label'],available=rows is not None,rows=rows))
    return dict(domains=domains,
                urban_available=(Path(os.environ.get('CHACOFLOOD_URBAN',DATA/'urban/generated'))/'manifest.json').is_file(),
                modes=[dict(id=k,label=v,available=ready(k)) for k,v in MODES.items()],
                visible_cpus=len(resources['affinity']), resources=resources, threshold_m=THRESHOLDS[0], max_frames=cfg['max_frames'],
                defaults=Scenario(profile='complete').model_dump())


@router.get('/resources')
def resources_for():
    return available_resources()


@router.get('/nodes')
def compute_nodes():
    if not REMOTE:
        return dict(deployment=MODE,nodes=[])
    try:
        hosts = mpi_hosts()
    except ValueError as exc:
        return dict(deployment=MODE,nodes=[],error=str(exc))
    nodes = []
    for i,(host,slots) in enumerate(hosts.items()):
        try:
            nodes.append(dict(host=host, slots=slots, status='ready', resources=worker_probe(host) if i else probe()))
        except (ConnectionError,ValueError,OSError) as exc:
            nodes.append(dict(host=host, slots=slots, status='unavailable', error=str(exc)))
    return dict(deployment=MODE,nodes=nodes)


def validate_run(p, cfg):
    entry = cfg['domains'].get(p.domain)
    if not entry:
        raise HTTPException(422, 'Dominio no configurado.')
    dem = DATA/entry['dem']
    if p.urban:
        manifest,_ = urban.bundle(DATA,p.urban)
        if p.domain!='yacuiba':
            raise HTTPException(422,'La red vial solo está disponible con el DEM Yacuiba.')
    if not dem.is_file() or not (DATA/'metadata/terrain.json').is_file():
        raise HTTPException(503, 'El terreno no está preparado.')
    with open_raster(dem) as src:
        return dem, validate_resources(p,cfg,src.height,src.width,src.res[0])


def validate_resources(p,cfg,rows,cols,cell):
    if not ready(p.mode):
        raise HTTPException(503, 'Compila el motor con make -C engine simulators y comprueba OpenMPI.')
    resources = available_resources()
    if p.ranks > 1 and resources['mpi_error']:
        raise HTTPException(422,resources['mpi_error'])
    if p.ranks == 1 and p.threads > resources['node_cpus']:
        raise HTTPException(422,'El presupuesto de CPU de Master es insuficiente.')
    if p.ranks > min(rows,resources['rank_limit']) or p.threads > resources['threads_limit']:
        raise HTTPException(422, f'Máximo para este dominio y entorno: {min(rows,resources["rank_limit"])} ranks y {resources["threads_limit"]} hilos por rank.')
    if p.ranks*p.threads > resources['recommended']:
        raise HTTPException(422, f'Sobresuscripción: {p.ranks*p.threads} hilos solicitados; máximo {resources["recommended"]}.')
    if REMOTE and p.ranks > 1:
        try:
            check_allocation(p.ranks,p.threads)
        except ConnectionError as exc:
            raise HTTPException(503,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
    if not p.urban and p.dt_s > cell**2/(4*p.k):
        raise HTTPException(422, 'El paso temporal excede el límite A/(4k).')
    frame_count = math.ceil(p.total_minutes*60/p.save_s)+1 if p.save_s else 1
    fields = frame_count*(1+3*p.vectors+4*p.sources)+2+p.transit+4*p.temporal
    if frame_count > cfg['max_frames']:
        raise HTTPException(422, f'Aumenta el intervalo de guardado. Se permiten hasta {cfg["max_frames"]} instantes.')
    extra = (8*rows*cols + (frame_count*(2*10000+3*10000*p.vectors+40000*p.sources)+40000*p.temporal)*8
             + 8*1024**2) if p.urban else 0
    return (fields*4+1)*rows*cols + 2097152 + extra


@router.post('', status_code=202)
async def launch(p: Scenario):
    cfg = configuration()
    dem, estimate = validate_run(p, cfg)
    return start_run(p, dem, cfg, estimate)


def storage(cfg, estimate=None):
    # Preserve the quota's original accounting: logical bytes of direct output files.
    used = sum(f.stat().st_size for f in RESULTS.glob('*/output/*')
               if not f.is_symlink() and not f.parent.is_symlink()
                and not f.parent.parent.is_symlink() and f.is_file())
    used += sum(f.stat().st_size for f in (RESULTS/'.urban').glob('*') if f.is_file() and not f.is_symlink())
    used += sum(f.stat().st_size for f in RESULTS.glob('*/stormwater-*.json') if f.is_file() and not f.is_symlink() and not f.parent.is_symlink())
    disk = shutil.disk_usage(RESULTS)
    remaining = max(0, cfg['max_results_bytes'] - used)
    reserve = cfg.get('disk_reserve_bytes', RESERVE_BYTES)
    return dict(disk_total=disk.total, disk_free=disk.free, quota_used=used,
                quota_limit=cfg['max_results_bytes'], reserved=reserve,
                quota_min=cfg.get('min_results_quota_bytes', 1024**2),
                quota_max=cfg.get('max_results_quota_bytes', 64*1024**3),
                usable=min(remaining, max(0, disk.free-reserve)), estimate=estimate)


def mib(value):
    return f'{value / 1024**2:,.1f} MiB'.replace(',', ' ').replace('.', ',')


@router.post('/estimate')
async def estimate_run(p: Scenario):
    RESULTS.mkdir(parents=True, exist_ok=True)
    cfg = configuration()
    return storage(cfg, validate_run(p,cfg)[1])


def start_run(p, dem, cfg, estimate, original=None, *, batch_owned=False, **extra):
    global task, active
    if active is not None or stopping or (not batch_owned and batch and batch['status'] == 'running'):
        raise HTTPException(409, 'Hay una ejecución en curso. Espera a que termine.')
    RESULTS.mkdir(parents=True, exist_ok=True)
    if any(s['status'] in ('running','processing') for s in catalog().values()):
        raise HTTPException(409, 'Una ejecución anterior sigue activa. Espera a que termine.')
    space = storage(cfg, estimate)
    reasons = []
    if estimate + space['quota_used'] > space['quota_limit']:
        reasons.append('cuota de resultados')
    if space['disk_free'] < estimate + space['reserved']:
        reasons.append('espacio libre tras la reserva')
    if reasons:
        raise HTTPException(507, dict(message=f'La ejecución requiere unos {mib(estimate)}; hay {mib(space["usable"])} utilizables. '
                                      f'Límite: {" y ".join(reasons)}. Reduce los instantes guardados o gestiona los resultados.', **space))
    run_id = uuid4().hex
    directory = RESULTS/run_id
    directory.mkdir()
    state = dict(id=run_id, status='running', created_at=datetime.now(timezone.utc).isoformat(),
                 scenario=p.model_dump(exclude={'urban'} if p.urban is None else None), **extra)
    save_json(directory/'status.json', state)
    active = run_id
    task = asyncio.create_task(execute(directory,state,p,dem,cfg,original))
    return state.copy()


def state_for(directory):
    path = directory/'status.json'
    if (directory.parent != RESULTS or not RUN_ID.fullmatch(directory.name) or directory.is_symlink()
            or path.is_symlink() or not path.is_file()):
        raise HTTPException(404, 'Ejecución no encontrada.')
    try:
        state = load_json(path)
        if (not isinstance(state, dict) or state.get('id') != directory.name
                or state.get('status') not in ('running','processing','failed','complete')
                or not isinstance(state.get('scenario'), dict)):
            raise ValueError('Metadatos inválidos')
    except (OSError, ValueError) as error:
        raise HTTPException(409, 'Metadatos de ejecución inválidos.') from error
    state.setdefault('created_at', datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat())
    if state['status'] == 'complete' and (not (directory/'result.json').is_file()
            or (directory/'result.json').is_symlink() or (directory/'output').is_symlink()
            or not (directory/'output/complete').is_file()):
        state.update(status='failed', error='Resultado incompleto: falta la publicación del motor o de la aplicación.')
    if state['status'] in ('running','processing') and state['id'] != active and not engine_is_writing(directory):
        state.update(status='failed', error='La ejecución fue interrumpida antes de completarse.')
    return state


def catalog():
    states = {}
    if RESULTS.is_dir():
        for directory in RESULTS.iterdir():
            if not RUN_ID.fullmatch(directory.name):
                continue
            try:
                states[directory.name] = state_for(directory)
            except HTTPException:
                continue  # No ownership verified. Report in storage, never delete here.
    return states


def file_stats(path):
    """Walk without following symlinks or entering another volume."""
    device = RESULTS.stat().st_dev
    pending = [path]
    while pending:
        item = pending.pop()
        try:
            info = item.lstat()
            if info.st_dev != device:
                continue
            if stat.S_ISDIR(info.st_mode):
                pending.extend(item.iterdir())
            elif stat.S_ISREG(info.st_mode):
                yield item, info
        except FileNotFoundError:
            continue  # The active engine may move or close a temporary file.


def allocated(files, *, releasable=False):
    inodes = {}
    for _, s in files:
        key = s.st_dev, s.st_ino
        inodes[key] = s.st_blocks*512, s.st_nlink, inodes.get(key, (0,0,0))[2]+1
    return sum(size for size, links, seen in inodes.values() if not releasable or seen >= links)


def ordered(states):
    return sorted(states.values(), key=lambda s: s['created_at'], reverse=True)


@router.get('/storage')
async def storage_for():
    RESULTS.mkdir(parents=True, exist_ok=True)
    states = catalog()
    rows = ordered(states)
    for item in rows:
        files = list(file_stats(RESULTS/item['id']))
        item['bytes'] = allocated(files)
        item['temporary_bytes'] = allocated((p,s) for p,s in files if p.relative_to(RESULTS/item['id']).parts[0].startswith('inputs-') or p.suffix == '.tmp')
    shared = RESULTS/'.urban'
    has_shared = shared.is_dir() and not shared.is_symlink()
    unknown = [p for p in RESULTS.iterdir() if p.name not in states and not (has_shared and p==shared)]
    return dict(**storage(configuration()), results_bytes=allocated(file_stats(RESULTS)),
                temporary_bytes=sum(s['temporary_bytes'] for s in rows),
                 count=sum(s['status']=='complete' for s in rows), items=rows,
                 shared_urban_bytes=allocated(file_stats(shared)) if has_shared else None,
                 unknown=[dict(name=p.name, bytes=allocated(file_stats(p))) for p in sorted(unknown)])


class Quota(BaseModel):
    model_config = ConfigDict(extra='forbid')
    max_results_bytes: int = Field(strict=True, gt=0)


@router.patch('/storage/quota', include_in_schema=False)
async def update_quota(body: Quota, request: Request):
    def local(host):
        try:
            return host == 'localhost' or ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False
    host = request.headers.get('host','')
    origin = request.headers.get('origin')
    try:
        direct = request.client and local(request.client.host)
        proxy_local = False
        if (MODE=='compose' and request.client and local(os.getenv('CHACOFLOOD_HTTP_BIND',''))
                and request.headers.get('x-chacoflood-proxy-local')=='1'):
            try:
                proxy_local = request.client.host in {entry[4][0] for entry in socket.getaddrinfo('frontend',None)}
            except socket.gaierror:
                pass
        local_request = ((direct or proxy_local)
                         and local(urlsplit(f'//{host}').hostname or '')
                         and (not origin or origin in (f'http://{host}', f'https://{host}'))
                         and request.headers.get('x-chacoflood-local') == 'quota')
    except ValueError:
        local_request = False
    if not local_request:
        raise HTTPException(403, 'La cuota solo se modifica desde el visor local.')
    if active or (batch and batch['status'] == 'running') or any(
        s['status'] in ('running','processing') or engine_is_writing(RESULTS/s['id']) for s in catalog().values()
    ):
        raise HTTPException(409, 'Espera a que finalicen las ejecuciones antes de cambiar la cuota.')
    RESULTS.mkdir(parents=True, exist_ok=True)
    limits = storage(configuration())
    value = body.max_results_bytes
    if not limits['quota_min'] <= value <= limits['quota_max']:
        raise HTTPException(422, 'Introduce una cuota dentro de los límites administrativos.')
    try:
        path = CONFIG.resolve()
        cfg = load_json(path)
        cfg['max_results_bytes'] = value
        save_json(path,cfg)
    except OSError as error:
        raise HTTPException(500, 'No se pudo guardar la cuota. Comprueba los permisos de la configuración.') from error
    return await storage_for()


class Rename(BaseModel):
    name: str = Field(max_length=100)


@router.patch('/{run_id}/name')
async def rename(run_id: UUID, body: Rename):
    path = RESULTS/run_id.hex
    state = state_for(path)
    if run_id.hex == active or engine_is_writing(path):
        raise HTTPException(409, 'Espera a que termine la ejecución.')
    # Preserve persisted execution status (including an interrupted execution).
    raw = load_json(path/'status.json')
    raw['created_at'] = state['created_at']
    raw['name'] = body.name.strip()
    save_json(path/'status.json', raw)
    return state_for(path)


class Selection(BaseModel):
    ids: list[str] = Field(min_length=1)
    confirmed: bool = False


def engine_is_writing(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False
    finally:
        os.close(fd)


def deletion_plan(body):
    if not all(RUN_ID.fullmatch(i) for i in body.ids) or len(set(body.ids)) != len(body.ids):
        raise HTTPException(422, 'Identificadores de ejecución inválidos o duplicados.')
    states = catalog()
    ids = set(body.ids)
    if ids - states.keys():
        raise HTTPException(404, 'Algún resultado ya no está en el catálogo.')
    # Replays are standalone after completion; drainage comparisons are not.
    pending = ids.copy()
    while pending:
        current = pending.pop()
        for s in states.values():
            if s.get('reference_id') == current and s['id'] not in ids:
                ids.add(s['id'])
                pending.add(s['id'])
    protected = {active}
    if batch and batch['status'] == 'running':
        protected.add(batch['reference_id'])
    for i, s in states.items():
        if i == active or s['status'] in ('running','processing') or engine_is_writing(RESULTS/i):
            protected.update((i,s.get('reference_id'),s.get('replay_of'),s.get('detailed_of')))
    return dict(selected=[states[i] for i in body.ids], dependents=ordered({i:states[i] for i in ids-set(body.ids)}),
                blocked=sorted(ids & protected),
                estimated_bytes=allocated((f for i in ids for f in file_stats(RESULTS/i)), releasable=True))


@router.post('/deletion/preview')
async def preview_deletion(body: Selection):
    return deletion_plan(body)


@router.post('/deletion')
async def delete_results(body: Selection):
    # These endpoints and launch run on one event loop in the supported single-worker setup.
    plan = deletion_plan(body)
    if not body.confirmed or plan['dependents'] or plan['blocked']:
        raise HTTPException(409, 'Confirma todos los resultados afectados y espera a que finalicen las ejecuciones activas.')
    if not shutil.rmtree.avoids_symlink_attacks:
        raise HTTPException(503, 'Esta plataforma no admite eliminación segura.')
    staging = RESULTS/f'.deletion-{uuid4().hex}'
    moved = []
    # Stage dependents first so an interruption cannot leave a visible intervention without its reference.
    pending = {s['id']:s.get('reference_id') for s in plan['selected']}
    order = []
    while pending:
        leaf = next((i for i in pending if i not in pending.values()), None)
        if leaf is None:
            raise HTTPException(409, 'El lote contiene dependencias cíclicas. Revisa los metadatos.')
        order.append(leaf)
        del pending[leaf]
    try:
        mounts = mounted_paths()
        staging.mkdir(mode=0o700)
        for i in order:
            # Reject mounted content (including bind mounts) before any recursive deletion.
            if any(p.is_relative_to(RESULTS/i) for p in mounts):
                raise OSError('El resultado contiene un punto de montaje.')
            (RESULTS/i).rename(staging/i)
            moved.append(i)
    except OSError as error:
        try:
            for i in reversed(moved):
                (staging/i).rename(RESULTS/i)
            if staging.exists():
                staging.rmdir()
        except OSError as rollback_error:
            raise HTTPException(500, f'No se pudo restaurar todo el lote. Revisa {staging.name}. No se ha confirmado espacio liberado.') from rollback_error
        raise HTTPException(500, 'No se pudo preparar la eliminación. Se conservan los resultados.') from error
    try:
        shutil.rmtree(staging)
    except OSError as error:
        raise HTTPException(500, f'El lote salió del catálogo, pero no se pudo borrar por completo. Revisa {staging.name}. No se ha confirmado espacio liberado.') from error
    finally:
        for render in (event_comparison, difference_png, png, analysis_png):
            render.cache_clear()
    return dict(deleted=body.ids, **storage(configuration()))


def mounted_paths():
    return [Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1],8)), line.split()[4]))
            for line in Path('/proc/self/mountinfo').read_text().splitlines()]


@router.get('')
async def recent():
    return ordered(catalog())


@router.get('/{run_id}')
def status_for(run_id: UUID):
    return state_for(RESULTS/run_id.hex)


def completed(run_id):
    directory = RESULTS/run_id.hex
    if state_for(directory)['status'] != 'complete':
        raise HTTPException(409, 'Los resultados aún no están disponibles.')
    return directory, load_json(directory/'result.json')


@router.get('/{run_id}/result')
def result_for(run_id: UUID):
    _, result = completed(run_id)
    return result


def reference_inputs(run_id):
    directory,result = completed(run_id)
    state = state_for(directory)
    if result.get('urban'):
        raise HTTPException(422,'La evaluación de drenaje requiere una referencia territorial. No está disponible para calles urbanas.')
    if result.get('drainage') or state.get('drainage'):
        raise HTTPException(422,'Selecciona una simulación sin drenaje como referencia.')
    if Scenario.model_fields.keys() - state['scenario'].keys() - {'profile','urban'} or result.get('scenario') != state['scenario']:
        raise HTTPException(422,'La configuración guardada de la referencia está incompleta o no coincide.')
    return snapshot_inputs(directory,result)


def stormwater_reference(run_id):
    directory,result = completed(run_id)
    if not result.get('urban') or result.get('stormwater') or result.get('drainage'):
        raise HTTPException(422,'Selecciona una simulación vial sin intervención.')
    state = state_for(directory)
    if result['scenario']!=state['scenario'] or Scenario.model_fields.keys()-state['scenario'].keys()-{'profile'}:
        raise HTTPException(422,'La referencia vial no conserva su configuración completa.')
    return snapshot_inputs(directory,result)


def stormwater_planner(original):
    directory,result=original
    try:
        digest=result['urban']['geometry']
        geo=urban.geometry(urban.archive(RESULTS,None,digest,'geojson'),digest)
        return stormwater.Planner(directory/'output',result,geo)
    except (ValueError,KeyError) as error:
        raise HTTPException(422,str(error)) from error
    except OSError as error:
        raise HTTPException(503,f'Falta un insumo de planificación vial: {error.filename}.') from error


def stormwater_budget(cfg):
    value=cfg.get('max_stormwater_evaluations',cfg.get('max_drainage_evaluations',9))
    if type(value) is not int or not 1<=value<=36:
        raise HTTPException(503,'El presupuesto urbano del servidor debe estar entre 1 y 36.')
    return value


class StreetSnap(BaseModel):
    model_config = stormwater.Settings.model_config
    point: tuple[float,float]
    margin_m: float = Field(60,ge=30,le=150)
    snap_m: float = Field(20,ge=1,le=60)


@router.get('/{run_id}/stormwater/catalogue')
def stormwater_catalogue(run_id: UUID, margin_m: float=Query(60,ge=30,le=150), connector_m: float=Query(60,ge=1,le=60)):
    planner=stormwater_planner(stormwater_reference(run_id)); s=stormwater.Settings(margin_m=margin_m,connector_m=connector_m)
    adj,edges=planner.graph(s.margin_m)
    return dict(version=planner.data['version'],hash=planner.digest,source=planner.data['source'],
                receivers=planner.receivers(adj,s),hydro=planner.data['hydro'],allowed=sorted(edges),
                server_budget=stormwater_budget(configuration()))


@router.post('/{run_id}/stormwater/snap')
def snap_street(run_id: UUID, body: StreetSnap):
    try:
        return stormwater_planner(stormwater_reference(run_id)).snap(body.point,
                stormwater.Settings(margin_m=body.margin_m,snap_m=body.snap_m))
    except ValueError as error:
        raise HTTPException(422,str(error)) from error


def stormwater_plan_path(directory, token):
    return directory/f'stormwater-plan-{token}.json'


@router.get('/{run_id}/stormwater/plan/{token}')
def saved_stormwater_plan(run_id: UUID, token: UUID):
    directory,_=stormwater_reference(run_id)
    path=stormwater_plan_path(directory,token.hex)
    if not path.is_file() or path.is_symlink(): raise HTTPException(404,'Plan vial no encontrado.')
    return load_json(path)


@router.post('/{run_id}/stormwater/plan')
async def plan_stormwater(run_id: UUID, settings: stormwater.Settings):
    global planning
    if planning or active or (batch and batch['status']=='running'):
        raise HTTPException(409,'Hay una evaluación o planificación en curso.')
    cfg=configuration()
    if settings.budget>stormwater_budget(cfg): raise HTTPException(422,'El presupuesto supera el límite del servidor.')
    original=stormwater_reference(run_id); require_event(original)
    started=time.perf_counter(); planning=True
    try:
        planner=await asyncio.to_thread(stormwater_planner,original)
        plan=await asyncio.to_thread(planner.plan,settings)
    except ValueError as error:
        raise HTTPException(422,str(error)) from error
    finally:
        planning=False
    directory,result=stormwater_reference(run_id)
    token=uuid4().hex
    plan.update(id=token,reference_id=run_id.hex,dataset=planner.digest,network=result['urban']['network'],
                geometry=result['urban']['geometry'],terrain=result['grid']['terrain_sha256'],
                settings=settings.model_dump(),planning_s=time.perf_counter()-started)
    if len(json.dumps(plan).encode())>storage(cfg)['usable']:
        raise HTTPException(507,'No hay espacio para guardar la planificación.')
    save_json(stormwater_plan_path(directory,token),plan)
    return plan


def prepare_stormwater_evaluation(run_id, body):
    original=stormwater_reference(run_id); require_event(original)
    try:
        plan=saved_stormwater_plan(run_id,UUID(body.plan))
    except ValueError as error:
        raise HTTPException(422,'Identificador de plan inválido.') from error
    cfg=configuration(); settings=stormwater.Settings.model_validate(plan['settings']); result=original[1]
    if (plan['dataset']!=stormwater.dataset()[1] or plan['network']!=result['urban']['network'] or
            plan['geometry']!=result['urban']['geometry'] or plan['terrain']!=result['grid']['terrain_sha256']):
        raise HTTPException(409,'Cambió el catálogo o la referencia; genera otro plan.')
    pairs=[(trial.proposal,trial.capacity) for trial in body.trials]
    counts={k:sum(p==k for p,_ in pairs) for k,_ in pairs}
    if (len(pairs)>min(settings.budget,stormwater_budget(cfg)) or len(counts)>settings.routes
            or max(counts.values())>len(settings.factors) or len(set(pairs))!=len(pairs)):
        raise HTTPException(422,'Ajusta recorridos, capacidades por recorrido o presupuesto.')
    reference=original[1]['scenario']; execution=body.execution or Execution(**{k:reference[k] for k in ('mode','ranks','threads')})
    _,estimate=variant_params(original,execution,body.profile,body.sources,cfg)
    known={p['id']:p for p in plan['proposals']}; contracts=[]
    for trial in body.trials:
        if trial.proposal not in known: raise HTTPException(422,'La propuesta no pertenece al plan.')
        p=known[trial.proposal]
        try:
            contract=stormwater.hydraulic_contract(p,trial)
        except ValueError as error:
            raise HTTPException(422,str(error)) from error
        contract.update(reference_id=run_id.hex,protected=plan['protected'],grid_cells=result['grid']['rows']*result['grid']['cols'],
                        receiver_neighbourhood=stormwater.neighbourhood(result['grid'],p['receiver']))
        contracts.append(contract)
    return original,execution,contracts,plan,cfg,estimate


@router.post('/{run_id}/stormwater/estimate')
async def estimate_stormwater(run_id: UUID, body: stormwater.Evaluate):
    _,_,contracts,_,cfg,estimate=prepare_stormwater_evaluation(run_id,body)
    return dict(**storage(cfg,estimate*len(contracts)),runs=len(contracts),max_job_seconds=cfg['max_job_seconds'])


@router.post('/{run_id}/stormwater/start',status_code=202)
async def start_stormwater(run_id: UUID, body: stormwater.Evaluate):
    global batch,batch_task
    if active or stopping or (batch and batch['status']=='running'):
        raise HTTPException(409,'Hay una ejecución en curso.')
    original,execution,contracts,plan,cfg,estimate=prepare_stormwater_evaluation(run_id,body)
    if estimate*len(contracts)>storage(cfg)['usable']:
        raise HTTPException(507,'El lote excede el espacio utilizable.')
    batch=dict(id=uuid4().hex,reference_id=run_id.hex,plan=plan['id'],stormwater=True,status='running',
               stop_requested=False,evaluations=len(contracts),attempts=[],ranking=[],current=None)
    save_json(original[0]/f'stormwater-batch-{batch["id"]}.json',batch)
    batch_task=asyncio.create_task(run_stormwater(original,execution,contracts,body,plan,batch))
    return batch


@router.get('/{run_id}/stormwater/batch/{token}')
async def stormwater_batch(run_id: UUID, token: UUID):
    if batch and batch.get('stormwater') and batch['reference_id']==run_id.hex and batch['id']==token.hex:
        return batch
    directory,_=stormwater_reference(run_id); path=directory/f'stormwater-batch-{token.hex}.json'
    if not path.is_file() or path.is_symlink(): raise HTTPException(404,'Lote vial no encontrado.')
    saved=load_json(path)
    if saved['status']=='running': saved.update(status='interrupted',current=None)
    return saved


@router.get('/{run_id}/stormwater/latest')
def latest_stormwater(run_id: UUID):
    directory,_=stormwater_reference(run_id)
    candidates=[f for f in directory.glob('stormwater-batch-*.json') if f.is_file() and not f.is_symlink()]
    if not candidates: return None
    result=load_json(max(candidates,key=lambda f:f.stat().st_mtime_ns))
    if result['status']=='running' and (not batch or result['id']!=batch['id']):
        result.update(status='interrupted',current=None)
    return result


async def run_stormwater(original,execution,contracts,body,plan,current):
    started=time.perf_counter(); path=original[0]/f'stormwater-batch-{current["id"]}.json'
    settings=plan['settings']
    try:
        for contract in contracts:
            if stopping or current['stop_requested']: break
            attempt=dict(proposal=contract['id'],capacity=contract['capacity_m3_s'],length=contract['length_m'],inlets=len(contract['captures']))
            current['current']=attempt
            try:
                job=start_variant(original,execution,body.profile,body.sources,batch_owned=True,reference_id=current['reference_id'],
                                  stormwater=contract,stormwater_batch=current['id'])
                attempt.update(id=job['id'],status='running'); save_json(path,current)
                await task
                directory=RESULTS/job['id']; state=state_for(directory)
                attempt.update(status=state['status'],error=state.get('error'),application_s=state.get('application_s'))
                if state['status']=='complete':
                    result=load_json(directory/'result.json'); a=result['stormwater_assessment']
                    gain=a['protected']['relieved_m']-a['protected']['new_m']
                    harm=a['other_roads']['new_m']+a['other_roads']['aggravated_m']
                    residual=a['residual']['new_m2']+a['residual']['aggravated_m2']
                    depth,duration=[(values[0]-values[1]) if values[0] is not None else 0.
                                    for values in (a['protected']['mean_peak_m'],a['protected']['mean_duration_s'])]
                    attempt.update(gain_m=gain,harm_m=harm,residual_harm_m2=residual,
                                   mean_peak_reduction_m=depth,mean_duration_reduction_s=duration,
                                   profile_conditional=not contract['profile']['buried_compatible'],
                                   receptor_review=contract['receiver']['status']=='review',
                                   eligible=gain>0 and gain>=settings['min_reduction_m'] and harm<=settings['max_new_m']
                                       and residual<=settings['max_new_residual_m2'])
            except Exception as error:
                attempt.update(status='failed',error=str(error.detail) if isinstance(error,HTTPException) else str(error))
            current['attempts'].append(attempt)
            eligible=[a for a in current['attempts'] if a.get('eligible')]
            def key(a):
                effort=(a['length'],a['inlets'],a['capacity']); benefit=(-a['gain_m'],a['harm_m'],a['residual_harm_m2'],
                    -a['mean_peak_reduction_m'],-a['mean_duration_reduction_s'],a['profile_conditional'],a['receptor_review'])
                return (effort,benefit) if settings['objective']=='minimal' else ((-a['gain_m']/max(1.,a['length']),benefit,effort)
                        if settings['objective']=='balanced' else (benefit,effort))
            current['ranking']=[a['id'] for a in sorted(eligible,key=key)]
            current['current']=None; save_json(path,current)
    finally:
        current.update(status='stopped' if stopping or current['stop_requested'] else 'complete',current=None,
                       batch_s=time.perf_counter()-started)
        save_json(path,current)


def snapshot_inputs(directory,result):
    grid = result['grid']
    size = grid['rows']*grid['cols']
    required = {'terrain.f32':size*4, 'regions.u8':size}
    if (not result.get('aoi_ring') or result.get('threshold_m') != THRESHOLDS[0]
            or any(not (path := directory/'output'/name).is_file() or path.is_symlink() or path.stat().st_size != length
                   for name,length in required.items())):
        raise HTTPException(422,'No se puede reproducir esta corrida con garantía: falta el terreno, la máscara original o el umbral compatible. Crea una referencia nueva.')
    return directory,result


def reproducible(run_id):
    directory,result = snapshot_inputs(*completed(run_id))
    state = state_for(directory)
    params = state['scenario']
    if Scenario.model_fields.keys() - params.keys() - {'profile','urban'}:
        raise HTTPException(422, 'La configuración guardada está incompleta. No se puede reproducir sin asumir parámetros.')
    if result.get('scenario') != params or result.get('drainage') != state.get('drainage') or result.get('stormwater')!=state.get('stormwater'):
        raise HTTPException(409, 'Los metadatos guardados no coinciden.')
    if state.get('drainage'):
        ref = state.get('reference_id')
        if not isinstance(ref,str) or not RUN_ID.fullmatch(ref):
            raise HTTPException(409,'Falta la referencia de drenaje original.')
        reference_inputs(UUID(ref))
    if state.get('stormwater'):
        stormwater_reference(UUID(state['reference_id']))
    return (directory,result),state


@router.get('/urban/network')
def urban_network():
    info, files = urban.bundle(DATA,urban.UrbanOptions())
    path,digest=files['geojson']
    urban.geometry(path,digest)
    return FileResponse(path,media_type='application/geo+json',headers={'ETag':f'"{info["geometry"]}"'})


@router.get('/{run_id}/urban/geometry')
def run_geometry(run_id: UUID):
    _,result = completed(run_id)
    if not result.get('urban'):
        return urban_network()
    key=result['urban']['geometry']
    path=urban.archive(RESULTS,None,key,'geojson')
    return FileResponse(path,media_type='application/geo+json',headers={'Cache-Control':'private, max-age=86400, immutable','ETag':f'"{key}"'})


@router.get('/{run_id}/urban/event')
def urban_event(run_id: UUID):
    directory,result=completed(run_id)
    if not result.get('urban'):
        raise HTTPException(404,'La corrida no incluye indicadores hidráulicos viales.')
    return urban.event(directory/'output',result['urban'])


@router.get('/{run_id}/urban/frames/{frame}')
def urban_frame(run_id: UUID, frame: int):
    directory,result=completed(run_id)
    if not 0<=frame<len(result['frames']):
        raise HTTPException(404,'Instante no disponible.')
    if result.get('urban'):
        return urban.frame(directory/'output',result,frame)
    _,files=urban.bundle(DATA,urban.UrbanOptions())
    geom=urban.geometry(*files['geojson'])
    if (result['grid']['rows'],result['grid']['cols'],result['grid']['affine'],result['grid']['crs']) != (1226,1452,[30,0,402840,0,-30,7583700],'EPSG:32720') or not geom.get('exposure'):
        raise HTTPException(422,'No hay intersección ráster–vías preparada para esta grilla.')
    h=raster_depth(directory,frame,len(result['frames']),result['grid']).reshape(-1)
    means=[]
    for fragments in geom['exposure']:
        num=den=0.
        for cell,le in fragments:
            if np.isfinite(h[cell]): num+=float(h[cell])*le; den+=le
        means.append(num/den if den else None)
    return dict(depth=means, exposure=True)


@router.get('/{run_id}/configuration')
async def replay_configuration(run_id: UUID):
    (_, result),state = reproducible(run_id)
    return dict(scenario=state['scenario'],grid=result['grid'],drainage=state.get('drainage'),stormwater=state.get('stormwater'),reference_id=state.get('reference_id'),
                source=(result.get('performance') or {}).get('build',{}).get('source'))


def prepare_replay(run_id, execution):
    original,state = reproducible(run_id)
    try:
        p = Scenario.model_validate({**state['scenario'], **execution.model_dump()})
    except ValidationError as error:
        raise HTTPException(422,'La configuración guardada o la combinación de ranks e hilos no es válida.') from error
    grid = original[1]['grid']
    cfg = configuration()
    estimate = validate_resources(p,cfg,grid['rows'],grid['cols'],grid['cell_m'])
    return original,state,p,cfg,estimate


@router.post('/{run_id}/replay/estimate')
async def estimate_replay(run_id: UUID, execution: Execution):
    _,_,_,cfg,estimate = prepare_replay(run_id,execution)
    return storage(cfg,estimate)


@router.post('/{run_id}/replay', status_code=202)
async def replay(run_id: UUID, execution: Execution):
    original,state,p,cfg,estimate = prepare_replay(run_id,execution)
    extra = {k:state[k] for k in ('drainage','stormwater','reference_id') if state.get(k)}
    return start_run(p,None,cfg,estimate,original,replay_of=run_id.hex,**extra)


class BenchmarkSelection(BaseModel):
    baseline: UUID | None = None
    ids: list[UUID] = Field(default_factory=list, max_length=128)
    metric: Literal['kernel_s','engine_s'] = 'kernel_s'


@router.post('/performance/compare')
async def compare_performance(body: BenchmarkSelection):
    def item(run_id):
        directory,result = completed(run_id)
        s = state_for(directory)
        return s, result.get('performance') or {}, result['ranks']
    baseline = baseline_problem = None
    if body.baseline:
        s, baseline, ranks = item(body.baseline)
        if s['scenario']['mode']!='sequential' or len(ranks)!=1 or ranks[0]['threads']!=1:
            raise HTTPException(422,'La referencia debe ser secuencial, con un rank y un hilo.')
        baseline_problem = allocation_problem(baseline,s['scenario'],ranks)
    rows = []
    chosen = dict.fromkeys(([body.baseline] if body.baseline else []) + body.ids)
    for i in chosen:
        s, perf, ranks = item(i)
        rows.append(dict(run=s, performance=perf or None, ranks=ranks, is_baseline=i==body.baseline,
                         **compare(baseline,perf,body.metric,base_problem=baseline_problem,
                                   target_problem=allocation_problem(perf,s['scenario'],ranks))))
    return dict(metric=body.metric, baseline=body.baseline.hex if body.baseline else None,
                scenario=baseline.get('work') if baseline else None, rows=rows)


def geometry_for(original, proposal):
    directory,result = original
    try:
        grid = result['grid']
        geometry = discretize(proposal,grid,field(directory,grid,'terrain'))
        frames = result['frames']
        samples = ((f['time_s'], raster_depth(directory,i,len(frames),grid)) for i,f in enumerate(frames))
        geometry['suggestion'] = capacity_suggestion(samples,geometry['capture_cells'],grid['cell_m']**2,proposal.evacuation_s)
        sample_time = geometry['suggestion']['time_s']
        if result.get('analysis',{}).get('sources') and sample_time is not None:
            index = next(i for i,f in enumerate(frames) if f['time_s']==sample_time)
            cells = geometry['capture_cells']
            geometry['suggestion']['sample_sources_m3'] = [float(field(directory,grid,f'source{k}',index)
                .reshape(-1)[cells].sum(dtype='f8')) for k in range(4)]
        return geometry
    except ValueError as error:
        raise HTTPException(422,str(error)) from error


@router.post('/{run_id}/drainage/preview')
def drainage_preview(run_id: UUID, proposal: Proposal):
    return geometry_for(reference_inputs(run_id),proposal)


def variant_params(original, execution, profile, sources, cfg):
    directory,result = original
    params = state_for(directory)['scenario']
    try:
        p = Scenario.model_validate({**params, **execution.model_dump(),
                                    'profile':profile,'sources':sources})
    except ValidationError as error:
        raise HTTPException(422,'Comprueba la combinación de modalidad, ranks, hilos y los parámetros de la referencia.') from error
    grid = result['grid']
    estimate = validate_resources(p,cfg,grid['rows'],grid['cols'],grid['cell_m'])
    return p,estimate


def start_variant(original, execution, profile='complete', sources=False, **extra):
    cfg = configuration()
    p,estimate = variant_params(original,execution,profile,sources,cfg)
    return start_run(p,None,cfg,estimate,original,**extra)


def require_event(original):
    directory,result = original
    if not result.get('analysis',{}).get('temporal') or any(not (directory/f'output/{name}.f32').is_file()
                                                          for name in ('arrival','peak','duration')):
        raise HTTPException(422,'Reproduce la referencia con indicadores del evento antes de evaluar.')


def validate_ascent(drain):
    if drain['ascending_segments'] and not (drain['idealized_ascent'] and drain['ascent_geometry'] == drain['geometry_key']):
        raise HTTPException(422,'Acepta la transferencia idealizada para la geometría validada o ajusta el trazado.')


@router.post('/{run_id}/drainage/replay', status_code=202)
async def replay_reference(run_id: UUID, execution: Execution):
    return start_variant(reference_inputs(run_id),execution,replay_of=run_id.hex)


@router.post('/{run_id}/drainage', status_code=202)
async def evaluate_drainage(run_id: UUID, evaluation: Evaluation):
    original = reference_inputs(run_id)
    require_event(original)
    proposal = Proposal.model_validate(evaluation.model_dump(exclude={'execution','profile','sources'}))
    drain = await asyncio.to_thread(geometry_for,original,proposal)
    reference_inputs(run_id)  # It may have been deleted during geometry preparation.
    validate_ascent(drain)
    execution = evaluation.execution or Execution.model_validate({k:state_for(original[0])['scenario'][k] for k in ('mode','ranks','threads')})
    return start_variant(original,execution,evaluation.profile,evaluation.sources,reference_id=run_id.hex,drainage=drain)


class Search(BaseModel):
    model_config = ConfigDict(extra='forbid',allow_inf_nan=False)
    execution: Execution
    objective: Literal['protection','minimal','balanced','capacity'] = 'balanced'
    max_length_m: float = Field(1800, gt=0, le=4000)
    candidates: int = Field(3, ge=1, le=6)
    capacities: list[float] = Field(default_factory=list,max_length=6)
    multipliers: list[float] = Field(default_factory=lambda:[.5,1.,2.],min_length=1,max_length=6)
    evacuation_s: float = Field(300,ge=1,le=86400)
    min_reduction_m2: float = Field(900,gt=0,le=1e9)
    min_reduction_pct: float | None = Field(None,gt=0,le=100)
    max_harm_m2: float = Field(9000,ge=0,le=1e9)
    allow_ascent: bool = False
    sources: bool = False
    target_bounds: tuple[float,float,float,float] | None = None
    outside_m: float = Field(0,ge=0,le=600)
    restrict_to_aoi: bool = False
    proposal: Proposal | None = None

    @model_validator(mode='after')
    def valid_bounds(self):
        if self.target_bounds:
            if not valid_target_bounds(self.target_bounds):
                raise ValueError('La zona objetivo debe tener límites WGS84 válidos.')
        if self.outside_m and self.restrict_to_aoi:
            raise ValueError('Elige la extensión exterior o el límite del área de interés.')
        return self


class StartSearch(BaseModel):
    token: UUID


search_plan = None


def valid_target_bounds(bounds):
    w,s,e,n = bounds
    return -180<=w<e<=180 and -85<=s<n<=85


def search_ring(result, bounds):
    if not bounds:
        return result['aoi_ring']
    w,s,e,n = bounds
    return [(w,s),(e,s),(e,n),(w,n),(w,s)]


def target_mask(directory, result, bounds, terrain=None):
    grid = result['grid']
    if terrain is None:
        terrain = field(directory,grid,'terrain')
    selected = polygon_mask(search_ring(result,bounds),grid)
    return selected, selected & np.isfinite(terrain)


def authorized_cells(result, target, terrain, outside_m, restrict_to_aoi):
    grid = result['grid']
    allowed = target.copy()
    if restrict_to_aoi:
        allowed &= polygon_mask(result['aoi_ring'],grid)
    for _ in range(int(outside_m/grid['cell_m'])):
        allowed = screening.spread(allowed)
    return allowed & np.isfinite(terrain)


@router.get('/{run_id}/drainage/authorized.png')
def authorized_preview(run_id: UUID, bounds: str = '', outside_m: float = Query(0,ge=0,le=600), restrict_to_aoi: bool = False):
    try:
        box = tuple(map(float,bounds.split(','))) if bounds else None
        if box and (len(box)!=4 or not valid_target_bounds(box)):
            raise ValueError
    except ValueError:
        raise HTTPException(422,'La zona objetivo debe tener límites WGS84 válidos.')
    directory,result = reference_inputs(run_id)
    grid = result['grid']
    terrain = field(directory,grid,'terrain')
    _,target = target_mask(directory,result,box,terrain)
    allowed = authorized_cells(result,target,terrain,outside_m,restrict_to_aoi)
    return Response(encode_categories(allowed.astype('uint8'),grid['affine'],grid['crs'],result['web_bounds'],['#b1731d']),media_type='image/png')


def route_allowed(geometry, grid, allowed, rings, maximum_m):
    if geometry['discharge']!='internal' or geometry['length_m']>maximum_m+1e-6:
        return False
    vertices = geometry['vertices_m']
    affine = ~Affine(*grid['affine'])
    cols = grid['cols']
    cells = {p['cell'] for p in geometry['profile']}
    cells.add(geometry['outlet_cell'])
    cells.update(geometry['capture_cells'])
    for x,y in vertices:
        c,r = (math.floor(round(v,8)) for v in affine*(x,y))
        if not (0<=r<grid['rows'] and 0<=c<cols):
            return False
        cells.add(r*cols+c)
    return all(allowed.flat[i] for i in cells) and all(screening.segment_inside(a,b,ring)
        for ring in rings for a,b in zip(vertices,vertices[1:]))


def search_context(original, settings):
    directory,result = original
    grid = result['grid']
    terrain = field(directory,grid,'terrain')
    _,target = target_mask(directory,result,settings.target_bounds,terrain)
    if not target.any():
        raise HTTPException(422,'La zona objetivo no incluye celdas válidas del dominio de referencia.')
    affected = target & np.isfinite(field(directory,grid,'arrival'))
    area = int(affected.sum())*grid['cell_m']**2
    minimum = settings.min_reduction_m2 if settings.min_reduction_pct is None else area*settings.min_reduction_pct/100
    return terrain,target,affected,area,minimum


@router.get('/{run_id}/drainage/target')
def target_preview(run_id: UUID, w: float, s: float, e: float, n: float, image: bool = False):
    bounds = w,s,e,n
    if not valid_target_bounds(bounds):
        raise HTTPException(422,'Dibuja un rectángulo con límites geográficos válidos.')
    directory,result = reference_inputs(run_id)
    grid = result['grid']
    selected,valid = target_mask(directory,result,bounds)
    cells = int(np.count_nonzero(valid))
    if not cells:
        raise HTTPException(422,'La zona no incluye celdas válidas del dominio de referencia. Dibuja una zona mayor o muévela dentro del dominio.')
    if image:
        return Response(encode_categories(valid.astype('uint8'), grid['affine'], grid['crs'], result['web_bounds'], ['#514797']), media_type='image/png')
    affine = Affine(*grid['affine'])
    inside = True
    for lon,lat in search_ring(result,bounds):
        x,y = transformer(grid['crs']).transform(lon,lat)
        c,r = ~affine*(x,y)
        inside = inside and 0<=c<=grid['cols'] and 0<=r<=grid['rows']
    return dict(cells=cells,area_m2=cells*grid['cell_m']**2,cell_m=grid['cell_m'],
                clipped=not inside or bool(np.any(selected & ~valid)),bounds=result['bounds'])


def aligned_accumulation(grid, terrain):
    """Use the prepared diagnostic only if its current DEM matches the snapshot."""
    def aligned(src):
        return (src.shape==terrain.shape and src.transform==Affine(*grid['affine'])
                and src.crs==grid['crs'])
    try:
        with open_raster(DATA/'processed/elevation.tif') as src:
            if not aligned(src) or not np.array_equal(src.read(1,masked=True).filled(np.nan),terrain,equal_nan=True):
                return None
        with open_raster(DATA/'processed/contributing_cells.tif') as src:
            return src.read(1) if aligned(src) else None
    except OSError:
        return None


def prepare_search(original, settings, context=None, rejected=None):
    directory,result = original
    grid = result['grid']
    if settings.proposal:
        proposals = [(settings.proposal,None)]
    else:
        terrain,target,affected,area,minimum = context or search_context(original,settings)
        if not area or area < minimum:
            return []
        authorized = authorized_cells(result,target,terrain,settings.outside_m,settings.restrict_to_aoi)
        planning_mask = polygon_mask(result['aoi_ring'],grid)
        rings = []
        if settings.outside_m < grid['cell_m']:
            rings.append(search_ring(result,settings.target_bounds))
        if settings.restrict_to_aoi:
            rings.append(result['aoi_ring'])
        transform = transformer(grid['crs'])
        rings = [[transform.transform(lon,lat) for lon,lat in ring] for ring in rings]
        protected = [transform.transform(lon,lat) for lon,lat in search_ring(result,settings.target_bounds)]
        sectors = screening.flood_sectors(grid,affected,field(directory,grid,'peak'),
                                         field(directory,grid,'duration'),planning_mask)
        analysis = result['analysis']
        transit = field(directory,grid,'transit') if analysis.get('transit') else None
        east = north = activity = None
        if analysis.get('vectors'):
            peak_activity = np.zeros(terrain.shape,'f4')
            east = np.zeros_like(peak_activity)
            north = np.zeros_like(peak_activity)
            if transit is None:
                activity = np.zeros_like(peak_activity)
            previous = 0.
            for i,frame in enumerate(result['frames']):
                rate = field(directory,grid,'activity',i)
                choose = rate > peak_activity
                east[choose] = field(directory,grid,'east',i)[choose]
                north[choose] = field(directory,grid,'north',i)[choose]
                peak_activity[choose] = rate[choose]
                if activity is not None:
                    activity += rate * (frame['time_s']-previous)
                previous = frame['time_s']
        if transit is None and activity is None:
            raise HTTPException(422,'Esta referencia no incluye tránsito ni actividad. Reprodúcela con análisis para buscar recorridos.')
        proposals = screening.routes(grid,terrain,target,affected,transit if transit is not None else activity,
                                      east,north,settings.max_length_m,settings.candidates*6,
                                      authorized=authorized,sectors=sectors,
                                      accumulation=aligned_accumulation(grid,terrain),allow_ascent=settings.allow_ascent)
    entries = []
    seen = set()
    for proposal, rationale in proposals:
        try:
            geometry = geometry_for(original,proposal.model_copy(update={'evacuation_s': settings.evacuation_s}))
        except HTTPException as error:
            if settings.proposal or error.status_code!=422:
                raise
            continue
        if rationale is not None:
            if not route_allowed(geometry,grid,authorized,rings,settings.max_length_m):
                if rejected is not None:
                    rejected['territory'] += 1
                continue
            sector = rationale['sector']
            geometry['screening'] = dict(**rationale,sector_center=location(sector['row'],sector['col'],grid),
                outside_target=not route_allowed(geometry,grid,target,[protected],settings.max_length_m))
        if geometry['ascending_segments']:
            if settings.proposal:
                validate_ascent(geometry)
            elif not settings.allow_ascent:
                continue
            else:
                geometry.update(idealized_ascent=True,ascent_geometry=geometry['geometry_key'])
        seed = geometry['suggestion']['capacity_m3_s']
        capacities = settings.capacities or ([seed*m for m in settings.multipliers] if seed is not None else [])
        route_key = (tuple(sorted(geometry['capture_cells'])),geometry['outlet_cell'])
        if route_key in seen or not capacities:
            continue
        capacities = sorted(set(c for c in capacities if 0<=c<=1e6))
        if not capacities:
            continue
        seen.add(route_key)
        entries.append(dict(geometry=geometry,capacities=capacities))
        if len(entries)>=settings.candidates:
            break
    return entries


@router.post('/{run_id}/drainage/search/plan')
async def plan_search(run_id: UUID, settings: Search):
    global search_plan,planning
    if planning or active or (batch and batch['status']=='running'):
        raise HTTPException(409,'Hay una evaluación en curso.')
    cfg = configuration()
    count = (1 if settings.proposal else settings.candidates)*len(settings.capacities or settings.multipliers)
    if (count > min(18,cfg.get('max_drainage_evaluations',9))
            or any(not 0<=x<=1e6 for x in settings.capacities)
            or any(not 0<x<=100 for x in settings.multipliers)):
        raise HTTPException(422,'Ajusta el número de evaluaciones o usa capacidades y factores válidos.')
    original = reference_inputs(run_id)
    require_event(original)
    _,estimate = variant_params(original,settings.execution,'alternatives',settings.sources,cfg)
    planning = True
    rejected = dict(territory=0)
    try:
        context = None if settings.proposal and settings.min_reduction_pct is None else await asyncio.to_thread(search_context,original,settings)
        entries = await asyncio.to_thread(prepare_search,original,settings,context,rejected)
    finally:
        planning = False
    reference_inputs(run_id)
    RESULTS.mkdir(parents=True,exist_ok=True)
    count = sum(len(e['capacities']) for e in entries)
    effective = settings.model_dump()
    area = None
    if context is not None:
        area,minimum = context[-2:]
        effective['min_reduction_m2'] = minimum
    search_plan = dict(token=uuid4().hex, reference_id=run_id.hex, entries=entries, evaluations=count,
                        estimate=estimate*count, execution=settings.execution.model_dump(), profile='alternatives',
                        settings=effective, baseline_flood_m2=area, method=screening.METHOD, rejected=rejected)
    return {**search_plan,'space':storage(configuration())}


@router.post('/{run_id}/drainage/search/start',status_code=202)
async def start_search(run_id: UUID, body: StartSearch):
    global batch,batch_task,search_plan
    if active or stopping or (batch and batch['status']=='running'):
        raise HTTPException(409,'Hay una ejecución en curso.')
    plan = search_plan
    if not plan or plan['token']!=body.token.hex or plan['reference_id']!=run_id.hex or not plan['evaluations']:
        raise HTTPException(409,'Prepara otra búsqueda antes de ejecutar.')
    cfg = configuration()
    if plan['evaluations']>min(18,cfg.get('max_drainage_evaluations',9)):
        raise HTTPException(409,'El presupuesto de evaluaciones cambió. Prepara otra búsqueda.')
    if plan['estimate']>storage(cfg)['usable']:
        raise HTTPException(507,'El lote estimado excede el espacio utilizable. Reduce las evaluaciones o gestiona los resultados.')
    original = reference_inputs(run_id)
    batch = dict(id=body.token.hex,reference_id=run_id.hex,status='running',stop_requested=False,
                 evaluations=plan['evaluations'],attempts=[],ranking=[],current=None, settings=plan['settings'])
    search_plan = None
    batch_task = asyncio.create_task(run_search(original,plan,batch))
    return batch


@router.get('/drainage/search/latest')
def latest_search():
    if batch and not batch.get('stormwater'):
        return batch
    # Recover the latest batch's published attempts after restarting the service.
    # Attempts rejected before admission have no scientific files to reconstruct.
    rows = [s for s in ordered(catalog()) if s.get('search') and not s.get('detailed_of')]
    if not rows:
        return None
    newest = rows[0]
    search = newest['search']
    attempts = []
    for state in reversed(rows):
        if state['search']['id'] != search['id']:
            continue
        drain = state['drainage']
        entry = dict(id=state['id'],status=state['status'],candidate=state['search']['candidate'],
                     capacity_m3_s=drain['capacity_m3_s'],length_m=drain['length_m'],error=state.get('error'))
        if state['status']=='complete':
            data = load_json(RESULTS/state['id']/'result.json')
            entry['metrics'] = data['assessment']['scopes']
        attempts.append(entry)
    total = search.get('evaluations')
    settings = search['settings']
    legacy = search.get('method') != screening.METHOD and not settings.get('proposal')
    ranking = [] if legacy else screening.rank(attempts,settings)
    return dict(id=search['id'],reference_id=newest['reference_id'],status='recovered',stop_requested=False,
                evaluations=total,attempts=attempts,current=None,settings=settings,ranking=ranking,legacy=legacy)


@router.get('/drainage/search/{batch_id}')
async def search_status(batch_id: UUID):
    if not batch or batch['id']!=batch_id.hex:
        raise HTTPException(404,'El estado del lote ya no está en memoria. Las corridas están en el administrador.')
    return batch


@router.post('/drainage/search/{batch_id}/stop')
async def stop_search(batch_id: UUID):
    current = await search_status(batch_id)
    current['stop_requested'] = True
    return current


async def run_search(original,plan,current):
    settings = plan['settings']
    execution = Execution.model_validate(plan['execution'])
    try:
        for i,entry in enumerate(plan['entries'],1):
            for capacity in entry['capacities']:
                if stopping or current['stop_requested']:
                    return
                drain = dict(entry['geometry'],capacity_m3_s=capacity)
                attempt = dict(candidate=i,capacity_m3_s=capacity,length_m=drain['length_m'])
                current['current'] = attempt.copy()
                try:
                    queued = start_variant(original,execution,'alternatives',settings['sources'],batch_owned=True,
                                           reference_id=plan['reference_id'],drainage=drain,
                                           search=dict(id=current['id'],candidate=i,method=screening.METHOD,settings=settings,
                                                       evaluations=plan['evaluations']))
                    attempt['id'] = queued['id']
                    await task
                    directory = RESULTS/queued['id']
                    state = state_for(directory)
                    attempt.update(status=state['status'],error=state.get('error'))
                    if state['status']=='complete':
                        attempt['metrics'] = load_json(directory/'result.json')['assessment']['scopes']
                except Exception as error:
                    attempt.update(status='failed',error=error.detail if isinstance(error,HTTPException) else str(error))
                current['attempts'].append(attempt)
                current['ranking'] = screening.rank(current['attempts'],settings)
    finally:
        current.update(status='stopped' if stopping or current['stop_requested'] else 'complete',current=None)


def event_arrays(directory,result):
    grid = result['grid']
    n = len(result['frames'])
    return (*[field(directory,grid,k) for k in ('peak','arrival','duration')],raster_depth(directory,n-1,n,grid))


def publish_assessment(directory,state):
    path = directory/'result.json'
    result = load_json(path)
    original,base = reference_inputs(UUID(state['reference_id']))
    grid = result['grid']
    if grid!=base['grid']:
        raise ValueError('La grilla de evaluación difiere de la referencia.')
    simultaneous = {}
    bounds = (state.get('search') or {}).get('settings',{}).get('target_bounds')
    target = polygon_mask(search_ring(result,bounds),grid)
    if result.get('simultaneous') and base.get('simultaneous'):
        pairs = [('domain','domain_m2')] + ([] if bounds else [('target','aoi_m2'),('outside','outside_m2')])
        for scope,key in pairs:
            if all(key in run['simultaneous'] for run in (base,result)):
                simultaneous[scope] = {**change(base['simultaneous'][key],result['simultaneous'][key]),'samples_only':False}
    b = event_arrays(directory,result)
    r,c = divmod(state['drainage']['outlet_cell'],grid['cols'])
    rr,cc = np.ogrid[:grid['rows'],:grid['cols']]
    outlet = ((rr-r)**2+(cc-c)**2)*grid['cell_m']**2 <= screening.OUTLET_RADIUS_M**2
    masks = {key:mask for key,mask in [('target',target),('outside',~target),('outlet',outlet),('domain',slice(None))]
             if key not in simultaneous}
    if masks:
        maxima = sampled_maxima(original,base,directory,result,masks)
        simultaneous.update({k:{**change(*v),'samples_only':True} for k,v in maxima.items()})
    result['assessment'] = dict(scopes=screening.metrics(event_arrays(original,base),b,grid,
        target,state['drainage']['outlet_cell'],simultaneous),
        outlet_radius_m=screening.OUTLET_RADIUS_M, depth_change_m=screening.DEPTH_CHANGE_M,
        duration_change_s=screening.DURATION_CHANGE_S, search=state.get('search'))
    if state.get('detailed_of'):
        source,light = completed(UUID(state['detailed_of']))
        checks = [bool(np.allclose(x,y,rtol=2e-7,atol=2e-7,equal_nan=True)) for x,y in zip(event_arrays(source,light),b)]
        result['detailed_check'] = dict(zip(('peak','arrival','duration','final'),checks))
        for key in ('captured_m3','internal_m3','external_m3'):
            result['detailed_check'][key] = bool(np.isclose(result['drainage_summary'][key],light['drainage_summary'][key],rtol=1e-9,atol=1e-8))
    save_json(path,result)


def sampled_maxima(base,a,target,b,masks):
    grid = b['grid']
    by_time = {f['time_s']:i for i,f in enumerate(a['frames'])}
    maxima = {k:[0.,0.] for k in masks}
    found = False
    for j,frame in enumerate(b['frames']):
        i = by_time.get(frame['time_s'])
        if i is None:
            continue
        found = True
        for x,(directory,index,result) in enumerate(((base,i,a),(target,j,b))):
            flooded = raster_depth(directory,index,len(result['frames']),grid)>=b['threshold_m']
            for key,mask in masks.items():
                maxima[key][x] = max(maxima[key][x],float(np.count_nonzero(flooded[mask])*grid['cell_m']**2))
    return maxima if found else {}


@router.post('/{run_id}/drainage/detail',status_code=202)
async def detailed_drainage(run_id: UUID, execution: Execution):
    _,result = completed(run_id)
    if not result.get('drainage') or not result.get('assessment'):
        raise HTTPException(422,'Selecciona una alternativa con indicadores del evento.')
    reference_id = result['reference_id']
    return start_variant(reference_inputs(UUID(reference_id)),execution,reference_id=reference_id,
                         drainage=result['drainage'],detailed_of=run_id.hex,search=result['assessment'].get('search'))


@router.get('/{run_id}/drainage/series')
def drainage_series(run_id: UUID):
    directory,result = completed(run_id)
    if not result.get('drainage'):
        raise HTTPException(404,'La simulación no tiene drenaje.')
    return read_csv(directory/'output/drainage.csv')


def frame_for(run_id, frame):
    directory, result = completed(run_id)
    if not 0 <= frame < len(result['frames']):
        raise HTTPException(404, 'Instante no encontrado.')
    return directory, result, result['grid']


def field(directory, grid, name, frame=None):
    suffix = f'-{frame}' if frame is not None else ''
    path = directory/f'output/{name}{suffix}.f32'
    if not path.is_file():
        raise HTTPException(404, 'Indicador no disponible para esta ejecución.')
    if path.stat().st_size != 4*grid['rows']*grid['cols']:
        raise HTTPException(409,'El indicador guardado no coincide con la grilla de la ejecución.')
    return np.memmap(path, dtype='<f4', mode='r', shape=(grid['rows'],grid['cols']))


def comparison_inputs(run_id):
    target,result = completed(run_id)
    if not result.get('reference_id'):
        raise HTTPException(422,'La ejecución no está vinculada a una referencia.')
    base,original = (stormwater_reference if result.get('stormwater') else reference_inputs)(UUID(result['reference_id']))
    ignore = {'mode','ranks','threads','vectors','transit','sources','temporal','images','save_s','profile'}
    def physics(directory):
        values = {k:v for k,v in Scenario.model_validate(state_for(directory)['scenario']).model_dump().items() if k not in ignore}
        if values['boundary']!='stage':
            values.pop('stage_m')
        return values
    def mask_id(run):
        return ((run.get('performance') or {}).get('work') or {}).get('rain_mask')
    if (original['grid'] != result['grid'] or original['aoi_ring'] != result['aoi_ring']
             or original['threshold_m'] != result['threshold_m'] or physics(base) != physics(target)
             or (mask_id(original) and mask_id(result) and mask_id(original)!=mask_id(result))):
        raise HTTPException(409,'Los escenarios no son comparables: difieren la grilla, las condiciones o el ámbito.')
    if result.get('stormwater') and any(original['urban'][k]!=result['urban'][k]
            for k in ('network','geometry','effective_dt_s','substeps')):
        raise HTTPException(409,'La red o los subpasos viales de la comparación no coinciden.')
    return base,original,target,result,result['grid']


def stormwater_assessment(directory,state):
    baseline,a=stormwater_reference(UUID(state['reference_id']))
    b=load_json(directory/'result.json'); p=b['stormwater']; grid=b['grid']; count=b['urban']['controls']
    base_result=(a.get('performance') or {}).get('work') or {}
    new_result=(b.get('performance') or {}).get('work') or {}
    if any(a['urban'][k]!=b['urban'][k] for k in ('network','geometry','effective_dt_s','substeps')) or (
            base_result.get('rain_mask') and base_result['rain_mask']!=new_result.get('rain_mask')):
        raise ValueError('La referencia y la alternativa no comparten red, lluvia o paso efectivo.')
    geo=urban.geometry(urban.archive(RESULTS,None,p['geometry'],'geojson'),p['geometry'])
    lens=np.zeros(count)
    for f in geo['features']:
        props=f['properties']
        if 'length_m' in props: lens[props['index']]=props['length_m']
    selected=np.zeros(count,dtype=bool); selected[p['protected']]=True
    def road(d,name): return urban.numeric(d/'output','road-'+name,count)
    pa,pb=(road(d,'peak') for d in (baseline,directory)); da,db=(road(d,'duration') for d in (baseline,directory))
    ha,hb=(road(d,f'depth-{len(r["frames"])-1}') for d,r in ((baseline,a),(directory,b)))
    va,vb=(road(d,f'volume-{len(r["frames"])-1}') for d,r in ((baseline,a),(directory,b)))
    wet_a=pa>=.05; wet_b=pb>=.05; worse=wet_a&wet_b&((pb-pa>=.01)|(db-da>=10))
    better=(wet_a|wet_b)&((pa-pb>=.01)|(da-db>=10))
    def roads(mask):
        segment=mask&(lens>0); junction=mask&~(lens>0); total=lens[segment].sum()
        return dict(network_m=float(total),event_m=[float(lens[segment&wet].sum()) for wet in (wet_a,wet_b)],
                    event_pct=[float(100*lens[segment&wet].sum()/total) if total else None for wet in (wet_a,wet_b)],
                    final_m=[float(lens[segment&(h>=.05)].sum()) for h in (ha,hb)],
                    mean_peak_m=[float(x[segment].mean()) if np.any(segment) else None for x in (pa,pb)],
                    mean_duration_s=[float(x[segment].mean()) if np.any(segment) else None for x in (da,db)],
                    segments=[int((segment&x).sum()) for x in (wet_a,wet_b)],junctions=[int((junction&x).sum()) for x in (wet_a,wet_b)],
                    new_m=float(lens[segment&~wet_a&wet_b].sum()), relieved_m=float(lens[segment&wet_a&~wet_b].sum()),
                    aggravated_m=float(lens[segment&worse].sum()),improved_m=float(lens[segment&better].sum()),
                    final_volume_m3=[float(x[mask].sum()) for x in (va,vb)])
    area=np.memmap(directory/'output/residual-area.f64',dtype='<f8',mode='r')
    qa,qb=(field(d,grid,'peak').reshape(-1) for d in (baseline,directory)); ta,tb=(field(d,grid,'duration').reshape(-1) for d in (baseline,directory))
    fa,fb=(raster_depth(d,len(r['frames'])-1,len(r['frames']),grid).reshape(-1) for d,r in ((baseline,a),(directory,b)))
    x=qa>=.05; y=qb>=.05
    def residual(mask):
        return dict(event_m2=[float(area[mask&z].sum()) for z in (x,y)],new_m2=float(area[mask&~x&y].sum()),
                    aggravated_m2=float(area[mask&x&y&((qb-qa>=.01)|(tb-ta>=10))].sum()),
                    max_depth_m=[float(np.nanmax(z[mask])) if mask.any() else None for z in (qa,qb)],
                    final_volume_m3=[float(np.nansum(z[mask]*area[mask])) for z in (fa,fb)])
    near=np.zeros(len(area),dtype=bool); near[p['receiver_neighbourhood']]=True; near &= area>0
    protected=roads(selected); receive=residual(near)
    protected.update(reference_simultaneous_sampled_m=max(float(lens[selected&(road(baseline,f'depth-{i}')>=.05)].sum())
                     for i in range(len(a['frames']))), intervention_simultaneous_exact_m=b['stormwater_summary']['protected_simultaneous_m'])
    receive.update(reference_simultaneous_sampled_m2=max(float(area[near&(raster_depth(baseline,i,len(a['frames']),grid).reshape(-1)>=.05)].sum())
                   for i in range(len(a['frames']))), intervention_simultaneous_exact_m2=b['stormwater_summary']['receiver_simultaneous_m2'])
    b['stormwater_assessment']=dict(protected=protected,other_roads=roads(~selected),residual=residual(area>0),receiver=receive,
        surface_return_to_roads_m3=[r['urban']['frames'][-1]['to_road_m3'] for r in (a,b)],
        domain_final_m3=[r['frames'][-1]['stored_m3'] for r in (a,b)],mass_residual_m3=b['frames'][-1]['residual_m3'],
        source_residual_m3=[r['residual_m3'] for r in b['frames'][-1].get('source_budget',[])])
    save_json(directory/'result.json',b)


@router.get('/{run_id}/stormwater/differences/{kind}')
def stormwater_differences(run_id: UUID,kind: Literal['depth','peak','duration']):
    a,ref,b,res,_=comparison_inputs(run_id)
    if not res.get('stormwater'): raise HTTPException(422,'Selecciona una evaluación vial.')
    n=res['urban']['controls']
    def road(d,r): return urban.numeric(d/'output',f'road-depth-{len(r["frames"])-1}' if kind=='depth' else 'road-'+kind,n)
    return urban.json_array(road(b,res)-road(a,ref))


@router.post('/{run_id}/stormwater/detail',status_code=202)
async def stormwater_detail(run_id: UUID, execution: Execution):
    _,result=completed(run_id)
    if not result.get('stormwater'): raise HTTPException(422,'Selecciona una evaluación vial.')
    reference=result['reference_id']
    return start_variant(stormwater_reference(UUID(reference)),execution,'complete',True,reference_id=reference,
                         stormwater=result['stormwater'],detailed_of=run_id.hex)


@lru_cache(maxsize=12)
def event_comparison(base,target,rows,cols,affine,crs,ring,threshold,scope):
    grid = dict(rows=rows, cols=cols, affine=affine, crs=crs)
    mask = polygon_mask(ring,grid) if scope == 'aoi' else slice(None)
    a,b = (field(d,grid,'peak')[mask] for d in (base,target))
    if not np.any(np.isfinite(a)):
        return None
    durations = [field(d,grid,'duration')[mask] for d in (base,target)]
    arrivals = [field(d,grid,'arrival')[mask] for d in (base,target)]
    x,y = [np.isfinite(values) for values in arrivals]
    area = abs(affine[0]*affine[4])
    def first(values):
        finite = values[np.isfinite(values)]
        return float(finite.min()) if finite.size else None
    return dict(event_flood_m2=change(float(x.sum()*area),float(y.sum()*area)),
                new_m2=float((~x & y).sum()*area), relieved_m2=float((x & ~y).sum()*area),
                both_m2=float((x & y).sum()*area), dry_m2=float((np.isfinite(a) & ~x & ~y).sum()*area),
                peak_m=change(float(np.nanmax(a)),float(np.nanmax(b))),
                max_duration_s=change(*(float(np.nanmax(x)) for x in durations)),
                first_arrival_s=[first(x) for x in arrivals])


@router.get('/{run_id}/comparison/{frame}')
def comparison(run_id: UUID, frame: int, scope: Literal['aoi','domain'] = 'aoi'):
    base,a,target,b,grid = comparison_inputs(run_id)
    if not 0 <= frame < len(b['frames']):
        raise HTTPException(404,'Instante no encontrado.')
    event = event_comparison(base,target,grid['rows'],grid['cols'],tuple(grid['affine']),grid['crs'],
                             tuple(map(tuple,b['aoi_ring'])),b['threshold_m'],scope)
    fb = b['frames'][frame]
    fa = next((f for f in a['frames'] if f['time_s']==fb['time_s']), None)
    sa,sb = ((fa or {}).get('aoi'),fb.get('aoi')) if scope == 'aoi' else (fa,fb)
    if event is None:
        raise HTTPException(422,'El área de interés no contiene celdas válidas. Selecciona el dominio.')
    def sources(f,s):
        return s.get('source_m3') if scope == 'aoi' else [r['stored_m3'] for r in f.get('source_budget',[])]
    exact = bool(a.get('simultaneous') and b.get('simultaneous'))
    if exact:
        maximum = change(*(run['simultaneous'][f'{scope}_m2'] for run in (a,b)))
    else:
        maximum = change(*(max((f['aoi'] if scope == 'aoi' else f)['flood_m2'] for f in run['frames']) for run in (a,b)))
    return dict(**event, scope=scope, time_s=fb['time_s'], threshold_m=b['threshold_m'],
                simultaneous_exact=exact, simultaneous_m2=maximum,
                 instant={key:change(sa[key],sb[key]) for key in ('flood_m2','max_m','stored_m3')} if sa and sb else None,
                 evacuated_m3=change(fa['boundary_m3']+fa['external_m3'],fb['boundary_m3']+fb['external_m3']) if fa else None,
                 stored_by_source_m3=[sources(fa,sa) if sa else None,sources(fb,sb) if sb else None])


@lru_cache(maxsize=12)
def difference_png(base,target,kind,frames,counts,rows,cols,affine,crs,bounds,cutoff):
    grid = dict(rows=rows,cols=cols)
    if kind == 'extent':
        cells = extent_categories(*(np.isfinite(field(d,grid,'arrival')) for d in (base,target)))
        return encode_categories(cells,affine,crs,bounds,EXTENT_COLORS)
    a,b = difference_fields(base,target,kind,frames,counts,grid)
    return encode_categories(categories(a,b,kind,cutoff),affine,crs,bounds,DIFFERENCE_COLORS)


def difference_fields(base,target,kind,frames,counts,grid):
    return tuple(raster_depth(d,f,n,grid) if kind == 'depth' else field(d,grid,kind)
                 for d,f,n in zip((base,target),frames,counts))


def matching_frames(a,b,kind,frame):
    if kind != 'depth':
        return (0,0),(0,0)
    match = next((i for i,f in enumerate(a['frames']) if f['time_s']==b['frames'][frame]['time_s']),None)
    if match is None:
        raise HTTPException(409,'No disponible: la referencia no guardó el mismo instante.')
    return (match,frame),(len(a['frames']),len(b['frames']))


@router.get('/{run_id}/differences/{kind}/{frame}.png')
def difference_image(run_id: UUID, kind: Literal['depth','peak','duration','extent'], frame: int,
                     cutoff: float = Query(.01,ge=0,le=10800,allow_inf_nan=False)):
    base,a,target,b,grid = comparison_inputs(run_id)
    count = len(b['frames'])
    if not 0 <= frame < count:
        raise HTTPException(404,'Instante no encontrado.')
    frames,counts = matching_frames(a,b,kind,frame)
    png_data = difference_png(base,target,kind,frames,counts,grid['rows'],grid['cols'],
                              tuple(grid['affine']),grid['crs'],tuple(b['web_bounds']),cutoff if kind!='extent' else 0)
    return Response(png_data,media_type='image/png',headers={'Cache-Control':'public, max-age=31536000, immutable'})


@router.get('/{run_id}/differences/{kind}/{frame}.tif')
def difference_tiff(run_id: UUID, kind: Literal['depth','peak','duration'], frame: int):
    base,original,target,b,grid = comparison_inputs(run_id)
    count = len(b['frames'])
    if not 0 <= frame < count:
        raise HTTPException(404,'Instante no encontrado.')
    frames,counts = matching_frames(original,b,kind,frame)
    a,h = difference_fields(base,target,kind,frames,counts,grid)
    return export_tiff(h.astype('f8')-a,grid,'s' if kind == 'duration' else 'm',f'difference-{kind}-{frame}',
                       intervention=run_id.hex,reference=b['reference_id'],method='intervention minus reference',
                       time_s=b['frames'][frame if kind=='depth' else -1]['time_s'])


def fraction(directory, grid, frame):
    highlands = field(directory,grid,'source0',frame)
    stored = highlands + sum(field(directory,grid,f'source{s}',frame) for s in range(1,4))
    return np.divide(highlands, stored, out=np.full_like(highlands,np.nan), where=stored >= 1e-6)


def encode_categories(category, affine, crs, bounds, colors):
    rows, cols = category.shape
    web = np.zeros_like(category)
    reproject(category, web, src_transform=Affine(*affine), src_crs=crs,
              dst_transform=from_bounds(*bounds, cols, rows), dst_crs='EPSG:3857',
              dst_nodata=0, resampling=Resampling.nearest)
    rgba = np.array([(0,0,0,0)]+[tuple(bytes.fromhex(c[1:]))+(255,) for c in colors], dtype=np.uint8)
    with BytesIO() as stream:
        Image.fromarray(rgba[web]).save(stream, format='PNG')
        return stream.getvalue()


def classify(values, breaks):
    category = np.zeros(values.shape, dtype=np.uint8)
    for i, threshold in enumerate(np.array(breaks,dtype=values.dtype),1):
        category[values >= threshold] = i
    return category


@lru_cache(maxsize=8)
def png(directory, frame, count, rows, cols, affine, crs, bounds):
    depth = raster_depth(directory,frame,count,dict(rows=rows,cols=cols))
    return encode_categories(classify(depth,THRESHOLDS), affine, crs, bounds, COLORS)


@router.get('/regions/{domain}/{region}.png')
def region_preview(domain: str, region: Literal['all','highlands','urban']):
    cfg = configuration()
    if domain not in cfg['domains']:
        raise HTTPException(404,'Dominio no configurado.')
    path = DATA/cfg['domains'][domain]['dem']
    if not path.is_file():
        raise HTTPException(503,'Terreno no disponible.')
    return Response(region_png(path, path.stat().st_mtime_ns, json.dumps(cfg['rain_regions']), region), media_type='image/png')


@lru_cache(maxsize=4)
def region_png(path, revision, specs, region):
    with open_raster(path) as src:
        affine, crs = src.transform, src.crs.to_string()
        grid = dict(rows=src.height,cols=src.width,affine=list(affine)[:6],crs=crs)
        z = src.read(1,masked=True).astype('float32').filled(np.nan)
        labels = rain_mask(grid,z,json.loads(specs))
        mask = np.isfinite(z) & (True if region == 'all' else labels == SOURCES.index(region))
        return encode_categories(mask.astype('uint8'), grid['affine'], crs,
                                 transform_bounds(crs,'EPSG:3857',*src.bounds), ['#b54f25'])


@router.get('/regions/{domain}')
def region_bounds(domain: str):
    entry = configuration()['domains'].get(domain)
    if not entry or not (DATA/entry['dem']).is_file():
        raise HTTPException(404,'Dominio no disponible.')
    with open_raster(DATA/entry['dem']) as src:
        web = transform_bounds(src.crs,'EPSG:3857',*src.bounds)
    return dict(bounds=transform_bounds('EPSG:3857','EPSG:4326',*web))


@router.get('/{run_id}/frames/{frame}.png')
def image(run_id: UUID, frame: int):
    directory, result, grid = frame_for(run_id, frame)
    if not result.get('analysis',{}).get('images',True):
        raise HTTPException(404,'Generación de imágenes desactivada para esta ejecución.')
    data = png(directory, frame, len(result['frames']), grid['rows'], grid['cols'], tuple(grid['affine']),
               grid['crs'], tuple(result['web_bounds']))
    return Response(data, media_type='image/png', headers={'Cache-Control':'public, max-age=31536000, immutable'})


# Fixed display classes shared with frontend/src/flow-legend.tsx (m³/s).
ACTIVITY_BREAKS = (0., .01, .1, 1., 10.)
ACTIVITY_COLORS = ('#a8d6cb','#7cbdaf','#509f93','#2c8077','#155d57')


@lru_cache(maxsize=8)
def activity_png(directory, frame, rows, cols, affine, crs, bounds, has_interval):
    activity = field(directory,dict(rows=rows,cols=cols),'activity',frame)
    category = classify(activity, ACTIVITY_BREAKS)
    category[~np.isfinite(activity) | (activity <= 0)] = 0
    if not has_interval:
        category.fill(0)
    return encode_categories(category,affine,crs,bounds,ACTIVITY_COLORS)


@router.get('/{run_id}/frames/{frame}/intensity.png')
def intensity_image(run_id: UUID, frame: int):
    directory, result, grid = frame_for(run_id,frame)
    analysis = result.get('analysis',{})
    if result.get('urban') or not analysis.get('vectors') or not analysis.get('images',True):
        raise HTTPException(404,'Ráster de intensidad no disponible para esta ejecución.')
    times = result['frames']
    has_interval = times[frame]['time_s'] > (times[frame-1]['time_s'] if frame else 0)
    data = activity_png(directory,frame,grid['rows'],grid['cols'],tuple(grid['affine']),
                        grid['crs'],tuple(result['web_bounds']),has_interval)
    return Response(data,media_type='image/png',headers={'Cache-Control':'public, max-age=31536000, immutable'})


@lru_cache(maxsize=12)
def analysis_png(directory, name, frame, rows, cols, affine, crs, bounds):
    grid = dict(rows=rows,cols=cols)
    data = fraction(directory,grid,frame) if name == 'origin' else field(directory,grid,name)
    breaks, colors = LAYER_STYLES[name]
    category = classify(data, breaks)
    if name == 'origin':
        # Keep the thematic layer legible; the scientific fraction and point query retain wet cells below this cutoff.
        stored = sum(field(directory,grid,f'source{s}',frame) for s in range(4))
        category[stored < THRESHOLDS[0]*affine[0]**2] = 0
    return encode_categories(category, affine, crs, bounds, colors)


@router.get('/{run_id}/layers/{name}/{frame}.png')
def layer_image(run_id: UUID, name: str, frame: int):
    directory, result, grid = frame_for(run_id,frame)
    if name not in result.get('layers', {}) or not result.get('analysis',{}).get('images',True):
        raise HTTPException(404,'Capa no disponible para esta ejecución.')
    data = analysis_png(directory,name,frame if name == 'origin' else None,grid['rows'],grid['cols'],
                        tuple(grid['affine']),grid['crs'],tuple(result['web_bounds']))
    return Response(data,media_type='image/png',headers={'Cache-Control':'public, max-age=31536000, immutable'})


@router.get('/{run_id}/frames/{frame}.tif')
def geotiff(run_id: UUID, frame: int):
    directory, result, grid = frame_for(run_id, frame)
    depth = raster_depth(directory, frame, len(result['frames']), grid)
    return export_tiff(depth,grid,'m',f'depth-{frame}',run_id=run_id.hex,time_s=result['frames'][frame]['time_s'],
                       scenario=json.dumps(state_for(directory)['scenario']))


def export_tiff(data, grid, unit, name, **tags):
    with MemoryFile() as file:
        with file.open(driver='GTiff', width=grid['cols'], height=grid['rows'], count=1,
                       dtype=data.dtype, nodata=np.nan, crs=grid['crs'], transform=Affine(*grid['affine']),
                       compress='deflate', tiled=True) as dst:
            dst.write(data, 1)
            dst.set_band_unit(1,unit)
            dst.update_tags(**tags)
        content = file.read()
    return Response(content, media_type='image/tiff', headers={'Content-Disposition': f'attachment; filename="{name}.tif"'})


@router.get('/{run_id}/layers/{name}/{frame}.tif')
def analysis_tiff(run_id: UUID, name: str, frame: int):
    directory, result, grid = frame_for(run_id,frame)
    if name not in FIELDS:
        raise HTTPException(404,'Indicador desconocido.')
    time = result['frames'][frame]['time_s']
    start = time
    if name in ('east','north','activity'):
        start = result['frames'][frame-1]['time_s'] if frame else 0
    if name == 'origin':
        data = fraction(directory,grid,frame)
    elif name in ('peak','peak-time','transit','arrival','duration'):
        start,time = 0,result['frames'][-1]['time_s']
        data = field(directory,grid,name)
    else:
        data = field(directory,grid,name,frame)
    unit, method = FIELDS[name]
    return export_tiff(data,grid,unit,f'{name}-{frame}',run_id=run_id.hex,version=2,from_s=start,to_s=time,
                       method=method, domain=grid.get('domain',''), scenario=json.dumps(state_for(directory)['scenario']))


@lru_cache(maxsize=8)
def transformer(crs):
    return Transformer.from_crs('EPSG:4326', crs, always_xy=True)


@lru_cache(maxsize=8)
def to_geographic(crs):
    return Transformer.from_crs(crs,'EPSG:4326',always_xy=True)


@router.get('/{run_id}/frames/{frame}/vectors')
def vectors(run_id: UUID, frame: int, west: float = Query(ge=-180,le=180), south: float = Query(ge=-85,le=85),
            east: float = Query(ge=-180,le=180), north: float = Query(ge=-85,le=85),
            spacing_m: float = Query(ge=1,le=1e7), threshold: float = Query(.001,ge=0,le=1e6)):
    directory, result, grid = frame_for(run_id,frame)
    if west >= east or south >= north:
        raise HTTPException(422,'Extensión de mapa inválida.')
    if not result.get('analysis',{}).get('vectors'):
        raise HTTPException(404,'Corrientes no disponibles para esta ejecución.')
    time = result['frames'][frame]['time_s']
    start = result['frames'][frame-1]['time_s'] if frame else 0
    response = dict(from_s=start,to_s=time,arrows=[])
    bounds = result['bounds']
    west,south,east,north = max(west,bounds[0]),max(south,bounds[1]),min(east,bounds[2]),min(north,bounds[3])
    if west >= east or south >= north or start == time:
        return response
    l,b,r,t = transform_bounds('EPSG:4326',grid['crs'],west,south,east,north)
    affine = Affine(*grid['affine'])
    r0,c0 = rowcol(affine,l,t)
    r1,c1 = rowcol(affine,r,b)
    r0,c0 = max(0,r0),max(0,c0)
    r1,c1 = min(grid['rows'],r1+1),min(grid['cols'],c1+1)
    if r0 >= r1 or c0 >= c1:
        return response
    stride = max(1,round(spacing_m/grid['cell_m']))
    while (math.ceil((r1-r0)/stride)+1)*(math.ceil((c1-c0)/stride)+1) > 1500:
        stride *= 2
    fields = [field(directory,grid,k,frame) for k in ('east','north','activity')]
    qe,qn,qa = fields
    rows,cols,es,ns,activities = [],[],[],[],[]
    for rr in range(r0//stride*stride,r1,stride):
        for cc in range(c0//stride*stride,c1,stride):
            y,x = max(rr,r0),max(cc,c0)
            block = qa[y:min(rr+stride,r1),x:min(cc+stride,c1)]
            idx = np.argmax(np.nan_to_num(block,nan=-1))
            j,i = np.unravel_index(idx,block.shape)
            activity = float(block[j,i])
            if not math.isfinite(activity) or activity <= 0 or activity < threshold:
                continue
            j,i = y+j,x+i
            rows.append(j); cols.append(i); activities.append(activity)
            es.append(float(qe[j,i])); ns.append(float(qn[j,i]))
    if rows:
        x,y = affine * (np.array(cols)+.5,np.array(rows)+.5)
        magnitude = np.hypot(es,ns)
        along = np.divide(grid['cell_m'],magnitude,out=np.zeros_like(magnitude),where=magnitude>0)
        transform = to_geographic(grid['crs'])
        lon,lat = transform.transform(x,y)
        lon2,lat2 = transform.transform(x+along*es,y+along*ns)
        response['arrows'] = [[a,b,c,d,q,m] for a,b,c,d,q,m in zip(lat,lon,lat2,lon2,activities,magnitude.tolist())
                              if south <= a <= north and west <= b <= east]
    return response


def location(r,c,grid):
    x,y = Affine(*grid['affine'])*(c+.5,r+.5)
    lon,lat = to_geographic(grid['crs']).transform(x,y)
    return dict(lat=lat,lon=lon)


def elevation(directory, grid, r, c):
    path = directory/'output/terrain.f32'
    if path.is_file():
        return float(field(directory,grid,'terrain')[r,c])
    # Legacy runs had no elevation snapshot. Use the current DEM only on the identical grid.
    entry = configuration()['domains'].get(state_for(directory)['scenario']['domain'])
    if entry and (DATA/entry['dem']).is_file():
        with open_raster(DATA/entry['dem']) as src:
            if (src.shape == (grid['rows'],grid['cols']) and src.transform == Affine(*grid['affine'])
                    and src.crs.to_string() == grid['crs']):
                from rasterio.windows import Window
                value = src.read(1,window=Window(c,r,1,1),masked=True)[0,0]
                if not np.ma.is_masked(value) and np.isfinite(value):
                    return float(value)
    return None


@router.get('/{run_id}/frames/{frame}/maximum')
def maximum(run_id: UUID, frame: int, scope: Literal['domain','aoi'] = 'domain', event: bool = False):
    directory, result, grid = frame_for(run_id,frame)
    depth = field(directory,grid,'peak') if event else raster_depth(directory,frame,len(result['frames']),grid)
    if scope == 'aoi':
        ring = result.get('aoi_ring') or load_json(DATA/'metadata/terrain.json')['aoi_ring']
        depth = np.where(polygon_mask(ring,grid),depth,np.nan)
    if not np.any(depth > 0):
        raise HTTPException(404,'No hay agua almacenada en el ámbito seleccionado.')
    r,c = np.unravel_index(np.nanargmax(depth),depth.shape)
    time = result['frames'][frame]['time_s']
    if event:
        peak_time = directory/'output/peak-time.f32'
        time = float(field(directory,grid,'peak-time')[r,c]) if peak_time.is_file() else None
        if time is not None and (not math.isfinite(time) or time < 0):
            time = None
    return dict(**location(r,c,grid),depth_m=float(depth[r,c]),time_s=time,elevation_m=elevation(directory,grid,r,c))


@router.get('/{run_id}/frames/{frame}/sample')
def sample(run_id: UUID, frame: int, lat: float = Query(ge=-90,le=90), lon: float = Query(ge=-180,le=180)):
    directory, result, grid = frame_for(run_id, frame)
    x,y = transformer(grid['crs']).transform(lon,lat)
    if math.isfinite(x) and math.isfinite(y):
        r,c = rowcol(Affine(*grid['affine']), x,y)
        if 0 <= r < grid['rows'] and 0 <= c < grid['cols']:
            depth = float(raster_depth(directory,frame,len(result['frames']),grid)[r,c])
            if math.isfinite(depth):
                analysis = result.get('analysis',{})
                ar = float(np.memmap(directory/'output/residual-area.f64',dtype='<f8',mode='r',shape=(grid['rows'],grid['cols']))[r,c]) if result.get('urban') else grid['cell_m']**2
                data = dict(depth_m=depth, lat=lat, lon=lon, time_s=result['frames'][frame]['time_s'], volume_m3=depth*ar)
                if analysis.get('sources'):
                    volumes = [float(field(directory,grid,f'source{s}',frame)[r,c]) for s in range(4)]
                    total = sum(volumes)
                    data['sources'] = ([dict(name=name,volume_m3=v,fraction=v/total) for name,v in zip(SOURCES,volumes)]
                                       if total >= 1e-6 else None)
                if analysis.get('vectors'):
                    e,n,q = (float(field(directory,grid,key,frame)[r,c]) for key in ('east','north','activity'))
                    data['flow'] = dict(east_m3_s=e,north_m3_s=n,activity_m3_s=q,resultant_m3_s=math.hypot(e,n),
                                        bearing_grid_deg=(math.degrees(math.atan2(e,n))%360 if e or n else None),
                                        from_s=result['frames'][frame-1]['time_s'] if frame else 0)
                for name in ('peak','peak-time','arrival','duration','transit'):
                    if analysis.get('transit' if name == 'transit' else 'temporal'):
                        value = float(field(directory,grid,name)[r,c])
                        data[name] = value if math.isfinite(value) else None
                return data
    raise HTTPException(404, 'Punto fuera del dominio o sin datos.')
