import {useEffect, useMemo, useRef, useState} from 'react';
import L from 'leaflet';
import type {Feature, FeatureCollection, Geometry, LineString} from 'geojson';
import {api, number, timestamp} from './simulation';
import {directionCanvas, projector} from './currents';
import type {DirectionOptions} from './currents';
import {flowClass, flowColors, roadWidths} from './flow-legend';

export type UrbanOptions = {width:.5|.7|.9;dv:number;dx:number;elevation:'length'|'bilinear';limited_contacts:boolean;max_dt_s:number};
export const urbanDefaults:UrbanOptions = {width:.7,dv:.5,dx:2,elevation:'length',limited_contacts:true,max_dt_s:15};
export type UrbanResult = {requested_dt_s:number;effective_dt_s:number;stable_dt_s:number|null;substeps:number;
  total_length_m:number;event_length_m:number|null;simultaneous_m:number|null;event_segments:number|null;max_depth_m:number|null;max_duration_s:number|null;
  frames:{road_m3:number;terrain_m3:number;length_m:number;segments:number;max_m:number;to_road_m3:number;to_terrain_m3:number}[]};
type P = {id?:string;osm?:number;index?:number;tags?:Record<string,string>;length_m?:number;area_m2?:number;excluded?:string;
  mask?:boolean;degree?:number;open_end?:boolean;clip_end?:boolean;a?:string;b?:string;z_m?:number;z_bilinear_mean_m?:number;
  full_width_m?:number;effective_width_m?:number;width_source?:string;slope_bilinear?:number;slope_direct?:number;slope_uncertain?:boolean};
type Geo = FeatureCollection<Geometry,P> & {links:[number,number][]};
type Field = (number|null)[]|null;
type Snapshot = {depth:Field;volume?:Field;activity?:Field;q?:Field;gross?:Field;source0?:Field;source1?:Field;source2?:Field;source3?:Field};
type Event = {peak:Field;arrival:Field;duration:Field};
type Props = {map:React.RefObject<L.Map|null>;active:boolean;ready:boolean;geometryUrl:string;frameUrl?:string;eventUrl?:string;
  exposure:boolean;depth:boolean;intensity:boolean;direction:DirectionOptions;threshold:number;options?:UrbanOptions;summary?:UrbanResult;
  index:number;interval?:[number,number];onReady:(url:string)=>void;onCurrents:(result:{url:string;available:boolean})=>void};
const credit = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> (ODbL)';
const blue = ['#77cafa','#3294dd','#1267ba','#193e90'];
const color = (h:number) => blue[h>=.30?3:h>=.20?2:h>=.10?1:0];
const title = (p:P) => p.tags?.name || p.id || (p.osm ? `OSM ${p.osm}` : 'Intersección');
const latlng = (x:number[]) => L.latLng(x[1],x[0]);
const cm = (h:number|null|undefined) => h==null?'No disponible':`${number(h*100,2)} cm`;
const val = (n:number|undefined, unit:string) => n==null?'No disponible':`${number(n,3)} ${unit}`;
const rate = (n:number|null|undefined) => n==null?'No disponible':`${String(n).replace('.',',')} m³/s`;

function useArtifact<T>(url?:string) {
  const [ready,setReady]=useState<{url:string;value?:T;error?:string}>();
  useEffect(()=>{
    if(!url) return;
    const req=new AbortController();
    api<T>(url,{signal:req.signal}).then(value=>setReady({url,value})).catch(e=>{if(!req.signal.aborted)setReady({url,error:e.message});});
    return ()=>req.abort();
  },[url]);
  return ready?.url===url?ready:undefined;
}

