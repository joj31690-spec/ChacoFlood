#!/usr/bin/env python3
"""Install offline urban network bundles; no download, no runtime Shapely dependency."""
import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'validation/urban_runoff'))
import analyze as a
from shapely.affinity import translate
from shapely.geometry import LineString, Polygon
from shapely.strtree import STRtree


def dump(path, data):
    path.write_text(json.dumps(data, allow_nan=False, ensure_ascii=False, separators=(',', ':'))+'\n')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(out, pilot=False):
    t = a.Terrain()
    source = json.loads((a.LOCAL/'source.json').read_text())
    assert digest(a.LOCAL/'yacuiba.osm') == source['sha256']
    metrics = json.loads((a.LOCAL/'metrics.json').read_text())
    assert digest(a.DEM) == metrics['dem']['sha256']
    mask = a.transform(a.UTM, Polygon(a.S['street_mask_wgs84']))
    tree = a.ET.parse(a.LOCAL/'yacuiba.osm').getroot()
    points = {int(e.attrib['id']): a.UTM(float(e.attrib['lon']),float(e.attrib['lat'])) for e in tree.findall('node')}
    ways, _, _ = a.scope(tree, points, mask)
    if pilot:
        r,c = a.S['pilot_center_dem_row_col']
        mask = mask.intersection(a.Point(t.aff*(c+.5,r+.5)).buffer(a.S['pilot_radius_m']))
    s,v,_ = a.network(ways, points, mask)
    assert len(s) == (metrics['pilot']['segments'] if pilot else metrics['network']['segments'])
    buildings = []
    for w in tree.findall('way'):
        if not a.special(a.tags(w),'building'):
            continue
        p = [points.get(int(n.attrib['ref'])) for n in w.findall('nd')]
        if len(p)>=4 and p[0]==p[-1] and None not in p:
            g = Polygon(p)
            if g.is_valid and g.intersects(mask):
                buildings.append(g.intersection(mask))
    btree = STRtree(buildings)
    rows,cols = t.z.shape
    variants={}
    for suffix, fraction in [('50',.5),('70',.7),('90',.9)]:
        for item in s:
            item['effective_width_m'] = fraction*item['full_width_m']
        inc, groups, jun, allocation, used = a.build(s,v,t,mask)
        ids, areas, z, rc, edges = a.edges_and_owners(s,v,inc,jun,allocation,t)
        n = len(allocation)
        assert n == len(s)+len(jun)
        gid = lambda cell: cell[0]*cols+cell[1]
        footprint = {cell:translate(g, *t.aff*(cell[1],cell[0])).buffer(2e-6) for cell,g in used.items()}
        # (Face openness) measured on the raster face after subtracting road
        # footprints and known building polygons. Faces unaffected by either
        # remain exactly territorial. No topology inferred from nearby lines.
        faces, blocked = {}, set()
        touched = set(used)
        for g in buildings:
            touched.update(cell for cell,b in t.cover(g) if b.intersects(g))
        for r,c in sorted(touched):
            cell = (r,c)
            if len(btree.query(t.cell(r,c), predicate='intersects')):
                blocked.add(cell)   # conservative exchange scenario, omits unknown barrier routing
            x,y = t.aff*(c,r)
            pairs = (((r-1,c),[(x,y),(x+30,y)]),((r,c+1),[(x+30,y),(x+30,y-30)]),
                     ((r+1,c),[(x,y-30),(x+30,y-30)]),((r,c-1),[(x,y),(x,y-30)]))
            for other,coords in pairs:
                if not (0<=other[0]<rows and 0<=other[1]<cols):
                    continue
                face = LineString(coords)
                key = tuple(sorted((gid(cell),gid(other))))
                if key in faces:
                    continue
                for g in (footprint.get(cell),footprint.get(other)):
                    if g is not None:
                        face = face.difference(g)
                if not face.is_empty:
                    for i in btree.query(face,predicate='intersects'):
                        face = face.difference(buildings[i])
                f = min(1.,max(0.,face.length/30))
                if f < 1.-1e-8:
                    faces[key]=f
        street_edges = [(i,j,k) for i,j,k,kind in edges if kind=='road']
        contacts = [(i,gid(cell),area,int(cell in blocked)) for i,fragments in sorted(allocation.items())
                    for cell,area in sorted(fragments.items())]
        for kind, pairs in (
            ('road link', (tuple(sorted((i,j))) for i,j,_ in street_edges)),
            ('road contact', ((i,c) for i,c,_,_ in contacts)),
        ):
            seen = set()
            for pair in pairs:
                if pair in seen:
                    raise ValueError(f'duplicate urban {kind} {pair}')
                seen.add(pair)
        entries = [len(s),n,len(street_edges),len(contacts),len(faces),rows,cols]
        variants[suffix]=dict(segments=len(s),controls=n,links=len(street_edges),contacts=len(contacts),
                              restricted_contacts=sum(e[-1] for e in contacts),modified_faces=len(faces),road_area_m2=sum(areas[:n]))
        out.mkdir(parents=True,exist_ok=True)
        with (out/f'network-{suffix}.txt').open('w') as f:
            f.write('CHACO-URBAN-1 '+' '.join(map(str,entries))+'\n')
            for i in range(n):
                b = s[i]['z_bilinear_mean_m'] if i<len(s) else t.bilinear(v[ids[i]])
                f.write(f'{gid(rc[i])} {z[i]:.17g} {b:.17g} {s[i]["g"].length if i<len(s) else 0:.17g}\n')
            for i,j,k in street_edges:
                f.write(f'{i} {j} {k:.17g}\n')
            for i,c,area,closed in contacts:
                f.write(f'{i} {c} {area:.17g} {closed}\n')
            for (i,j),factor in sorted(faces.items()):
                f.write(f'{i} {j} {factor:.17g}\n')
        geo = []
        if suffix=='50':
            exposure=[[(gid(cell),length) for cell,b in t.cover(item['g']) if (length:=item['g'].intersection(b).length)>a.EPS]
                      for item in s]
        for i,item in enumerate(s):
            p = {k:val for k,val in item.items() if k!='g'}
            geo.append(a.feature(item['g'],p|dict(index=i,area_m2=areas[i],length_m=item['g'].length,
                       slope_uncertain=item['slope_direct']*item['slope_bilinear']<0)))
        for i in range(len(s),n):
            node=ids[i]
            geo.append(a.feature(v[node],dict(id=node,index=i,degree=len(inc[node]),area_m2=areas[i],z_m=z[i])))
        for node in sorted(inc):
            if node not in jun and len(inc[node])==1:
                geo.append(a.feature(v[node],dict(id=node,open_end=True,clip_end=not node.startswith('osm:'))))
        if not pilot:
            eligible={x['osm'] for x in s}
            for w in ways:
                if w['id'] not in eligible:
                    reason=('nivel o cobertura' if a.suspended(w['tags']) else 'geometría no simple' if not w['line'].is_simple else 'clase o área no incluida')
                    geo.append(a.feature(w['geom'],dict(osm=w['id'],tags=w['tags'],excluded=reason)))
        geo.append(a.feature(mask,dict(mask=True)))
        dump(out/f'geometry-{suffix}.geojson',dict(type='FeatureCollection',attribution=a.ATTR,features=geo,
             links=[(i,j) for i,j,_ in street_edges],exposure=exposure))
        if suffix=='70' and not pilot:
            assert n == 6002 and len(street_edges)==6813 and len(contacts)==17304
            assert abs(sum(areas[:n])-metrics['network']['storage_area_m2'])<.01
    dump(out/'manifest.json',dict(version=1,pilot=pilot,source=source,dem=metrics['dem'],
        terrain_sha256=hashlib.sha256(t.z.astype('<f4').tobytes()).hexdigest(),
        settings=a.S,variants=variants,
        files={p.name:digest(p) for p in sorted(out.iterdir()) if p.suffix in ('.txt','.geojson')}))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=ROOT/'data/urban/generated')
    parser.add_argument('--pilot',action='store_true')
    args=parser.parse_args()
    prepare(args.out,args.pilot)
