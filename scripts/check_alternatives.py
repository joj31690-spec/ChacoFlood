"""Focused regression checks for drainage profiles and exploratory screening."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

import numpy as np
from pydantic import ValidationError
from starlette.requests import Request

from backend import alternatives as a, simulations as s
from backend.drainage import Proposal, capacity_suggestion, discretize, write_contract
from scripts.check_analysis import execute, read, rows


class GeometryTests(TestCase):
    def setUp(self):
        self.grid = dict(rows=11,cols=15,cell_m=10, affine=[10,0,425000,0,-10,7580000],crs='EPSG:32720')
        self.inverse = s.to_geographic(self.grid['crs'])

    def xy(self,r,c):
        return self.inverse.transform(425000+10*(c+.5),7580000-10*(r+.5))

    def test_interception_profile_and_no_extraction_in_conduction(self):
        z = np.zeros((11,15),dtype='<f4')
        vertices = [self.xy(0,c) for c in range(6)]
        full = discretize(Proposal(vertices=vertices,capacity_m3_s=4),self.grid,z)
        cut = discretize(Proposal(vertices=vertices,capacity_m3_s=4,capture_end=1),self.grid,z)
        self.assertEqual(full['capture_cells'],[0,1,2,3,4])
        self.assertEqual(cut['capture_cells'],[0,1])
        self.assertEqual(cut['profile'][-1]['cell'],5)
        self.assertAlmostEqual(cut['capture_length_m'],10)
        self.assertAlmostEqual(cut['conveyance_length_m'],40)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            z.tofile(path/'z.f32')
            write_contract(path/'drain.txt',cut)
            execute(path/'z.f32',path/'out',z.shape,dx=10,rain=0,rain_s=0,total=1,dt=1,initial=.1,
                    edge='closed',drainage=path/'drain.txt')
            np.testing.assert_allclose(read(path/'out','final.f64',z.shape)[0,:6],[.08,.08,.1,.1,.1,.14],atol=1e-14)

    def test_suggestion_uses_simultaneous_stock(self):
        data = [(0,np.array([.4,0.])),(10,np.array([0.,.9]))]
        result = capacity_suggestion(data,[0,1],100,30)
        self.assertEqual((result['samples'],result['max_m3'],result['capacity_m3_s']),(2,90,3))
        self.assertEqual(capacity_suggestion(data[-1:],[0,1],100,30)['samples'],1)
        self.assertIsNone(capacity_suggestion([], [0],100,30)['capacity_m3_s'])
        self.assertIsNone(capacity_suggestion([(0,np.zeros(2))],[0],100,30)['capacity_m3_s'])

    def test_routes_are_deterministic_and_avoid_nodata(self):
        z = np.tile(np.arange(15,0,-1,dtype='f4'),(11,1))
        z[3,5]=np.nan
        target = np.zeros_like(z,dtype=bool);target[:,3:10]=True
        affected=np.zeros_like(target);affected[2:5,3:5]=True;affected[8,4]=True
        peak = np.where(affected,.2,0.)
        activity = np.zeros_like(z);activity[2,4]=5;activity[8,4]=9
        def find(allowed=target,terrain=z,ascents=False,wet=affected):
            sectors=a.flood_sectors(self.grid,wet,peak,wet*60.,target)
            return [dict(discretize(p,self.grid,terrain),sector=info['sector']) for p,info in a.routes(
                self.grid,terrain,target,wet,activity,np.ones_like(z),np.zeros_like(z),100,3,
                authorized=allowed & np.isfinite(terrain),sectors=sectors,allow_ascent=ascents)]
        one,two=find(),find()
        self.assertTrue(one)
        self.assertEqual(one,two)
        self.assertEqual(one[0]['sector']['area_m2'],600)
        self.assertEqual(len({tuple(p['capture_cells']) for p in one}),len(one))
        for p in one:
            self.assertNotIn(p['outlet_cell'],p['capture_cells'])
            self.assertEqual(p['ascending_segments'],0)
            self.assertLessEqual(p['length_m'],100.00001)
            self.assertTrue(s.route_allowed(p,self.grid,target,[],100))
        self.assertEqual(find(wet=target),[])
        barrier = z.copy();barrier[:,5]+=20;barrier[:,3]+=20
        self.assertEqual(find(target,barrier),[])
        idealized=find(target,barrier,True)
        self.assertTrue(idealized)
        self.assertTrue(all(p['ascending_segments']>0 for p in idealized))

    def test_geographic_selection_and_crossed_cells(self):
        z=np.zeros((11,15),'f4')
        w,so=self.xy(7,2)
        e,n=self.xy(2,10)
        bounds=(w,so,e,n)
        result=dict(grid=self.grid,aoi_ring=s.search_ring({},bounds))
        target=s.target_mask(None,result,bounds,z)[1]
        self.assertTrue(target[4,5]); self.assertFalse(target[4,1])
        self.assertFalse(s.authorized_cells(result,target,z,0,False)[4,1])
        extension=s.authorized_cells(result,target,z,20,False)
        self.assertTrue(extension[4,1]); self.assertFalse(extension[4,14])
        g=discretize(Proposal(vertices=[self.xy(4,1),self.xy(4,5)],capacity_m3_s=1),self.grid,z)
        self.assertFalse(s.route_allowed(g,self.grid,target,[],100))
        self.assertTrue(s.route_allowed(g,self.grid,extension,[],100))
        self.assertFalse(s.route_allowed(dict(g,discharge='external'),self.grid,extension,[],100))
        extension[4,3]=False
        self.assertFalse(s.route_allowed(g,self.grid,extension,[],100))
        extension[4,3]=True;extension[4,5]=False
        self.assertFalse(s.route_allowed(g,self.grid,extension,[],100))
        ring=[(0,0),(5,0),(5,5),(3,5),(3,2),(2,2),(2,5),(0,5),(0,0)]
        self.assertFalse(a.segment_inside((1,4),(4,4),ring))
        self.assertTrue(a.segment_inside((1,1),(4,1),ring))

    def test_no_dry_search_and_percentage_uses_reference_flood(self):
        z=np.zeros((11,15),'f4')
        result=dict(grid=self.grid,aoi_ring=s.search_ring({},(-64,-23,-63,-21)))
        opts=s.Search(execution=dict(mode='sequential',ranks=1,threads=1),min_reduction_pct=25)
        arrival=np.full_like(z,np.nan);arrival[4,5:9]=0.
        with patch.object(s,'field',side_effect=[z,arrival]):
            self.assertEqual(s.search_context((None,result),opts)[-2:],(400,100))
        self.assertEqual(s.prepare_search((None,result),opts,(z,z==0,z>0,0,0)),[])

    def test_rank_excludes_nonadmissible_for_all_objectives(self):
        def record(id,gain,harm,length,capacity):
            return dict(id=id,length_m=length,capacity_m3_s=capacity,metrics=dict(
                target=dict(event_m2=dict(delta=-gain)),domain=dict(new_m2=harm,aggravated_m2=0)))
        entries=[record('small',100,0,20,1),record('harmful',1000,500,30,1),
                 record('balanced',400,0,100,3),record('protection',500,200,90,2),record('minimal',300,50,50,2)]
        for objective in ('balanced','protection','minimal'):
            ordering=a.rank(entries,dict(objective=objective,min_reduction_m2=300,max_harm_m2=200))
            self.assertEqual(ordering[0],objective)
            self.assertEqual(len(ordering),3)
        self.assertEqual(entries[0]['failures'],['benefit'])
        self.assertEqual(entries[1]['failures'],['harm'])
        self.assertEqual(a.rank(entries,dict(objective='balanced',min_reduction_m2=2000,max_harm_m2=0)),[])

    def test_more_capacity_can_increase_harm(self):
        z=np.zeros((11,15),'f4')
        z[0,1:5]=np.nan
        capture=[0];outlet=5
        target=np.zeros(z.shape,dtype=bool);target.flat[0]=True
        with TemporaryDirectory() as tmp:
            path=Path(tmp);z.tofile(path/'z.f32')
            opts=dict(dx=10,rain=0,rain_s=0,total=1,dt=1,initial=.055,edge='closed')
            def load(out):
                return tuple(read(out,k,z.shape) for k in ('peak.f32','arrival.f32','duration.f32','final.f64'))
            execute(path/'z.f32',path/'base',z.shape,**opts)
            entries=[]
            for q in (.2,4.):
                write_contract(path/'drain.txt',dict(capture_cells=capture,outlet_cell=outlet,capacity_m3_s=q,discharge='internal'))
                out=path/f'q-{q}';execute(path/'z.f32',out,z.shape,**opts,drainage=path/'drain.txt')
                stats=a.metrics(load(path/'base'),load(out),self.grid,target,outlet,{})
                entries.append(dict(id=str(q),metrics=stats,length_m=50,capacity_m3_s=q))
            self.assertEqual(entries[0]['metrics']['outlet']['aggravated_m2'],0)
            self.assertGreater(entries[1]['metrics']['outlet']['aggravated_m2'],0)
            self.assertEqual(a.rank(entries,dict(objective='balanced',min_reduction_m2=100,max_harm_m2=0)),[])
            self.assertEqual(entries[0]['failures'],['benefit'])
            self.assertIn('harm',entries[1]['failures'])

    def test_internal_recirculation_is_not_a_volume_loss(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            np.zeros((1,2),dtype='<f4').tofile(path/'z.f32')
            write_contract(path/'drain.txt',dict(capture_cells=[0],outlet_cell=1,capacity_m3_s=10,discharge='internal'))
            out=path/'out'
            frames=execute(path/'z.f32',out,(1,2),dx=1,rain=0,rain_s=0,total=4,dt=.25,initial=.1,
                           edge='closed',drainage=path/'drain.txt')
            self.assertAlmostEqual(frames[-1]['stored_m3'],.2)
            self.assertAlmostEqual(frames[-1]['external_m3'],0)
            self.assertAlmostEqual(frames[-1]['residual_m3'],0)
            self.assertGreater(rows(out/'drainage.csv')[-1]['cumulative_m3'],.2)

    def test_profiles_and_calendar(self):
        full,light,perf = (s.Scenario(profile=p) for p in ('complete','alternatives','performance'))
        self.assertTrue(full.vectors and full.sources and full.transit and full.temporal)
        self.assertEqual((light.save_s,light.sources,light.vectors,light.temporal), (0,False,False,True))
        self.assertFalse(perf.temporal or perf.images or perf.sources or perf.save_s)
        base=dict(frames=[dict(time_s=x) for x in [0,10,30]])
        variant=dict(frames=[dict(time_s=x) for x in [20,30]])
        self.assertEqual(s.matching_frames(base,variant,'depth',1),((2,1),(3,2)))
        with self.assertRaises(s.HTTPException):
            s.matching_frames(base,variant,'depth',0)
        self.assertEqual(s.matching_frames(base,variant,'duration',0),((0,0),(0,0)))


class QuotaTests(IsolatedAsyncioTestCase):
    async def test_atomic_local_quota_and_reserve(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp); config=root/'config.json'; results=root/'results'
            config.write_text(s.CONFIG.read_text())
            def request(origin,peer='127.0.0.1'):
                return Request(dict(type='http',client=(peer,12345),headers=[(b'host',b'localhost:5173'),
                    (b'origin',origin.encode()),(b'x-chacoflood-local',b'quota')]))
            update=s.Quota(max_results_bytes=2**30)
            with patch.multiple(s,CONFIG=config,RESULTS=results):
                for invalid in (request('https://example.org'),request('http://localhost:5173','10.0.0.2')):
                    with self.assertRaises(s.HTTPException) as error:
                        await s.update_quota(update,invalid)
                    self.assertEqual(error.exception.status_code,403)
                valid=request('http://localhost:5173')
                with patch.object(s,'active','running'):
                    with self.assertRaises(s.HTTPException) as error:
                        await s.update_quota(update,valid)
                    self.assertEqual(error.exception.status_code,409)
                out=await s.update_quota(update,valid)
                self.assertEqual(json.loads(config.read_text())['max_results_bytes'],2**30)
                self.assertEqual(out['reserved'],2**31)
                self.assertEqual(out['usable'],min(2**30,max(0,out['disk_free']-out['reserved'])))
        for value in (float('inf'),0,-1,True,.1):
            with self.assertRaises(ValidationError):
                s.Quota(max_results_bytes=value)
