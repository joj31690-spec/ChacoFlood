import { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import L from 'leaflet';
import { Crosshair, ExternalLink, Layers2, MapPinned, Mountain, ScanLine } from 'lucide-react';
import { api, Indicators, layerNames, number, Processing, RunPicker, ScenarioForm, sourceNames, timestamp, useSimulation } from './simulation';
import type { ResultLayer } from './simulation';
import { currents } from './currents';
import type { Density } from './currents';
import { DrainComparison, DrainConfiguration, DrainViews, useDrainage } from './drainage';
import type { TargetBounds } from './drainage';
import { ResultManager } from './results';
import 'leaflet/dist/leaflet.css';
import './style.css';

type Layer = 'elevation' | 'slope' | 'd8' | 'contributing_cells';
type XY = [number, number];
type Raster = { bounds: [number, number, number, number]; palette: string[]; min: number; max: number; breaks?: number[] };
type Terrain = {
  layers: Record<Layer, Raster>; center_latlon: XY; domain_ring: XY[]; aoi_ring: XY[];
  crs: string; cell_m: number; grid: { rows: number; cols: number; area_km2: number };
  source: { name: string; credit: string; catalog: string; license: string; vertical: string };
};
type Sample = { lat: number; lon: number; elevation_m: number; slope_deg: number | null };
type FloodSample = { depth_m:number; volume_m3:number; time_s:number; peak?:number; arrival?:number|null; duration?:number; transit?:number;
  sources?: {name:keyof typeof sourceNames; volume_m3:number; fraction:number}[]|null;
  flow?: {activity_m3_s:number; resultant_m3_s:number; bearing_grid_deg:number|null; from_s:number} };
type Maximum = {lat:number; lon:number; depth_m:number; time_s:number|null; elevation_m:number|null; event:boolean; scope:'aoi'|'domain'};
type Reading = { point: XY; source: string; path: string } & (
  { data: Sample | FloodSample; error?: never } | { data?: never; error: string }
);

const fmt = (v: number, digits = 0) => new Intl.NumberFormat('es-BO', { maximumFractionDigits: digits }).format(v);
const toLatLon = ([lon,lat]: XY): XY => [lat,lon];
const labels: Record<Layer,string> = { elevation: 'Elevación', slope: 'Pendiente', d8:'Dirección topográfica', contributing_cells:'Acumulación topográfica' };
const tabs = { terrain: 'Diagnóstico territorial', flood: 'Simulación de inundaciones', drainage: 'Evaluación de drenaje', processing: 'Procesamiento' };
type Tab = keyof typeof tabs;
const prompt = 'Selecciona un punto del mapa para consultar la celda.';

function App() {
  const [terrain, setTerrain] = useState<Terrain>();
  const [error, setError] = useState('');
  const [layer, setLayer] = useState<Layer>('elevation');
  const [osm, setOsm] = useState(false);
  const [tileError, setTileError] = useState(false);
  const [layerError, setLayerError] = useState(false);
  const [tab, setTab] = useState<Tab>('terrain');
  const allRuns = useSimulation();
  const drain = useDrainage(allRuns);
  const isDrain = tab === 'drainage';
  const isFlood = tab === 'flood' || isDrain;
  const sim = isDrain ? {...allRuns, result:drain.displayResult, viewed:drain.displayRun, resultError:drain.displayError ?? ''} : allRuns;
  const [drainAoi,setDrainAoi] = useState(true);
  const difference = isDrain && drain.difference;
  const [rainPreview,setShowRegion] = useState(false);
  const showRegion = !isDrain && rainPreview;
  const [timeChoice, setTimeChoice] = useState<{id:string; index:number}>();
  const [playingRun, setPlayingRun] = useState<string>();
  const [imageStatus, setImageStatus] = useState<{key: string; loaded: boolean}>();
  const [resultChoice, setResultChoice] = useState<ResultLayer>('depth');
  const [showCurrents, setShowCurrents] = useState(false);
  const [currentsError, setCurrentsError] = useState(false);
  const [currentsReady, setCurrentsReady] = useState('');
  const [flowThreshold, setFlowThreshold] = useState(.001);
  const [density, setDensity] = useState<Density>('normal');
  const [relief, setRelief] = useState(false);
  const currentOverlay = useRef<ReturnType<typeof currents>>(undefined);
  const displayedImage = useRef<{group:string; layer:L.ImageOverlay}>(undefined);
  const [pixelated, setPixelated] = useState(true);
  const [regionError, setRegionError] = useState(false);
  const [aoi, setAoi] = useState(false);
  const [maximum, setMaximum] = useState<Maximum>();
  const [maximumError, setMaximumError] = useState('');
  const maximumRequest = useRef<AbortController>(undefined);
  const simId = sim.result && sim.viewed?.id;
  const clockId = isDrain ? drain.reference?.id : simId;
  const last = (sim.result?.frames.length ?? 1)-1;
  const frameIndex = timeChoice && timeChoice.id === clockId ? Math.min(last,timeChoice.index) : last;
  const frame = sim.result?.frames[frameIndex];
  const sameDepthTime = !difference || drain.kind!=='depth' || !!drain.referenceResult?.frames.some(x=>x.time_s===frame?.time_s);
  const frameUrl = simId ? `/api/simulations/${simId}/frames/${frameIndex}` : '';
  const maxScope = (isDrain ? drainAoi : aoi) && frame?.aoi ? 'aoi' : 'domain';
  const resultLayer = resultChoice === 'depth' || sim.result?.layers?.[resultChoice] ? resultChoice : 'depth';
  const eventLayer = resultLayer !== 'depth' && resultLayer !== 'origin';
  const layerPath = resultLayer === 'depth' ? frameUrl : `/api/simulations/${simId}/layers/${resultLayer}/${eventLayer ? last : frameIndex}`;
  const imageKey = difference && drain.alternative
    ? sameDepthTime ? `/api/simulations/${drain.alternative.id}/differences/${drain.kind}/${drain.kind === 'depth' ? frameIndex : 0}.png?cutoff=${drain.cutoff}` : ''
    : simId ? `${layerPath}.png?v=2` : '';
  const images = sim.result?.analysis?.images !== false;
  const currentsKey = !difference && showCurrents && sim.result?.analysis?.vectors && frameUrl ? `${frameUrl}:${flowThreshold}:${density}` : '';
  const [selected, setSelected] = useState<XY>();
  const pointByTab = useRef<Partial<Record<Tab,XY>>>({});
  const [reading, setReading] = useState<Reading>();
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const domainRef = useRef<L.LatLngBounds | null>(null);
  const domainLine = useRef<L.Polygon | null>(null);
  const drawClick = useRef<(p:L.LatLng)=>void>(undefined);
  const [zoneDrawing,setZoneDrawing] = useState<string>();
  const [zoneError,setZoneError] = useState('');
  const selectingZone = !!zoneDrawing && zoneDrawing===drain.reference?.id && isDrain && drain.automatic;
  const blockMapClick = useRef(false);
  const selectingRef = useRef(false);
  selectingRef.current = selectingZone;
  drawClick.current = isDrain && drain.drawing ? p => drain.add(p.wrap().lng,p.lat) : undefined;
  const draftGeometry = drain.validated?.data;
  const drawnGeometry = draftGeometry ?? drain.plannedGeometry ?? (!drain.vertices.length && !drain.drawing ? drain.alternative?.drainage : undefined);
  const route = drain.vertices.length ? drain.vertices : drawnGeometry?.vertices;
  function cancelZone() { setZoneDrawing(undefined);setZoneError(''); }
  function setZone(bounds?:TargetBounds) {
    cancelZone();
    drain.setTargetBounds(bounds);
    drain.setPlannedGeometry(undefined);
  }
  const zone = {
    drawing:selectingZone,error:zoneError,cancel:cancelZone,clear:()=>setZone(),
    capture:()=>{
      const b=mapRef.current?.getBounds();
      if (b) setZone([b.getWest(),b.getSouth(),b.getEast(),b.getNorth()]);
      else setZoneError('Espera a que cargue el mapa antes de capturar su extensión.');
    },
    draw:()=>{
      if (!drain.reference || !container.current) {setZoneError('Espera a que cargue el mapa antes de seleccionar.');return;}
      setZoneError('');setPlayingRun(undefined);setZoneDrawing(drain.reference.id);
      container.current.scrollIntoView({block:'nearest'});
      container.current.focus({preventScroll:true});
    },
  };
  useEffect(()=>{
    const map=mapRef.current;
    if (!map || !isDrain || !drain.automatic || !drain.targetBounds) return;
    const [w,s,e,n]=drain.targetBounds;
    if (!(-180<=w && w<e && e<=180 && -85<=s && s<n && n<=85)) return;
    const {data,error}=drain.target ?? {};
    const layer=L.rectangle([[s,w],[n,e]],{pane:'drainage',interactive:false,color:error?'#963e2d':'#514797',dashArray:'4 5',weight:2,fillOpacity:data && !data.clipped ? .12 : 0}).addTo(map);
    let mask:L.ImageOverlay|undefined;
    if (data?.clipped) {
      const [l,b,r,t]=data.bounds;
      mask=L.imageOverlay(`${drain.targetUrl}&image=true`,[[b,l],[t,r]],{pane:'target-mask',interactive:false,opacity:.17,className:'cell-pixels',alt:'Celdas válidas de la zona objetivo'}).addTo(map);
    }
    return ()=>{layer.remove();mask?.remove();};
  },[terrain,isDrain,drain.automatic,drain.targetBounds,drain.target,drain.targetUrl]);

  const showAuthorized = isDrain && drain.automatic && (drain.outside ? drain.outsideM>0 && drain.outsideM<=600 : drain.restrictAoi);
  const authorizedBounds = drain.referenceResult?.bounds;
  useEffect(()=>{
    const map=mapRef.current;
    if (!map || !showAuthorized || !drain.reference || !authorizedBounds) return;
    const [w,s,e,n]=authorizedBounds;
    const q=new URLSearchParams({bounds:drain.targetBounds?.join(',') ?? '',
      outside_m:String(drain.outside?drain.outsideM:0),restrict_to_aoi:String(!drain.outside && drain.restrictAoi)});
    const layer=L.imageOverlay(`/api/simulations/${drain.reference.id}/drainage/authorized.png?${q}`,[[s,w],[n,e]],
      {pane:'target-mask',interactive:false,opacity:.28,className:'cell-pixels',alt:'Región autorizada para recorridos'}).addTo(map);
    return ()=>{layer.remove();};
  },[terrain,showAuthorized,authorizedBounds,drain.reference?.id,drain.targetBounds,drain.outside,drain.outsideM,drain.restrictAoi]);

  useEffect(()=>{
    const map=mapRef.current, el=container.current;
    if (!selectingZone || !map || !el) return;
    const handlers=[map.dragging,map.boxZoom,map.doubleClickZoom,map.scrollWheelZoom,map.touchZoom,map.keyboard].filter(handler=>handler.enabled());
    handlers.forEach(handler=>handler.disable());
    let start:L.Point|undefined, pointer:number|undefined, preview:L.Rectangle|undefined;
    const coords=(event:PointerEvent)=>{
      const p=map.mouseEventToContainerPoint(event), size=map.getSize();
      return L.point(Math.max(0,Math.min(size.x,p.x)),Math.max(0,Math.min(size.y,p.y)));
    };
    const down=(event:PointerEvent)=>{
      if (event.button!==0 || event.pointerType!=='mouse' || pointer!==undefined || !(event.target instanceof Element) || event.target.closest('.leaflet-control')) return;
      event.preventDefault();event.stopPropagation();
      blockMapClick.current=true;
      pointer=event.pointerId; start=coords(event); setZoneError('');
      el.setPointerCapture(pointer);
      const p=map.containerPointToLatLng(start);
      preview=L.rectangle(L.latLngBounds(p,p),{pane:'drainage',interactive:false,color:'#514797',weight:2,fillOpacity:.16}).addTo(map);
    };
    const move=(event:PointerEvent)=>{
      if (event.pointerId!==pointer || !start) return;
      preview?.setBounds(L.latLngBounds(map.containerPointToLatLng(start),map.containerPointToLatLng(coords(event))));
    };
    const reset=()=>{
      const id=pointer;
      pointer=undefined;start=undefined;preview?.remove();preview=undefined;
      if (id!==undefined && el.hasPointerCapture(id)) el.releasePointerCapture(id);
    };
    const up=(event:PointerEvent)=>{
      if (event.pointerId!==pointer || !start) return;
      event.preventDefault();event.stopPropagation();
      const end=coords(event), origin=start;
      reset();
      if (Math.abs(origin.x-end.x)<3 || Math.abs(origin.y-end.y)<3) {
        setZoneError('Arrastra para dibujar un rectángulo con ancho y alto.');return;
      }
      const b=L.latLngBounds(map.containerPointToLatLng(origin),map.containerPointToLatLng(end));
      setZone([b.getWest(),b.getSouth(),b.getEast(),b.getNorth()]);
    };
    const cancel=()=>{reset();cancelZone();};
    const escape=(event:KeyboardEvent)=>{if (event.key==='Escape') {event.preventDefault();event.stopImmediatePropagation();cancel();}};
    el.addEventListener('pointerdown',down,true);
    el.addEventListener('pointermove',move);
    el.addEventListener('pointerup',up,true);
    el.addEventListener('pointercancel',cancel);
    window.addEventListener('keydown',escape,true);
    window.addEventListener('blur',cancel);
    return ()=>{
      el.removeEventListener('pointerdown',down,true);el.removeEventListener('pointermove',move);
      el.removeEventListener('pointerup',up,true);el.removeEventListener('pointercancel',cancel);
      window.removeEventListener('keydown',escape,true);window.removeEventListener('blur',cancel);
      reset();handlers.forEach(handler=>handler.enable());
    };
  },[terrain,selectingZone]);
  const region = sim.scenario?.rain_region;
  const regionDomain = sim.scenario?.domain;

  function clearSelection() {
    maximumRequest.current?.abort();
    setMaximum(undefined); setMaximumError(''); setSelected(undefined);
  }

  useEffect(() => {
    maximumRequest.current?.abort();
    setMaximum(undefined); setMaximumError('');
    return () => maximumRequest.current?.abort();
  }, [frameUrl, maxScope, tab]);

  async function locate(event: boolean) {
    clearSelection();
    setPlayingRun(undefined);
    const abort = new AbortController();
    maximumRequest.current = abort;
    try {
      const point = await api<Omit<Maximum,'event'|'scope'>>(`${frameUrl}/maximum?scope=${maxScope}&event=${event}`,{signal:abort.signal});
      if (abort.signal.aborted) return;
      setMaximum({...point,event,scope:maxScope}); setSelected([point.lat,point.lon]);
      const map = mapRef.current;
      if (map) map.setView([point.lat,point.lon],Math.max(map.getZoom(),14));
    } catch (e) { if (!abort.signal.aborted) setMaximumError((e as Error).message); }
  }

  useEffect(() => {
    const abort = new AbortController();
    fetch('/api/terrain', { signal: abort.signal })
      .then(r => { if (!r.ok) throw Error(String(r.status)); return r.json(); })
      .then(setTerrain)
      .catch(e => { if (e.name !== 'AbortError') setError(e.message === '503'
        ? 'El terreno no está preparado. Ejecuta el script de preparación y recarga la página.'
        : 'No se pudo conectar con el servicio de terreno. Comprueba el arranque local y recarga la página.'); });
    return () => abort.abort();
  }, []);

  useEffect(() => {
    if (!terrain || !container.current) return;
    const map = L.map(container.current, { zoomControl: false, zoomSnap: 0.25, maxZoom: 17, trackResize: false });
    mapRef.current = map;
    map.createPane('terrain').style.zIndex = '250';
    map.createPane('depth').style.zIndex = '350';
    map.createPane('target-mask').style.cssText='z-index:570;pointer-events:none';
    map.createPane('drainage').style.zIndex = '575';
    map.getPane('drainage')!.style.pointerEvents = 'none';
    L.control.zoom({ position: 'topright', zoomInTitle: 'Acercar', zoomOutTitle: 'Alejar' }).addTo(map);
    L.control.scale({ imperial: false }).addTo(map);
    map.attributionControl.setPrefix(false);
    const domain = L.polygon(terrain.domain_ring.map(toLatLon), { color: '#273957', weight: 1.4, opacity:.68, fill: false, interactive: false }).addTo(map);
    domainLine.current = domain;
    L.polygon(terrain.aoi_ring.map(toLatLon), { color: '#43675f', weight: 1.4, opacity:.75, dashArray: '6 5', fill: false, interactive: false }).addTo(map);
    domainRef.current = domain.getBounds();
    map.fitBounds(domainRef.current, { padding: [26, 26] });
    const lookup = (p: L.LatLng) => {
      if (drawClick.current) {drawClick.current(p);return;}
      maximumRequest.current?.abort(); setMaximum(undefined); setMaximumError('');
      setSelected([p.lat,p.wrap().lng]);
    };
    map.on('click', e => {if (!selectingRef.current && !blockMapClick.current) lookup(e.latlng);});
    const el = container.current;
    const resetClick=()=>{blockMapClick.current=false;};
    el.addEventListener('pointerdown',resetClick,true);
    const keyboard = (e: KeyboardEvent) => { if (!selectingRef.current && e.key === 'Enter' && e.target === el) lookup(map.getCenter()); };
    el.addEventListener('keydown', keyboard);
    const observer = new ResizeObserver(() => {
      // Procesamiento oculta el mapa. No recalcular mientras no tenga dimensiones.
      if (el.clientWidth && el.clientHeight) map.invalidateSize({debounceMoveend:true});
    });
    observer.observe(el);
    return () => { observer.disconnect(); el.removeEventListener('keydown', keyboard); el.removeEventListener('pointerdown',resetClick,true); map.remove(); displayedImage.current = undefined; mapRef.current = null; domainLine.current = null; };
  }, [terrain]);

  useEffect(() => {
    if (!mapRef.current) return;
    const overlay = currents(mapRef.current,(error,key) => {setCurrentsError(error);setCurrentsReady(key);});
    currentOverlay.current = overlay;
    return () => {overlay.remove(); currentOverlay.current = undefined;};
  }, [terrain]);

  useEffect(() => {
    if (!selected) return;
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !(e.target instanceof HTMLElement && e.target.closest('input,select,textarea,[contenteditable]'))) clearSelection();
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [selected]);

  const samplePath = tab === 'terrain' ? '/api/sample' : isFlood && frameUrl ? `${frameUrl}/sample` : '';
  const sampleSource = tab === 'terrain' ? 'terrain' : isFlood ? simId : undefined;
  useEffect(() => {
    if (!selected || !samplePath || !sampleSource) return;
    const abort = new AbortController();
    const request = { point: selected, path: samplePath, source: sampleSource };
    api<Sample | FloodSample>(`${samplePath}?lat=${selected[0]}&lon=${selected[1]}`, { signal:abort.signal })
      .then(data => { if (!abort.signal.aborted) setReading({ ...request, data }); })
      .catch(e => { if (!abort.signal.aborted) setReading({ ...request, error: e.message }); });
    return () => abort.abort();
  }, [selected, samplePath, sampleSource]);

  const pointReading = reading && reading.point === selected && reading.source === sampleSource ? reading : undefined;
  const currentReading = pointReading?.path === samplePath ? pointReading : undefined;
  const sampleData = currentReading?.data;
  const sample = sampleData && 'elevation_m' in sampleData ? sampleData : undefined;
  const flood = sampleData && 'depth_m' in sampleData ? sampleData : undefined;
  const sampleMessage = currentReading?.error ?? (isFlood && !samplePath
    ? 'Ejecuta una simulación para consultar la profundidad.' : selected ? 'Consultando la celda…' : prompt);
  const markerPoint = pointReading?.data && !(isDrain && drain.drawing) ? pointReading.point : undefined;
  useEffect(() => {
    const map = mapRef.current;
    if (!terrain || !map || !markerPoint) return;
    const marker = L.circleMarker(markerPoint, { radius: 7, color: '#fff', weight: 2, fillColor: '#b95139', fillOpacity: 1, interactive: false }).addTo(map);
    return () => { marker.remove(); };
  }, [terrain, markerPoint]);

  const resultDomain = isFlood ? sim.result : undefined;
  useEffect(() => {
    if (!terrain || !domainLine.current) return;
    domainRef.current = domainLine.current.setLatLngs((resultDomain?.domain_ring ?? terrain.domain_ring).map(toLatLon)).getBounds();
  }, [terrain,resultDomain]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !isDrain || !route?.length) return;
    const line = route.map(toLatLon);
    const group = L.layerGroup().addTo(map);
    const style = {pane:'drainage',interactive:false};
    if (drain.showCells && drawnGeometry) {
      const renderer = L.canvas({pane:'drainage'}).addTo(map);
      group.addLayer(renderer);
      for (const xy of drawnGeometry.capture_centers) L.circleMarker(toLatLon(xy),{...style,renderer,radius:3,stroke:false,fillColor:'#ec9a26',fillOpacity:.85}).addTo(group);
    }
    if (line.length>1) {
      L.polyline(line,{...style,color:'#fff',weight:6,opacity:.9}).addTo(group);
      L.polyline(line,{...style,color:'#915026',weight:3,dashArray:'8 5'}).addTo(group);
      const capture = drawnGeometry?.capture_vertices?.map(toLatLon) ?? (drain.captureEnd===null ? line : line.slice(0,drain.captureEnd+1));
      L.polyline(capture,{...style,color:'#007872',weight:4}).addTo(group);
      const pts = line.map(p=>map.project(p,0));
      const segments = pts.slice(1).map((p,i)=>p.distanceTo(pts[i]));
      let rest = segments.reduce((sum,d)=>sum+d,0)/2;
      for (const [i,len] of segments.entries()) {
        if (len && rest<=len) {
          const vector = pts[i+1].subtract(pts[i]);
          const angle = Math.atan2(vector.y,vector.x)*180/Math.PI;
          const icon = L.divIcon({className:'drain-arrow',iconSize:[16,16],html:`<span style="transform:rotate(${angle}deg)">➤</span>`});
          L.marker(map.unproject(pts[i].add(vector.multiplyBy(rest/len)),0),{...style,icon,keyboard:false}).addTo(group);
          break;
        }
        rest -= len;
      }
    }
    L.circleMarker(line[0],{...style,radius:5,color:'#fff',weight:2,fillOpacity:1,fillColor:'#784525'}).addTo(group);
    if (drain.drawing === 'route' || (drain.finished && drain.vertices.length)) line.forEach((p,i)=>{
      const icon = L.divIcon({className:'drain-vertex',iconSize:[11,11]});
      const vertex = L.marker(p,{icon,draggable:true,keyboard:false,bubblingMouseEvents:false,title:`Vértice ${i+1}`}).addTo(group);
      vertex.on('dragend',()=>{const xy=vertex.getLatLng().wrap();drain.moveVertex(i,[xy.lng,xy.lat]);});
    });
    if (drain.finished || drawnGeometry) {
      const outlet = drawnGeometry ? toLatLon(drawnGeometry.outlet_center) : line[line.length-1];
      L.circleMarker(outlet,{...style,radius:7,color:'#fff',weight:2,fillOpacity:1,fillColor:'#a1332b'}).addTo(group);
    }
    return () => {group.remove();};
  }, [terrain,isDrain,route,drain.finished,drain.drawing,drawnGeometry,drain.showCells,drain.captureEnd]);

  useEffect(() => {
    setImageStatus(undefined);
    const map = mapRef.current;
    const clear = () => {displayedImage.current?.layer.remove();displayedImage.current=undefined;};
    if (!map || !isFlood || !sim.result || !imageKey || showRegion || (!images && !difference)) {clear();return;}
    const group = `${tab}:${simId}:${difference ? `diff:${drain.kind}:${drain.cutoff}` : resultLayer}:${pixelated}`;
    if (displayedImage.current?.group !== group) clear();
    const [l,b,r,t] = sim.result.bounds;
    const overlay = L.imageOverlay(imageKey, [[b,l],[t,r]], {pane:'depth', alt:difference?'Mapa de diferencias':layerNames[resultLayer], interactive:false, className:pixelated?'cell-pixels':''});
    const load = () => {clear();displayedImage.current={group,layer:overlay};setImageStatus({ key: imageKey, loaded: true });};
    const fail = () => {clear();overlay.remove();setImageStatus({ key: imageKey, loaded: false }); setPlayingRun(undefined);};
    overlay.on('load', load).on('error', fail);
    overlay.addTo(map);
    return () => {
      // Leaflet needs its own `remove` listener to unsubscribe from map zoom events.
      if (displayedImage.current?.layer !== overlay) overlay.remove();
      overlay.off('load', load).off('error', fail);
    };
  }, [terrain,tab,isFlood,simId,sim.result,imageKey,resultLayer,pixelated,showRegion,images,difference,drain.kind,drain.cutoff]);

  useEffect(() => {
    setCurrentsError(false);
    setCurrentsReady('');
    currentOverlay.current?.set(isFlood && !showRegion && currentsKey ? {url:frameUrl,threshold:flowThreshold,density,key:currentsKey} : undefined);
  }, [terrain,isFlood,showRegion,currentsKey,frameUrl,flowThreshold,density]);

  useEffect(() => {
    setRegionError(false);
    const map = mapRef.current;
    if (!terrain || !map || tab !== 'flood' || !showRegion || !region || !regionDomain) return;
    let overlay: L.ImageOverlay | undefined;
    const abort = new AbortController();
    const url = `/api/simulations/regions/${encodeURIComponent(regionDomain)}`;
    const fail = () => setRegionError(true);
    api<{bounds:[number,number,number,number]}>(url,{signal:abort.signal}).then(({bounds:[l,b,r,t]}) => {
      if (abort.signal.aborted) return;
      overlay = L.imageOverlay(`${url}/${region}.png`,[[b,l],[t,r]],{pane:'depth',opacity:.58,alt:'Máscara de precipitación',className:'cell-pixels'});
      overlay.on('error',fail).addTo(map);
    }).catch(() => { if (!abort.signal.aborted) fail(); });
    return () => { abort.abort(); overlay?.remove().off('error',fail); };
  }, [terrain,tab,showRegion,region,regionDomain]);

  const playing = isFlood && !showRegion && !!clockId && playingRun === clockId;
  const imageFailed = imageStatus?.key === imageKey && !imageStatus.loaded;
  useEffect(() => {
    if (!playing || !simId || !clockId || (images && (imageStatus?.key !== imageKey || !imageStatus.loaded)) ||
        (currentsKey && currentsReady !== currentsKey)) return;
    const tick = window.setTimeout(() => {
      if (frameIndex >= last) setPlayingRun(undefined);
      else setTimeChoice({id:clockId,index:frameIndex+1});
    }, 700);
    return () => window.clearTimeout(tick);
  }, [playing,simId,clockId,imageKey,imageStatus,frameIndex,last,images,currentsKey,currentsReady]);

  const baseLayer = isFlood && relief ? 'elevation' : tab === 'terrain' ? layer : undefined;
  useEffect(() => {
    setLayerError(false);
    if (!mapRef.current || !terrain || !baseLayer || !terrain.layers[baseLayer]) return;
    const [l,b,r,t] = terrain.layers[baseLayer].bounds;
    const fail = () => setLayerError(true);
    const overlay = L.imageOverlay(`/api/layers/${baseLayer}.png`, [[b,l],[t,r]], {
      pane: 'terrain', opacity: tab === 'terrain' ? (osm ? .68 : 1) : (osm ? .28 : .6), alt: `Ráster de ${labels[baseLayer].toLowerCase()}`,
    }).on('error', fail).addTo(mapRef.current);
    return () => { overlay.remove().off('error', fail); };
  }, [terrain, baseLayer, osm, tab]);

  const showOsm = osm && tab !== 'processing';
  useEffect(() => {
    if (!showOsm || !mapRef.current || !terrain) return;
    setTileError(false);
    const fail = () => setTileError(true);
    const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>', maxZoom: 19,
    }).on('tileerror', fail).addTo(mapRef.current);
    return () => { tiles.remove().off('tileerror', fail); };
  }, [showOsm, terrain]);

  const raster = terrain?.layers[layer];
  const resultLegend = resultLayer === 'depth' && sim.result ? {breaks:sim.result.breaks_m,palette:sim.result.palette,unit:'m',method:''} :
    resultLayer === 'depth' ? undefined : sim.result?.layers?.[resultLayer];
  const baseToggle = <label className="base"><input type="checkbox" checked={osm} disabled={!terrain} onChange={e => setOsm(e.target.checked)} /> Mapa base OpenStreetMap</label>;
  function navigate(next:Tab) {
    if (next === tab) return;
    cancelZone();
    pointByTab.current[tab]=selected;
    clearSelection();
    setSelected(pointByTab.current[next]);
    setPlayingRun(undefined);
    setTab(next);
  }
  function configureProcessing() {
    navigate('processing');
    window.scrollTo(0,0);
    requestAnimationFrame(()=>document.querySelector<HTMLSelectElement>('.process-layout select')?.focus({preventScroll:true}));
  }
  return <>
    <ResultManager sim={allRuns} />
    <header className="top"><div className="mark"><Mountain size={23} aria-hidden /></div>
      <div className="brand">ChacoFlood</div><span className="top-note">Proyecto académico</span></header>
    <main>
      <nav className="views" aria-label="Secciones de ChacoFlood">{(Object.keys(tabs) as Tab[]).map(key =>
        <button key={key} type="button" aria-current={tab === key ? 'page' : undefined} onClick={() => navigate(key)}>{tabs[key]}</button>)}</nav>
      <div className="intro"><p className="place-label"><MapPinned size={15} aria-hidden /> Yacuiba · Tarija, Bolivia</p>
        <h1>{tabs[tab]}</h1><p className="subtitle">{tab === 'terrain' ? 'Explora el relieve de Yacuiba y su entorno transfronterizo.' : isDrain ? 'Traza una transferencia hipotética y compara dónde baja el agua y dónde vuelve a acumularse.' : isFlood
          ? 'Lluvia hipotética sobre terreno real. El modelo explora la escorrentía y no está calibrado para predecir eventos en Yacuiba.'
          : 'Consulta cómo se repartió el dominio y qué calculó cada proceso.'}</p></div>
      {tab === 'processing' && <Processing sim={sim} />}
      <div className="workspace" style={tab === 'processing' ? {display:'none'} : undefined}>
        <aside aria-label={isFlood ? 'Escenario y controles del mapa' : 'Controles y datos del terreno'}>
           {tab==='flood' && <ScenarioForm sim={sim} onProcessing={configureProcessing} />}
           <DrainConfiguration d={drain} sim={allRuns} zone={zone} onProcessing={configureProcessing} active={isDrain} />
           {isFlood ? <><section><h2><Layers2 size={16} aria-hidden /> Capas de resultados</h2>
            {isDrain ? <DrainViews d={drain} /> : <><RunPicker sim={sim} />
            <label className="base"><input type="checkbox" checked={showRegion} disabled={!region} onChange={e => {setShowRegion(e.target.checked);setPlayingRun(undefined);}} /> Ver región de lluvia configurada</label></>}
            {sim.resultError && <p className="form-error" role="alert">{sim.resultError}</p>}
            {sim.result && !difference ? <>
              <label className="field">Capa principal<select value={resultLayer} disabled={showRegion || !images} onChange={e => setResultChoice(e.target.value as ResultLayer)}>
                {(Object.keys(layerNames) as ResultLayer[]).map(k => <option key={k} value={k} disabled={k !== 'depth' && !sim.result?.layers?.[k]}>{layerNames[k]}{k !== 'depth' && !sim.result?.layers?.[k] ? ' (no disponible)' : ''}</option>)}
              </select></label>
              {showRegion ? <p className="muted">Naranja: celdas expuestas en el próximo escenario. Selección preliminar, no delimita una cuenca.</p> : !images ?
                <p className="muted">Imágenes desactivadas. Puedes consultar los datos y descargar GeoTIFF.</p> : resultLegend &&
                <div className="legend depth-legend"><span>{eventLayer ? 'Evento completo' : 'Instante seleccionado'} · {resultLayer === 'origin' ? '%' : resultLegend.unit}</span>
                  {resultLegend.breaks.map((v,i,a) => {
                    const f = resultLayer === 'origin' ? 100 : 1;
                    return <span key={v}><i style={{background:resultLegend.palette[i]}} /> {number(v*f,3)}{i === a.length-1 ? ' o más' : ` a < ${number(a[i+1]*f,3)}`}</span>;
                  })}
                  {resultLegend.method && <small>{resultLegend.method}</small>}
                  {resultLayer === 'origin' && <small>El mapa muestra celdas con al menos 0,05 m. La consulta incluye láminas menores.</small>}
                  {resultLayer === 'depth' && <small>Secas, NoData y profundidades &lt; 0,05 m se muestran transparentes.</small>}
                </div>}
              <label className="base"><input type="checkbox" checked={showCurrents && !!sim.result.analysis?.vectors} disabled={showRegion || !sim.result.analysis?.vectors} onChange={e => setShowCurrents(e.target.checked)} /> Flechas de corriente{!sim.result.analysis?.vectors && ' (no disponibles)'}</label>
               {showCurrents && sim.result.analysis?.vectors && !showRegion && frame && <>
                 <label className="field">Densidad de corrientes<select value={density} onChange={e => setDensity(e.target.value as Density)}><option value="low">Baja</option><option value="normal">Normal</option><option value="detailed">Detallada</option></select></label>
                <p className="muted">{frame.time_s === 0 ? 'Sin intervalo en el estado inicial.' : `Promedio: ${timestamp(sim.result.frames[frameIndex-1]?.time_s ?? 0)} a ${timestamp(frame.time_s)}.`} Longitud: magnitud del tránsito. Círculo: actividad sin dirección neta clara.</p>
                <label className="field">Umbral visual (m³/s)<input type="number" min="0" max="1000000" step="any" defaultValue={flowThreshold} onChange={e => {const n=e.target.valueAsNumber; if (n >= 0 && n <= 1e6) setFlowThreshold(n);}} /></label>
              </>}
              <label className="base"><input type="checkbox" checked={pixelated} onChange={e => setPixelated(e.target.checked)} /> Mostrar celdas sin suavizado</label>
            </> : !showRegion && !difference && <p className="muted">Selecciona o ejecuta una simulación para ver resultados.</p>}
             <label className="base"><input type="checkbox" checked={relief} onChange={e => setRelief(e.target.checked)} /> Mostrar relieve</label>
            {baseToggle}</section></> : <section><h2><Layers2 size={16} aria-hidden /> Capas del terreno</h2>
            <label className="field">Capa de terreno<select value={layer} disabled={!terrain} onChange={e => setLayer(e.target.value as Layer)}>
              {(Object.keys(labels) as Layer[]).map(key => <option key={key} value={key} disabled={!terrain?.layers[key]}>{labels[key]}</option>)}
            </select></label>
            {raster?.breaks ? <div className="legend depth-legend">
              {raster.breaks.map((v,i,a) => <span key={v}><i style={{background:raster.palette[i]}} /> {layer === 'd8' ? ['Sin descenso','E','SE','S','SO','O','NO','N','NE'][v] : `${v}${i === a.length-1 ? '+' : ` a < ${a[i+1]}`} celdas`}</span>)}
              <small>Tendencia del relieve. D8 no resuelve planos ni depresiones y no delimita cuencas definitivas.</small>
            </div> : raster && <div className="legend"><span>{labels[layer]} {layer === 'elevation' ? '(m)' : '(°)'}</span>
              <div className="ramp" style={{ background: `linear-gradient(90deg, ${raster.palette.join(',')})` }} />
              <div className="range"><span>{fmt(raster.min)}</span><span>{fmt(raster.max)}{layer === 'slope' ? '+' : ''}</span></div>
            </div>}
            {baseToggle}
          </section>}
          <section aria-live="polite"><h2><Crosshair size={16} aria-hidden /> Consulta de punto</h2>
             {difference && <p className="muted">{sameDepthTime?'La consulta muestra valores de la intervención.':'Diferencia de profundidad no disponible: los escenarios no guardaron el mismo instante.'}</p>}
            {isFlood && selected && flood ? <><dl className="sample"><div><dt>Profundidad del instante</dt><dd>{number(flood.depth_m,4)} m</dd></div>
              <div><dt>Agua en la celda</dt><dd>{number(flood.volume_m3,3)} m³</dd></div>
              <div><dt>Instante</dt><dd>{timestamp(flood.time_s)}</dd></div>
              {flood.flow && flood.time_s > flood.flow.from_s && <div><dt>Tránsito medio</dt><dd>{number(flood.flow.activity_m3_s,5)} m³/s{flood.flow.bearing_grid_deg !== null && flood.flow.resultant_m3_s >= .12*flood.flow.activity_m3_s ? ` · ${number(flood.flow.bearing_grid_deg,1)}° de malla` : ''}</dd></div>}
              <div className="coords"><dt>Latitud, longitud</dt><dd>{selected[0].toFixed(5)}, {selected[1].toFixed(5)}</dd></div></dl>
              {flood.sources ? <dl className="sample">{flood.sources.map(s => <div key={s.name}><dt>{sourceNames[s.name]}</dt><dd>{number(100*s.fraction,1)} % · {number(s.volume_m3,3)} m³</dd></div>)}</dl> :
                <p className="muted">{flood.sources === null ? 'Procedencia no aplicable: agua insuficiente.' : 'Procedencia no disponible.'}</p>}
              {(flood.peak !== undefined || flood.transit !== undefined) && <details className="balance"><summary>Indicadores de la celda en el evento</summary><dl className="sample">
                {flood.peak !== undefined && <><div><dt>Profundidad máxima</dt><dd>{number(flood.peak,4)} m</dd></div>
                  <div><dt>Llegada al umbral</dt><dd>{flood.arrival == null ? 'No alcanzado' : timestamp(flood.arrival)}</dd></div>
                  <div><dt>Duración total</dt><dd>{timestamp(flood.duration ?? 0)}</dd></div></>}
                {flood.transit !== undefined && <div><dt>Flujo acumulado</dt><dd>{number(flood.transit,3)} m³</dd></div>}
              </dl></details>}
            </> :
              !isFlood && sample ? <dl className="sample"><div><dt>Elevación</dt><dd>{fmt(sample.elevation_m, 1)} m</dd></div>
              <div><dt>Pendiente</dt><dd>{sample.slope_deg === null ? 'Sin datos' : `${fmt(sample.slope_deg, 1)}°`}</dd></div>
              <div className="coords"><dt>Latitud, longitud</dt><dd>{sample.lat.toFixed(5)}, {sample.lon.toFixed(5)}</dd></div></dl>
               : <p className="muted">{sampleMessage}</p>}
            {selected && <button className="quiet" type="button" onClick={clearSelection}>Limpiar selección</button>}
          </section>
          {terrain && !isFlood && <section className="source"><h2>Fuente y resolución</h2>
            <a href={terrain.source.catalog} target="_blank" rel="noreferrer">{terrain.source.name} <ExternalLink size={12} aria-hidden /></a>
            <p>{terrain.source.credit}<br />{terrain.source.license} · {terrain.source.vertical}</p>
            <p>{terrain.cell_m} m por celda · {terrain.crs}<br />{fmt(terrain.grid.rows)} filas × {fmt(terrain.grid.cols)} columnas</p>
          </section>}
        </aside>
        <div className="map-column"><div className="map-rail"><section className="map-card map-sticky" aria-label={isFlood ? 'Mapa de resultados' : 'Mapa de diagnóstico territorial'}>
          <div className="map-toolbar"><span><ScanLine size={16} aria-hidden /> Dominio preliminar</span>{terrain &&
            <button type="button" onClick={() => domainRef.current && mapRef.current?.fitBounds(domainRef.current, { padding: [26,26] })}>Centrar dominio</button>}</div>
           <div className={`map-frame${isFlood?' result-map':''}${selectingZone || (isDrain && drain.drawing)?' drawing-map':''}${selectingZone?' target-drawing':''}`}>
            {terrain ? <div ref={container} className="map" tabIndex={0} aria-label={selectingZone?'Mapa de Yacuiba. Arrastra para dibujar la zona objetivo.':isDrain && drain.drawing?'Mapa de Yacuiba. Pulsa Enter para marcar el centro.':'Mapa de Yacuiba. Pulsa Enter para consultar el centro.'} />
              : <div className="map-empty" role={error ? 'alert' : 'status'}>{error || 'Cargando terreno…'}</div>}
             {(layerError || (isFlood && (imageFailed || currentsError || (!isDrain && regionError))) || (osm && tileError)) && <p className="map-error" role="status">{layerError ? 'No se pudo cargar la capa local.' : isFlood && imageFailed ? 'No se pudo cargar la capa del resultado.' : isFlood && currentsError ? 'No se pudieron cargar las corrientes.' : !isDrain && regionError ? 'No se pudo cargar la máscara de lluvia.' : 'OpenStreetMap no está disponible. Puedes activar el relieve local.'}</p>}
             {selectingZone && <div className="target-instructions"><span>{zoneError || 'Arrastra con el botón izquierdo para dibujar la zona.'}</span><button type="button" className="quiet" onClick={cancelZone}>Cancelar (Esc)</button></div>}
          </div>
           <div className="map-key"><span><i /> Dominio de simulación</span><span><i className="dashed" /> Área de interés</span>
             {isDrain && drain.automatic && drain.targetBounds && <span><i className="target-key" /> Zona objetivo{drain.target?.error?' no válida':''}</span>}
             {showAuthorized && <span><i className="authorized-key" /> Región autorizada</span>}
            {isDrain && !!route?.length && <>
              <span><i style={{borderTop:'3px solid #007872'}} /> Captación</span>
              {(drawnGeometry?.conveyance_vertices?.length || drain.captureEnd!==null) ? <span><i className="drain-line" /> Conducción</span> : null}
              <span><b className="outlet-key" aria-hidden /> Descarga</span>
              <button className="quiet" type="button" onClick={()=>mapRef.current?.fitBounds(L.latLngBounds(route.map(toLatLon)),{padding:[36,36],maxZoom:17})}>Centrar trazado</button>
            </>}
            {terrain && <span className="map-area">{fmt(resultDomain ? resultDomain.grid.valid_cells*resultDomain.grid.cell_m**2/1e6 : terrain.grid.area_km2,1)} km²</span>}</div>
          {isFlood && frame && clockId && simId && sim.result && sim.viewed && <>
            <div className="timeline">
              <button className="quiet" type="button" disabled={last === 0 || showRegion} onClick={() => {
                if (!playing && frameIndex === last) setTimeChoice({id:clockId,index:0});
                setPlayingRun(playing ? undefined : clockId);
              }}>{playing ? 'Pausar' : 'Reproducir'}</button>
              <button className="quiet" type="button" disabled={frameIndex === 0} onClick={() => {setPlayingRun(undefined);setTimeChoice({id:clockId,index:frameIndex-1});}}>Anterior</button>
              <button className="quiet" type="button" disabled={frameIndex === last} onClick={() => {setPlayingRun(undefined);setTimeChoice({id:clockId,index:frameIndex+1});}}>Siguiente</button>
              <label>Instante <input type="range" min={0} max={Math.max(1,last)} value={frameIndex} disabled={last === 0}
                aria-valuetext={timestamp(frame.time_s)} onChange={e => {setPlayingRun(undefined); setTimeChoice({id:clockId,index:Number(e.target.value)});}} /></label>
              <output>{timestamp(frame.time_s)}</output>{!difference ? <a href={`${layerPath}.tif`}>GeoTIFF</a> : drain.kind !== 'extent' && sameDepthTime && <a href={`/api/simulations/${drain.alternative?.id}/differences/${drain.kind}/${drain.kind==='depth'?frameIndex:0}.tif`}>GeoTIFF de diferencias</a>}
            </div>
             {!difference && <div className="map-toolbar maxima-toolbar">
               <label>Ámbito <select value={maxScope} onChange={e=>(isDrain?setDrainAoi:setAoi)(e.target.value==='aoi')}><option value="domain">Dominio</option><option value="aoi" disabled={!frame.aoi}>Área de interés</option></select></label>
               <button type="button" title="Busca la celda más profunda en el estado guardado que se muestra." onClick={() => void locate(false)}>Localizar mayor profundidad actual</button>
               <button type="button" title={sim.result.analysis?.temporal?'Busca la celda que alcanzó la mayor profundidad durante todo el evento.':'El resultado no incluye indicadores temporales.'} disabled={!sim.result.analysis?.temporal} onClick={() => void locate(true)}>Localizar mayor profundidad del evento</button></div>}
             {maximumError && <p className="form-error" role="status">{maximumError}</p>}
             {!difference && maximum && <p className="muted maximum-reading" role="status">
               <strong>Máximo {maximum.event?'del evento':'del instante'}:</strong> {number(maximum.depth_m,4)} m · {maximum.scope==='aoi'?'Área de interés':'Dominio'}<br />
               {maximum.lat.toFixed(5)}, {maximum.lon.toFixed(5)} · {maximum.time_s===null?'instante no registrado':`a los ${timestamp(maximum.time_s)}`}
               {maximum.event && maximum.time_s!==frame.time_s && <>. El mapa sigue en {timestamp(frame.time_s)}.</>}
             </p>}
           </>}
         </section></div>
         {isFlood && frame && sim.result && sim.viewed && <div className="map-card map-details">
           {isDrain && drain.alternative ? <DrainComparison d={drain} frame={frameIndex} aoi={drainAoi} setAoi={setDrainAoi} /> : <Indicators frame={frame} result={sim.result} run={sim.viewed} aoi={isDrain?drainAoi:aoi} setAoi={isDrain?setDrainAoi:setAoi} />}
         </div>}
         </div>
      </div>
      <footer>Uso académico y exploratorio. Los datos de terreno no constituyen una predicción de inundaciones.</footer>
    </main>
  </>;
}

createRoot(document.getElementById('root')!).render(<App />);
