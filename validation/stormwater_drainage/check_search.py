"""Read-only replay of candidate planning (never dispatches a simulation)."""
from collections import Counter
import json
from pathlib import Path
import sys
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from backend import simulations as s
from fastapi import HTTPException
from spatial import BOX, load, partition, proj


def probe(original, options):
    settings = s.Search(execution={'mode': 'sequential', 'ranks': 1, 'threads': 1}, **options)
    s.require_event(original)
    context = s.search_context(original, settings)
    counts, geometry_errors, rejected_ascents = Counter(), Counter(), []
    actual = s.geometry_for

    def geometry(*args):
        counts['yielded_and_inspected'] += 1
        try:
            g = actual(*args)
            counts['discretized'] += 1
            return g
        except HTTPException as exc:
            geometry_errors[exc.detail] += 1
            raise

    # Branches of prepare_search at 96e4711; assert anchors before using.
    source = Path(s.__file__).read_text().splitlines()
    anchors = {1413: ('continue','ascent'), 1420: ('continue','duplicate_or_no_suggestion'),
               1423: ('continue','capacity_out_of_range')}
    for line, (text, _) in anchors.items():
        assert source[line-1].strip() == text

    def trace(frame, event, _):
        if frame.f_code is not s.prepare_search.__code__:
            return None
        if event == 'line' and frame.f_lineno in anchors:
            key = anchors[frame.f_lineno][1]
            if frame.f_lineno == 1420:
                v = frame.f_locals
                key = 'duplicate' if v['route_key'] in v['seen'] else 'no_suggestion'
            if frame.f_lineno == 1413:
                g = frame.f_locals['geometry']
                rejected_ascents.append(dict(vertices=g['vertices'], count=g['ascending_segments'],
                                             max_rise_m=g['max_step_rise_m'],
                                             start_to_interception_m=g['profile'][2]['elevation_m']-g['start_m']))
            counts[key] += 1
        return trace

    rejected = {'territory': 0}
    s.geometry_for = geometry
    try:
        sys.settrace(trace)
        entries = s.prepare_search(original, settings, context, rejected)
    finally:
        sys.settrace(None)
        s.geometry_for = actual
    boundary = load(HERE/'frontier_osm.geojson')['features']
    line = []
    for f in boundary:
        coords = f['geometry']['coordinates']
        assert not line or line[-1] == coords[0], 'Expected a continuous west-to-east boundary'
        line.extend(coords[1:] if line else coords)
    north = proj([*line,[line[-1][0],BOX[3]+.01],[line[0][0],BOX[3]+.01],line[0]])

    def side(vertices):
        w,b,e,n = BOX
        if not all(w <= x <= e and b <= y <= n for x,y in vertices):
            return 'outside_comparison_extent'
        sides = {ok for ok,_ in partition(proj(vertices),north)}
        return 'crosses' if len(sides)>1 else 'north' if True in sides else 'south'

    return dict(options=options, target_cells=int(context[1].sum()), affected_cells=int(context[2].sum()),
                counts=dict(counts), geometry_errors=dict(geometry_errors), ascent_examples=rejected_ascents, **rejected,
                admitted=len(entries), planned=sum(len(e['capacities']) for e in entries), evaluated=0,
                routes=[dict(length_m=e['geometry']['length_m'], vertices=e['geometry']['vertices'],
                             capacities=e['capacities'], outside_target=e['geometry']['screening']['outside_target'],
                             osm_frontier_side=side(e['geometry']['vertices']))
                        for e in entries])


if __name__ == '__main__':
    observations = {}
    for path in sorted(s.RESULTS.glob('*/result.json')):
        run = path.parent.name
        try:
            original = s.reference_inputs(UUID(run))
            observations[run] = [probe(original, opts) for opts in (
                {}, {'allow_ascent': True},
                {'target_bounds': [-63.704,-22.055,-63.65,-22.022]},
                {'target_bounds': [-63.695,-22.037,-63.67,-22.016], 'outside_m': 300})]
        except HTTPException as exc:
            observations[run] = dict(rejected_reference=exc.detail)
    (HERE/'search_observations.json').write_text(json.dumps(observations, ensure_ascii=False, indent=2)+'\n')
