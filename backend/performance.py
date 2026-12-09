"""Work identity and metrics for comparable, completed executions."""
import hashlib
import json
import math

SCOPE = 'windows-max-v1'
EXECUTION = {'mode','ranks','threads'}


def identity(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def scenario_work(scenario, grid, result, inputs, source):
    physical = {k:v for k,v in scenario.items() if k not in EXECUTION}
    if physical.get('profile') == 'custom':
        physical.pop('profile')
    if physical['boundary'] != 'stage':
        physical.pop('stage_m',None)
    return dict(**physical, engine_source=source,
                grid={k:grid[k] for k in ('rows','cols','cell_m','affine','crs')},
                terrain=inputs['terrain'], rain_mask=inputs['rain_mask'], aoi_mask=inputs['aoi_mask'],
                aoi_ring=result['aoi_ring'], threshold_m=result['threshold_m'],
                steps=result['ranks'][0]['steps'], frames_s=[f['time_s'] for f in result['frames']],
                drainage_geometry=inputs['drainage_geometry'], drainage_capacity=inputs['drainage_capacity'],
                drainage_outlet=inputs['drainage_outlet'], drainage_contract=inputs['drainage_contract'])


def positive(value):
    return type(value) in (int,float) and math.isfinite(value) and value>0


def relative(baseline, elapsed, resources):
    if not all(positive(x) for x in (baseline,elapsed,resources)):
        return None
    speedup = baseline/elapsed
    efficiency = 100*(speedup/resources)
    reduction = 100*(1-elapsed/baseline)
    if not all(math.isfinite(x) for x in (speedup,efficiency,reduction)):
        return None
    return dict(speedup=speedup, efficiency_pct=efficiency, reduction_pct=reduction)


def differences(a,b):
    return sorted(k for k in a.keys() | b.keys() if k not in a or k not in b or a[k]!=b[k])


def compare(base,target,metric):
    scope_ok = target.get('scope')==SCOPE and (not base or base.get('scope')==SCOPE)
    workload_ok = base and base.get('work') and target.get('work')
    work_diff = differences(base['work'],target['work']) if workload_ok else []
    env_ok = base and base.get('environment') and target.get('environment')
    env_diff = differences(base['environment'],target['environment']) if env_ok else []
    value = target.get(metric) if positive(target.get(metric)) else None
    stats = None
    if base and scope_ok and workload_ok and not work_diff and env_ok and not env_diff and base.get('resources')==1:
        stats = relative(base.get(metric),value,target.get('resources'))
    return dict(time_s=value, relative=stats, work_differences=work_diff, environment_differences=env_diff,
                work_status='no_reference' if base is None else 'unverified' if not workload_ok else 'different' if work_diff else 'equal',
                environment_status='no_reference' if base is None else 'unverified' if not env_ok else 'different' if env_diff else 'equal',
                time_scope_compatible=scope_ok)
