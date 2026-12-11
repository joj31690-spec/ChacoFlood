"""One real-domain reference and one stormwater evaluation through Compose API."""
import json
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

out = Path(sys.argv[1])
resume = '--resume-plan' in sys.argv[2:]
data = json.loads(out.read_text()) if resume else {}


def record(**values):
    data.update(values)
    out.write_text(json.dumps(data,indent=2)+'\n')


def call(path='', payload=None):
    url = 'http://127.0.0.1:8080/api/simulations'+path
    request = Request(url,None if payload is None else json.dumps(payload).encode(),{'Content-Type':'application/json'})
    with urlopen(request, timeout=120) as f:
        return json.load(f)


def wait(path):
    for _ in range(230):
        run = call(path)
        if run['status'] not in ('running','processing'):
            return run
        time.sleep(4)
    raise TimeoutError(path)


assert not any(r['status'] in ('running','processing') for r in call())
execution = dict(mode='mpi',ranks=3,threads=1)
if resume:
    assert 'batch' not in data and data['reference']['status']=='complete'
    root = '/'+data['reference']['id']
    plan = call(root+'/stormwater/plan/'+data['plan']['id'])
else:
    body = dict(profile='alternatives',sources=True,rain_region='urban',urban={},**execution)
    estimate = call('/estimate',body)
    record(reference_estimate=estimate)
    assert 2*estimate['estimate']+64*2**20<estimate['usable']
    ref = call('',body)
    record(reference=ref)
    root = '/'+ref['id']
    ref = wait(root)
    record(reference=ref)
    assert ref['status']=='complete',ref
    plan = call(root+'/stormwater/plan',dict(explore_review=True,factors=[1],routes=1))
    record(plan=dict(id=plan['id'],counts=plan['counts'],eligible=len(plan['proposals'])))
trial = next(p for p in plan['proposals'] if p['profile']['buried_compatible'] and p['suggestion']['max_m3']>0)
capacity = trial['suggestion']['capacity'] or .8  # Explicit smoke-test value, not sizing.
body = dict(plan=plan['id'],trials=[dict(proposal=trial['id'],capacity=capacity,accept_review=True)],execution=execution,profile='alternatives',sources=True)
estimate = call(root+'/stormwater/estimate',body)
record(trial=body,estimate=estimate)
assert estimate['estimate']+64*2**20<estimate['usable']
batch = call(root+'/stormwater/start',body)
record(batch=batch)
batch = wait(root+'/stormwater/batch/'+batch['id'])
record(batch=batch)
run, = batch['attempts']
assert run['status']=='complete',run
result = call('/'+run['id']+'/result')
record(result={k:result[k] for k in ('stormwater_summary','stormwater_assessment','ranks','performance','frames')})
summary = result['stormwater_summary']
assert abs(summary['captured_m3']-summary['deposited_m3'])<1e-8
assert max(map(abs,summary['transfer_residual_by_source_m3']))<1e-8
