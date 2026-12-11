"""Planning and contracts for one exploratory collector on a frozen street network."""
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
from heapq import heappop, heappush
import json
import math
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from pyproj import Transformer
from rasterio import Affine

from .drainage import Execution, crossings
from .performance import identity
from .urban import numeric

ROOT = Path(__file__).resolve().parents[1]
FWD = Transformer.from_crs(4326,32720,always_xy=True)
INV = Transformer.from_crs(32720,4326,always_xy=True)
SCHEMA = 'CHACO-STORMWATER-1'


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    bounds: tuple[float,float,float,float] | None = None
    streets: list[str] = Field(default_factory=list, max_length=500)
    receiver: str | None = Field(None,max_length=150)
    explore_review: bool = False
    preliminary: int = Field(20,ge=1,le=60)
    routes: int = Field(3,ge=1,le=9)
    shown: int = Field(3,ge=1,le=9)
    budget: int = Field(9,ge=1,le=36)
    factors: list[float] = Field(default_factory=lambda:[.5,1,2],min_length=1,max_length=3)
    length_m: float = Field(1800,ge=30,le=4000)
    margin_m: float = Field(60,ge=30,le=150)
    connector_m: float = Field(60,ge=1,le=60)
    slope: float = Field(.005,gt=0,le=.1)
    initial_m: float = Field(1.5,gt=0,le=15)
    depth_m: float = Field(5,gt=0,le=20)
    exterior_m: float = Field(0,ge=0,le=3)
    cover_m: float = Field(.3,ge=0,le=5)
    family: bool = True
    evacuation_s: float = Field(300,ge=1,le=86400)
    snap_m: float = Field(20,ge=1,le=60)
    captures: list[str] = Field(default_factory=list,max_length=12)
    via: list[str] = Field(default_factory=list,max_length=12)
    path_edges: list[str] = Field(default_factory=list,max_length=256)
    objective: Literal['protection','balanced','minimal'] = 'balanced'
    min_reduction_m: float = Field(0,ge=0,le=100000)
    max_new_m: float = Field(0,ge=0,le=100000)
    max_new_residual_m2: float = Field(0,ge=0,le=1e9)


class Trial(BaseModel):
    model_config = Settings.model_config
    proposal: str = Field(min_length=64,max_length=64)
    capacity: float = Field(ge=0,le=1000)
    individual: list[float] | None = Field(None,max_length=12)
    activation_m: float = Field(0,ge=0,le=10)
    accept_review: bool = False
    accept_idealized: bool = False


class Evaluate(BaseModel):
    model_config = Settings.model_config
    plan: str = Field(min_length=32,max_length=32)
    trials: list[Trial] = Field(min_length=1,max_length=36)
    execution: Execution | None = None
    profile: Literal['alternatives','complete'] = 'alternatives'
    sources: bool = True


@lru_cache(maxsize=1)
def dataset():
    raw = (ROOT/'config/stormwater-yacuiba-v1.json').read_bytes()
    return json.loads(raw),sha256(raw).hexdigest()


def unpack(f):
    return f['properties'],f['geometry']['coordinates']


def length(line):
    return sum(math.dist(a,b) for a,b in zip(line,line[1:]))


def interpolate(line):
    half = length(line)/2
    for a,b in zip(line,line[1:]):
        d = math.dist(a,b)
        if 0 < d and half <= d:
            return tuple(x+(y-x)*half/d for x,y in zip(a,b))
        half -= d
    return line[-1]


def shortest(adj,start,limit,banned=(),blocked=None,goal=None):
    """Length is both cost and hard budget; no shorter feasible label is suppressed."""
    dist,prev = {start:0.},{}
    heap = [(0.,start)]
    while heap:
        cost,node = heappop(heap)
        if cost != dist[node]: continue
        if node == goal: break
        for nxt,k,d in adj.get(node,()):
            v = cost+d
            if k == blocked or nxt in banned or v>limit or v>=dist.get(nxt,math.inf): continue
            dist[nxt],prev[nxt] = v,(node,k)
            heappush(heap,(v,nxt))
    return dist,prev


