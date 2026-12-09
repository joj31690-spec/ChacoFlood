"""Deterministic screening on the frozen reference grid; no hydraulic calculation."""
from functools import lru_cache
from heapq import heappop, heappush
from math import hypot, isfinite

import numpy as np
from pyproj import Transformer
from rasterio import Affine

from .drainage import Proposal, change

CARDINAL = ((0,1),(1,0),(0,-1),(-1,0))
D8 = CARDINAL + ((1,1),(1,-1),(-1,-1),(-1,1))
OUTLET_RADIUS_M = 150.
DEPTH_CHANGE_M = .01
DURATION_CHANGE_S = 10.
METHOD = 'sector-transit-bounded-2'


def spread(mask):
    out = mask.copy()
    out[1:] |= mask[:-1]; out[:-1] |= mask[1:]
    out[:,1:] |= mask[:,:-1]; out[:,:-1] |= mask[:,1:]
    return out


def segment_inside(a,b,ring):
    """Check every interval cut by the polygon boundary, including re-entry."""
    def cross(u,v):
        return u[0]*v[1]-u[1]*v[0]

    edges = list(zip(ring,ring[1:]))
    def covered(p):
        inside = False
        for u,v in edges:
            if (min(u[0],v[0])-1e-7<=p[0]<=max(u[0],v[0])+1e-7
                    and min(u[1],v[1])-1e-7<=p[1]<=max(u[1],v[1])+1e-7
                    and abs(cross((v[0]-u[0],v[1]-u[1]),(p[0]-u[0],p[1]-u[1])))
                        <= 1e-7*hypot(v[0]-u[0],v[1]-u[1])):
                return True
            if (u[1]>p[1]) != (v[1]>p[1]) and p[0] < u[0]+(v[0]-u[0])*(p[1]-u[1])/(v[1]-u[1]):
                inside = not inside
        return inside

    direction = b[0]-a[0],b[1]-a[1]
    axis = int(abs(direction[1])>abs(direction[0]))
    if not direction[axis]:
        return covered(a)
    knots = [0.,1.]
    for u,v in edges:
        edge = v[0]-u[0],v[1]-u[1]
        offset = u[0]-a[0],u[1]-a[1]
        denom = cross(direction,edge)
        if denom:
            t = cross(offset,edge)/denom
            if 0<t<1 and 0<=cross(offset,direction)/denom<=1:
                knots.append(t)
        elif abs(cross(offset,direction)) <= 1e-7*hypot(*direction):
            knots.extend(t for p in (u,v) if 0<(t := (p[axis]-a[axis])/direction[axis])<1)
    knots.sort()
    return covered(a) and covered(b) and all(covered((a[0]+t*direction[0],a[1]+t*direction[1]))
        for t in ((lo+hi)/2 for lo,hi in zip(knots,knots[1:])))


def flood_sectors(grid, affected, peak, duration, planning):
    """Four-connected event sectors; score is sum of peak m × (1 + duration min).

    This combines extent, depth and persistence without excluding single cells.
    The peak depth sum is not a simultaneous stored volume.
    """
    rows,cols = affected.shape
    labels = np.zeros_like(affected, dtype='i4')
    sectors = []
    for r,c in zip(*np.nonzero(affected)):
        seed = (int(r),int(c))
        if labels[seed]:
            continue
        index = len(sectors)+1
        labels[seed] = index
        cells,queue = [],[seed]
        while queue:
            p = queue.pop()
            cells.append(p)
            for dr,dc in CARDINAL:
                q = p[0]+dr,p[1]+dc
                if 0<=q[0]<rows and 0<=q[1]<cols and affected[q] and not labels[q]:
                    labels[q] = index
                    queue.append(q)
        rr,cc = zip(*cells)
        depths = np.nan_to_num(peak[rr,cc].astype('f8'),nan=0.)
        times = np.nan_to_num(duration[rr,cc].astype('f8'),nan=0.)
        weights = depths * (1+times/60)
        strongest = int(np.argmax(weights))
        sectors.append(dict(id=index, row=rr[strongest], col=cc[strongest],
            area_m2=len(cells)*grid['cell_m']**2, peak_m=float(depths.max()), duration_s=float(times.max()),
            score=float(weights.sum()), priority=float((weights*(1+planning[rr,cc])).sum())))
    # Propagate each sector's priority six cells for nearby corridor discovery.
    priority = np.array([0.,*(s['priority'] for s in sectors)])
    nearby = labels.copy()
    for _ in range(6):
        source = nearby.copy()
        for dst,src in ((nearby[1:],source[:-1]), (nearby[:-1],source[1:]),
                        (nearby[:,1:],source[:,:-1]), (nearby[:,:-1],source[:,1:])):
            np.copyto(dst,src,where=priority[src]>priority[dst])
        nearby[affected] = labels[affected]
    return labels, nearby, sectors


