"""Isolated checks: python -m unittest scripts.check_results."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from backend import simulations as sim
from backend.performance import allocation_problem, compare, identity, INFRASTRUCTURE_SCHEMA, relative, SCOPE


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/'runs'
        self.root.mkdir()
        for target in (patch.object(sim, 'RESULTS', self.root), patch.object(sim, 'active', None)):
            target.start()
            self.addCleanup(target.stop)

    def create(self, **extra):
        run = uuid4().hex
        d = self.root/run
        (d/'output').mkdir(parents=True)
        (d/'output/complete').touch()
        (d/'output/data').write_bytes(b'x'*2**20)
        sim.save_json(d/'result.json', {})
        sim.save_json(d/'status.json', dict(id=run, status='complete', scenario=sim.Scenario().model_dump(), **extra))
        return run

    async def test_rename_delete_and_effective_accounting(self):
        a,b = self.create(),self.create()
        created = sim.state_for(self.root/a)['created_at']
        await sim.rename(sim.UUID(a),sim.Rename(name='  Referencia urbana  '))
        self.assertEqual(sim.state_for(self.root/a)['created_at'],created)
        self.assertEqual(sim.state_for(self.root/a)['name'],'Referencia urbana')
        before = await sim.storage_for()
        with self.assertRaises(HTTPException):
            await sim.delete_results(sim.Selection(ids=[a]))
        self.assertTrue((self.root/a/'output/data').exists())
        await sim.delete_results(sim.Selection(ids=[a],confirmed=True))
        after = await sim.storage_for()
        self.assertGreaterEqual(before['results_bytes']-after['results_bytes'],2**20)
        self.assertEqual(before['quota_used']-after['quota_used'],2**20)
        self.assertTrue((self.root/b/'output/data').exists())

    async def test_dependencies_active_and_group(self):
        a = self.create()
        b = self.create(reference_id=a)
        c = self.create()
        selection = sim.Selection(ids=[a],confirmed=True)
        self.assertEqual([s['id'] for s in sim.deletion_plan(selection)['dependents']],[b])
        with self.assertRaises(HTTPException):
            await sim.delete_results(selection)
        batch = sim.Selection(ids=[a,b],confirmed=True)
        with patch.object(sim,'active',b):
            self.assertEqual(set(sim.deletion_plan(batch)['blocked']),{a,b})
            with self.assertRaises(HTTPException):
                await sim.delete_results(batch)
        await sim.delete_results(batch)
        self.assertEqual(list(sim.catalog()),[c])

    async def test_paths_and_purge_error(self):
        a = self.create()
        outside = self.root.parent/'external'
        outside.mkdir()
        (outside/'keep').touch()
        forged = uuid4().hex
        (self.root/forged).symlink_to(outside,target_is_directory=True)
        for bad in ('../external',forged):
            with self.assertRaises(HTTPException):
                await sim.delete_results(sim.Selection(ids=[bad],confirmed=True))
        (self.root/a/'output/link').symlink_to(outside,target_is_directory=True)
        with patch.object(sim.shutil,'rmtree',side_effect=OSError('test'),autospec=True):
            # Keep the filesystem safety capability visible on the mocked implementation.
            sim.shutil.rmtree.avoids_symlink_attacks = True
            with self.assertRaisesRegex(HTTPException,'no se pudo borrar por completo'):
                await sim.delete_results(sim.Selection(ids=[a],confirmed=True))
        self.assertFalse((self.root/a).exists())
        self.assertTrue((outside/'keep').exists())
        self.assertTrue((await sim.storage_for())['unknown'])

    async def test_interrupted_inputs_and_hard_links(self):
        a,b = self.create(),self.create()
        left,right = self.root/a,self.root/b
        (left/'output/complete').unlink()
        (left/'inputs-residue').mkdir()
        (left/'inputs-residue/terrain.f32').write_bytes(b'x'*8192)
        (right/'shared').hardlink_to(left/'output/data')
        item = next(s for s in (await sim.storage_for())['items'] if s['id']==a)
        self.assertEqual(item['status'],'failed')
        self.assertGreaterEqual(item['temporary_bytes'],8192)
        body = sim.Selection(ids=[a],confirmed=True)
        self.assertLess(sim.deletion_plan(body)['estimated_bytes'],2**20)
        await sim.delete_results(body)
        self.assertEqual((right/'shared').stat().st_size,2**20)

    async def test_lease_protects_run_after_service_restart(self):
        a = self.create()
        b = self.create(replay_of=a)
        path = self.root/b/'status.json'
        state = sim.load_json(path)
        sim.save_json(path, {**state, 'status':'running'})
        fd = sim.os.open(self.root/b, sim.os.O_RDONLY | sim.os.O_DIRECTORY)
        try:
            sim.fcntl.flock(fd, sim.fcntl.LOCK_EX | sim.fcntl.LOCK_NB)
            plan = sim.deletion_plan(sim.Selection(ids=[a]))
            self.assertEqual(plan['blocked'],[a])
        finally:
            sim.os.close(fd)
        self.assertFalse(sim.deletion_plan(sim.Selection(ids=[a]))['blocked'])


class PerformanceTests(unittest.TestCase):
    def performance(self, kernel_s=20, resources=1, **changes):
        env = dict(schema=INFRASTRUCTURE_SCHEMA, deployment='compose', cpu_budget=4,
                   service_host='master', nodes={host:dict(slots=1,node_cpus=4,boot_fingerprint='same-boot')
                                                 for host in ('master','worker1','worker2')})
        env.update(changes)
        return dict(environment=env,environment_hash=identity(env),work=dict(rain_mm_h=60,profile='complete'),
                    scope=SCOPE,resources=resources,requested=resources,kernel_s=kernel_s,engine_s=kernel_s+10,
                    oversubscribed=False,topology_verified=True)

    def test_metrics_and_edge_values(self):
        self.assertEqual(relative(20,8,4),dict(speedup=2.5,efficiency_pct=62.5,reduction_pct=60))
        self.assertEqual(relative(20,40,4)['reduction_pct'],-100)
        self.assertGreater(relative(20,1,4)['efficiency_pct'],100)
        for invalid in (0,-1,None,float('nan'),float('inf')):
            self.assertIsNone(relative(20,invalid,4))
            self.assertIsNone(relative(invalid,8,4))
            self.assertIsNone(relative(20,8,invalid))

    def test_controlled_different_allocations_and_measured_arithmetic(self):
        base = self.performance(23.054898)
        for mode,hosts,threads,elapsed,speed,efficiency,reduction in (
            ('sequential',['master'],1,23.054898,1,100,0),
            ('openmp',['master'],2,13.51434,1.7060,85.30,41.38),
            ('mpi',['master','worker1','worker2'],1,8.420945,2.7378,91.26,63.47),
            ('hybrid',['master','worker1'],2,10.71832,2.1510,53.77,53.51),
            ('hybrid',['master','worker1','worker2'],1,8.420945,2.7378,91.26,63.47),
        ):
            with self.subTest(mode=mode,hosts=hosts):
                scenario = dict(mode=mode,ranks=len(hosts),threads=threads)
                ranks = [dict(host=host,rank=i,threads=threads,affinity=[0,1,2,3]) for i,host in enumerate(hosts)]
                nodes = [dict(host=h,ranks=1,node_cpus=4,threads_limit=4) for h in hosts] if len(hosts)>1 else []
                target = {**self.performance(elapsed,len(hosts)*threads),'hosts':hosts,'nodes':nodes}
                problem = allocation_problem(target,scenario,ranks)
                row = compare(base,target,'kernel_s',target_problem=problem)
                if mode=='hybrid' and threads==1:
                    self.assertEqual(row['comparison_reason'],'allocation_inconsistent')
                    self.assertIsNone(row['relative'])
                    continue
                self.assertEqual(row['comparison_status'],'controlled')
                self.assertEqual(round(row['relative']['speedup'],4),speed)
                self.assertEqual(round(row['relative']['efficiency_pct'],2),efficiency)
                self.assertEqual(round(row['relative']['reduction_pct'],2),reduction)
                total = compare(base,target,'engine_s',target_problem=problem)
                self.assertEqual(total['time_s'],elapsed+10)
                self.assertAlmostEqual(total['relative']['speedup'],base['engine_s']/(elapsed+10))

    def test_rejects_work_infrastructure_and_scope_mismatches(self):
        base, parallel = self.performance(), self.performance(8,4)
        incompatible = compare(base,{**parallel,'work':{**parallel['work'],'rain_mm_h':65}},'kernel_s')
        self.assertEqual(incompatible['work_differences'],['rain_mm_h'])
        self.assertEqual(incompatible['time_s'],8)
        self.assertIsNone(incompatible['relative'])
        for change, reason in ((dict(work={**parallel['work'],'profile':'custom'}),'different_work'),
                               (self.performance(8,4,deployment='native'),'different_infrastructure'),
                               (self.performance(8,4,cpu_budget=5),'different_infrastructure'),
                               (self.performance(8,4,nodes={'master':{'boot_fingerprint':'other'}}),'different_infrastructure'),
                               (dict(scope='other'),'different_scope')):
            row = compare(base,{**parallel,**change},'kernel_s')
            self.assertEqual(row['comparison_status'],'incompatible')
            self.assertEqual(row['comparison_reason'],reason)
            self.assertIsNone(row['relative'])
        for reference in (None,{}, {**base,'scope':'old'}, {**base,'kernel_s':None}):
            self.assertIsNone(compare(reference,parallel,'kernel_s')['relative'])
        self.assertEqual(compare({},parallel,'kernel_s')['comparison_status'],'insufficient')

    def test_legacy_placement_is_ignored_but_recorded_limits_still_matter(self):
        env = dict(deployment='compose',service_host='master',cpu_budget=4)
        master = dict(host='master',node_cpus=4)
        base = {**self.performance(),'environment':dict(**env,hosts=['master'],policy='local',node_limits=[])}
        parallel = {**self.performance(8,3),
                    'environment':dict(**env,hosts=['master','worker1','worker2'],policy='distributed',node_limits=[master])}
        result = compare(base,parallel,'kernel_s')
        self.assertEqual(result['comparison_status'],'indicative')
        self.assertEqual(result['relative']['speedup'],2.5)
        self.assertIn('legacy_infrastructure',result['infrastructure_gaps'])
        other = {**parallel,'environment':{**parallel['environment'],'node_limits':[dict(host='master',node_cpus=5)]}}
        self.assertEqual(compare(parallel,other,'kernel_s')['comparison_status'],'incompatible')
        missing = compare(base,{**parallel,'work':None},'kernel_s')
        self.assertEqual(missing['comparison_status'],'insufficient')
        self.assertEqual(missing['time_s'],8)
        self.assertIsNone(missing['relative'])

    def test_oversubscription_and_unverified_placement_block_metrics(self):
        base = self.performance()
        scenario = dict(mode='openmp',ranks=1,threads=5)
        ranks = [dict(host='master',rank=0,threads=5,affinity=[0,1,2,3])]
        parallel = self.performance(8,5)
        for perf,expected in ((parallel,'oversubscribed'),({**parallel,'topology_verified':False},'allocation_unverified'),
                              ({**parallel,'resources':2},'allocation_inconsistent')):
            problem = allocation_problem(perf,scenario,ranks)
            self.assertEqual(problem,expected)
            row = compare(base,perf,'kernel_s',target_problem=problem)
            self.assertEqual(row['comparison_reason'],expected)
            self.assertIsNone(row['relative'])
