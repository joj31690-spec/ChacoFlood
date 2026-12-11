#!/usr/bin/env python3
"""Independently check pilot budgets and attach the selected run to its map."""
import csv
import json
import math
from collections import defaultdict

from fetch_osm import LOCAL


def main():
    with (LOCAL/'run_balance.csv').open() as f:
        balances = list(csv.DictReader(f))
    with (LOCAL/'run_depths.csv').open() as f:
        states = defaultdict(dict)
        for row in csv.DictReader(f):
            states[row['case']][row['id']] = row
    metrics = json.loads((LOCAL/'metrics.json').read_text())
    geo = json.loads((LOCAL/'pilot_segments.geojson').read_text())
    lengths = {f['properties']['id']: f['properties']['length_m'] for f in geo['features']}
    expected_area = metrics['pilot']['cells']*900
    base = states['pilot_base_dt_0.125000']
    summaries = {}
    for row in balances:
        case = row['case']
        if not case.startswith('pilot_'):
            continue
        data = states[case]
        streets = {i:d for i,d in data.items() if d['street']=='1'}
        assert streets.keys() == lengths.keys()
        a = sum(float(d['area_m2']) for d in data.values())
        p = a*float(row['rain_mm_h'])/3600000*float(row['rain_s'])
        assert math.isclose(a, expected_area, abs_tol=1e-6, rel_tol=0)
        assert math.isclose(float(row['rain_m3']), p, abs_tol=1e-5, rel_tol=0)
        assert math.isclose(float(row['loss_m3']), p*float(row['loss_fraction']), abs_tol=1e-5, rel_tol=0)
        assert math.isclose(float(row['final_m3']), sum(float(d['final_m3']) for d in data.values()), abs_tol=1e-6, rel_tol=0)
        assert abs(float(row['max_abs_residual_m3']))<=1e-6
        affected = sum(lengths[i] for i,d in streets.items() if float(d['peak_m'])>=.05)
        summaries[case] = dict(
            street_length_m=sum(lengths.values()), street_length_ever_at_5cm_m=affected,
            fraction_length_ever_at_5cm=affected/sum(lengths.values()),
            street_length_final_at_5cm_m=sum(lengths[i] for i,d in streets.items() if float(d['final_depth_m'])>=.05),
            max_street_duration_5cm_s=max(float(d['duration_5cm_s']) for d in streets.values()),
            earliest_street_arrival_5cm_s=min((float(d['arrival_5cm_s']) for d in streets.values() if d['arrival_5cm_s']), default=None),
            linf_final_street_depth_difference_vs_base_fine_m=max(abs(float(d['final_depth_m'])-float(base[i]['final_depth_m'])) for i,d in streets.items()),
            linf_peak_street_depth_difference_vs_base_fine_m=max(abs(float(d['peak_m'])-float(base[i]['peak_m'])) for i,d in streets.items()))
    assert len(summaries) == 6
    for f in geo['features']:
        p = f['properties']; d = base[p['id']]
        p.update(final_cm=100*float(d['final_depth_m']), peak_cm=100*float(d['peak_m']),
                 duration_5cm_s=float(d['duration_5cm_s']), arrival_5cm_s=float(d['arrival_5cm_s']) if d['arrival_5cm_s'] else None,
                 scenario='experimental_hypothetical_pilot_base_dt_0.125')
    (LOCAL/'pilot_simulated.geojson').write_text(json.dumps(geo, ensure_ascii=False, indent=2)+'\n')
    (LOCAL/'pilot_summary.json').write_text(json.dumps(summaries, ensure_ascii=False, indent=2)+'\n')
    print('Verified area, rain, losses and mass; exported pilot_summary.json and pilot_simulated.geojson')


if __name__ == '__main__':
    main()
