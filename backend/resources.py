"""Resource limits for FastAPI and its compute nodes."""
from functools import lru_cache
import math
import os
from pathlib import Path
import re
import shutil
import subprocess

MAX_RANKS = MAX_THREADS = 128


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ''


def cgroup_paths():
    groups = {}
    for line in read('/proc/self/cgroup').splitlines():
        _, controllers, path = line.split(':',2)
        groups.update((name,Path(path)) for name in controllers.split(','))
    for line in read('/proc/self/mountinfo').splitlines():
        left,right = line.split(' - ',1)
        fs,_,options = right.split()
        if fs not in ('cgroup','cgroup2'):
            continue
        local_root,mount = map(Path,left.split()[3:5])
        for name in ([''] if fs=='cgroup2' else options.split(',')):
            group = groups.get(name)
            if group is None:
                continue
            directory = mount/group.relative_to(local_root) if group.is_relative_to(local_root) else mount
            while directory.is_relative_to(mount):
                yield name,directory
                if directory==mount:
                    break
                directory = directory.parent


def local_mpi_flags(banner):
    return ['--mca','plm','isolated'] if banner and re.search(r'Open MPI\) [1-4]\.',banner) else ['--host','localhost']


@lru_cache(maxsize=8)
def mpi_info(launcher, affinity):
    if not launcher:
        return None, None
    try:
        env = dict(os.environ, LC_ALL='C')
        result = subprocess.run([launcher,'--version'],capture_output=True,text=True,timeout=4,env=env)
        banner = result.stdout.splitlines()[0] if result.returncode==0 and result.stdout else None
        if not banner or 'Open MPI' not in banner:
            return banner, None
        args = [launcher, *local_mpi_flags(banner), '-np','1','--bind-to','none','--nooversubscribe',
                '--display-allocation','/bin/true']
        result = subprocess.run(args,capture_output=True,text=True,timeout=5,env=env)
        slots = re.findall(r'\bslots\s*=\s*(\d+)',result.stdout+'\n'+result.stderr)
        return banner, int(slots[0]) if result.returncode==0 and len(slots)==1 else None
    except (OSError,subprocess.TimeoutExpired):
        return None,None


def available_resources(*, node_only=False):
    affinity = sorted(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else list(range(os.cpu_count() or 1))
    budgets, memory, memory_limits = [], [], []
    for name,path in cgroup_paths():
        if not name:
            quota = read(path/'cpu.max').split()
            if len(quota)==2 and all(v.isdigit() for v in quota) and int(quota[1])>0:
                budgets.append(int(quota[0])/int(quota[1]))
            maximum, current = read(path/'memory.max'), read(path/'memory.current')
        elif name=='cpu':
            quota, period = read(path/'cpu.cfs_quota_us'), read(path/'cpu.cfs_period_us')
            if quota.isdigit() and period.isdigit() and int(period)>0:
                budgets.append(int(quota)/int(period))
            continue
        elif name=='memory':
            maximum, current = read(path/'memory.limit_in_bytes'), read(path/'memory.usage_in_bytes')
        else:
            continue
        if maximum.isdigit() and int(maximum)<2**60:
            memory_limits.append(int(maximum))
            if current.isdigit():
                memory.append(max(0,int(maximum)-int(current)))
    meminfo = read('/proc/meminfo')
    host_memory = re.search(r'^MemAvailable:\s+(\d+) kB',meminfo,re.M)
    total_memory = re.search(r'^MemTotal:\s+(\d+) kB',meminfo,re.M)
    if host_memory:
        memory.append(int(host_memory[1])*1024)
    quota = min(budgets,default=None)
    effective = min(len(affinity),max(1,math.floor(quota))) if quota is not None else len(affinity)
    version, slots = mpi_info(shutil.which('mpirun'),tuple(affinity))
    recommended, rank_budget, error, hosts = effective, effective, None, {}
    if not node_only:
        from .deployment import MODE, REMOTE, mpi_hosts
        if REMOTE:
            try:
                hosts = mpi_hosts()
                cap = os.getenv('CHACOFLOOD_SHARED_CPUS','')
                if (cap and (not cap.isdigit() or int(cap)<1)) or (MODE=='multi-vm' and not cap):
                    raise ValueError('Configura un presupuesto de CPU positivo para el despliegue MPI.')
                if cap:
                    recommended = min(effective,int(cap)) if MODE=='compose' else int(cap)
                slots = sum(hosts.values())
                rank_budget = recommended
            except ValueError as exc:
                error, slots, rank_budget = str(exc), None, 1
    thread_limit = os.getenv('OMP_THREAD_LIMIT','').strip()
    return dict(logical_cpus=os.cpu_count(), affinity=affinity, cpu_quota=quota, recommended=recommended,
                node_cpus=effective, **({} if node_only else dict(deployment=MODE, mpi_error=error, mpi_hosts=hosts)),
                mpi_slots=slots, mpi_version=version, memory_available=min(memory,default=None),
                memory_limit=min(memory_limits,default=None), memory_total=int(total_memory[1])*1024 if total_memory else None,
                rank_limit=min(MAX_RANKS,rank_budget,slots if slots is not None else rank_budget),
                threads_limit=min(MAX_THREADS,effective,int(thread_limit) if thread_limit.isdigit() and int(thread_limit)>0 else MAX_THREADS),
                app_max_ranks=MAX_RANKS, app_max_threads=MAX_THREADS, oversubscription_allowed=False)
