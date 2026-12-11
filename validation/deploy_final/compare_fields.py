"""Check final operational fields and conservation without copying rasters."""
import argparse
import json
from pathlib import Path

import numpy as np

cli = argparse.ArgumentParser(description=__doc__)
cli.add_argument('campaign',type=Path)
cli.add_argument('--catalog',type=Path,default=Path('results/simulations'))
args = cli.parse_args()
data = json.loads(args.campaign.read_text())
evidence = {}
for group,runs in data['results'].items():
    completed = {mode:run for mode,run in runs.items() if run['run']['status']=='complete' and 'frames' in run}
    ref = args.catalog/completed['sequential']['run']['id']/'output'
    evidence[group] = {}
    for mode,item in completed.items():
        out = args.catalog/item['run']['id']/'output'
        fields = {}
        for f in sorted(ref.glob('*.f64')):
            a,b = (np.memmap(p,dtype='<f8',mode='r') for p in (f,out/f.name))
            np.testing.assert_allclose(a,b,rtol=1e-12,atol=1e-12)
            valid = np.isfinite(a)
            fields[f.name] = float(np.max(np.abs(a[valid]-b[valid]),initial=0))
        assert fields
        frame = item['frames'][-1]
        balance = abs(frame['residual_m3'])
        assert balance<1e-8*max(1.,frame['rain_m3']+frame['initial_m3'])
        evidence[group][mode] = dict(fields=fields,mass_residual_abs_m3=balance)
print(json.dumps(evidence,indent=2))
