"""Isolated checks: python -m unittest scripts.check_results."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from backend import simulations as sim
from backend.performance import compare, relative, SCOPE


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
    def test_metrics_and_edge_values(self):
        self.assertEqual(relative(20,8,4),dict(speedup=2.5,efficiency_pct=62.5,reduction_pct=60))
        self.assertEqual(relative(20,40,4)['reduction_pct'],-100)
        self.assertGreater(relative(20,1,4)['efficiency_pct'],100)
        for invalid in (0,-1,None,float('nan'),float('inf')):
            self.assertIsNone(relative(20,invalid,4))
            self.assertIsNone(relative(invalid,8,4))
            self.assertIsNone(relative(20,8,invalid))

    def test_same_scope_work_and_environment(self):
        base = dict(work={'rain_mm_h':30},environment={'hosts':['local']},scope=SCOPE,resources=1,kernel_s=20,engine_s=40)
        parallel = {**base,'kernel_s':8,'engine_s':16,'resources':4}
        for metric in ('kernel_s','engine_s'):
            self.assertEqual(compare(base,parallel,metric)['relative']['speedup'],2.5)
        incompatible = compare(base,{**parallel,'work':{'rain_mm_h':60}},'kernel_s')
        self.assertEqual(incompatible['work_differences'],['rain_mm_h'])
        self.assertEqual(incompatible['time_s'],8)
        self.assertIsNone(incompatible['relative'])
        different_host = compare(base,{**parallel,'environment':{'hosts':['other']}},'kernel_s')
        self.assertEqual(different_host['work_status'],'equal')
        self.assertEqual(different_host['environment_status'],'different')
        self.assertIsNone(different_host['relative'])
        for reference in (None,{}, {**base,'scope':'old'}, {**base,'kernel_s':None}):
            self.assertIsNone(compare(reference,parallel,'kernel_s')['relative'])
        self.assertEqual(compare({},parallel,'kernel_s')['work_status'],'unverified')