def routes(grid, z, target, affected, transit, east, north, maximum_m, limit,
           *, authorized, sectors, accumulation=None, allow_ascent=False):
    """Pairs of short transverse captures and bounded least-cost conductions."""
    rows,cols = z.shape
    cell = grid['cell_m']
    budget = min(245, int(maximum_m/cell))
    if budget < 3:
        return

    def neighbors(p, offsets):
        r,c = p
        for dr,dc in offsets:
            q = r+dr,c+dc
            if 0 <= q[0] < rows and 0 <= q[1] < cols and isfinite(z[q]):
                yield q,dr,dc

    @lru_cache(maxsize=100000)
    def downstream(p):
        slope,best = 0.,None
        for q,dr,dc in neighbors(p,D8):
            descent = (float(z[p])-float(z[q]))/hypot(dr,dc)
            if descent > slope:
                slope,best = descent,q
        return best

    def reaches(p, test, n):
        for _ in range(n):
            if test(p):
                return True
            p = downstream(p)
            if p is None:
                break
        return False

    def path(start, donors, downhill):
        # Length is kept separate from cost. A constrained fallback may omit a viable route.
        costs = {start:0.}
        previous = {}
        queue = [(0.,0,start)]
        while queue:
            cost,steps,p = heappop(queue)
            if cost != costs[p]:
                continue
            if (steps >= 2 and not affected[p] and float(z[p]) < float(z[start])
                    and not reaches(p,lambda q: affected[q] or q in donors,48)
                    and not any(hypot(p[0]-a,p[1]-b)<2 for a,b in donors)):
                result = [p]
                while p != start:
                    p = previous[p]
                    result.append(p)
                return result[::-1]
            if steps >= budget-1:
                continue
            for q,_,_ in neighbors(p,CARDINAL):
                if not authorized[q] or q in donors:
                    continue
                rise = max(0.,float(z[q])-float(z[p]))
                if rise and downhill:
                    continue
                # Per metre of path; positive penalty for rising and traversing active surface corridors.
                value = cost+cell+30*rise+min(cell,float(np.log1p(max(0., transit[q]))))
                if value < costs.get(q,float('inf')):
                    costs[q] = value
                    previous[q] = p
                    heappush(queue,(value,steps+1,q))
        return None

    labels,nearby,info = sectors
    eligible = authorized & ((nearby>0) | ~target) & (transit > 0)
    if not eligible.any():
        return
    priorities = np.array([0.,*(s['priority'] for s in info)])
    score = np.where(eligible,np.log1p(np.maximum(0,transit)),0.) * (1+np.log1p(priorities[nearby]))
    if accumulation is not None:
        score *= 1 + np.clip(np.log1p(np.maximum(0,accumulation))/32,0,.25)
    seeds = []
    spacing = max(4,min(12,budget//2))
    for _ in range(72):
        index = int(np.argmax(score))
        r,c = seed = divmod(index,cols)
        weight = float(score[seed])
        if weight <= 0:
            break
        score[max(0,r-spacing):r+spacing+1,max(0,c-spacing):c+spacing+1] = 0
        p = seed
        sector = 0
        for _ in range(budget+1):
            sector = labels[p]
            if sector:
                break
            p = downstream(p)
            if p is None:
                break
        if not sector and not target[seed]:
            continue
        sector = sector or nearby[seed]
        if sector:
            seeds.append((-priorities[sector],-weight,seed,int(sector)))

    affine = Affine(*grid['affine'])
    inverse = Transformer.from_crs(grid['crs'],'EPSG:4326',always_xy=True)
    def xy(p):
        return inverse.transform(*(affine*(p[1]+.5,p[0]+.5)))

    accepted = []
    for _,_,seed,sector in sorted(seeds):
        r,c = seed
        if any(hypot(r-a,c-b)<spacing for a,b in accepted):
            continue
        fallback = downstream(seed)
        e,n = (float(east[seed]),float(north[seed])) if east is not None else (0.,0.)
        if not hypot(e,n)>1e-10 and fallback:
            e,n = fallback[1]-c,r-fallback[0]
        offsets = sorted(CARDINAL,key=lambda d:abs(e*d[1]-n*d[0]))
        for dr,dc in offsets:
            start = r+dr,c+dc
            if not (0 <= start[0]<rows and 0<=start[1]<cols and authorized[start]):
                continue
            donors = {start,seed}
            route = path(seed,donors,True)
            if not route and allow_ascent:
                route = path(seed,donors,False)
            if route:
                points = [start,*route]
                accepted.append(seed)
                yield (Proposal(vertices=[xy(p) for p in points],capture_end=1,capacity_m3_s=0.),
                       dict(sector=info[sector-1], interception=list(xy(seed))))
                break
        if len(accepted) >= limit:
            return


def metrics(a,b,grid,target,outlet,simultaneous):
    """Arrays are (peak, arrival, duration, final) on the same grid."""
    area = grid['cell_m']**2
    r,c = divmod(outlet,grid['cols'])
    rr,cc = np.ogrid[:grid['rows'],:grid['cols']]
    local = ((rr-r)**2+(cc-c)**2)*area <= OUTLET_RADIUS_M**2
    valid = np.isfinite(a[0]) & np.isfinite(b[0])
    first,second = np.isfinite(a[1]),np.isfinite(b[1])
    common = first & second
    deeper = common & (b[0]-a[0]>=DEPTH_CHANGE_M)
    longer = common & (b[2]-a[2]>=DURATION_CHANGE_S)
    result = {}
    for scope,mask in [('target',target),('outside',~target),('outlet',local),('domain',valid)]:
        m = mask & valid
        if not m.any():
            result[scope] = None
            continue
        def surface(condition):
            return float(np.count_nonzero(m & condition)*area)
        result[scope] = dict(event_m2=change(surface(first),surface(second)),
            new_m2=surface(~first & second), relieved_m2=surface(first & ~second),
            aggravated_m2=surface(deeper | longer), deeper_m2=surface(deeper), longer_m2=surface(longer),
            peak_m=change(float(a[0][m].max()),float(b[0][m].max())),
            duration_s=change(float(a[2][m].max()),float(b[2][m].max())),
            stored_m3=change(float(a[3][m].sum(dtype='f8')*area),float(b[3][m].sum(dtype='f8')*area)),
            simultaneous_m2=simultaneous.get(scope))
    return result


def rank(entries, settings):
    def indicators(entry):
        target,domain = (entry['metrics'][k] for k in ('target','domain'))
        gain = -target['event_m2']['delta']
        harm = domain['new_m2'] + domain['aggravated_m2']
        return gain,harm,entry['length_m'],entry['capacity_m3_s']
    valid = [e for e in entries if e.get('metrics') and e['metrics']['target'] and e['metrics']['domain']]
    for entry in valid:
        gain,harm,_,_ = indicators(entry)
        failures = []
        if gain < settings['min_reduction_m2']:
            failures.append('benefit')
        if harm > settings['max_harm_m2']:
            failures.append('harm')
        entry.update(satisfies=not failures, failures=failures)
    def order(entry):
        gain,harm,length,capacity = indicators(entry)
        objective = settings['objective']
        if objective=='capacity':
            return not entry['satisfies'],capacity,-gain,harm
        if objective=='minimal':
            return not entry['satisfies'],length,capacity,-gain,harm
        if objective=='balanced':
            return not entry['satisfies'],harm-gain,harm,length,capacity
        return not entry['satisfies'],-gain,harm,length,capacity
    return [e['id'] for e in sorted((e for e in valid if e['satisfies']),key=order)]
