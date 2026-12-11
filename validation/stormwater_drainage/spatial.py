"""Bounded diagnostic of local OSM, existing rasters and IGN WFS. No solver."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen
import xml.etree.ElementTree as ET

import numpy as np
from pyproj import Transformer
import rasterio
from rasterio.features import geometry_mask
from PIL import Image, ImageDraw


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OSM = ROOT/'validation/urban_runoff/local/yacuiba.osm'
URBAN = ROOT/'data/urban/generated'
RUN = '0021a7288628486ca860fabb8d9da286'
WFS = ('https://wms.ign.gob.ar/geoserver/ows?service=WFS&version=2.0.0&request=GetFeature'
       '&typeNames=ign:linea_de_limite_FA004&count=2&outputFormat=application/json&srsName=EPSG:4326'
       '&bbox=-63.72,-22.06,-63.64,-21.97,urn:ogc:def:crs:OGC:1.3:CRS84')
BOX = [-63.72,-22.06,-63.64,-21.97]
DIRS = [(0,0),(0,1),(1,1),(1,0),(1,-1),(0,-1),(-1,-1),(-1,0),(-1,1)]
PAD = 60  # exploratory exclusion, not a legal margin
DIST = 60  # exploratory proximity, not a design limit
FWD = Transformer.from_crs(4326,32720,always_xy=True)
INV = Transformer.from_crs(32720,4326,always_xy=True)


def load(path):
    return json.loads(path.read_text())


def write(name, obj):
    (HERE/name).write_text(json.dumps(obj, ensure_ascii=False, separators=(',',':'), allow_nan=False)+'\n')


def feature(id_, typ, coords, p):
    return dict(type='Feature',id=id_,geometry=dict(type=typ,coordinates=coords),properties=p)


def fc(name, features, **props):
    write(name, dict(type='FeatureCollection',features=features,**props))


def proj(points, tr=FWD):
    p = np.array(points)
    return np.column_stack(tr.transform(p[:,0],p[:,1]))


def segments(line):
    return np.stack((line[:-1],line[1:]),axis=1)


def cross(a,b):
    return a[...,0]*b[...,1]-a[...,1]*b[...,0]


def project(p,segs):
    a,b = segs[:,0],segs[:,1]
    v = b-a
    t = np.clip(np.sum((p-a)*v,axis=-1)/np.maximum(1e-20,np.sum(v*v,axis=-1)),0,1)
    q = a+v*t[...,None]
    return np.sum((p-q)**2,axis=-1),q


def nearest(piece, segs):
    a,b = piece
    c,d = segs[:,0],segs[:,1]
    u,v = b-a,d-c
    den = cross(u,v)
    nonparallel = abs(den)>1e-12
    safe = np.where(nonparallel,den,1)
    t,s = cross(c-a,v)/safe,cross(c-a,u)/safe
    hits = np.flatnonzero(nonparallel & (0<=t) & (t<=1) & (0<=s) & (s<=1))
    if len(hits):
        i = hits[0]; p = a+t[i]*u
        return 0.,p,p,int(i)
    options = []
    for x in (a,b):
        dist,q = project(x,segs); i = int(dist.argmin()); options.append((dist[i],x,q[i],i))
    for x in (c,d):
        dist,q = project(x,np.array([piece])); i = int(dist.argmin()); options.append((dist[i],q[i],x[i],i))
    val,p,q,i = min(options,key=lambda result: result[0])
    return float(val**.5),p,q,i


def inside(p, ring):
    a,b = ring[:-1],ring[1:]
    x,y = p
    dy = b[:,1]-a[:,1]
    return bool(np.count_nonzero(((a[:,1]>y)!=(b[:,1]>y)) &
                       (x<a[:,0]+(y-a[:,1])*(b[:,0]-a[:,0])/np.where(dy==0,1,dy)))%2)


def partition(line, ring):
    """Split a polyline into intervals on either side of ring (boundary excluded)."""
    c,d = ring[:-1],ring[1:]; v=d-c
    for a,b in segments(line):
        u=b-a; den=cross(u,v); nz=abs(den)>1e-12
        t=cross(c-a,v)/np.where(nz,den,1); s=cross(c-a,u)/np.where(nz,den,1)
        knots=np.unique(np.r_[0.,t[nz & (0<t) & (t<1) & (0<=s) & (s<=1)],1.])
        for i,j in zip(knots[:-1],knots[1:]):
            p,q=a+i*u,a+j*u
            yield inside((p+q)/2,ring),np.array([p,q])


def collect(pieces):
    out=[]
    for p,q in pieces:
        if out and np.linalg.norm(out[-1][-1]-p)<1e-10:
            out[-1].append(q)
        else:
            out.append([p,q])
    return [np.array(line) for line in out]


def length(pieces):
    return round(sum(float(np.linalg.norm(q-p)) for p,q in pieces),1)


def components(edges):
    adj = defaultdict(set)
    for a,b in edges:
        adj[a].add(b); adj[b].add(a)
    comp, sizes = {},[]
    for a in adj:
        if a in comp:
            continue
        stack = [a]; comp[a]=len(sizes); size=0
        while stack:
            p=stack.pop(); size+=1
            for q in adj[p]:
                if q not in comp:
                    comp[q]=comp[a]; stack.append(q)
        sizes.append(size)
    return adj,comp,sizes


def main(refresh):
    meta=load(URBAN/'manifest.json'); osm=meta['source']
    assert osm['sha256']==hashlib.sha256(OSM.read_bytes()).hexdigest()
    elements=ET.parse(OSM).getroot()
    nodes={e.get('id'):[float(e.get('lon')),float(e.get('lat'))] for e in elements.findall('node')}
    ways={e.get('id'):({t.get('k'):t.get('v') for t in e.findall('tag')},[n.get('ref') for n in e.findall('nd')],e.attrib)
          for e in elements.findall('way')}
    relations=defaultdict(list)
    for e in elements.findall('relation'):
        if e.find("tag[@k='type'][@v='waterway']") is not None:
            for n in e.findall("member[@type='way']"):
                relations[n.get('ref')].append(e.get('id'))
    w,s,e,n=BOX
    box=np.array([[w,s],[e,s],[e,n],[w,n],[w,s]])
    border_ids=['799227836','799227839','799227837','799227838','799227792','799227840']
    border=[]; border_f=[]
    for id_ in border_ids:
        tags,refs,attrs=ways[id_]; coords=[nodes[x] for x in refs]
        assert not border or border[-1]==coords[0]
        border.extend(coords if not border else coords[1:])
        border_f.append(feature('way/'+id_,'LineString',coords,dict(tags=tags,osm=attrs)))
    assert border[0][0]<w and border[-1][0]>e
    fc('frontier_osm.geojson',border_f,source=osm)
    border=np.array(border)
    north=proj([*border,[border[-1,0],n+.01],[border[0,0],n+.01],border[0]])
    border_seg=segments(proj(border))
    mask=proj(meta['settings']['street_mask_wgs84'])

    if refresh:
        with urlopen(WFS, timeout=35) as response:
            source=json.load(response)
        official=[]
        for f in source['features']:
            g=f['geometry']; lines=g['coordinates'] if g['type']=='MultiLineString' else [g['coordinates']]
            local=[l.tolist() for line in lines for l in collect(p for ok,p in partition(np.array(line),box) if ok)]
            if local:
                official.append(feature(f['id'],'MultiLineString',local,f['properties']))
        assert official
        fc('frontier_ign_local.geojson',official,source=WFS,source_crs='EPSG:4326',
           extracted_utc=datetime.now(timezone.utc).isoformat(),
           license_note='IGN Argentina; condiciones de reutilización no verificadas para esta capa WFS; recorte para contraste técnico.')
    ign_f=load(HERE/'frontier_ign_local.geojson')['features']
    ign_seg=np.concatenate([segments(proj(line)) for f in ign_f for line in f['geometry']['coordinates']])
    compare=[]
    for ok,piece in partition(border,box):
        if ok:
            steps=max(1,int(np.ceil(np.linalg.norm(piece[1]-piece[0])*112000/20)))
            for p in proj(np.linspace(piece[0],piece[1],steps,endpoint=False)):
                compare.append(float(project(p,ign_seg)[0].min()**.5))

    def permitted(piece):
        return (inside(piece[0],north) and all(inside(p,north) for p in piece)
                and nearest(piece,border_seg)[0]>=PAD and nearest(piece,ign_seg)[0]>=PAD)

    geo=load(URBAN/'geometry-70.geojson')
    streets=[f for f in geo['features'] if 'a' in f['properties'] and 'b' in f['properties']]
    edges=[(f['properties']['a'],f['properties']['b']) for f in streets]
    full,_,sizes=components(edges)
    roads=[proj(f['geometry']['coordinates']) for f in streets]
    indices=[i for i,line in enumerate(roads) if all(permitted(p) for p in segments(line))]
    edges_ok=[edges[i] for i in indices]
    adj,comp,sizes_ok=components(edges_ok)
    edges_segs=np.concatenate([segments(line) for line in roads]); seg_ids=np.repeat(np.arange(len(roads)),[len(line)-1 for line in roads])
    points={key:value for (a,b),line in zip(edges,roads) for key,value in ((a,line[0]),(b,line[-1]))}
    anchor_ids=[key for key,row in adj.items() if len(row)==1 or len(row)>=3]
    anchors=np.array([points[key] for key in anchor_ids]); accepted=set(indices)
    polygons = []
    for id_,(tags,refs,_) in ways.items():
        if len(refs)<4 or refs[0]!=refs[-1] or not all(x in nodes for x in refs):
            continue
        kind = ('building' if tags.get('building') not in (None,'no') else
                'mapped_park_or_square' if tags.get('leisure')=='park' or tags.get('place')=='square' else None)
        if kind:
            ring=proj([nodes[x] for x in refs]); polygons.append((kind,id_,ring,ring.min(axis=0),ring.max(axis=0)))

    def mapped_overlap(conn):
        left,right=conn.min(axis=0),conn.max(axis=0)
        hits=defaultdict(list)
        for kind,id_,ring,lo,hi in polygons:
            if np.all(lo<=right) and np.all(hi>=left) and any(ok for ok,_ in partition(conn,ring)):
                hits[kind].append('way/'+id_)
        return dict(hits)

    dem=ROOT/'data/processed'; out=ROOT/'results/simulations'/RUN/'output'
    fields={}
    with rasterio.open(dem/'elevation.tif') as ds:
        shape=ds.shape; trans=ds.transform; crs=ds.crs
        fields['elevation_m']=ds.read(1,masked=True).filled(np.nan)
    for key,file in [('slope_deg','slope'),('acc_cells','contributing_cells'),('d8','d8')]:
        with rasterio.open(dem/(file+'.tif')) as ds:
            assert (ds.shape,ds.transform,ds.crs)==(shape,trans,crs)
            fields[key]=ds.read(1,masked=True).astype('f8').filled(np.nan)
    field=np.memmap(out/'terrain.f32',mode='r',dtype='<f4',shape=shape)
    assert np.array_equal(field,fields['elevation_m'],equal_nan=True)
    for name in ('peak','duration'):
        fields['urban_residual_'+name]=np.memmap(out/(name+'.f32'),mode='r',dtype='<f4',shape=shape)
    area=np.memmap(out/'residual-area.f64',mode='r',dtype='<f8',shape=shape)
    aoi_cfg=load(ROOT/'config/domain.json')['aoi_wgs84']; x,y,X,Y=aoi_cfg
    aoi=proj([[x,y],[X,y],[X,Y],[x,Y],[x,y]])
    aoi_mask=geometry_mask([dict(type='Polygon',coordinates=[aoi.tolist()])],shape,trans,invert=True)
    urban_mask=geometry_mask([dict(type='Polygon',coordinates=[mask.tolist()])],shape,trans,invert=True)

    def sample(p):
        c,r=(int(np.floor(v)) for v in (~trans)*tuple(p))
        if not (0<=r<shape[0] and 0<=c<shape[1]) or not np.isfinite(fields['elevation_m'][r,c]):
            return {}
        vals={k:round(float(a[r,c]),4) if np.isfinite(a[r,c]) else None for k,a in fields.items()}
        vals.update(cell=r*shape[1]+c,residual_area_m2=round(float(area[r,c]),3),d8_reaches_street_mask=False,
                    d8_enters_or_reenters_street_mask=False,d8_reaches_aoi=False)
        i,j=r,c
        outside_streets=not bool(urban_mask[i,j])
        for step in range(200):
            d=int(fields['d8'][i,j]) if np.isfinite(fields['d8'][i,j]) else 0
            if not d:
                break
            di,dj=DIRS[d]; i+=di; j+=dj
            if not (0<=i<shape[0] and 0<=j<shape[1]):
                break
            vals['d8_reaches_street_mask'] |= bool(urban_mask[i,j]); vals['d8_reaches_aoi'] |= bool(aoi_mask[i,j])
            vals['d8_enters_or_reenters_street_mask'] |= outside_streets and bool(urban_mask[i,j])
            outside_streets |= not bool(urban_mask[i,j])
        return vals

    hydro=[]; links=[]; rows=[]; comp_access=set(); missing=[]
    for id_,(tags,refs,attrs) in ways.items():
        if tags.get('waterway') not in {'river','stream','drain','canal','ditch','tidal_channel'}:
            continue
        if not all(x in nodes for x in refs):
            missing.append(id_); continue
        coords=[nodes[x] for x in refs]
        lines=[proj(l) for l in collect(p for ok,p in partition(np.array(coords),box) if ok)]
        pieces=np.concatenate([segments(line) for line in lines]) if lines else []
        if not len(pieces):
            continue
        min_dist,p,q,k=min((nearest(piece,edges_segs) for piece in pieces), key=lambda h:h[0])
        z=sample(p); river_id='way/'+id_; near=0
        country=set(); permitted_pieces=[]
        for line in lines:
            for ok,piece in partition(line,north):
                country.add(ok)
                if ok and permitted(piece):
                    permitted_pieces.append(piece)
        # Fixed sample grid of anchor snaps, not all possible connections.
        potential=[]; culvert=tags.get('tunnel')=='culvert'
        if permitted_pieces and not culvert:
            best=np.full(len(anchors),np.inf); snaps=np.zeros_like(anchors)
            for piece in permitted_pieces:
                d2,ps=project(anchors,np.array([piece])); choose=d2<best
                best[choose]=d2[choose]; snaps[choose]=ps[choose]
            for j in np.flatnonzero(best<=DIST**2):
                a=anchors[j]; b=snaps[j]; conn=np.array([a,b]); vals=sample(b)
                if vals.get('residual_area_m2',0)<=0 or not permitted(conn):
                    continue
                key=anchor_ids[j]; dist=float(best[j]**.5)
                potential.append((dist,key,a,b,vals)); comp_access.add(comp[key])
                near+=1
        # Keep one illustrative shortest anchor connection per way.
        if potential:
            dist,key,a,b,vals=min(potential,key=lambda x:x[0]);
            p0,p1=proj([a,b],INV).tolist()
            props=dict(receptor=river_id,street_node=key,degree=len(adj[key]),component=comp[key],distance_m=round(dist,2),
                       off_network=dist>.01,status='hypothetical',osm_mapped_overlap=mapped_overlap(np.array([a,b])),**vals)
            links.extend([feature(river_id+'/point','Point',p1,props),feature(river_id+'/connection','LineString',[p0,p1],props)] if dist>.01
                         else [feature(river_id+'/point','Point',p1,props)])
        row=dict(id=river_id,type=tags['waterway'],name=tags.get('name'),intermittent=tags.get('intermittent'),
                 seasonal=tags.get('seasonal'),culvert=culvert,local_length_m=length(pieces),
                 aoi_length_m=length(p for line in lines for ok,p in partition(line,aoi) if ok),
                 street_mask_length_m=length(p for line in lines for ok,p in partition(line,mask) if ok),
                 osm_side='crosses' if len(country)>1 else 'north' if True in country else 'south',
                 clear_north_piece_m=length(permitted_pieces),min_road_distance_m=round(min_dist,2),
                 nearest_segment=streets[seg_ids[k]]['properties']['id'],nearest_segment_allowed=int(seg_ids[k]) in accepted,
                 near_anchor_count=near,screen='accessible_geometry_only' if near else 'identified_only',**z)
        rows.append(row)
        hydro.append(feature(river_id,'MultiLineString',[proj(line,INV).tolist() for line in lines],dict(**row,tags=tags,osm=attrs,relations=relations[id_])))

    fc('waterways.geojson',hydro,source=osm,clip_bbox=BOX)
    fc('connections.geojson',links,source=osm,threshold_m=DIST,buffer_m=PAD)
    with (HERE/'receptor_inventory.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    write('coverage.json',dict(bbox=BOX,run=RUN,receptors=len(rows),water_types=dict(Counter(r['type'] for r in rows)),
          culverts=sum(r['culvert'] for r in rows),intermittent=sum(r['intermittent']=='yes' for r in rows),missing_osm_way_nodes=missing,
          lengths_m={key:round(sum(r[key] for r in rows),1) for key in ('local_length_m','aoi_length_m','street_mask_length_m')},
          countries=dict(Counter(r['osm_side'] for r in rows)),positive_clear_north_piece=sum(r['clear_north_piece_m']>0 for r in rows),
          segment_count=len(streets),junctions_degree3=sum(len(v)>=3 for v in full.values()),nodes=len(full),components=len(sizes),
          largest_nodes=max(sizes),street_count_allowed=len(indices),street_count_excluded=len(streets)-len(indices),
          allowed_components=len(sizes_ok),allowed_nodes=len(adj),allowed_largest_nodes=max(sizes_ok),
          allowed_components_with_access=len(comp_access),allowed_component_access_sizes=sorted(sizes_ok[i] for i in comp_access),
          allowed_anchor_pairs=sum(r['near_anchor_count'] for r in rows),receptors_with_connection=sum(r['near_anchor_count']>0 for r in rows),
          illustrated_off_network=sum(f['geometry']['type']=='LineString' for f in links),zero_distance_all_roads=sum(r['min_road_distance_m']==0 for r in rows),
          border_comparison_osm_to_ign_m=dict(samples=len(compare),median=float(np.median(compare)),p95=float(np.percentile(compare,95)),max=max(compare))))

    image=Image.new('RGB',(1080,1240),'white'); draw=ImageDraw.Draw(image)
    left,bottom=np.min(proj(box),axis=0); right,top=np.max(proj(box),axis=0)
    scale=min(990/(right-left),1090/(top-bottom))
    def pixels(line):
        return [(40+(x-left)*scale,75+(top-y)*scale) for x,y in line]
    draw.text((40,20),'Yacuiba | Validacion exploratoria de receptores (EPSG:32720; norte arriba)',fill='black')
    draw.line(pixels(mask),fill='#808080',width=2)
    for i,line in enumerate(roads):
        draw.line(pixels(line),fill='#a8b9a2' if i in accepted else '#d7c0b8')
    for f in hydro:
        for line in f['geometry']['coordinates']:
            draw.line(pixels(proj(line)),fill='#387bc3' if f['properties']['type']!='drain' else '#20a9ad',width=2)
    for ok,piece in partition(border,box):
        if ok: draw.line(pixels(proj(piece)),fill='#cd472e',width=3)
    for f in ign_f:
        for line in f['geometry']['coordinates']:
            draw.line(pixels(proj(line)),fill='#9b4da4')
    for f in links:
        if f['geometry']['type']=='Point':
            x,y=pixels(proj([f['geometry']['coordinates']]))[0]
            draw.ellipse([x-4,y-4,x+4,y+4],fill='#e4a022',outline='black')
    for i,(label,color) in enumerate([('Vial elegible / excluido','#a8b9a2'),('Cursos / drenajes','#387bc3'),
                                      ('Frontera OSM / IGN (superpuestas)','#cd472e'),('Conexiones hipoteticas','#e4a022')]):
        draw.text((40+i*248,1170),label,fill=color)
    draw.text((40,1200),'Map data: OpenStreetMap contributors (ODbL 1.0) | Frontera de contraste: IGN Argentina',fill='black')
    image.save(HERE/'validation_map.png')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--refresh-ign',action='store_true',help='Fetch the WFS feature and save only the local clip')
    main(parser.parse_args().refresh_ign)