def unravel(prev,end):
    path=[]
    while end in prev:
        start,k=prev[end]; path.append((k,start,end)); end=start
    return path[::-1]


def underground(grid,terrain,line,s):
    inv = ~Affine(*grid['affine']); rows,cols = terrain.shape
    def cell(rc):
        c,r = rc
        if not (0<=r<rows and 0<=c<cols and np.isfinite(terrain[r,c])):
            raise ValueError('trazado sobre NoData')
        return float(terrain[r,c])
    pixels = [tuple(round(x,8) for x in inv*p) for p in line]
    z0 = cell(tuple(map(math.floor,pixels[0]))); z1 = cell(tuple(map(math.floor,pixels[-1])))
    station = 0.; surface=[(0.,0.,z0)]
    for i,(a,b) in enumerate(zip(pixels,pixels[1:])):
        d = math.dist(line[i],line[i+1]);
        if not d: continue
        surface.extend((station+l*d,station+r*d,cell((c,row))) for c,row,l,r in crossings(a,b,intervals=True))
        station += d
    tested=[]
    required=s.cover_m+s.exterior_m
    for factor in ((1,.4,2) if s.family else (1,)):
        for shift in ((0.,-.5,.75,1.5) if s.family else (0.,)):
            depth=s.initial_m+shift; slope=s.slope*factor
            if depth<=0 or slope>.1: continue
            base=z0-depth
            def p(x,z): return z-base+slope*x
            minimum=min(p(a,z) for a,_,z in surface)
            maximum=max(p(b,z) for _,b,z in surface)
            penalty=max(0,required-minimum)+max(0,maximum-s.depth_m)
            tested.append((penalty,depth,slope,minimum,maximum,base))
    _,depth,slope,minimum,maximum,base=min(tested,key=lambda x:x[0]); problems=[]
    if minimum<0: problems.append('El fondo emerge antes de la descarga.')
    elif minimum<required: problems.append('Recubrimiento inferior a la hipótesis.')
    if maximum>s.depth_m: problems.append('Profundidad hasta el fondo superior al límite hipotético.')
    return dict(status='incompatible' if problems else 'conditional', buried_compatible=not problems,
                slope=slope,initial_m=depth,max_m=maximum,min_m=minimum,cover_m=minimum-s.exterior_m,
                outlet_surface_m=z1,outlet_invert_m=base-slope*station,outlet_compatibility='undetermined',
                tested=len(tested),problems=problems,samples=[dict(from_m=a,to_m=b,elevation_m=z,
                    invert_from_m=base-slope*a,invert_to_m=base-slope*b) for a,b,z in [*surface,(station,station,z1)]])


