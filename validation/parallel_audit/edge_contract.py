"""H01: reject repeated hydraulic pairs before stepping, in every mode."""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from controlled import MODES, TEMP, run, space


def check():
    cases = {}
    for anchor in (2, 4):
        prefix = f'CHACO-URBAN-1 1 1 0 2 0 3 2\n{anchor} 0 0 10\n'
        cases[f'contact-{anchor}'] = (prefix, ['0 4 90 0', '0 4 45 0'], 'road contact (0, 4)')
    for anchor in (2, 4):
        prefix = f'CHACO-URBAN-1 2 2 2 2 0 3 2\n2 2 2 10\n{anchor} 1 1 10\n'
        for inverse in ('0 1', '1 0'):
            cases[f'link-{anchor}-{inverse}'] = (prefix, ['0 1 1', f'{inverse} .5'], 'road link (0, 1)')
    space()
    result = {}
    with TemporaryDirectory(dir=TEMP, prefix='chaco-final-edge-') as tmp:
        p = Path(tmp)
        np.ones((3, 2), dtype='<f4').tofile(p/'z')
        for case, (prefix, lines, diagnostic) in cases.items():
            for reverse in (False, True):
                suffix = ['0 2 90 1', '1 4 90 1'] if case.startswith('link') else []
                (p/'net').write_text(prefix+'\n'.join((lines[::-1] if reverse else lines)+suffix)+'\n')
                for mode in MODES:
                    name = f'{case}-{int(reverse)}-{mode}'
                    out = p/name
                    try:
                        run(p, out, mode, initial=.1, flags=('--urban-network',p/'net','--urban-no-faces'), capture=True)
                    except subprocess.CalledProcessError as e:
                        assert e.returncode == 1 and f'duplicate urban {diagnostic}' in e.stderr, e.stderr
                        assert not (out/'frames.csv').exists(), name
                        result[name] = diagnostic
                    else:
                        raise AssertionError(f'accepted duplicate: {name}')
    return result


if __name__ == '__main__':
    print(json.dumps(check(), indent=2))
