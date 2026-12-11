#!/usr/bin/env python3
"""Run one or two representative light evaluations on a development service."""
import argparse
import json
import time
from urllib.request import Request, urlopen


def main():
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('--url',default='http://127.0.0.1:8000')
    args.add_argument('--reference',default='0021a7288628486ca860fabb8d9da286')
    args.add_argument('--runs',type=int,choices=(1,2),default=1)
    opt=args.parse_args(); root=opt.url+'/api/simulations'; url=root+'/'+opt.reference+'/stormwater'

    def send(path,data=None):
        req=Request(path, None if data is None else json.dumps(data).encode(), {'Content-Type':'application/json'})
        with urlopen(req,timeout=20) as f: return json.load(f)

    plan=send(url+'/plan',dict(explore_review=True, factors=[1],routes=opt.runs))
    selected=sorted((p for p in plan['proposals'] if p['profile']['buried_compatible'] and len(p['captures'])>=2),
                    key=lambda p:p['length_m'])[:opt.runs]
    assert len(selected)==opt.runs
    body=dict(plan=plan['id'],trials=[dict(proposal=p['id'],capacity=p['suggestion']['capacity'],accept_review=True) for p in selected],
              execution=dict(mode='sequential',ranks=1,threads=1))
    print('Plan',plan['id'],plan['counts'],'trials',[(p['receiver']['id'],len(p['captures'])) for p in selected],flush=True)
    print('Estimate',send(url+'/estimate',body),flush=True)
    batch=send(url+'/start',body)
    print('Batch',batch['id'],flush=True)
    while batch['status']=='running':
        time.sleep(3); batch=send(url+'/batch/'+batch['id'])
    print('Attempts',batch['attempts'],flush=True)
    for a in batch['attempts']:
        assert a['status']=='complete',a
        result=send(root+'/'+a['id']+'/result'); s=result['stormwater_summary']; c=result['stormwater_assessment']
        assert abs(s['captured_m3']-s['deposited_m3'])<1e-8 and abs(c['mass_residual_m3'])<1e-6
        assert all(abs(x)<1e-6 for x in c['source_residual_m3'])
        print(a['id'],s,c, 'kernel_s',result['performance']['kernel_s'],'rss_kib',result['ranks'][0]['rss_kib'],flush=True)


if __name__=='__main__': main()
