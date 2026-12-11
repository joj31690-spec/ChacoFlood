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

from .performance import INFRASTRUCTURE_SCHEMA
from .resources import read


ROOT = Path(__file__).resolve().parents[1]
SCIENTIFIC_FILES = ('src/simulate.cpp','include/runoff.hpp','include/urban.hpp','include/stormwater.hpp')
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


def runtime_fingerprint(engine):
    """Record linked library contents, without depending on paths or load addresses."""
    result = subprocess.run(['ldd', engine],capture_output=True,text=True,timeout=3,check=True,
                            env=dict(os.environ, LC_ALL='C'))
    libraries = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts)>2 and parts[1]=='=>' and parts[2]=='not':
            raise ValueError('No se pudo identificar una biblioteca del motor.')
        if parts:
            path = parts[2] if len(parts)>2 and parts[1]=='=>' else parts[0]
            if path.startswith('/'):
                libraries[parts[0] if '=>' in parts else Path(path).name] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    if not libraries:
        raise ValueError('No se pudieron identificar las bibliotecas del motor.')
    info = subprocess.run([engine,'--build-info'],capture_output=True,text=True,timeout=3)
    fields = info.stdout.splitlines()
    build = (dict(zip(('source','compiler','flags','variant_flags','openmp','mpi'),fields))
             if info.returncode==0 and len(fields)==6 and re.fullmatch('[0-9a-f]{64}',fields[0]) else None)
    return dict(binary=hashlib.sha256(Path(engine).read_bytes()).hexdigest(), libraries=libraries, build=build)


def scientific_sources():
    return {name:hashlib.sha256((ROOT/'engine'/name).read_bytes()).hexdigest() for name in SCIENTIFIC_FILES}


def scientific_digest(files):
    return hashlib.sha256(''.join(f'{files[name]}  {name}\n' for name in SCIENTIFIC_FILES).encode()).hexdigest()


def threading_environment(env):
    return {k:v for k,v in env.items() if k.startswith(('OMP_','GOMP_','KMP_','OMPI_MCA_','PMIX_MCA_','PRTE_MCA_'))}


def node_environment(resources):
    # The kernel boot ID is shared by Compose containers on one host. Use a
    # digest and require fresh measurements after a reboot rather than guessing.
    boot = read('/proc/sys/kernel/random/boot_id')
    cpu = re.search(r'^model name\s*:\s*(.+)$',read('/proc/cpuinfo'),re.M)
    return {k:resources[k] for k in ('logical_cpus','node_cpus','threads_limit','affinity','cpu_quota',
                                     'memory_limit','memory_total','mpi_version')} | dict(
        boot_fingerprint=hashlib.sha256(boot.encode()).hexdigest() if boot else None,
        machine=os.uname().machine, kernel=os.uname().release, cpu_model=cpu[1] if cpu else None,
        threading_environment=threading_environment(os.environ))


def probe(*, infrastructure=False):
    from .resources import available_resources
    resources = available_resources(node_only=True)
    engine = engine_path()
    if not os.access(engine,os.X_OK) or not shutil.which('orted') or not resources['mpi_version']:
        raise ValueError('Falta el motor MPI o el runtime OpenMPI 4.')
    result = {k:resources[k] for k in ('node_cpus','threads_limit','affinity','cpu_quota','mpi_version','memory_available')} | dict(
        host=socket.gethostname(), binary=hashlib.sha256(engine.read_bytes()).hexdigest(),
        engine=str(engine))
    if infrastructure:
        result['infrastructure'] = node_environment(resources) | dict(host=result['host'], runtime=runtime_fingerprint(engine))
    return result


def worker_probe(host, *, infrastructure=False):
    command = os.getenv('CHACOFLOOD_MPI_PROBE', 'cd /opt/chaco && /opt/venv/bin/python -m backend.deployment probe')
    if infrastructure:
        command += ' --infrastructure'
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


