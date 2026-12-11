"""Run in Master on stdin to sample Docker during a small MPI calculation."""
import csv
import shutil
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.deployment import check_allocation, launch_flags

if shutil.disk_usage('/tmp').free <= 2**31 + 32 * 2**20:
    raise SystemExit('No hay espacio suficiente sobre la reserva de 2 GiB.')

hosts, _ = check_allocation(3, 1)
with TemporaryDirectory(prefix='chaco-stats-') as tmp:
    p = Path(tmp)
    nan = float('nan')
    (p / 'z').write_bytes(struct.pack('<6f', nan, nan, 2, nan, 1, nan))
    cmd = ['mpirun', *launch_flags(hosts), '-np', '3', '--nooversubscribe',
           '--bind-to', 'none', '/opt/chaco/engine/build/simulate-mpi',
           p / 'z', p / 'out', 3, 2, 30, 0, 0, 25000, 0, .1, 1, .25, 0, 'closed', 1]
    subprocess.run(list(map(str, cmd)), timeout=45, check=True, stdout=subprocess.DEVNULL)
    with (p / 'out' / 'ranks.csv').open() as f:
        for row in csv.DictReader(f):
            print(row['host'], 'steps=' + row['steps'], 'threads=' + row['threads'])
