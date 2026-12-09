"""Deployment-only MPI placement and readiness; the numerical engine is unchanged."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
SSH = ROOT/'docker/mpi-ssh.sh'
MODE = os.getenv('CHACOFLOOD_DEPLOYMENT', 'native')
REMOTE = MODE in ('compose', 'multi-vm')


def mpi_hosts():
    """Ordered OpenMPI host list; the first entry must be the real local hostname."""
    path = os.getenv('CHACOFLOOD_MPI_HOSTFILE')
    try:
        entries = ([line.split('#',1)[0].strip() for line in Path(path).read_text().splitlines()]
                   if path else os.getenv('CHACOFLOOD_MPI_HOSTS','').split())
    except OSError as exc:
        raise ValueError(f'No se puede leer el hostfile MPI: {exc.strerror}.') from exc
    hosts = {}
    for entry in filter(None,entries):
        match = re.fullmatch(r'([a-zA-Z0-9][a-zA-Z0-9.-]*)(?::|\s+slots=)([1-9][0-9]{0,2})',entry)
        if not match or match[1] in hosts or match[1] == 'localhost':
            raise ValueError('Hosts MPI inválidos: indica hosts únicos y slots positivos.')
        hosts[match[1]] = int(match[2])
    if not hosts or next(iter(hosts)) != socket.gethostname():
        raise ValueError('El primer host MPI debe ser el hostname de Master.')
    return hosts


def allocation(ranks):
    hosts = []
    for name,slots in mpi_hosts().items():
        count = min(ranks,slots)
        if count:
            hosts.append((name,count))
            ranks -= count
    if ranks:
        raise ValueError('No hay slots MPI suficientes.')
    if len(hosts) < 2:
        raise ValueError('Una ejecución distribuida debe usar Master y al menos un Worker.')
    return hosts


def launch_flags(hosts):
    return ['--host', ','.join(f'{name}:{slots}' for name,slots in hosts), '--map-by', 'slot',
            '--rank-by', 'slot', '--mca', 'plm', 'rsh', '--mca', 'plm_rsh_agent', str(SSH),
            '--mca', 'plm_rsh_no_tree_spawn', '1']


def engine_path():
    return Path(os.getenv('CHACOFLOOD_ENGINE',ROOT/'engine/build')).resolve()/'simulate-mpi'


def probe():
    from .resources import available_resources
    resources = available_resources(node_only=True)
    engine = engine_path()
    if not os.access(engine,os.X_OK) or not shutil.which('orted') or not resources['mpi_version']:
        raise ValueError('Falta el motor MPI o el runtime OpenMPI 4.')
    return {k:resources[k] for k in ('node_cpus','threads_limit','affinity','cpu_quota','mpi_version','memory_available')} | dict(
        host=socket.gethostname(), binary=hashlib.sha256(engine.read_bytes()).hexdigest(),
        engine=str(engine))


def worker_probe(host):
    command = os.getenv('CHACOFLOOD_MPI_PROBE', 'cd /opt/chaco && /opt/venv/bin/python -m backend.deployment probe')
    try:
        result = subprocess.run([SSH,host,command],capture_output=True,text=True,timeout=5)
        if result.returncode:
            detail = result.stderr.strip().splitlines()
            raise ValueError(detail[-1] if detail else 'no respondió el diagnóstico MPI')
        node = json.loads(result.stdout)
        for key,kind in (('host',str),('binary',str),('engine',str),('mpi_version',str),
                         ('node_cpus',int),('threads_limit',int),('affinity',list)):
            if not isinstance(node,dict) or not isinstance(node.get(key),kind):
                raise ValueError('respuesta de diagnóstico inválida')
        return node
    except (ValueError,OSError,subprocess.TimeoutExpired) as exc:
        raise ConnectionError(f'Worker {host} no preparado o inaccesible: {exc}.') from exc


def check_allocation(ranks, threads):
    hosts = allocation(ranks)
    local = probe()
    if not re.search(r'Open MPI\) 4\.',local['mpi_version']):
        raise ValueError('El lanzamiento distribuido de ChacoFlood requiere OpenMPI 4.')
    nodes = []
    seen = set()
    for i,(host,count) in enumerate(hosts):
        node = worker_probe(host) if i else local
        if not node['host'] or node['host'] in seen or (MODE=='compose' and node['host']!=host):
            raise ValueError(f'El host MPI {host} no identifica un nodo distinto.')
        seen.add(node['host'])
        if any(node[k]!=local[k] for k in ('binary','engine','mpi_version')):
            raise ValueError(f'El motor, su ruta o OpenMPI en {host} no coincide con Master.')
        if count*threads > node['node_cpus'] or threads > node['threads_limit']:
            raise ValueError(f'Recursos insuficientes en {host}: {count} × {threads} supera su presupuesto efectivo.')
        nodes.append(node | dict(address=host,ranks=count))
    return hosts,nodes


def base_health():
    from .app import health
    from .simulations import CONFIG, DATA, RESULTS, configuration, ready
    cfg = configuration()
    return bool(health()['terrain_ready'] and ready('sequential') and ready('openmp') and
                os.access(CONFIG.parent,os.W_OK) and os.access(RESULTS,os.W_OK) and
                all((DATA/domain['dem']).is_file() for domain in cfg['domains'].values()))


if __name__ == '__main__':
    if sys.argv[1] == 'probe':
        print(json.dumps(probe()))
    elif sys.argv[1] == 'health':
        with urlopen('http://127.0.0.1:8000/api/health',timeout=2) as response:
            sys.exit(0 if response.status==200 and base_health() else 1)