def infrastructure_snapshot(resources, engines, allocation_nodes):
    """Capture available nodes, even for a launch that only uses Master."""
    master = node_environment(resources)
    name = socket.gethostname()
    runtimes, inventory = {}, {}
    gaps = []
    for variant, engine in engines.items():
        try:
            runtimes[variant] = runtime_fingerprint(engine) if os.access(engine,os.X_OK) else 'unavailable'
        except (ValueError,OSError,subprocess.SubprocessError):
            gaps.append(f'runtime:{variant}')
    master |= dict(host=name, runtime=runtimes.get('mpi'))
    configured = resources.get('mpi_hosts',{}) if REMOTE else {name:resources['mpi_slots']}
    if REMOTE and (not configured or resources.get('mpi_error')):
        gaps.append('node_inventory')
    allocated = {node['address']:node for node in allocation_nodes}
    seen = {name}
    for host,slots in configured.items():
        if host==name:
            node = master
        else:
            try:
                node = worker_probe(host,infrastructure=True).get('infrastructure')
            except ConnectionError:
                node = None
            if not isinstance(node,dict) or not node.get('host') or node['host'] in seen or (MODE=='compose' and node['host']!=host):
                gaps.append(f'node:{host}')
                inventory[host] = dict(slots=slots)
                continue
            seen.add(node['host'])
        if not all(node.get(k) for k in ('boot_fingerprint','cpu_model','memory_total')):
            gaps.append(f'node:{host}')
        if REMOTE and (not isinstance(node.get('runtime'),dict) or not node.get('mpi_version')):
            gaps.append(f'runtime:{host}')
        if host in allocated and any(node.get(k)!=allocated[host][k] for k in
                                     ('host','node_cpus','affinity','cpu_quota','threads_limit','mpi_version')):
            gaps.append(f'node:{host}')
        if host in allocated and (not isinstance(node.get('runtime'),dict) or node['runtime'].get('binary')!=allocated[host]['binary']):
            gaps.append(f'runtime:{host}')
        inventory[host] = dict(slots=slots, **node)
    if not master['boot_fingerprint']:
        gaps.append('boot_fingerprint')
    snapshot = dict(schema=INFRASTRUCTURE_SCHEMA, nodes=inventory, engines=runtimes,
                    shared_cpu_cap=os.getenv('CHACOFLOOD_SHARED_CPUS','') if REMOTE else '',
                    rank_limit=resources['rank_limit'])
    return snapshot, sorted(set(gaps))


def check_allocation(ranks, threads):
    hosts = allocation(ranks)
    local = probe(infrastructure=True)
    if not re.search(r'Open MPI\) 4\.',local['mpi_version']):
        raise ValueError('El lanzamiento distribuido de ChacoFlood requiere OpenMPI 4.')
    nodes = []
    seen = set()
    boot_ids = set()
    for i,(host,count) in enumerate(hosts):
        node = worker_probe(host,infrastructure=True) if i else local
        if not node['host'] or node['host'] in seen or (MODE=='compose' and node['host']!=host):
            raise ValueError(f'El host MPI {host} no identifica un nodo distinto.')
        seen.add(node['host'])
        if any(node[k]!=local[k] for k in ('binary','engine','mpi_version')):
            raise ValueError(f'El motor, su ruta o OpenMPI en {host} no coincide con Master.')
        runtime = (node.get('infrastructure') or {}).get('runtime')
        if not runtime or not runtime.get('build') or runtime!=local['infrastructure']['runtime']:
            raise ValueError(f'La identidad de construcción o las bibliotecas MPI en {host} no coinciden con Master.')
        if MODE=='multi-vm':
            boot = node['infrastructure'].get('boot_fingerprint')
            if not boot or boot in boot_ids:
                raise ValueError(f'No se verificó un arranque independiente en {host}.')
            boot_ids.add(boot)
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
        print(json.dumps(probe(infrastructure='--infrastructure' in sys.argv[2:])))
    elif sys.argv[1] == 'health':
        with urlopen('http://127.0.0.1:8000/api/health',timeout=2) as response:
            sys.exit(0 if response.status==200 and base_health() else 1)
