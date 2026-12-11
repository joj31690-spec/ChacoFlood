"""Work identity and metrics for comparable, completed executions."""
import hashlib
import json
import math

SCOPE = 'windows-max-v1'
INFRASTRUCTURE_SCHEMA = 'experiment-v1'
EXECUTION = {'mode','ranks','threads'}


def identity(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def scenario_work(scenario, grid, result, inputs, source):
    physical = {k:v for k,v in scenario.items() if k not in EXECUTION}
    if physical['boundary'] != 'stage':
        physical.pop('stage_m',None)
    network = result.get('urban')
    if network:
        physical.update(urban_input={k:network[k] for k in ('network','geometry','mask','terrain','effective_dt_s','stable_dt_s','substeps')})
    physical.update(model='urban' if network else 'territorial',
                    temporal_contract='urban-cfl08-event-v1' if network else 'territorial-fixed-event-v1',
                    network_contract='CHACO-URBAN-1' if network else None,
                    intervention='drainage' if inputs['drainage_contract'] else 'none',
                    intervention_contract='CHACO-DRAIN-1' if inputs['drainage_contract'] else None)
    if inputs.get('stormwater'):
        physical.update(intervention='stormwater',intervention_contract='CHACO-STORMWATER-1',stormwater_identity=inputs['stormwater'])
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


def known_environment(perf):
    env = dict(perf.get('environment') or {})
    if perf.get('deployment'):
        env.setdefault('deployment',perf['deployment'])
    if env.get('schema') == INFRASTRUCTURE_SCHEMA:
        return env
    # Legacy node_limits only covers participants. Compare limits of common
    # nodes, but never take the union as a verified inventory or fill it from today.
    for key in ('hosts','policy'):
        env.pop(key,None)
    nodes = {n['host']:n for n in env.pop('node_limits',[]) if n.get('host')}
    for node in perf.get('nodes',[]):
        if node.get('host'):
            nodes.setdefault(node['host'],{}).update({k:node[k] for k in
                ('host','node_cpus','threads_limit','affinity','cpu_quota','mpi_version') if k in node})
    if nodes:
        env['nodes'] = nodes
    return {k:v for k,v in env.items() if v is not None or k=='cpu_quota'}


def environment_differences(left,right):
    def shared_differences(a,b,prefix=''):
        for k in sorted(a.keys() & b.keys()):
            x,y = a[k],b[k]
            if isinstance(x,dict) and isinstance(y,dict) and (not prefix and k in ('nodes','engines') or prefix=='nodes:'):
                yield from shared_differences(x,y,f'{prefix}{k}:')
            elif x!=y and (x is not None and y is not None or k in ('cpu_quota','memory_limit','slots')):
                yield f'{prefix}{k}'
    a,b = known_environment(left),known_environment(right)
    complete = all(e.get('schema')==INFRASTRUCTURE_SCHEMA and not p.get('infrastructure_gaps') and
                   p.get('environment_hash')==identity(e)
                   for p,e in ((left,a),(right,b)))
    if not complete:
        return False,list(shared_differences(a,b))
    return True,differences(a,b)


def allocation_problem(perf,scenario,ranks):
    if perf.get('oversubscribed') is True:
        return 'oversubscribed'
    if (perf.get('topology_verified') is not True or perf.get('oversubscribed') is not False or
            not ranks or not all(r.get('host') and r.get('affinity') for r in ranks)):
        return 'allocation_unverified'
    count,threads = scenario.get('ranks'),scenario.get('threads')
    valid_mode = {'sequential':count==threads==1, 'openmp':count==1 and positive(threads) and threads>=2,
                  'mpi':positive(count) and count>=2 and threads==1,
                  'hybrid':positive(count) and count>=2 and positive(threads) and threads>=2}
    if (type(count) is not int or type(threads) is not int or not valid_mode.get(scenario.get('mode')) or count!=len(ranks) or
            any(r.get('threads')!=threads or r.get('rank')!=i for i,r in enumerate(ranks)) or
            not positive(perf.get('resources')) or perf['resources']!=count*threads or
            perf.get('requested')!=count*threads):
        return 'allocation_inconsistent'
    actual = {}
    for rank in ranks:
        actual[rank['host']] = actual.get(rank['host'],0) + 1
    environment = perf.get('environment') or {}
    budget = environment.get('cpu_budget')
    if positive(budget) and perf['resources']>budget:
        return 'oversubscribed'
    nodes = perf.get('nodes') or []
    if nodes:
        if actual != {n['host']:n['ranks'] for n in nodes}:
            return 'allocation_inconsistent'
        if any(n['ranks']*threads>n['node_cpus'] or threads>n['threads_limit'] for n in nodes):
            return 'oversubscribed'
    elif len(actual)!=1 or (environment.get('service_host') and environment['service_host'] not in actual):
        return 'allocation_inconsistent'
    return None


def compare(base,target,metric,*,base_problem=None,target_problem=None):
    scope_ok = target.get('scope')==SCOPE and (base is None or base.get('scope')==SCOPE)
    workload_ok = bool(base and base.get('work') and target.get('work'))
    # Older versions omitted the default profile in the work signature.
    work_diff = differences({'profile':'custom',**base['work']},{'profile':'custom',**target['work']}) if workload_ok else []
    verified,env_diff = environment_differences(base,target) if base is not None else (False,[])
    value = target.get(metric) if positive(target.get(metric)) else None
    stats = None
    status,reason = 'insufficient',None
    partition_changed = bool(base) and (base.get('experiment') or {}).get('partition') != (target.get('experiment') or {}).get('partition')
    if base is None:
        reason = 'no_reference'
    elif work_diff:
        status,reason = 'incompatible','different_work'
    elif not workload_ok:
        reason = 'missing_work'
    elif env_diff:
        status,reason = 'incompatible','different_infrastructure'
    elif not scope_ok:
        reason = 'missing_scope' if not base.get('scope') or not target.get('scope') else 'different_scope'
        if reason=='different_scope':
            status = 'incompatible'
    elif base_problem or target_problem:
        reason = 'reference_' + base_problem if base_problem else target_problem
    elif base.get('resources')!=1:
        reason = 'reference_allocation_inconsistent'
    else:
        stats = relative(base.get(metric),value,target.get('resources'))
        if stats is None:
            reason = 'invalid_time_or_resources'
        else:
            status = 'controlled' if verified and not partition_changed else 'indicative'
    gaps = sorted(set((base or {}).get('infrastructure_gaps',[]) + target.get('infrastructure_gaps',[])))
    if partition_changed:
        gaps.append('different_partition_policy')
    if status=='indicative' and any((p.get('environment') or {}).get('schema')!=INFRASTRUCTURE_SCHEMA
                                   for p in (base,target)):
        gaps = ['legacy_infrastructure',*gaps]
    return dict(time_s=value, relative=stats, work_differences=work_diff, environment_differences=env_diff,
                 work_status='no_reference' if base is None else 'unverified' if not workload_ok else 'different' if work_diff else 'equal',
                 environment_status='no_reference' if base is None else 'different' if env_diff else 'equal' if verified else 'unverified',
                 time_scope_compatible=scope_ok, comparison_status=status, comparison_reason=reason, infrastructure_gaps=gaps)