// Each half follows the stored street axis, including bends. No link is drawn
// across a gap or between two controls without a common endpoint.
function halves(feature:Feature<Geometry,P>) {
  if(feature.geometry.type!=='LineString')return;
  const pts=feature.geometry.coordinates.map(latlng);
  const lengths=pts.slice(1).map((pt,i)=>pt.distanceTo(pts[i]));
  let half=lengths.reduce((a,b)=>a+b,0)/2;
  for(const [i,len] of lengths.entries()) {
    if(len && half<=len) {
      const [a,b]=[pts[i],pts[i+1]], t=half/len;
      const middle=L.latLng(a.lat+(b.lat-a.lat)*t,a.lng+(b.lng-a.lng)*t);
      return {a:[...pts.slice(0,i+1),middle],b:[...pts.slice(i+1).reverse(),middle]};
    }
    half-=len;
  }
}

export function StreetLayer(p:Props) {
  const data=useArtifact<Geo>(p.active?p.geometryUrl:undefined);
  const frame=useArtifact<Snapshot>(p.active?p.frameUrl:undefined);
  const event=useArtifact<Event>(p.active?p.eventUrl:undefined);
  const [selected,setSelected]=useState<{key:string;feature:Feature<Geometry,P>}>();
  const [sort,setSort]=useState<'peak'|'duration'>('peak');
  const geo=data?.value, snap=frame?.value, ev=event?.value;
  const current=selected?.key===p.geometryUrl?selected.feature:undefined;
  const group=useRef<L.GeoJSON<P>|null>(null);
  const indexed=useMemo(()=>{
    const f:Feature<Geometry,P>[]=[];
    for(const x of geo?.features??[])if(x.properties.index!=null)f[x.properties.index]=x;
    return f;
  },[geo]);
  const paths=useMemo(()=>{
    const pieces=indexed.map(halves);
    return geo?.links?.map(([i,k])=>{
      const a=indexed[i]?.properties,b=indexed[k]?.properties;
      if(!a||!b)return;
      const node=[a.a,a.b,a.id].find(n=>n!=null&&(n===b.a||n===b.b||n===b.id));
      if(!node)return;
      const first=node===a.a?pieces[i]?.a:node===a.b?pieces[i]?.b:undefined;
      const last=node===b.a?pieces[k]?.a:node===b.b?pieces[k]?.b:undefined;
      if(first&&last&&!first[0].equals(last[0]))return;
      return first?[...first.slice().reverse(),...(last?.slice(1)??[])]:last;
    });
  },[geo,indexed]);
  const hasInterval=!!p.interval&&p.interval[1]>p.interval[0];
  const q=p.active&&hasInterval?snap?.q:undefined;
  const isResult=!!p.frameUrl;
  const select=(feature:Feature<Geometry,P>)=>setSelected({key:p.geometryUrl,feature});
  useEffect(()=>{
    const map=p.map.current;
    if(!p.active||!p.ready||!map||!geo)return;
    const renderer=L.canvas({pane:'street-network',padding:.25});
    const options:L.GeoJSONOptions<P>&{renderer:L.Canvas}={pane:'street-network',renderer, attribution:credit,
      filter:f=>!isResult||f.properties.index!=null||!!f.properties.mask,
      pointToLayer:(_f,ll)=>L.circleMarker(ll,{radius:3,pane:'street-network',renderer,bubblingMouseEvents:false}),
      onEachFeature:(f,l)=>{if(!f.properties.mask)l.on('click',()=>select(f));}
    };
    const layer=L.geoJSON<P>(geo,options).addTo(map);
    group.current=layer;
    return ()=>{layer.remove();renderer.remove();group.current=null;};
  // Style updates below do not replace geometry while the timeline plays.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[p.active,p.ready,geo,p.map,p.geometryUrl,isResult]);
  useEffect(()=>{
    group.current?.eachLayer(l=>{
      const path=l as L.Path&{feature:Feature<Geometry,P>};
      const f=path.feature.properties;
      const h=f.index==null?null:snap?.depth?.[f.index];
      if(f.mask){path.setStyle({color:'#684b83',fill:false,weight:1.3,dashArray:'5 6',opacity:.8,interactive:false});return;}
      const chosen=current?.properties===f, wet=p.depth&&h!=null&&h>=.05;
      const c=chosen?'#8b4a00':wet?color(h):f.excluded?'#963f3a':f.slope_uncertain?'#795293':'#17384d';
      const opacity=isResult&&!wet&&!chosen?0:(f.excluded ? .65 : .9);
      path.setStyle({color:c,weight:chosen?5:wet?4:2,opacity,fillColor:c,fillOpacity:opacity*.85,
        dashArray:f.excluded?'4 3':undefined,bubblingMouseEvents:false,interactive:!isResult||f.index!=null||chosen});
    });
    if(p.frameUrl&&snap&&geo)p.onReady(p.frameUrl);
  },[geo,p.active,p.ready,isResult,snap,current,p.frameUrl,p.onReady,p.depth]);
  useEffect(()=>{
    if(p.frameUrl&&frame)p.onCurrents({url:p.frameUrl,available:!!snap?.q});
  },[p.frameUrl,frame,snap,p.onCurrents]);
  useEffect(()=>{
    const map=p.map.current;
    if(!p.ready||!map||!p.intensity||!paths||!q)return;
    const bins:L.LatLng[][][]=flowColors.map(()=>[]);
    paths.forEach((path,j)=>{const value=Math.abs(q[j]??0);if(path&&value>0)bins[flowClass(value)].push(path);});
    const renderer=L.canvas({pane:'street-intensity',padding:.2});
    const layer=L.layerGroup().addTo(map);
    bins.forEach((lines,i)=>{if(lines.length)L.polyline(lines,{pane:'street-intensity',renderer,interactive:false,
      color:flowColors[i],weight:roadWidths[i],opacity:.78+i*.045,smoothFactor:0}).addTo(layer);});
    return ()=>{layer.remove();renderer.remove();};
  },[p.map,p.ready,p.intensity,paths,q]);
  const directionRef=useRef(p.direction);
  directionRef.current=p.direction;
  const overlay=useRef<ReturnType<typeof directionCanvas>>(undefined);
  const directional=p.direction.arrows||p.direction.animate;
  useEffect(()=>{
    const map=p.map.current;
    if(!p.ready||!map||!directional||!q||!paths)return;
    const canvas=directionCanvas(map);
    overlay.current=canvas;
    const lines=q.flatMap((value,j)=>{
      const path=paths[j];
      return value&&Math.abs(value)>=p.threshold&&path?[{points:value>0?path:path.slice().reverse(),strength:Math.abs(value)}]:[];
    }).sort((a,b)=>b.strength-a.strength);
    const draw=()=>{
      const project=projector(map), bounds=map.getBounds();
      canvas.set(lines.filter(l=>L.latLngBounds(l.points).intersects(bounds)).map(l=>({points:l.points.map(project),
        strength:Math.min(1,Math.log10(1+l.strength/.001)/3)})),directionRef.current);
    };
    draw();map.on('moveend resize',draw).on('movestart zoomstart',canvas.hide);
    return ()=>{map.off('moveend resize',draw).off('movestart zoomstart',canvas.hide);canvas.remove();overlay.current=undefined;};
  },[p.ready,p.map,directional,p.threshold,p.direction.density,q,paths]);
  useEffect(()=>{overlay.current?.options(p.direction);},[p.direction]);

  const ranked=useMemo(()=>{
    const series=sort==='peak'?ev?.peak:ev?.duration;
    return indexed.filter(x=>x?.geometry.type==='LineString' && x.properties.index!=null && (ev?.peak?.[x.properties.index]??0)>=.05)
      .sort((a,b)=>(series?.[b.properties.index!]??0)-(series?.[a.properties.index!]??0)).slice(0,12);
  },[indexed,ev,sort]);
  if(!p.active)return null;
  const c=current?.properties,i=c?.index;
  const mb=p.summary?.frames[p.index];
  const focus=(f:Feature<Geometry,P>)=>{
    select(f);
    if(f.geometry.type==='LineString')p.map.current?.fitBounds(L.latLngBounds((f.geometry as LineString).coordinates.map(latlng)),{padding:[70,70],maxZoom:17});
  };
  const flows=i==null||!hasInterval||p.exposure?[]:(geo?.links??[]).flatMap(([a,b],j)=>{
    if(i!==a&&i!==b)return [];
    const value=snap?.q?.[j], gross=snap?.gross?.[j];
    return [{j,other:b===i?a:b,q:value==null?null:value*(i===a?1:-1),gross}];
  });
  return <section aria-label="Red vial urbana"><h2>{p.exposure?'Exposición vial sobre ráster':isResult?'Resultados de calles urbanas':'Red vial urbana'}</h2>
    {(data?.error||frame?.error||event?.error)&&<p className="form-error" role="alert">{data?.error||frame?.error||event?.error}</p>}
    {geo&&<button type="button" className="quiet" onClick={()=>{const f=geo.features.find(x=>x.properties.mask);if(f?.geometry.type==='Polygon')p.map.current?.fitBounds(L.latLngBounds(f.geometry.coordinates[0].map(latlng)),{padding:[20,20],maxZoom:15});}}>Centrar red vial</button>}
    {isResult&&p.depth&&<div className="legend depth-legend"><small>Profundidad media simulada. No indica transitabilidad.</small>
      {['5 a < 10 cm','10 a < 20 cm','20 a < 30 cm','30 cm o más'].map((x,j)=><span key={x}><i style={{background:blue[j]}}/> {x}</span>)}
      {p.exposure&&<small>Promedio territorial ponderado por longitud. No simula transferencias viales.</small>}</div>}
    {p.summary&&mb&&<dl className="sample"><div><dt>Longitud inundada ahora</dt><dd>{val(mb.length_m,'m')} ({val(100*mb.length_m/p.summary.total_length_m,'%')})</dd></div>
      <div><dt>Longitud total de ejes incluidos</dt><dd>{val(p.summary.total_length_m/1000,'km')}</dd></div>
      <div><dt>Alcanzó 5 cm alguna vez</dt><dd>{p.summary.event_length_m==null?'No guardado':`${val(p.summary.event_length_m,'m')} · ${p.summary.event_segments} tramos`}</dd></div>
      <div><dt>Máxima longitud simultánea</dt><dd>{val(p.summary.simultaneous_m??undefined,'m')}</dd></div>
      <div><dt>Mayor profundidad / duración del evento</dt><dd>{cm(p.summary.max_depth_m)} · {p.summary.max_duration_s==null?'—':timestamp(p.summary.max_duration_s)}</dd></div>
      <div><dt>Agua en calles / terreno</dt><dd>{val(mb.road_m3,'m³')} / {val(mb.terrain_m3,'m³')}</dd></div>
      <div><dt>Intercambio acumulado hacia calles / terreno</dt><dd>{val(mb.to_road_m3,'m³')} / {val(mb.to_terrain_m3,'m³')}</dd></div>
      <div><dt>Paso solicitado / límite / efectivo</dt><dd>{val(p.summary.requested_dt_s,'s')} / {val(p.summary.stable_dt_s??undefined,'s')} / {val(p.summary.effective_dt_s,'s')}</dd></div>
      <div><dt>Subpasos</dt><dd>{number(p.summary.substeps)}</dd></div></dl>}
    {c?<><h3>{title(c)}</h3><dl className="sample"><div><dt>Identificador</dt><dd>{c.id??c.osm}</dd></div>
      {c.tags&&<><div><dt>Clase vial</dt><dd>{c.tags.highway}</dd></div><div><dt>Carriles</dt><dd>{c.tags.lanes??'Sin registro'}</dd></div></>}
      {c.degree&&<div><dt>Ramales en la intersección</dt><dd>{c.degree}</dd></div>}
      {c.open_end&&<div><dt>Tipo de extremo</dt><dd>{c.clip_end?'Corte de máscara':'Un solo enlace'}; sin descarga automática</dd></div>}
      {c.excluded&&<div><dt>Excluido</dt><dd>{c.excluded}</dd></div>}
      {c.length_m!=null&&<div><dt>Longitud</dt><dd>{val(c.length_m,'m')}</dd></div>}
      {c.effective_width_m!=null&&<div><dt>Ancho total / efectivo, estimados</dt><dd>{val(c.full_width_m,'m')} / {val(c.effective_width_m,'m')} · {c.width_source==='osm_lanes_assumption'?'por carriles':c.width_source==='osm_width'?'registro OSM':'por clase vial'}</dd></div>}
      {c.z_m!=null&&<div><dt>Cota aproximada</dt><dd>{val(p.options?.elevation==='bilinear'?(c.z_bilinear_mean_m??c.z_m):c.z_m,'m')}</dd></div>}
      {c.slope_direct!=null&&<div><dt>Pendiente longitudinal</dt><dd>{val(100*(p.options?.elevation==='bilinear'?(c.slope_bilinear??c.slope_direct):c.slope_direct),'%')}{c.slope_uncertain&&' · el signo cambia según el muestreo ANADEM'}</dd></div>}
      {i!=null&&snap&&<><div><dt>Profundidad media actual</dt><dd>{cm(snap.depth?.[i])}</dd></div>
        {!p.exposure&&<><div><dt>Volumen almacenado</dt><dd>{val(snap.volume?.[i]??undefined,'m³')}</dd></div>
          <div><dt>Máximo / primera llegada / duración</dt><dd>{cm(ev?.peak?.[i])} / {ev?.arrival?.[i]!=null?timestamp(ev.arrival[i]!):'—'} / {ev?.duration?.[i]!=null?timestamp(ev.duration[i]!):'—'}</dd></div>
          <div><dt>Actividad media del control</dt><dd>{rate(hasInterval?snap.activity?.[i]:null)}</dd></div>
          <div><dt>Intervalo de corrientes</dt><dd>{hasInterval&&p.interval?`${timestamp(p.interval[0])} a ${timestamp(p.interval[1])}`:'Sin intervalo'}</dd></div>
          {snap.source0&&<div><dt>Agua por fuente (m³)</dt><dd>Serranía {val(snap.source0[i]??undefined,'')} · urbana {val(snap.source1?.[i]??undefined,'')} · otra {val(snap.source2?.[i]??undefined,'')} · inicial {val(snap.source3?.[i]??undefined,'')}</dd></div>}
        </>}
      </>}
    </dl>{flows.length>0&&<ul>{flows.map(f=><li key={f.j}>{title(indexed[f.other]?.properties??{})} · {f.q==null?'dirección no disponible':f.q>0?'salida':f.q<0?'entrada':'sin dirección neta'}<br />Magnitud neta: {rate(f.q==null?null:Math.abs(f.q))}. Actividad: {rate(f.gross)}.</li>)}</ul>}</>:<p className="muted">Selecciona un tramo o una intersección en el mapa.</p>}
    {ev?.peak&&<details><summary>Tramos más afectados</summary><label className="field">Ordenar por<select value={sort} onChange={e=>setSort(e.target.value as typeof sort)}><option value="peak">Profundidad</option><option value="duration">Duración</option></select></label>
      {ranked.length?<table><thead><tr><th>Tramo</th><th>Máximo</th><th>Duración</th></tr></thead><tbody>{ranked.map(f=><tr key={f.properties.id}><td><button type="button" className="quiet" onClick={()=>focus(f)} title={f.properties.id}>{title(f.properties)}</button></td><td>{cm(ev.peak?.[f.properties.index!])}</td><td>{timestamp(ev.duration?.[f.properties.index!]??0)}</td></tr>)}</tbody></table>:<p className="muted">No hubo tramos con 5 cm o más.</p>}</details>}
  </section>;
}
