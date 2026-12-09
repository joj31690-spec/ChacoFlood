"""Bounded MPI transport and hydraulic checks inside Master with three ready containers."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from backend.deployment import check_allocation, launch_flags
from backend.resources import available_resources
from scripts.check_analysis import directions
from scripts.check_drainage import controlled
from scripts.check_simulation import BUILD, MODES, checks


def main():
    resources = available_resources()
    if resources['deployment'] != 'compose' or resources['recommended'] < 4:
        raise SystemExit('La prueba requiere Compose y un presupuesto de al menos cuatro CPU lógicas.')
    for mode,ranks,threads in [('mpi',3,1),('hybrid',2,2)]:
        hosts, nodes = check_allocation(ranks,threads)
        launcher = ['mpirun',*launch_flags(hosts),'-np',str(ranks),'--bind-to','none','--nooversubscribe','--timeout','120']
        smoke = subprocess.check_output(launcher+['-x','OMP_NUM_THREADS',str(BUILD/'mpi-smoke')],text=True,
                                        env=dict(os.environ, OMP_NUM_THREADS=str(threads)))
        for i,node in enumerate(nodes):
            assert any(line.startswith(f'rank={i} host={node["host"]} ') and line.endswith(f'threads={threads}')
                       for line in smoke.splitlines()), smoke
        print(smoke,flush=True)
        MODES[mode] = (launcher+[BUILD/'simulate-mpi'],threads)
    with TemporaryDirectory(prefix='chaco-docker-') as tmp:
        root = Path(tmp)
        for name,check in [('hydraulic',lambda path: checks(path,False)),('analysis',directions),('drainage',controlled)]:
            path = root/name
            path.mkdir()
            check(path)


if __name__ == '__main__':
    main()
