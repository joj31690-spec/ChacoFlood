"""Small native publication and comparator checks in a fresh external catalog."""
import asyncio
import json
import os
import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import numpy as np

path = Path(sys.argv[1]).resolve()
assert path.parent == Path('/tmp/opencode') and not any(path.iterdir())
os.environ['CHACOFLOOD_RESULTS'] = str(path/'catalog')
from backend import simulations as s
from backend.performance import compare, identity, relative


async def run():
    s.RESULTS.mkdir()
    assert s.storage(s.configuration())['disk_free'] > s.RESERVE_BYTES+32*2**20
    archived = path/'reference/output'
    archived.mkdir(parents=True)
    np.ones((3,2),dtype='<f4').tofile(archived/'terrain.f32')
    np.array([0,0,1,1,2,2],dtype='u1').tofile(archived/'regions.u8')
    dem_hash = s.digest_file(archived/'terrain.f32')
    grid = dict(rows=3,cols=2,cell_m=30,affine=[30,0,0,0,-30,90],crs='EPSG:3857',terrain_sha256=dem_hash)
    ring = [[0,0],[.001,0],[.001,.001],[0,.001],[0,0]]
    base = dict(grid=grid,aoi_ring=ring,threshold_m=.05)
    net = path/'roads.txt'
    net.write_text('CHACO-URBAN-1 1 1 0 1 0 3 2\n0 1 1 10\n0 0 100 1\n')
    geo = path/'roads.geojson'
    geo.write_text(json.dumps(dict(type='FeatureCollection',features=[dict(type='Feature',geometry=dict(type='LineString',coordinates=[[0,0],[.0001,.0001]]),properties=dict(length_m=10,index=0))])))
    for src, ext in ((net,'txt'),(geo,'geojson')):
        s.urban.archive(s.RESULTS,src,s.digest_file(src),ext)
    base['urban'] = dict(network=s.digest_file(net),geometry=s.digest_file(geo),terrain=dem_hash,osm='test',mask='test',version=1,graph='test')
    drain = dict(capacity_m3_s=1.,discharge='internal',capture_cells=[0,2],outlet_cell=4,vertices=[],outlet_center=[0,0])
    collector = dict(receiver=dict(cell=4),capacity_m3_s=.8,captures=[dict(gid=6)],individual_m3_s=[.8],activation_m=0.,protected=[],receiver_neighbourhood=[],grid_cells=6)
    async def launch(name, mode, intervention=None, plan_name=None, cuts=None, stale=False):
        count,threads = dict(sequential=(1,1),openmp=(1,2),mpi=(3,1),hybrid=(2,2))[mode]
        opts = dict(urban={}) if intervention=='stormwater' else {}
        p = s.Scenario(mode=mode,ranks=count,threads=threads,rain_minutes=0,total_minutes=.25/60,
                       dt_s=.25,loss_pct=0,initial_m=.01,boundary='closed',save_s=0,temporal=False,
                       images=False,**opts)
        id = uuid4().hex
        dest = s.RESULTS/id
        dest.mkdir()
        state = dict(id=id,status='running',created_at='2026-12-11T00:00:00Z',name=name,scenario=p.model_dump())
        if intervention:
            state[intervention] = drain if intervention=='drainage' else collector | dict(name=plan_name)
        s.save_json(dest/'status.json',state)
        cfg = s.configuration()
        cfg['urban_blocks'] = {str(count):cuts} if cuts else {}
        await s.execute(dest,state,p,None,cfg,(archived.parent,base))
        if stale:
            assert state['status']=='failed' and 'no corresponde a las fuentes instaladas' in state['error'], state
            assert not (dest/'output').exists()
            return None
        assert state['status']=='complete',state.get('error')
        return id,s.load_json(dest/'result.json')['performance']

    products = {}
    for kind in ('drainage','stormwater'):
        products[kind] = {}
        for mode in ('sequential','openmp','mpi','hybrid'):
            products[kind][mode] = await launch(f'Prueba {kind} {mode}',mode,kind,mode)
        _,seq=products[kind]['sequential']
        for mode,(_,perf) in products[kind].items():
            assert compare(seq,perf,'kernel_s')['comparison_status']=='controlled'
            assert perf['binary_sha256']==seq['binary_sha256'] if mode=='sequential' else perf['binary_sha256']!=seq['binary_sha256']
    _,seq=products['stormwater']['sequential']
    _,mpi=products['stormwater']['mpi']
    _,explicit=await launch('Prueba stormwater con corte explícito','hybrid','stormwater','explicit',[1,2])
    assert explicit['experiment']['urban_blocks']==[1,2]
    assert explicit['experiment']['observed_row_blocks']==[[0,1],[1,2]]
    assert compare(seq,explicit,'kernel_s')['comparison_status']=='indicative'
    cases = dict()
    for key, value in dict(engine_source='other',model='territorial',profile='complete',stormwater_identity='other').items():
        test = mpi | dict(work=mpi['work'] | {key:value})
        cases[key] = compare(seq,test,'kernel_s')['comparison_reason']
        assert cases[key]=='different_work'
    for key in ('libraries','boot_fingerprint'):
        env = deepcopy(mpi['environment'])
        if key=='libraries': env['engines']['mpi']['libraries']['libmpi.so.40']='other'
        else: next(iter(env['nodes'].values()))[key]='other'
        assert compare(seq,mpi | dict(environment=env,environment_hash=identity(env)),'kernel_s')['comparison_reason']=='different_infrastructure'
    assert compare(seq,mpi | dict(experiment=dict(partition='explicit-row-blocks-v1')),'kernel_s')['comparison_status']=='indicative'
    assert compare(seq,mpi | dict(work=None),'kernel_s')['comparison_reason']=='missing_work'
    assert compare(seq,mpi,'kernel_s',base_problem='allocation_inconsistent')['relative'] is None
    assert compare(seq,mpi | dict(kernel_s=0),'kernel_s')['relative'] is None
    assert relative(1,2,2)['reduction_pct']==-100 and relative(3,1,2)['efficiency_pct']==150
    with patch.object(s,'scientific_digest',return_value='0'*64):
        await launch('Ejecutable con identidad desactualizada','sequential',stale=True)
    storage=await s.storage_for()
    assert storage['count']==9 and storage['shared_urban_bytes']>0 and not storage['unknown']
    return {kind:{mode:dict(id=id,source=p['build']['source'],binary=p['binary_sha256'],kernel_s=p['kernel_s'],experiment=p['experiment'])
                  for mode,(id,p) in runs.items()} for kind,runs in products.items()}


print(json.dumps(asyncio.run(run()),indent=2))
