"""One full-domain API run at a time; keep measurements and use profile performance."""
import argparse
import json
import time
from pathlib import Path
from urllib.request import Request, urlopen

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('evidence', type=Path)
parser.add_argument('--url', default='http://127.0.0.1:8080')
args = parser.parse_args()


def api(path='', body=None):
    url = args.url+'/api/simulations'+path
    req = Request(url, None if body is None else json.dumps(body).encode(), {'Content-Type':'application/json'})
    with urlopen(req, timeout=60) as response:
        return json.load(response)


def save():
    args.evidence.write_text(json.dumps(data, indent=2)+'\n')


data = dict(estimates={}, results={}, comparisons={})
modes = dict(sequential=(1,1), mpi=(3,1), openmp=(1,2), hybrid=(2,2))
scenarios = {group:{mode:dict(profile='performance', domain='yacuiba', rain_region='urban',
                              mode=mode,ranks=ranks,threads=threads, urban={} if group=='urban' else None)
                    for mode,(ranks,threads) in modes.items()} for group in ('territorial','urban')}
for group, jobs in scenarios.items():
    data['estimates'][group] = {mode:api('/estimate',body)['estimate'] for mode,body in jobs.items()}
storage = api('/storage')
required = sum(sum(group.values()) for group in data['estimates'].values())
assert required+64*2**20 < min(storage['usable'],storage['quota_limit']-storage['quota_used'])
data['storage_before'] = {k:storage[k] for k in ('usable','quota_used','reserved')}
save()
# Each model gets a reference and a three-host run before optional modes.
for mode in modes:
    for group, jobs in scenarios.items():
        assert not any(r['status'] in ('running','processing') for r in api())
        body = jobs[mode]
        estimate = api('/estimate',body)
        assert estimate['estimate']+64*2**20 < estimate['usable']
        run = api('',body)
        rid = run['id']
        record = data['results'].setdefault(group,{})[mode] = dict(run=run)
        save()
        print(group,mode,rid,flush=True)
        limit = time.monotonic()+1200
        while run['status'] in ('running','processing') and time.monotonic()<limit:
            time.sleep(4)
            run = api('/'+rid)
        record['run'] = run
        save()
        assert run['status']=='complete',run
        result = api('/'+rid+'/result')
        record.update({k:result[k] for k in ('grid','ranks','performance','frames','analysis')})
        if 'urban' in result:
            record['urban'] = result['urban']
        base = data['results'][group]['sequential']['run']['id']
        ids = [r['run']['id'] for r in data['results'][group].values()]
        data['comparisons'][group] = {metric:api('/performance/compare',dict(baseline=base,ids=ids,metric=metric))
                                      for metric in ('kernel_s','engine_s')}
        save()
        print(group,mode,'complete',result['performance']['kernel_s'],flush=True)