class Planner:
    def __init__(self,out,result,geo):
        self.data,self.digest=dataset(); self.grid=result['grid']; self.out=out; self.result=result
        m=result['urban']; grid=self.grid
        if (m['network'] not in self.data['network'] or m['geometry'] not in self.data['geometry']
            or m['osm']!=self.data['source']['sha256'] or grid['terrain_sha256']!=self.data['terrain']
            or any(grid[k]!=v for k,v in self.data['grid'].items())):
            raise ValueError('La red o el DEM de referencia no coincide con el catálogo de Yacuiba.')
        self.shape=grid['rows'],grid['cols']; self.ncells=math.prod(self.shape); self.count=m['controls']
        self.terrain=np.memmap(out/'terrain.f32',mode='r',dtype='<f4',shape=self.shape)
        self.residual=np.memmap(out/'residual-area.f64',mode='r',dtype='<f8',shape=self.ncells)
        self.edges={}; self.junctions={}; self.points={}; self.props={}; self.controls={}
        for f in geo['features']:
            p,ll=unpack(f)
            if 'index' not in p: continue
            k=p['id']; self.props[k]=p; self.controls[k]=p['index']
            if 'a' in p:
                line=[FWD.transform(*x) for x in ll]; a,b=p['a'],p['b']
                self.edges[k]=(a,b,line,length(line)); self.points[a],self.points[b]=line[0],line[-1]
                self.points[k]=interpolate(line)
            else:
                self.points[k]=FWD.transform(*ll); self.junctions[k]=p['index']

    def graph(self,margin):
        adj=defaultdict(list); allowed=set()
        for k,(a,b,_,d) in sorted(self.edges.items()):
            if self.data['edge_clearance'].get(k,0)>=margin:
                allowed.add(k); adj[a].append((b,k,d)); adj[b].append((a,k,d))
        return adj,allowed

    def receivers(self,adj,s):
        result=[]
        for row in self.data['receivers']:
            cell=row['cell']; area=float(self.residual[cell]); elevation=float(self.terrain.flat[cell]); reasons=[]
            if row['status']=='excluded': reasons.append('obstáculo o incompatibilidad cartográfica')
            if row['node'] not in adj or row['clearance_m']<s.margin_m: reasons.append('frontera o zona excluida')
            if row['distance_m']>s.connector_m: reasons.append('conector final excesivo')
            if not math.isfinite(area) or area<=0 or not math.isfinite(elevation): reasons.append('control residual incompatible')
            result.append(dict(row,area_m2=area if math.isfinite(area) else None,reasons=reasons,
                               status='excluded' if reasons else row['status']))
        return result

    def protected(self,s,allowed,adj):
        if s.streets and s.bounds: raise ValueError('Selecciona calles o un sector, no ambos.')
        if s.streets:
            if not set(s.streets)<=allowed: raise ValueError('La selección contiene calles no elegibles.')
            selected=set(s.streets)
        elif s.bounds:
            w,b,e,n=s.bounds
            if not (-180<=w<e<=180 and -90<=b<n<=90): raise ValueError('Sector WGS84 inválido.')
            selected={k for k in allowed if (p:=INV.transform(*self.points[k])) and w<=p[0]<=e and b<=p[1]<=n}
        else: selected=allowed
        junction={a for a in self.junctions if any(k in selected for _,k,_ in adj.get(a,()))}
        return selected|junction

    def snap(self,ll,s):
        if not all(math.isfinite(v) for v in ll) or not (-180<=ll[0]<=180 and -85<=ll[1]<=85):
            raise ValueError('Punto WGS84 inválido.')
        adj,allowed=self.graph(s.margin_m); point=np.array(FWD.transform(*ll)); near=[]
        for k in allowed|{j for j in self.junctions if j in adj}:
            if k in allowed:
                g=np.array(self.edges[k][2]); a=g[:-1]; v=np.diff(g,axis=0)
                t=np.clip(((point-a)*v).sum(axis=1)/np.maximum(1e-20,(v*v).sum(axis=1)),0,1)
                d=float(np.linalg.norm(a+t[:,None]*v-point,axis=1).min())
            else: d=math.dist(self.points[k],point)
            if d<=s.snap_m:
                p=self.props[k]; near.append(dict(id=k,point=INV.transform(*self.points[k]),distance_m=d,
                    name=p.get('tags',{}).get('name'),layer=p.get('tags',{}).get('layer','0'),junction=k in self.junctions))
        return sorted(near,key=lambda x:(x['distance_m'],x['id']))[:8]

    def suggest(self,donors,s):
        indices=[self.controls[k] for k in donors]; peak=None; count=0
        for i,f in enumerate(self.result['frames']):
            v=numeric(self.out,f'road-volume-{i}',self.count)
            if v is None or not np.isfinite(v[indices]).all(): continue
            count+=1; values=v[indices]; total=float(values.sum())
            if peak is None or total>peak[0]: peak=total,values,f['time_s']
        q=peak[0]/s.evacuation_s if count>=2 and peak[0]>0 else None
        weights=(peak[1]/peak[0]).tolist() if peak is not None and peak[0]>0 else [1/len(indices)]*len(indices)
        return dict(samples=count,capacity=q,weights=weights,max_m3=peak[0] if peak else None,time_s=peak[2] if peak else None)

    def proposal(self,path,receiver,donors,s):
        if not path: raise ValueError('recorrido sin colector vial')
        line=[]; anchor={}; station=0.; nodes={path[0][1]}
        for k,a,b in path:
            if b in nodes: raise ValueError('recorrido cíclico')
            nodes.add(b)
            x,_,g,d=self.edges[k]; g=g if a==x else g[::-1]
            if line and math.dist(line[-1],g[0])>1e-3: raise ValueError('geometría vial discontinua')
            anchor.update({a:station,k:station+d/2,b:station+d}); station+=d
            line.extend(g if not line else g[1:])
        conn=receiver['connector']; start,end=[FWD.transform(*x) for x in conn]
        if path[-1][2]!=receiver['node'] or math.dist(start,line[-1])>1e-3:
            raise ValueError('anclaje receptor incompatible')
        if station+math.dist(start,end)>s.length_m: raise ValueError('longitud excesiva')
        if not donors or any(k not in anchor for k in donors): raise ValueError('captación fuera del colector')
        profile=underground(self.grid,self.terrain,[*line,end],s)
        donors=sorted(set(donors),key=lambda k:(anchor[k],k))
        suggestion=self.suggest(donors,s)
        qq=suggestion['capacity']
        value=dict(schema=SCHEMA,network=self.result['urban']['network'],geometry=self.result['urban']['geometry'],
                   terrain=self.grid['terrain_sha256'],restrictions=self.digest,margin_m=s.margin_m,
                   edges=[k for k,_,_ in path],line=[INV.transform(*p) for p in line],length_m=station+receiver['distance_m'],
                   receiver=receiver,captures=[dict(id=k,gid=self.ncells+self.controls[k],station_m=anchor[k],
                         point=INV.transform(*self.points[k])) for k in donors],profile=profile,suggestion=suggestion,
                   capacities=sorted(set(qq*f for f in s.factors if qq is not None and qq*f<=1000)))
        return dict(value,id=identity(value))

    def manual(self,adj,allowed,receiver,s):
        if s.path_edges:
            if not set(s.path_edges)<=allowed:
                raise ValueError('El trazado adoptado contiene aristas que ya no son elegibles.')
            at=receiver['node']; path=[]
            for k in reversed(s.path_edges):
                a,b,_,_=self.edges[k]
                if at not in (a,b): raise ValueError('El trazado adoptado no es continuo hasta el receptor.')
                start=b if at==a else a
                path.append((k,start,at)); at=start
            return path[::-1]
        # Traverse specified capture/waypoint edges in order, trying both orientations.
        anchors=list(dict.fromkeys([*s.captures,*s.via])); attempts=0
        def walk(i,at,path,seen,left):
            nonlocal attempts
            attempts+=1
            if attempts>128: return None
            if i==len(anchors):
                target=receiver['node']
                dist,prev=shortest(adj,at,left,seen-{at},goal=target)
                return path+unravel(prev,target) if target in dist else None
            k=anchors[i]
            if any(k in (edge,a,b) for edge,a,b in path):
                return walk(i+1,at,path,seen,left)
            if k in allowed:
                a,b,_,d=self.edges[k]; choices=[(a,b,d),(b,a,d)]
            else: choices=[(k,k,0.)] if k in adj and k in self.junctions else []
            for a,b,d in choices:
                if at is None: sub=[]; cost=0.
                else:
                    dist,prev=shortest(adj,at,left-d,seen-{at}|({b} if d else set()),blocked=k,goal=a)
                    if a not in dist: continue
                    sub=unravel(prev,a); cost=dist[a]
                if left<cost+d or (d and b in seen): continue
                step=sub+([(k,a,b)] if d else [])
                trial=walk(i+1,b,path+step,seen|{a,b}|{v for _,_,v in sub},left-cost-d)
                if trial: return trial
            return None
        return walk(0,None,[],set(),s.length_m-receiver['distance_m'])

    def plan(self,s):
        if any(not math.isfinite(x) or not 0<x<=100 for x in s.factors): raise ValueError('Factores inválidos.')
        if (s.via or s.path_edges) and not s.captures:
            raise ValueError('Los pasos de un recorrido manual requieren al menos un sumidero.')
        if s.via and s.path_edges:
            raise ValueError('Usa pasos nuevos o el trazado adoptado, no ambos.')
        adj,allowed=self.graph(s.margin_m); target=self.protected(s,allowed,adj)
        catalogue=self.receivers(adj,s); rejected=Counter(); counts=Counter(); proposals=[]
        receivers=[]
        for r in catalogue:
            if s.receiver and r['id']!=s.receiver: continue
            if r['status']=='excluded':
                rejected.update(r['reasons']); counts['receivers_excluded']+=1; continue
            if r['status']=='review' and not (s.receiver or s.explore_review):
                rejected['receptor requiere selección consciente']+=1; continue
            receivers.append(r)
        if s.receiver and not receivers: raise ValueError('Receptor desconocido, excluido o fuera de límites.')
        if s.captures:
            if not s.receiver: raise ValueError('Selecciona un receptor para el recorrido manual.')
            if not set(s.captures)<=target: raise ValueError('Los sumideros deben pertenecer a la zona protegida.')
            path=self.manual(adj,allowed,receivers[0],s)
            if not path: rejected['sin conexión vial simple dentro de la longitud permitida']+=1
            else:
                counts['generated']+=1
                try:
                    p=self.proposal(path,receivers[0],s.captures,s); proposals.append(p); counts['geometric']+=1
                    if p['profile']['problems']: counts['needs_idealized']+=1
                    if p['suggestion']['capacity'] is None: counts['needs_manual_capacity']+=1
                except ValueError as exc: rejected[str(exc)]+=1
        elif receivers:
            fields=[numeric(self.out,'road-'+k,self.count) for k in ('peak','duration','arrival')]
            if any(f is None for f in fields): raise ValueError('La referencia no contiene indicadores viales del evento.')
            peak,duration,arrival=fields; areas=np.zeros(self.count)
            for p in self.props.values(): areas[p['index']]=p['area_m2']
            def score(k):
                i=self.controls[k]
                return peak[i]*areas[i]*(1+duration[i]/300)/(1+max(0,arrival[i])/3600)
            seeds=sorted((k for k in target if np.isfinite(arrival[self.controls[k]])),key=lambda k:(-score(k),k))
            chosen=[]
            for k in seeds:
                if all(math.dist(self.points[k],self.points[q])>=60 for q in chosen): chosen.append(k)
                if len(chosen)==max(24,s.preliminary): break
            def paths(seed):
                counts['seeds']+=1
                if seed in allowed:
                    a,b,_,d=self.edges[seed]; starts=[(b,a,d),(a,b,d)]
                else: starts=[(seed,None,0.)]
                options=[]
                for start,origin,d in starts:
                    dist,prev=shortest(adj,start,s.length_m-d,{origin},blocked=seed)
                    for r in receivers:
                        if r['node'] not in dist or dist[r['node']]+d+r['distance_m']>s.length_m:
                            rejected['sin conexión vial dentro de la longitud permitida']+=1; continue
                        path=([(seed,origin,start)] if origin else [])+unravel(prev,r['node'])
                        options.append((dist[r['node']]+d+r['distance_m'],r,path))
                first=[]; alternatives=[]; seen=set()
                for _,r,path in sorted(options,key=lambda x:(x[0],x[1]['id'],x[2])):
                    key=(r['way'],r['cell'])
                    (alternatives if key in seen else first).append((seed,r,path)); seen.add(key)
                # Prefer distinct outlets but keep other orientations available.
                yield from first
                yield from alternatives
            active=[iter(paths(k)) for k in chosen]
            while active and counts['generated']<s.preliminary:
                following=[]
                for it in active:
                    if counts['generated']>=s.preliminary:
                        following.append(it); break
                    item=next(it,None)
                    if item is None: continue
                    following.append(it); counts['generated']+=1
                    seed,r,path=item
                    onpath={q for step in path for q in step}
                    others=sorted((k for k in onpath&target if k!=seed and np.isfinite(arrival[self.controls[k]])),key=lambda k:(-score(k),k))
                    captures=[seed]
                    for k in others:
                        if all(math.dist(self.points[k],self.points[q])>=30 for q in captures): captures.append(k)
                        if len(captures)==3: break
                    try: p=self.proposal(path,r,captures,s)
                    except ValueError as exc: rejected[str(exc)]+=1; continue
                    counts['geometric']+=1
                    if p['profile']['problems']: counts['needs_idealized']+=1
                    if p['suggestion']['capacity'] is None: counts['needs_manual_capacity']+=1
                    edges=set(p['edges']); ids={c['gid'] for c in p['captures']}
                    if any(edges and len(edges&set(q['edges']))/len(edges|set(q['edges']))>=.8
                           and q['receiver']['way']==r['way'] and ids&{c['gid'] for c in q['captures']} for q in proposals):
                        rejected['similitud de aristas, captaciones y tramo receptor']+=1; continue
                    proposals.append(p)
                active=following
            if active and counts['generated']>=s.preliminary: counts['preliminary_limit_reached']=1
            if not chosen: counts['no_flooded_seeds']=1
        proposals.sort(key=lambda p:(not p['profile']['buried_compatible'],p['receiver']['status']!='available',p['length_m'],p['id']))
        return dict(proposals=proposals,rejected=dict(rejected),counts=dict(counts,admitted=len(proposals)),
                    protected=sorted(self.controls[k] for k in target),allowed_edges=len(allowed))


