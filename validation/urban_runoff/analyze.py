#!/usr/bin/env python3
"""Offline OSM/ANADEM validation; all calculated geometry is in UTM 20S."""
import hashlib
import json
import math
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from shapely import set_precision
from shapely.affinity import translate
from shapely.geometry import LineString, Point, Polygon, box, mapping
from shapely.ops import substring, transform, unary_union
from shapely.strtree import STRtree

from fetch_osm import LOCAL, SETTINGS as S

ROOT = Path(__file__).resolve().parents[2]
DEM = ROOT / 'data/processed/elevation.tif'
UTM = Transformer.from_crs(4326, 32720, always_xy=True).transform
WGS = Transformer.from_crs(32720, 4326, always_xy=True).transform
ATTR = '© OpenStreetMap contributors — ODbL 1.0'
CLASSES = S['class_widths_m']
EPS = 1e-6  # geometric tolerance in metres, never a snapping radius


def write(name, content):
    (LOCAL / name).write_text(json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def feature(g, properties):
    return dict(type='Feature', geometry=mapping(transform(WGS, g)), properties=properties)


def geo(name, features):
    write(name + '.geojson', dict(type='FeatureCollection', attribution=ATTR, features=features))


def stats(values):
    return dict(zip(('min', 'median', 'p95', 'max'), map(float, np.percentile(values, [0, 50, 95, 100])))) if len(values) else {}


def parts(g):
    if g.geom_type == 'LineString':
        if g.length > EPS:
            yield g
    elif hasattr(g, 'geoms'):
        for p in g.geoms:
            yield from parts(p)


def tags(e):
    return {t.attrib['k']: t.attrib['v'] for t in e.findall('tag')}


def lvl(t):
    return t.get('layer', '0')


def special(t, k):
    return k in t and t[k].lower() not in ('no', 'false', '0', '')


def suspended(t):
    return special(t, 'bridge') or special(t, 'tunnel') or special(t, 'covered') or lvl(t) != '0' or t.get('level', '0') != '0' or t.get('location') in ('underground', 'underwater', 'overhead')


def base_class(t):
    return t['highway'].removesuffix('_link')


def width(t):
    v = t.get('width', '').lower().strip().replace(',', '.')
    try:
        w = float(v.removesuffix('m').strip())
        lo, hi = S['hypothetical_width_range_m']
        if lo <= w <= hi:
            return w, 'osm_width'
    except ValueError:
        pass
    v = t.get('lanes', '')
    if v.isdecimal() and 1 <= int(v) <= 8:
        return int(v) * S['lane_width_m'], 'osm_lanes_assumption'
    return CLASSES[base_class(t)], 'class_assumption'


def scope(osm, points, mask):
    ways, other, invalid = [], defaultdict(Counter), Counter()
    for e in sorted(osm.findall('way'), key=lambda v: int(v.attrib['id'])):
        ident, t = int(e.attrib['id']), tags(e)
        nodes = [int(n.attrib['ref']) for n in e.findall('nd')]
        if len(nodes) < 2 or any(n not in points for n in nodes):
            if 'highway' in t:
                invalid['incomplete_in_snapshot'] += 1
            continue
        line = LineString([points[n] for n in nodes])
        for label in categories(t):
            geom = Polygon(line.coords) if line.is_ring and label not in ('waterway', 'canal_or_ditch') else line
            if geom.intersects(mask):
                other[label]['ways'] += 1
                if geom.geom_type == 'Polygon' and geom.is_valid:
                    other[label]['valid_polygon_ways'] += 1
        if 'highway' not in t or not line.intersects(mask):
            continue
        if not line.is_valid or line.length <= EPS:
            invalid['invalid_or_zero_length_inside'] += 1
            continue
        geom = line.intersection(mask)
        length = sum(p.length for p in parts(geom))
        if length > EPS:
            ways.append(dict(id=ident, tags=t, nodes=nodes, line=line, geom=geom, length=length))
    by_id = {r.attrib['id']: r for r in osm.findall('way')}
    for rel in osm.findall('relation'):
        tt = tags(rel)
        labels = categories(tt)
        if not labels:
            continue
        # Candidate only: no assembly of multipolygon rings or route relations.
        if any(by_id.get(m.attrib['ref']) is not None and any(
            int(n.attrib['ref']) in points and mask.covers(Point(points[int(n.attrib['ref'])]))
            for n in by_id[m.attrib['ref']].findall('nd'))
               for m in rel.findall('member') if m.attrib['type'] == 'way'):
            for label in labels:
                other[label]['relations_candidate'] += 1
    return ways, dict(other), invalid


def categories(t):
    rules = {'building': special(t, 'building'), 'block_explicit': t.get('place') == 'city_block',
             'park': t.get('leisure') == 'park', 'square': t.get('place') == 'square',
             'green': t.get('landuse') in ('grass', 'meadow', 'village_green', 'recreation_ground') or t.get('leisure') == 'garden',
             'open': t.get('landuse') in ('brownfield', 'greenfield', 'farmland') or t.get('natural') in ('grassland', 'scrub', 'bare_rock'),
             'waterway': 'waterway' in t, 'canal_or_ditch': t.get('waterway') in ('canal', 'drain', 'ditch'),
             'water_area': t.get('natural') == 'water' or 'water' in t}
    return [k for k, v in rules.items() if v]


def network(ways, points, mask):
    eligible = [w for w in ways if base_class(w['tags']) in CLASSES and w['tags'].get('area') != 'yes'
                and not suspended(w['tags']) and w['line'].is_simple]
    unique, duplicates = [], []
    seen = {}
    for w in eligible:
        coords = tuple(w['line'].coords)
        key = min(coords, coords[::-1])
        if key in seen:
            duplicates.append([seen[key], w['id']])
        else:
            seen[key] = w['id']
            unique.append(w)
    connections = Counter(n for w in unique for n in set(w['nodes']))
    segments, vertices = [], {}
    for w in unique:
        coords = list(w['line'].coords)
        start = 0
        for end in range(1, len(coords)):
            if end != len(coords)-1 and connections[w['nodes'][end]] == 1:
                continue
            line = LineString(coords[start:end+1])
            for p, geom in enumerate(sorted(parts(line.intersection(mask)), key=lambda g: line.project(g.interpolate(.5, normalized=True)))):
                if not geom.is_ring and line.project(Point(geom.coords[0])) > line.project(Point(geom.coords[-1])):
                    geom = LineString(list(geom.coords)[::-1])
                count = math.ceil(geom.length / S['max_target_length_m'])
                prefix = f"w{w['id']}:{start}:{p}"
                ends = [f'{prefix}:n0', f'{prefix}:n{count}']
                for j, idx in enumerate((start, end)):
                    if Point(geom.coords[0 if j == 0 else -1]).distance(Point(points[w['nodes'][idx]])) < EPS:
                        ends[j] = f"osm:{w['nodes'][idx]}"
                total, source = width(w['tags'])
                for j in range(count):
                    g = substring(geom, j*geom.length/count, (j+1)*geom.length/count)
                    u = ends[0] if j == 0 else f'{prefix}:n{j}'
                    v = ends[1] if j == count-1 else f'{prefix}:n{j+1}'
                    vertices[u] = Point(g.coords[0]); vertices[v] = Point(g.coords[-1])
                    segments.append(dict(id=f'{prefix}:s{j}', g=g, a=u, b=v, osm=w['id'], tags=w['tags'],
                                         full_width_m=total, effective_width_m=total*S['effective_width_fraction'], width_source=source))
            start = end
    return segments, vertices, duplicates


def inspect_crossings(ways, mask, points):
    # Union (clipped) catches both partial collinear duplicates and at-grade candidates.
    geoms = [w['geom'] for w in ways]
    tree = STRtree(geoms)
    counts = Counter()
    examples = []
    for i, g in enumerate(geoms):
        for j in tree.query(g, predicate='intersects'):
            if j <= i:
                continue
            w, v = ways[i], ways[j]
            x = g.intersection(geoms[j])
            if x.length > EPS:
                counts['positive_length_overlap_pairs'] += 1
                if len(examples) < 30:
                    examples.append([w['id'], v['id'], 'overlap_m', x.length])
                if g.equals(geoms[j]):
                    counts['equal_clipped_geometries_pairs'] += 1
            shared = set(w['nodes']) & set(v['nodes'])
            for p in ([x] if x.geom_type == 'Point' else getattr(x, 'geoms', [])):
                if p.geom_type != 'Point' or not mask.boundary.distance(p) > EPS:
                    continue
                a, b = w['tags'], v['tags']
                key = 'grade_or_level_flag' if suspended(a) or suspended(b) else 'surface_unshared_node'
                # Check the point, not simply whether the ways share any node elsewhere.
                if not any(p.distance(Point(points[n])) < EPS for n in shared):
                    counts[key] += 1
                    if len(examples) < 30:
                        examples.append([w['id'], v['id'], key, list(WGS(p.x, p.y))])
    return dict(counts), examples


class Terrain:
    def __init__(self):
        with rasterio.open(DEM) as ds:
            self.z = ds.read(1, masked=True).filled(np.nan).astype(float)
            self.inv = ~ds.transform
            self.aff = ds.transform
            self.crs = ds.crs.to_string()
        assert self.crs == 'EPSG:32720' and self.aff.a == 30 and self.aff.e == -30 and self.aff.b == self.aff.d == 0

    def rc(self, p):
        c, r = self.inv * (p.x, p.y)
        return math.floor(r), math.floor(c)

    def cell(self, r, c):
        x, y = self.aff*(c, r)
        return box(x, y-30, x+30, y)

    def cover(self, g):
        x0, y0, x1, y1 = g.bounds
        r0, c0 = self.rc(Point(x0, y1)); r1, c1 = self.rc(Point(x1, y0))
        for r in range(max(0, r0), min(r1+1, self.z.shape[0])):
            for c in range(max(0, c0), min(c1+1, self.z.shape[1])):
                if np.isfinite(self.z[r, c]):
                    yield (r, c), self.cell(r, c)

    def bilinear(self, p):
        c, r = self.inv*(p.x, p.y)
        r, c = r-.5, c-.5
        i, j = math.floor(r), math.floor(c)
        if not (0 <= i < self.z.shape[0]-1 and 0 <= j < self.z.shape[1]-1):
            return math.nan
        a, b = r-i, c-j
        return float([1-a,a] @ self.z[i:i+2, j:j+2] @ np.array([1-b,b]))

    def sample_segment(self, s):
        g = s['g']; p0, p1 = (Point(g.coords[k]) for k in (0, -1))
        mid = g.interpolate(.5, normalized=True)
        cells = [(rc, g.intersection(cell).length) for rc, cell in self.cover(g)]
        cells = [(rc, length) for rc, length in cells if length > EPS]
        total = sum(length for _, length in cells)
        if not math.isclose(total, g.length, abs_tol=1e-5):
            # Fail loudly for exact grid-face ties or incomplete DEM coverage.
            raise ValueError(f'DEM coverage / ambiguous exact grid face: {s["id"]}')
        zr = float(self.z[self.rc(mid)])
        zline = sum(self.z[rc]*le for rc, le in cells)/total
        zb = float(np.mean([self.bilinear(g.interpolate(f, normalized=True)) for f in (.125,.375,.625,.875)]))
        e0, e1 = (float(self.z[self.rc(p)]) for p in (p0,p1))
        sb = (self.bilinear(p1)-self.bilinear(p0))/g.length
        return dict(dem_cell=self.rc(mid), dem_cells_crossed=len(cells), z_direct_m=zr, z_m=zline,
                    z_bilinear_mean_m=zb, slope_direct=(e1-e0)/g.length, slope_bilinear=sb)


def build(s, v, t, mask, fraction=None):
    inc, adj = defaultdict(list), defaultdict(set)
    for i, seg in enumerate(s):
        for n in (seg['a'], seg['b']):
            inc[n].append(i)
        adj[seg['a']].add(seg['b']); adj[seg['b']].add(seg['a'])
        seg.update(t.sample_segment(seg))
    todo = set(adj)
    groups = []
    while todo:
        stack = [min(todo)]; todo.remove(stack[0]); count = 0
        while stack:
            n = stack.pop(); count += 1
            new = adj[n] & todo
            todo -= new; stack.extend(sorted(new))
        groups.append(count)
    sk = [item['g'].buffer((item['full_width_m']*fraction if fraction is not None else item['effective_width_m'])/2, cap_style='flat') for item in s]
    junctions = {}
    for n in sorted(inc):
        indices = sorted(set(inc[n]))
        if len(indices) >= 3:
            radius = min(max((s[i]['full_width_m']*fraction if fraction is not None else s[i]['effective_width_m'])/2 for i in indices),
                         .22*min(s[i]['g'].length for i in indices))
            j = v[n].buffer(radius).intersection(unary_union([sk[i] for i in indices]))
            junctions[n] = (len(sk), radius)
            sk.append(j)
    used, allocation, by_cell = {}, defaultdict(dict), defaultdict(list)
    for i in range(len(sk)):
        g = sk[i].intersection(mask)
        if g.is_empty:
            continue
        for rc, cell in t.cover(g):
            g0 = g.intersection(cell)
            if g0.area > EPS:
                by_cell[rc].append((g0, i))
    for rc, fragments in by_cell.items():
        # Disjoint overlay atoms: junctions take precedence; if multiple eligible
        # controls claim one atom, they share its area once, in equal fractions.
        atoms = []
        x, y = t.aff*(rc[1], rc[0])
        local = [(set_precision(translate(g, -x, -y), EPS), i) for g,i in fragments]
        for g, i in local:
            new = []
            for atom, members in atoms:
                if not g.intersects(atom):
                    new.append((atom, members))
                    continue
                overlap = g.intersection(atom)
                remainder = atom.difference(g)
                if overlap.area > 1e-12:
                    new.append((overlap, (*members, i)))
                    g = g.difference(atom)
                    if remainder.area > 1e-12:
                        new.append((remainder, members))
                else:
                    new.append((atom, members))
            if g.area > 1e-12:
                new.append((g, (i,)))
            atoms = new
        used[rc] = unary_union([a for a, _ in local])
        for atom, members in atoms:
            credited = [i for i in members if i >= len(s)] or members
            for i in credited:
                allocation[i][rc] = allocation[i].get(rc, 0) + atom.area/len(credited)
    missing = [s[i]['id'] if i < len(s) else next(n for n,(j,_) in junctions.items() if j == i)
               for i in range(len(sk)) if i not in allocation]
    assert not missing, f'Controls without unique area: {missing}'
    assert all(g.area <= 900+EPS for g in used.values())
    mismatch = [(rc, g.area-sum_a) for rc, (g, sum_a) in surface_sums(used, allocation).items()
                if not math.isclose(g.area, sum_a, abs_tol=2e-4)]
    assert not mismatch, f'Intersection area closure failures: {mismatch[:10]}'
    return inc, sorted(groups, reverse=True), junctions, allocation, used


def surface_sums(used, allocation):
    sums = Counter()
    for fragments in allocation.values():
        sums.update(fragments)
    return {rc: (g, sums[rc]) for rc, g in used.items()}


def export(s, v, inc, junctions, allocation, used, t, name):
    geo(name + '_segments', [feature(x['g'], {k: val for k, val in x.items() if k != 'g'} | dict(
        length_m=x['g'].length, storage_m2=sum(allocation[i].values()))) for i, x in enumerate(s)])
    geo(name + '_nodes', [feature(v[n], dict(id=n, degree=len(inc[n]),
        revision_type=('junction' if n in junctions else 'open_end' if len(inc[n]) == 1 else 'connection'),
        z_direct_m=float(t.z[t.rc(v[n])]), z_bilinear_m=t.bilinear(v[n]),
        clip_end=(len(inc[n]) == 1 and not n.startswith('osm:')),
        storage_m2=sum(allocation[junctions[n][0]].values()) if n in junctions else 0)) for n in sorted(inc)])
    with (LOCAL / f'{name}_cell_areas.csv').open('w') as f:
        f.write('control_id,row,col,area_m2\n')
        ids = [x['id'] for x in s]+[n for n in junctions]
        for i, fragments in sorted(allocation.items()):
            for (r,c), a in sorted(fragments.items()):
                f.write(f'{ids[i]},{r},{c},{a:.12g}\n')
        for (r,c), g in sorted(used.items()):
            f.write(f'residual:{r}:{c},{r},{c},{900-g.area:.12g}\n')


def edges_and_owners(s, v, inc, junctions, allocation, t):
    areas = [sum(allocation[i].values()) for i in range(len(allocation))]
    z = [x['z_m'] for x in s]+[float(t.z[t.rc(v[n])]) for n in junctions]
    rc = [x['dem_cell'] for x in s]+[t.rc(v[n]) for n in junctions]
    ids = [x['id'] for x in s]+list(junctions)
    edges = []
    for n in sorted(inc):
        j = sorted(set(inc[n]))
        if n in junctions:
            k, radius = junctions[n]
            edges.extend((i, k, s[i]['effective_width_m']/max(12, .5*s[i]['g'].length), 'road') for i in j)
        elif len(j) == 2:
            a, b = (s[i] for i in j)
            edges.append((*j, min(a['effective_width_m'], b['effective_width_m'])/max(12, .5*(a['g'].length+b['g'].length)), 'road'))
    cell_index = {}
    cell_used = Counter()
    for fragments in allocation.values():
        cell_used.update(fragments)
    for i in range(len(allocation)):
        for cell, area in sorted(allocation[i].items()):
            if cell not in cell_index:
                cell_index[cell] = len(ids)
                r, c = cell
                ids.append(f'residual:{r}:{c}'); z.append(float(t.z[cell])); rc.append(cell)
                areas.append(900-cell_used[cell])
            k = cell_index[cell]
            if areas[k] > EPS:
                edges.append((i, k, area/900, 'exchange'))
    return ids, areas, z, rc, edges


def mpi_stats(t, s, rc, edges, nroad, n, cuts=None):
    rows = t.z.shape[0]
    if cuts is None:
        cuts = np.cumsum([rows//n+(i < rows%n) for i in range(n)])[:-1]
    owners = [int(np.searchsorted(cuts, r, side='right')) for r,_ in rc]
    ys = [t.aff.f+t.aff.e*r for r in cuts]
    return dict(cuts=list(map(int,cuts)), road_controls=[owners[:nroad].count(i) for i in range(n)],
                territorial_rows=list(map(int,np.diff([0,*cuts,rows]))),
                segments_crossing_rows=sum(any(x['g'].bounds[1] < y < x['g'].bounds[3] for y in ys) for x in s),
                cross_edges=dict(Counter(k for a,b,_,k in edges if owners[a] != owners[b])))


def main():
    raw = LOCAL / 'yacuiba.osm'
    source = json.loads((LOCAL/'source.json').read_text())
    assert hashlib.sha256(raw.read_bytes()).hexdigest() == source['sha256']
    osm = ET.parse(raw).getroot()
    points = {int(e.attrib['id']): UTM(float(e.attrib['lon']), float(e.attrib['lat'])) for e in osm.findall('node')}
    mask = transform(UTM, Polygon(S['street_mask_wgs84']))
    assert mask.is_valid and transform(UTM, box(*S['source_bbox_wsen'])).covers(mask)
    t = Terrain()
    ways, other, invalid = scope(osm, points, mask)
    s, v, duplicates = network(ways, points, mask)
    inc, components, jun, allocation, used = build(s, v, t, mask)
    export(s, v, inc, jun, allocation, used, t, 'city')
    geo('street_mask', [feature(mask, dict(official_boundary=False, role='exploratory_street_dynamics'))])
    geo('mapped_highways', [feature(w['geom'], dict(osm=w['id'], tags=w['tags'])) for w in ways])
    crossing, examples = inspect_crossings(ways, mask, points)
    ids, areas, z, rc, edges = edges_and_owners(s, v, inc, jun, allocation, t)
    sum_k = np.zeros(len(ids))
    for a,b,k,kind in edges:
        sum_k[[a,b]] += k*(.5 if kind == 'road' else 2.)
    city_bound = min(a/k for a,k in zip(areas,sum_k) if k>0)
    midpoint_counts = Counter(x['z_direct_m'] for x in s)
    mainr, mainc = S['pilot_center_dem_row_col']
    center = Point(t.aff*(mainc+.5, mainr+.5))
    ref = ROOT / 'results/simulations' / S['pilot_reference_run'] / 'output'
    reference = dict(run=S['pilot_reference_run'], verified=False)
    if (ref/'grid.json').is_file() and (ref/'final.f64').is_file():
        grid = json.loads((ref/'grid.json').read_text())
        assert grid['terrain_sha256'] == hashlib.sha256(t.z.astype('<f4').tobytes()).hexdigest()
        assert grid['affine'] == list(t.aff)[:6] and grid['crs'] == t.crs
        depth = np.fromfile(ref/'final.f64', dtype='<f8').reshape(t.z.shape)
        reference.update(verified=True, depth_at_center_m=float(depth[mainr,mainc]))
    pilot_area = center.buffer(S['pilot_radius_m']).intersection(mask)
    assert not pilot_area.is_empty
    ps, pv, _ = network(ways, points, pilot_area)
    pi, pc, pj, pa, pu = build(ps, pv, t, pilot_area)
    export(ps, pv, pi, pj, pa, pu, t, 'pilot')
    geo('pilot_extent', [feature(pilot_area, dict(role='pilot')), feature(center, dict(role='prior_territorial_candidate', row=mainr, col=mainc))])
    # Use a distinct discretization for the pilot; boundary is closed, not a free exit.
    pilot_stats = {}
    for label, fraction in [('base', S['effective_width_fraction']), ('narrow', .5), ('wide', .9)]:
        for p in ps:
            p['effective_width_m'] = p['full_width_m']*fraction
        ii, cc, jj, aa, uu = (pi, pc, pj, pa, pu) if label == 'base' else build(ps, pv, t, pilot_area)
        names, a, zz, rows, ee = edges_and_owners(ps, pv, ii, jj, aa, t)
        # Keep rainfall extent fixed across widths: the union is prepared below.
        pilot_stats[label] = (names, a, zz, rows, ee)
    # Include full cells touched by the window in every width scenario.
    rain_cells = sorted(cell for cell, g in t.cover(pilot_area) if g.intersection(pilot_area).area > EPS)
    for label, (names, a, zz, rows, ee) in pilot_stats.items():
        with (LOCAL / f'pilot_{label}.txt').open('w') as f:
            missing = sorted(set(rain_cells)-{cell for ident, cell in zip(names, rows) if ident.startswith('residual:')})
            f.write(f'{len(names)+len(missing)} {len(ee)}\n')
            for i, (ident, area, height) in enumerate(zip(names, a, zz)):
                f.write(f'{ident} {area:.16g} {height:.16g} {int(i < len(ps))}\n')
            for r,c in missing:
                f.write(f'residual:{r}:{c} 900 {t.z[r,c]:.16g} 0\n')
            for i,j,k,typ in ee:
                f.write(f'{i} {j} {k:.16g} {typ}\n')
    mapped = Counter(w['tags']['highway'] for w in ways)
    attr = {k: sum(bool(w['tags'].get(k)) for w in ways) for k in
            ('name','width','lanes','surface','bridge','tunnel','layer','level','oneway','junction','est_width')}
    data = dict(source=source, dem=dict(path=str(DEM.relative_to(ROOT)), sha256=hashlib.sha256(DEM.read_bytes()).hexdigest(),
                 crs=t.crs, shape=t.z.shape, affine=list(t.aff)[:6]), mask_km2=mask.area/1e6,
                ways=len(ways), length_km=sum(w['length'] for w in ways)/1e3, classes=dict(mapped),
                tag_counts=attr, tag_percent={k:100*n/len(ways) for k,n in attr.items()},
                explicit_valid_width_all=sum(width(w['tags'])[1]=='osm_width' for w in ways if base_class(w['tags']) in CLASSES),
                ambient={k:other.get(k,{}) for k in ('building','block_explicit','park','square','green','open','waterway','canal_or_ditch','water_area')},
                invalid=dict(invalid), non_simple_ways=sum(not w['line'].is_simple for w in ways),
                positive_bridge=sum(special(w['tags'],'bridge') for w in ways), positive_tunnel=sum(special(w['tags'],'tunnel') for w in ways),
                excluded_grade_or_level=sum(suspended(w['tags']) for w in ways), duplicates=duplicates,
                crossings=crossing, crossing_examples=examples,
                network=dict(ways=len({x['osm'] for x in s}), length_km=sum(x['g'].length for x in s)/1e3,
                   segments=len(s), nodes=len(v), junctions=len(jun), endpoints=sum(len(j)==1 for j in inc.values()),
                   clip_endpoints=sum(len(j)==1 and not n.startswith('osm:') for n,j in inc.items()),
                   simple_connections=sum(len(j)==2 for j in inc.values()),
                   components=len(components), component_sizes_nodes=components,
                   short_segments=sum(x['g'].length<S['min_target_length_m'] for x in s), length_stats_m=stats([x['g'].length for x in s]),
                   width_source_segments=dict(Counter(x['width_source'] for x in s)),
                   width_source_ways=dict(Counter(dict((x['osm'],x['width_source']) for x in s).values())),
                   storage_area_m2=sum(g.area for g in used.values()), rectangular_sum_area_m2=sum(x['g'].length*x['effective_width_m'] for x in s),
                   storage_stats_m2=stats(areas[:len(allocation)]), cells=len(used), edges=dict(Counter(k for *_,k in edges)),
                    experimental_dt_bound_s=float(city_bound),
                    track_length_km=sum(x['g'].length for x in s if x['tags']['highway']=='track')/1e3,
                    mpi={str(n):mpi_stats(t,s,rc,edges,len(allocation),n) for n in (3,6)} |
                        {'3_custom':mpi_stats(t,s,rc,edges,len(allocation),3,[570,665])}),
                elevation=dict(multi_cell=sum(x['dem_cells_crossed']>1 for x in s),
                    unique_direct=len(midpoint_counts), repeated_direct=sum(n for n in midpoint_counts.values() if n>1),
                    unique_length_weighted=len({round(x['z_m'],6) for x in s}),
                    repeated_length_weighted=sum(n for n in Counter(round(x['z_m'],6) for x in s).values() if n>1),
                    base_stats_m=stats([x['z_m'] for x in s]),
                    direct_zero=sum(x['slope_direct']==0 for x in s), bilinear_near_zero=sum(abs(x['slope_bilinear'])<1e-6 for x in s),
                    direct_abs_slope=stats([abs(x['slope_direct']) for x in s]), bilinear_abs_slope=stats([abs(x['slope_bilinear']) for x in s]),
                    direct_gt_10pct=sum(abs(x['slope_direct'])>.1 for x in s), bilinear_gt_10pct=sum(abs(x['slope_bilinear'])>.1 for x in s),
                    slope_opposite_sign=sum(x['slope_direct']*x['slope_bilinear']<0 for x in s),
                    abs_difference_line_vs_direct_m=stats([abs(x['z_m']-x['z_direct_m']) for x in s]),
                    abs_difference_line_vs_bilinear_m=stats([abs(x['z_m']-x['z_bilinear_mean_m']) for x in s])),
                pilot=dict(segments=len(ps), nodes=len(pv), junctions=len(pj), components=len(pc),
                           length_m=sum(x['g'].length for x in ps), cells=len(rain_cells),
                           elevation_m=stats([x['z_m'] for x in ps]), extent_m2=pilot_area.area,
                           center_wgs84=WGS(center.x,center.y), territorial_reference=reference,
                           nearest_road_center_m=min(x['g'].distance(center) for x in ps)))
    write('metrics.json', data)
    print(f'{len(ways)} ways; {len(s)} segments; {len(ps)} pilot segments; metrics.json')


if __name__ == '__main__':
    main()
