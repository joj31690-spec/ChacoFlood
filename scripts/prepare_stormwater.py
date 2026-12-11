#!/usr/bin/env python3
"""Build the local planning catalogue from the frozen validation inputs. Offline."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import numpy as np
from rasterio import Affine
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import nearest_points, transform
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'validation/stormwater_drainage'))
import spatial as s


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    manifest = s.load(s.URBAN/'manifest.json')
    assert digest(s.OSM) == manifest['source']['sha256']
    paths = {name:s.HERE/f'{name}.geojson' for name in ('waterways','connections','frontier_osm','frontier_ign_local')}
    geo = s.URBAN/'geometry-70.geojson'
    assert digest(geo) == manifest['files'][geo.name]
    roads = [f for f in s.load(geo)['features'] if 'a' in f['properties']]
    metric = lambda g: transform(s.FWD.transform, g)
    street = [metric(shape(f['geometry'])) for f in roads]
    border = []
    for f in s.load(paths['frontier_osm'])['features']:
        coords = f['geometry']['coordinates']
        assert not border or border[-1] == coords[0]
        border.extend(coords[1:] if border else coords)
    _,_,_,north_lat = s.BOX
    north = metric(Polygon([*border,(border[-1][0],north_lat+.01),(border[0][0],north_lat+.01)]))
    coverage = metric(Polygon([(s.BOX[i],s.BOX[j]) for i,j in ((0,1),(2,1),(2,3),(0,3))]))
    osm_line = metric(LineString(border))
    ign = [metric(shape(f['geometry'])) for f in s.load(paths['frontier_ign_local'])['features']]

    def clearance(g):
        if not coverage.covers(g) or not north.covers(g):
            return 0
        # Round down to millimetres. Store only scalar distances, not IGN geometry.
        return int(1000*min(osm_line.distance(g),*(line.distance(g) for line in ign)))/1000

    clear = {f['properties']['id']:clearance(g) for f,g in zip(roads,street)}
    nodes, adj = {}, defaultdict(set)
    for f,g in zip(roads,street):
        p = f['properties']; a,b = p['a'],p['b']
        nodes[a],nodes[b] = Point(g.coords[0]),Point(g.coords[-1])
        if clear[p['id']] >= 60:
            adj[a].add(b); adj[b].add(a)
    anchors = {a:nodes[a] for a in sorted(adj) if len(adj[a]) == 1 or len(adj[a]) >= 3}
    anchor_ids = list(anchors)
    anchor_tree = STRtree(list(anchors.values()))
    xml = ET.parse(s.OSM).getroot()
    xy = {e.get('id'):(float(e.get('lon')),float(e.get('lat'))) for e in xml.findall('node')}
    ways = {f'way/{e.get("id")}':([n.get('ref') for n in e.findall('nd')],
                                  {t.get('k'):t.get('v') for t in e.findall('tag')}) for e in xml.findall('way')}
    obstacles, obstacle_ids = [], []
    for key,(refs,tags) in ways.items():
        if len(refs)<2 or not all(x in xy for x in refs):
            continue
        building = len(refs)>=4 and refs[0]==refs[-1] and tags.get('building') not in (None,'no')
        if building or (tags.get('railway') not in (None,'abandoned','disused') or tags.get('barrier') in ('wall','retaining_wall','fence')):
            g = metric((Polygon if building else LineString)([xy[x] for x in refs]))
            if not g.is_valid and building:
                g = g.buffer(0)
            obstacles.append(g); obstacle_ids.append(key)
    obstacle_tree, road_tree = STRtree(obstacles), STRtree(street)
    out = ROOT/'results/simulations'/s.RUN/'output'
    grid = s.load(out/'grid.json'); affine = Affine(*grid['affine']); inv = ~affine
    dims = grid['rows'],grid['cols']
    assert digest(out/'terrain.f32') == manifest['terrain_sha256']
    dem = np.memmap(out/'terrain.f32', dtype='<f4',mode='r',shape=dims)
    area = np.memmap(out/'residual-area.f64', dtype='<f8',mode='r',shape=dims)
    hydro = s.load(paths['waterways'])
    representatives = {f['properties']['receptor']:f['properties']['street_node']
                       for f in s.load(paths['connections'])['features'] if f['geometry']['type']=='Point'}
    by_node, by_relation = defaultdict(set), defaultdict(set)
    for f in hydro['features']:
        for n in ways[f['id']][0]: by_node[n].add(f['id'])
        for r in f['properties']['relations']: by_relation[r].add(f['id'])
    trans = {f['id'] for f in hydro['features'] if f['properties']['osm_side'] != 'north'}
    neighbours = {f['id']:set().union(*(by_node[n] for n in ways[f['id']][0]),
                                    *(by_relation[r] for r in f['properties']['relations'])) for f in hydro['features']}
    stack = list(trans)
    while stack:
        k = stack.pop()
        for j in neighbours[k]-trans:
            trans.add(j); stack.append(j)

    items = []
    for f in hydro['features']:
        key,p = f['id'],f['properties']
        lines = metric(shape(f['geometry']))
        if p['culvert']:
            continue  # retained in hydro inventory, not a point of discharge
        # Match the reference screen: use complete hydro pieces north of the margin.
        pieces = [LineString([a,b]) for line in lines.geoms for a,b in zip(line.coords,list(line.coords)[1:])]
        best = {}
        for seg in pieces:
            if clearance(seg) < 60: continue
            for i in anchor_tree.query(seg.buffer(60)):
                node = anchor_ids[i]; a = anchors[node]; b = nearest_points(a,seg)[1]; d = a.distance(b)
                if 0 < d <= 60 and (node not in best or d < best[node][0]):
                    best[node] = (d,b)
        for node,(d,b) in sorted(best.items()):
            a = anchors[node]; conn = LineString([a,b]); pad = clearance(conn)
            x,y = inv*(b.x,b.y); r,c = int(np.floor(y)),int(np.floor(x))
            if pad<60 or not (0<=r<dims[0] and 0<=c<dims[1]) or not np.isfinite(dem[r,c]) or area[r,c]<=0:
                continue
            warnings = ['Cota de solera, tirante, capacidad y derechos de paso desconocidos.',
                        'El inventario de obstáculos es incompleto. Puede haber retorno a calles y efectos aguas abajo.']
            veto = [obstacle_ids[i] for i in obstacle_tree.query(conn,predicate='intersects')]
            for i in road_tree.query(conn,predicate='intersects'):
                props = roads[i]['properties']; hit = street[i].intersection(conn)
                at_anchor = node in (props['a'],props['b']) and hit.geom_type=='Point' and hit.distance(a)<1e-5
                tags = props['tags']
                grade = tags.get('bridge','no')!='no' or tags.get('tunnel','no')!='no' or tags.get('layer','0')!='0'
                if not at_anchor or grade: veto.append(props['id'])
            if clearance(Point(affine*(c+.5,r+.5))) < 60:
                veto.append('centro de celda residual en zona excluida')
            conditions = []
            if key in trans: conditions.append('Conectado por nodos o relaciones OSM a un tramo transfronterizo o al sur.')
            if p['intermittent']=='yes': conditions.append('Tramo intermitente según OSM.')
            refs = ways[key][0]
            # The end of the OSM way can be another mapped reach. Without one,
            # require review unless there is mapped continuation in this reach.
            end_distance = b.distance(Point(s.FWD.transform(*xy[refs[-1]])))
            if end_distance < 30 and len(by_node[refs[-1]])==1:
                conditions.append('Continuidad cartográfica no confirmada cerca del extremo del tramo.')
            if veto: warnings.append('Veto cartográfico: '+', '.join(sorted(set(veto))))
            items.append(dict(id=f'{key}@{node}',way=key,name=p['name'],classification=p['type'],
                              node=node, connector=[list(s.INV.transform(q.x,q.y)) for q in (a,b)],
                              distance_m=d, clearance_m=min(pad,clearance(Point(affine*(c+.5,r+.5)))),
                              cell=r*dims[1]+c, area_m2=float(area[r,c]), elevation_m=float(dem[r,c]),
                              representative=representatives.get(key)==node, warnings=warnings+conditions,
                              status='excluded' if veto else 'review' if conditions else 'available'))
    output = ROOT/'config/stormwater-yacuiba-v1.json'
    # The inventory carries OSM tags and geometry. Do not include the restricted IGN geometry.
    payload = dict(version='YACUIBA-STORMWATER-1',source=manifest['source'],license='ODbL 1.0',
                   reproduction='scripts/prepare_stormwater.py',comparison='IGN WFS parcela FA004, entidad 40624, 2026-12-11 UTC',
                   hashes={k:digest(v) for k,v in paths.items()},terrain=manifest['terrain_sha256'],
                   geometry=[manifest['files'][f'geometry-{i}.geojson'] for i in (50,70,90)],
                   network=[manifest['files'][f'network-{i}.txt'] for i in (50,70,90)],
                   grid={k:grid[k] for k in ('rows','cols','affine','crs')},
                   bbox=s.BOX,edge_clearance=clear,hydro=hydro,receivers=items)
    output.write_text(json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n')
    print('Aristas a 60 m:',sum(v>=60 for v in clear.values()),'excluidas:',sum(v<60 for v in clear.values()))
    print('Conectores:',len(items),dict(Counter(x['status'] for x in items)),
          'representativos:',dict(Counter(x['status'] for x in items if x['representative'])))


if __name__ == '__main__':
    main()