def hydraulic_contract(p,trial):
    if p['receiver']['status']=='review' and not trial.accept_review:
        raise ValueError('Acepta la revisión para el receptor seleccionado.')
    if not p['profile']['buried_compatible'] and not trial.accept_idealized:
        raise ValueError('Acepta la transferencia idealizada sin interpretación por gravedad o ajusta el perfil.')
    capacities=trial.individual
    if capacities is None:
        capacities=[trial.capacity*w for w in p['suggestion']['weights']]
    if len(capacities)!=len(p['captures']) or any(not math.isfinite(x) or not 0<=x<=1000 for x in capacities):
        raise ValueError('Capacidades individuales inválidas o incompletas.')
    return dict(p,capacity_m3_s=trial.capacity,activation_m=trial.activation_m, individual_m3_s=capacities,
                accept_review=trial.accept_review,accept_idealized=trial.accept_idealized)


def write_contract(path,p):
    with path.open('w') as f:
        f.write(f'{SCHEMA}\n{p["receiver"]["cell"]} {p["capacity_m3_s"]:.17g} {len(p["captures"])}\n')
        for donor,q in zip(p['captures'],p['individual_m3_s']):
            f.write(f'{donor["gid"]} {q:.17g} {p["activation_m"]:.17g}\n')
        roads=p['protected']; residual=p['receiver_neighbourhood']
        f.write(f'SCOPES {len(roads)} {len(residual)}\n')
        f.write(' '.join(str(i+p['grid_cells']) for i in roads)+'\n')
        f.write(' '.join(map(str,residual))+'\n')


def neighbourhood(grid,receiver):
    a=Affine(*grid['affine']); x,y=FWD.transform(*receiver['connector'][-1]); c,r=(~a)*(x,y)
    return [i*grid['cols']+j for i in range(max(0,int(r)-6),min(grid['rows'],int(r)+7))
            for j in range(max(0,int(c)-6),min(grid['cols'],int(c)+7)) if math.dist(a*(j+.5,i+.5),(x,y))<=150]
