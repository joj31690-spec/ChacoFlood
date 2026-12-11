import { useEffect, useState } from 'react';
import { api, Balance, ExecutionSelector, Help, executionLabel, number, regionNames, root, RunStatus, sourceNames, timestamp, VisibleRun } from './simulation';
import type { Result, Run, Simulation } from './simulation';
import { bytes, ManageResults } from './results';

type XY = [number,number];
type Discharge = 'internal' | 'external';
export type Geometry = { vertices:XY[]; capture_cells:number[]; capture_centers:XY[]; outlet_center:XY;
  length_m:number; start_m:number; end_m:number; drop_m:number; ascending_segments:number; max_step_rise_m:number;
  capacity_m3_s:number; discharge:Discharge; idealized_ascent:boolean; geometry_key?:string; capture_end?:number|null;
  capture_vertices?:XY[]; conveyance_vertices?:XY[]; capture_length_m?:number; conveyance_length_m?:number;
  cumulative_rise_m?:number; profile?:{from_m:number;to_m:number;elevation_m:number;capture:boolean}[];
  suggestion?:{samples:number;max_m3:number|null;capacity_m3_s:number|null;time_s:number|null;sample_sources_m3?:number[]};
  screening?:{sector:{id:number;area_m2:number;peak_m:number;duration_s:number};sector_center:{lat:number;lon:number};interception:XY;outside_target:boolean} };
export type Difference = 'depth' | 'peak' | 'duration' | 'extent';
type View = 'reference' | 'intervention' | 'difference';
type Change = { reference:number; intervention:number; delta:number; reduction_pct:number|null };
type Scope = {event_m2:Change; simultaneous_m2:(Change & {samples_only?:boolean})|null; new_m2:number; relieved_m2:number; aggravated_m2:number; peak_m:Change; duration_s:Change; stored_m3:Change};
export type Assessment = {scopes:Record<string,Scope|null>;outlet_radius_m:number;depth_change_m:number;duration_change_s:number};
type Criteria = {min_reduction_m2:number;min_reduction_pct?:number|null;max_harm_m2:number};
type Plan = {token:string;evaluations:number;estimate:number;space:{usable:number};baseline_flood_m2:number|null;settings:Criteria;rejected:{territory:number};entries:{geometry:Geometry;capacities:number[]}[]};
type Attempt = {id?:string;candidate:number;capacity_m3_s:number;status?:string;error?:string;satisfies?:boolean;failures?:string[];metrics?:Assessment['scopes']};
type Batch = {id:string;reference_id:string;status:string;stop_requested:boolean;evaluations:number|null;current:Attempt|null;attempts:Attempt[];ranking:string[];settings?:Criteria;legacy?:boolean};
export type TargetBounds = [number,number,number,number];
type TargetPreview = {cells:number;area_m2:number;cell_m:number;clipped:boolean;bounds:TargetBounds};
type ZoneControls = {capture:()=>void; draw:()=>void; clear:()=>void; cancel:()=>void; drawing:boolean; error:string};
const capacityFormat = new Intl.NumberFormat('es-BO',{maximumSignificantDigits:3});
const capacityInputFormat = new Intl.NumberFormat('en-US',{maximumSignificantDigits:3,useGrouping:false});
const flowRate = (v:number) => capacityFormat.format(v);
type Comparison = { time_s:number; threshold_m:number; event_flood_m2:Change; simultaneous_m2:Change; simultaneous_exact:boolean;
  new_m2:number; relieved_m2:number; both_m2:number; dry_m2:number; peak_m:Change; max_duration_s:Change;
  first_arrival_s:[number|null,number|null]; evacuated_m3:Change|null; stored_by_source_m3:(number[]|null)[];
  instant: { flood_m2:Change; max_m:Change; stored_m3:Change }|null };

export function useDrainage(sim: Simulation) {
  const [referenceId,setReferenceId] = useState('');
  const [alternativeId,setAlternativeId] = useState('');
  const [view,setView] = useState<View>('reference');
  const [kind,setKind] = useState<Difference>('peak');
  const [cutoffs,setCutoffs] = useState({depth:.01,peak:.01,duration:10,extent:0});
  const [vertices,setVertices] = useState<XY[]>([]);
  const [drawing,setDrawing] = useState<'route'|'outlet'>();
  const [finished,setFinished] = useState(false);
  const [capacity,setCapacity] = useState('');
  const [capacityFromResult,setCapacityFromResult] = useState(false);
  function updateCapacity(text:string,fromResult=false) {setCapacity(text);setCapacityFromResult(fromResult);}
  const [discharge,setDischarge] = useState<Discharge>('internal');
  const [ascent,setAscent] = useState(false);
  const [showCells,setShowCells] = useState(false);
  const [automatic,setAutomatic] = useState(()=>{
    try { return localStorage.getItem('chacoflood.drainage-mode')!=='manual'; } catch { return true; }
  });
  useEffect(()=>{
    try { localStorage.setItem('chacoflood.drainage-mode',automatic?'automatic':'manual'); } catch { /* keep session state */ }
  },[automatic]);
  const [captureEnd,setCaptureEnd] = useState<number|null>(null);
  const [evacuation,setEvacuation] = useState(300);
  const [sources,setSources] = useState(false);
  const [profile,setProfile] = useState<'alternatives'|'complete'>('alternatives');
  const [batch,setBatch] = useState<Batch>();
  const [plannedGeometry,setPlannedGeometry] = useState<Geometry>();
  const [targetBounds,setTargetBounds] = useState<TargetBounds>();
  const [outside,setOutside] = useState(false);
  const [outsideM,setOutsideM] = useState(180);
  const [restrictAoi,setRestrictAoi] = useState(false);
  const [preview,setPreview] = useState<{key:string; data?:Geometry; error?:string}>();
  const [requested,setRequested] = useState<{id:string; replay:boolean}>();
  const references = sim.history.filter(r => !r.drainage && !r.scenario.urban);
  const reference = references.find(r => r.id === referenceId) ?? references[0];
  const targetUrl = reference && targetBounds ? `${root}/${reference.id}/drainage/target?${new URLSearchParams(
    Object.fromEntries(['w','s','e','n'].map((k,i)=>[k,String(targetBounds[i])]))
  )}` : '';
  const [targetStatus,setTargetStatus] = useState<{url:string;data?:TargetPreview;error?:string}>();
  useEffect(()=>{
    if (!automatic || !targetUrl) return;
    const abort=new AbortController();
    api<TargetPreview>(targetUrl,{signal:abort.signal}).then(data=>{
      if (!abort.signal.aborted) setTargetStatus({url:targetUrl,data});
    }).catch(e=>{if (!abort.signal.aborted) setTargetStatus({url:targetUrl,error:e.message});});
    return ()=>abort.abort();
  },[targetUrl,automatic]);
  const target = targetStatus?.url===targetUrl ? targetStatus : undefined;
  useEffect(()=>{
    if (referenceId && referenceId!==reference?.id) {
      setReferenceId('');setAlternativeId('');setView('reference');
      setVertices([]);setFinished(false);setDrawing(undefined);setAscent(false);
    }
  },[referenceId,reference?.id]);
  const alternatives = sim.history.filter(r => r.reference_id === reference?.id);
  const alternative = alternatives.find(r => r.id === alternativeId) ?? alternatives[0];
  const loadedReference = useResult(reference?.id), loadedAlternative = useResult(alternative?.id);
  const referenceResult = loadedReference?.data;
  const alternativeResult = loadedAlternative?.data;
  const candidate = view !== 'reference' && !!alternative;
  const displayRun = candidate ? alternative : reference;
  const displayResult = candidate ? alternativeResult : referenceResult;
  const displayError = (candidate ? loadedAlternative : loadedReference)?.error;
  const difference = view === 'difference' && !!alternative;
  const analysis = referenceResult?.analysis;
  const needsReplay = !!referenceResult && (!analysis?.temporal || (automatic && !analysis.transit && !analysis.vectors));
  const cutoff = cutoffs[kind];
  const validCapacity = capacity.trim() !== '' && Number.isFinite(Number(capacity)) && Number(capacity)>=0 && Number(capacity)<=1e6;
  const previewBody = reference && finished && vertices.length>=2 && Number.isFinite(evacuation)
    ? JSON.stringify({vertices,capacity_m3_s:0,discharge,capture_end:captureEnd,evacuation_s:evacuation}) : '';
  const previewKey = previewBody && `${reference?.id}:${previewBody}`;
  useEffect(() => {
    if (!previewKey || !previewBody || !reference) return;
    const abort = new AbortController();
    api<Geometry>(`${root}/${reference.id}/drainage/preview`,post(previewBody,abort.signal))
      .then(data => {if (!abort.signal.aborted) setPreview({key:previewKey,data});})
      .catch(e => {if (!abort.signal.aborted) setPreview({key:previewKey,error:e.message});});
    return () => abort.abort();
  }, [previewKey,previewBody,reference?.id]);
  useEffect(() => {
    if (!requested || sim.run?.id !== requested.id || sim.run.status !== 'complete') return;
    if (requested.replay) {setReferenceId(requested.id);setView('reference');}
    else {setAlternativeId(requested.id);setView('difference');}
    setRequested(undefined);
  }, [requested,sim.run]);
  const validated = preview?.key === previewKey ? preview : undefined;
  const input = {vertices,capacity_m3_s:capacity === '' ? 0 : Number(capacity),discharge,capture_end:captureEnd,
    evacuation_s:evacuation,idealized_ascent:ascent,ascent_geometry:ascent ? validated?.data?.geometry_key : undefined};
  const batchRunning = batch?.status==='running';
  useEffect(()=>{
    const controller=new AbortController();
    api<Batch|null>(`${root}/drainage/search/latest`,{signal:controller.signal}).then(state=>{
      if (state && !controller.signal.aborted) setBatch(current=>current ?? state);
    }).catch(()=>{});
    return ()=>controller.abort();
  },[]);
  useEffect(()=>{
    if (!batch?.id || !batchRunning) return;
    let timer:number|undefined;
    const controller = new AbortController();
    const poll = async()=>{
      try {
        const state = await api<Batch>(`${root}/drainage/search/${batch.id}`,{signal:controller.signal});
        if (controller.signal.aborted) return;
        setBatch(state);
        await sim.refreshCatalog();
        if (state.status==='running' && !controller.signal.aborted) timer=window.setTimeout(poll,1000);
      } catch {
        if (!controller.signal.aborted) timer=window.setTimeout(poll,2000);
      }
    };
    timer=window.setTimeout(poll,600);
    return ()=>{controller.abort();window.clearTimeout(timer);};
  },[batch?.id,batchRunning]);
  function remove() { setVertices([]);setFinished(false);setDrawing(undefined);setAscent(false);setCaptureEnd(null);setPlannedGeometry(undefined); }
  function begin() { remove();setDrawing('route'); }
  function edit() {setAscent(false);setFinished(false);setVertices(v => v.slice(0,-1));setDrawing('route');}
  function undo() {
    if (captureEnd !== null && captureEnd>=vertices.length-2) setCaptureEnd(null);
    setAscent(false);setVertices(v => v.slice(0,-1));setFinished(false);setDrawing('route');
  }
  function add(lon:number,lat:number) {
    if (!drawing || vertices.length >= (drawing === 'outlet' ? 256 : 255)) return;
    setVertices(v => [...v,[lon,lat]]);
    if (drawing === 'outlet') {setFinished(true);setDrawing(undefined);}
  }
  function chooseReference(id:string) {setReferenceId(id);setAlternativeId('');setView('reference');setTargetBounds(undefined);remove();}
  function moveVertex(index:number, xy:XY) {setAscent(false);setVertices(v=>v.map((p,i)=>i===index?xy:p));}
  function editSaved(g:Geometry) {
    setVertices(g.vertices);setDrawing(undefined);setFinished(true);updateCapacity(String(g.capacity_m3_s),true);
    setDischarge(g.discharge);setAscent(false);setCaptureEnd(g.capture_end ?? null);setAutomatic(false);
  }
  async function run(replay:boolean) {
    if (!reference || !sim.scenario) return;
    const {mode,ranks,threads} = sim.scenario;
    const execution = {mode,ranks,threads};
    const next = await sim.launch(`${root}/${reference.id}/drainage${replay ? '/replay' : ''}`,replay ? execution : {...input,execution,profile,sources});
    if (next) setRequested({id:next.id,replay});
  }
  async function detail(id:string) {
    if (!sim.scenario) return;
    const {mode,ranks,threads}=sim.scenario;
    const next=await sim.launch(`${root}/${id}/drainage/detail`,{mode,ranks,threads});
    if (next) setRequested({id:next.id,replay:false});
  }
  return { references,reference,referenceResult,alternatives,alternative,alternativeResult,displayRun,displayResult,displayError,
    setAlternativeId,chooseReference,view,setView,difference,kind,setKind,cutoff,setCutoff:(value:number) => setCutoffs(v=>({...v,[kind]:value})),
    vertices,drawing,setDrawing,finished,begin,edit,undo,add,moveVertex,remove,capacity,updateCapacity,capacityFromResult,discharge,setDischarge,ascent,setAscent,
    showCells,setShowCells,editSaved,validated,needsReplay,validCapacity,run,detail,automatic,setAutomatic,input,
    captureEnd,setCaptureEnd,evacuation,setEvacuation,sources,setSources,profile,setProfile,batch,setBatch,batchRunning,plannedGeometry,setPlannedGeometry,targetBounds,setTargetBounds,target,targetUrl,
    outside,setOutside,outsideM,setOutsideM,restrictAoi,setRestrictAoi };
}

export type Drainage = ReturnType<typeof useDrainage>;

function post(body:string,signal?:AbortSignal):RequestInit {return {method:'POST',body,signal,headers:{'Content-Type':'application/json'}};}

function useResult(id?:string) {
  const [state,setState] = useState<{id:string; data?:Result; error?:string}>();
  useEffect(() => {
    if (!id) return;
    const abort = new AbortController();
    api<Result>(`${root}/${id}/result`,{signal:abort.signal}).then(data => {if (!abort.signal.aborted) setState({id,data});})
      .catch(e => {if (!abort.signal.aborted) setState({id,error:e.message});});
    return () => abort.abort();
  }, [id]);
  return state?.id === id ? state : undefined;
}

function title(r:Run) {
  if (r.name) return r.name;
  const s = r.scenario;
  return `${number(s.rain_mm_h)} mm/h · ${regionNames[s.rain_region ?? 'all']} · ${r.id.slice(0,6)}${r.replay_of ? ' · reproducida' : ''}`;
}

function Longitudinal({g}:{g:Geometry}) {
  if (!g.profile?.length) return null;
  let lo=g.start_m,hi=g.start_m;
  for (const p of g.profile) {lo=Math.min(lo,p.elevation_m);hi=Math.max(hi,p.elevation_m);}
  const x=(m:number)=>12+336*m/g.length_m, y=(m:number)=>76-64*(m-lo)/Math.max(.01,hi-lo);
  const lines={capture:[] as string[],conveyance:[] as string[],rise:[] as string[],drop:[] as string[]};
  for (const [i,p] of g.profile.entries()) {
    const left=x(p.from_m).toFixed(2), height=y(p.elevation_m).toFixed(2), prev=g.profile[i-1];
    (p.capture?lines.capture:lines.conveyance).push(`M${left} ${height}H${x(p.to_m).toFixed(2)}`);
    if (prev && prev.elevation_m!==p.elevation_m)
      (p.elevation_m>prev.elevation_m?lines.rise:lines.drop).push(`M${left} ${y(prev.elevation_m).toFixed(2)}V${height}`);
  }
  return <details className="advanced"><summary>Perfil longitudinal del DEM</summary>
    <svg width="100%" viewBox="0 0 360 88" role="img" aria-label={`Perfil escalonado de ${number(lo)} a ${number(hi)} metros`}>
      <path d="M12 8V79H348" stroke="#89958f" fill="none"/>
      <path d={lines.drop.join('')} stroke="#89958f" fill="none"/><path d={lines.rise.join('')} stroke="#c53f31" fill="none"/>
      <path d={lines.capture.join('')} stroke="#007872" strokeWidth="2" fill="none"/>
      <path d={lines.conveyance.join('')} stroke="#915026" strokeWidth="2" fill="none"/>
      <circle cx={x(g.length_m)} cy={y(g.end_m)} r="3" fill="#514797"/>
    </svg>
    <p className="muted">0 a {number(g.length_m,1)} m · cotas {number(lo,2)} a {number(hi,2)} m · ascenso acumulado {number(g.cumulative_rise_m ?? 0,2)} m.</p>
    <p className="muted">Verde: captación. Ocre: conducción. Rojo: ascenso. Violeta: descarga. El DEM no representa una rasante de obra.</p>
  </details>;
}

function RouteExplanation({g}:{g:Geometry}) {
  const s=g.screening;
  if (!s) return null;
  const coords=(lon:number,lat:number)=>`${lat.toFixed(5)}, ${lon.toFixed(5)}`;
  return <div className="muted">
    <p>Sector {s.sector.id}, cerca de {coords(s.sector_center.lon,s.sector_center.lat)}. En la referencia: {number(s.sector.area_m2)} m² inundados, pico de {number(s.sector.peak_m,3)} m y duración máxima de {number(s.sector.duration_s)} s.</p>
    <p>Intercepción estimada: {coords(...s.interception)}. Descarga interna: {coords(...g.outlet_center)}. Captación: {number(g.capture_length_m ?? 0)} m. Conducción: {number(g.conveyance_length_m ?? 0)} m.</p>
    <p>{s.outside_target?'Parte del recorrido queda fuera de la zona objetivo, dentro de la región autorizada.':'Todo el recorrido queda dentro de la zona objetivo.'} {g.ascending_segments?'El DEM indica ascensos; requiere una transferencia idealizada.':'El DEM no indica ascensos a esta resolución.'}</p>
  </div>;
}

const objectives = {
  balanced:'Equilibra la reducción neta en la zona objetivo con el área nueva o agravada en el dominio.',
  protection:'Prioriza la mayor reducción neta en la zona objetivo. Aún puede haber perjuicios.',
  minimal:'Entre las alternativas que cumplen, prioriza el recorrido más corto y después la menor capacidad. No estima el costo de obra.',
};

function TargetControls({d,zone}:{d:Drainage;zone:ZoneControls}) {
  return <fieldset className="target-controls"><legend>Zona objetivo</legend>
    <p className="muted">{d.targetBounds?'Usa el rectángulo capturado en el mapa.': 'Usa el área de interés predeterminada, distinta de la región de lluvia urbana.'}</p>
    <div className="drain-actions">
      <button type="button" className="quiet" disabled={!d.targetBounds && !zone.drawing && !zone.error} onClick={zone.clear}>Área de interés predeterminada</button>
      <button type="button" className="quiet" onClick={zone.capture}>Usar zona visible del mapa</button>
      {zone.drawing ? <button type="button" className="quiet" onClick={zone.cancel}>Cancelar selección</button> :
        <button type="button" className="quiet" onClick={zone.draw}>Seleccionar zona en el mapa{d.targetBounds?' de nuevo':''}</button>}
    </div>
    {zone.drawing && <p className="muted" role="status">Arrastra con el botón izquierdo del ratón. Pulsa Escape para cancelar.</p>}
    {zone.error && <p className="form-error" role="alert">{zone.error}</p>}
    {d.targetBounds && <div aria-live="polite">{d.target?.error ? <p className="form-error">{d.target.error}</p> : d.target?.data ?
      <p className="muted">{number(d.target.data.area_m2)} m² utilizados · {number(d.target.data.cells,0)} celdas válidas de {d.target.data.cell_m} m.
        {d.target.data.clipped && ' Solo se utiliza la zona sombreada: el resto cae fuera del dominio o no tiene datos.'}</p> : <p className="muted">Comprobando la zona…</p>}</div>}
    <Help label="la zona que quieres proteger">Por defecto, la captación, la conducción y la descarga quedan dentro de la zona objetivo. El área de interés orienta la búsqueda hacia Yacuiba, pero no identifica edificaciones ni uso del suelo.</Help>
  </fieldset>;
}

function SearchAlternatives({d,sim,manual=false,zone,onProcessing}:{d:Drainage;sim:Simulation;manual?:boolean;zone?:ZoneControls;onProcessing?:()=>void}) {
  const [objective,setObjective]=useState<keyof typeof objectives>('balanced');
  const [length,setLength]=useState(1800), [limit,setLimit]=useState(3);
  const [capacities,setCapacities]=useState(''),[factors,setFactors]=useState('0.5; 1; 2');
  const [gain,setGain]=useState(900),[harm,setHarm]=useState(9000),[ascents,setAscents]=useState(false);
  const [percent,setPercent]=useState(false),[gainPct,setGainPct]=useState<number>();
  const [plan,setPlan]=useState<{key:string;data:Plan}>(),[error,setError]=useState(''),[working,setWorking]=useState(false);
  const s=sim.scenario;
  const parse=(text:string)=>text.trim() ? text.split(';').map(v=>v.trim() ? Number(v.trim().replace(',','.')) : NaN) : [];
  const options={execution:s && {mode:s.mode,ranks:s.ranks,threads:s.threads},objective:manual?'capacity':objective,
    max_length_m:length,candidates:manual?1:limit,capacities:parse(capacities),multipliers:parse(factors),evacuation_s:d.evacuation,
    min_reduction_m2:percent?900:gain,min_reduction_pct:percent?gainPct:undefined,max_harm_m2:harm,allow_ascent:ascents,sources:d.sources,
    proposal:manual?d.input:undefined,target_bounds:manual?undefined:d.targetBounds,
    outside_m:!manual && d.outside?d.outsideM:0,restrict_to_aoi:!manual && !d.outside && d.restrictAoi};
  const key=JSON.stringify([d.reference?.id,options]);
  const p=plan?.key===key ? plan.data : undefined;
  const b=d.batch?.reference_id===d.reference?.id ? d.batch : undefined;
  const url=`${root}/${d.reference?.id}/drainage/search`;
  const action=async(fn:()=>Promise<void>)=>{setWorking(true);setError('');try{await fn();}catch(e){setError((e as Error).message);}finally{setWorking(false);}};
  const disabled=working||d.batchRunning||d.needsReplay||!sim.canLaunch||!d.referenceResult||
    (percent && !(gainPct && gainPct>0 && gainPct<=100)) ||
    (!manual && d.outside && !(d.outsideM>=d.referenceResult.grid.cell_m && d.outsideM<=600)) ||
    (!manual && (!!zone?.drawing || (!!d.targetBounds && !d.target?.data))) ||
    (manual && (!d.validated?.data || (!!d.validated.data.ascending_segments && !d.ascent)));
  const finished=b?.attempts.filter(e=>e.status==='complete').length ?? 0;
  const wanted=b?.ranking.map(id=>b.attempts.find(e=>e.id===id)!).concat(b.attempts.filter(e=>!e.id || !b.ranking.includes(e.id))) ?? [];
  return <div className="scenario">
    {!manual && <><label className="field">Objetivo de búsqueda<select value={objective} onChange={e=>setObjective(e.target.value as keyof typeof objectives)}>
      <option value="balanced">Equilibrado</option><option value="protection">Mayor protección</option><option value="minimal">Menor intervención</option>
    </select></label><p className="muted" aria-live="polite">{objectives[objective]}</p>{zone && <TargetControls d={d} zone={zone}/>}</>}
    <details className="advanced"><summary>Opciones {manual?'de capacidad':'avanzadas'}</summary>
      {!manual && <><label className="field">Longitud máxima (m)<input type="number" min="1" max="4000" value={length || ''} onChange={e=>setLength(e.target.valueAsNumber)}/></label>
      <label className="base"><input type="checkbox" checked={d.outside} onChange={e=>{d.setOutside(e.target.checked);d.setPlannedGeometry(undefined);}}/> Permitir intercepción fuera de la zona seleccionada</label>
      {d.outside ? <><label className="field">Extensión exterior máxima (m)<input type="number" min={d.referenceResult?.grid.cell_m ?? 30} max="600" value={d.outsideM || ''} onChange={e=>{d.setOutsideM(e.target.valueAsNumber);d.setPlannedGeometry(undefined);}}/></label>
        <p className="muted">La franja ocre se mide en pasos de celda desde la zona objetivo. El beneficio se mide en la zona objetivo y la descarga permanece dentro del dominio.</p></> :
        <label className="base"><input type="checkbox" checked={d.restrictAoi} onChange={e=>{d.setRestrictAoi(e.target.checked);d.setPlannedGeometry(undefined);}}/> Limitar recorridos a la intersección con el área de interés</label>}
      <ExecutionSelector sim={sim} onProcessing={onProcessing}/>
      <label className="field">Máximo de recorridos<input type="number" min="1" max="6" value={limit || ''} onChange={e=>setLimit(e.target.valueAsNumber)}/></label>
      <label className="field">Plazo hipotético (s)<input type="number" min="1" value={d.evacuation || ''} onChange={e=>d.setEvacuation(e.target.valueAsNumber)}/></label>
      <Help label="el plazo de evacuación">Se usa para estimar la capacidad sugerida a partir del agua almacenada en la referencia. No es un tiempo de viaje.</Help>
      <label className="base"><input type="checkbox" checked={ascents} onChange={e=>setAscents(e.target.checked)}/> Admitir ascensos como transferencia idealizada</label>
      <label className="base"><input type="checkbox" checked={d.sources} onChange={e=>d.setSources(e.target.checked)}/> Conservar procedencia final</label></>}
      <label className="field">Capacidades en m³/s, separadas por «;»<input value={capacities} placeholder="Usar factores de la sugerencia" onChange={e=>setCapacities(e.target.value)}/></label>
      <label className="field">Factores de la sugerencia, separados por «;»<input value={factors} onChange={e=>setFactors(e.target.value)}/></label>
      <label className="field">Unidad del objetivo de protección<select value={percent?'pct':'area'} onChange={e=>setPercent(e.target.value==='pct')}><option value="area">Superficie (m²)</option><option value="pct">Porcentaje de la superficie inundada de referencia</option></select></label>
      <label className="field">Reducción neta requerida en zona objetivo ({percent?'%':'m²'}){percent ?
        <input type="number" min="0" max="100" step="any" value={gainPct || ''} onChange={e=>setGainPct(e.target.valueAsNumber)}/> :
        <input type="number" min="1" value={gain || ''} onChange={e=>setGain(e.target.valueAsNumber)}/>}</label>
      <label className="field">Máximo de área nueva o agravada en el dominio (m²)<input type="number" min="0" value={Number.isFinite(harm)?harm:''} onChange={e=>setHarm(e.target.valueAsNumber)}/></label>
      <Help label="los criterios y capacidades">Se muestran primero los ensayos que cumplen los límites de reducción y perjuicio. El perjuicio suma el área nueva y la agravada. {manual && 'Después se ordena por capacidad.'} Si no indicas capacidades específicas, se multiplica la capacidad sugerida por los factores indicados.</Help>
    </details>
    <button className={manual?'quiet':'primary'} disabled={disabled} onClick={()=>void action(async()=>{
      setPlan(undefined);d.setPlannedGeometry(undefined);
      const data=await api<Plan>(`${url}/plan`,post(JSON.stringify(options)));
      setPlan({key,data});
    })}>{manual?'Buscar capacidad':'Buscar alternativas'}</button>
    {!manual && s && <p className="muted"><strong>Próxima evaluación:</strong> {executionLabel(s)}.</p>}
    {working && <p role="status">Preparando la búsqueda…</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {p && <><p className="muted">{p.baseline_flood_m2!==null && `Referencia inundada: ${number(p.baseline_flood_m2)} m². `}Reducción exigida: {number(p.settings.min_reduction_m2,2)} m²{p.settings.min_reduction_pct && ` (${number(p.settings.min_reduction_pct)} %)`}. Perjuicio máximo: {number(p.settings.max_harm_m2)} m².</p>
      {!!p.rejected?.territory && <p className="muted">Recorridos descartados antes de simular por incumplir los límites territoriales o de longitud: {p.rejected.territory}.</p>}
      {p.baseline_flood_m2!==null && d.referenceResult && p.baseline_flood_m2<=d.referenceResult.grid.cell_m**2 && <p className="muted">{p.baseline_flood_m2 ? 'La referencia solo registra una celda inundada en esta zona.' : 'La referencia no alcanza el umbral de inundación en esta zona.'}</p>}
    {p.evaluations===0 ? <p className="muted">No se encontraron alternativas que cumplan los criterios establecidos. No se ejecutó el motor. Revisa la superficie inundada, la región autorizada, la longitud o la capacidad.</p> : <>
      <p>{p.entries.length} recorridos · {p.evaluations} evaluaciones · {bytes(p.estimate)} estimados · perfil Evaluación de alternativas · {s && executionLabel(s)}</p>
      {p.entries.some(e=>(e.geometry.suggestion?.samples ?? 0)<2) && <p className="muted">La referencia no tiene una serie temporal suficiente. Las sugerencias usan solo los estados disponibles.</p>}
      {p.entries.map(({geometry,capacities},i)=><button className="quiet" key={i} aria-pressed={d.plannedGeometry===geometry} onClick={()=>d.setPlannedGeometry(geometry)}>
        Ver recorrido {i+1}: {number(geometry.length_m)} m · {capacities.map(flowRate).join(' / ')} m³/s{geometry.ascending_segments ? ' · con ascensos' : ''}{geometry.screening?.outside_target && ' · sale de la zona objetivo'}
      </button>)}
      {d.plannedGeometry && <RouteExplanation g={d.plannedGeometry}/>}
      {p.estimate>p.space.usable && <p className="form-error">El lote supera el espacio utilizable estimado.</p>}
      <button className="primary" disabled={disabled || p.estimate>p.space.usable} onClick={()=>void action(async()=>{
        d.setBatch(await api<Batch>(`${url}/start`,post(JSON.stringify({token:p.token}))));setPlan(undefined);d.setPlannedGeometry(undefined);
      })}>Evaluar lote</button>
    </>}</>}
    {b && <><p role="status">{finished}{b.evaluations!==null ? ` de ${b.evaluations}` : ''} evaluaciones completas · {b.attempts.filter(e=>e.status==='failed').length} fallidas.
      {b.current && ` En curso: recorrido ${b.current.candidate}, ${flowRate(b.current.capacity_m3_s)} m³/s.`}
      {b.status==='stopped' && ' Lote detenido.'}{b.status==='recovered' && ' Solo se muestran intentos conservados en el catálogo.'}</p>
      {b.status==='running' && <button className="quiet" disabled={working||b.stop_requested} onClick={()=>void action(async()=>d.setBatch(await api<Batch>(`${root}/drainage/search/${b.id}/stop`,post('{}'))))}>Detener después del intento actual</button>}
      {b.settings && <p className="muted">Criterios del lote: reducción de al menos {number(b.settings.min_reduction_m2,2)} m² y perjuicio de hasta {number(b.settings.max_harm_m2)} m².</p>}
      {b.legacy ? <p>Lote histórico. La búsqueda anterior no verificaba el recorrido completo respecto de la zona objetivo.</p> :
        b.status!=='running' && !b.ranking.length && <p>No se encontraron alternativas que cumplan los criterios establecidos.</p>}
      {!!wanted.length && <div className="table-scroll"><table><thead><tr><th>Recorrido</th><th>m³/s</th><th>Reducción objetivo</th><th>Estado</th></tr></thead><tbody>
        {wanted.map((e,i)=><tr key={i}>
          <td>{e.id && e.status==='complete' && sim.history.some(r=>r.id===e.id) ? <button className="quiet" aria-pressed={d.alternative?.id===e.id} onClick={()=>{d.remove();d.setAlternativeId(e.id!);d.setView('difference');}}>Ver {e.candidate}</button>:e.candidate}</td>
          <td>{flowRate(e.capacity_m3_s)}</td><td>{e.metrics?.target ? `${number(-e.metrics.target.event_m2.delta || 0)} m²`:'No disponible'}</td>
          <td>{e.status==='failed'?`Fallida: ${e.error ?? ''}`:e.satisfies?(e.id===b.ranking[0]?'Mejor entre las evaluadas':'Cumple'):
            e.failures?.map(reason=>reason==='benefit'?'Beneficio insuficiente':'Perjuicio excesivo').join(' · ') || 'Sin evaluación de criterios'}</td></tr>)}
      </tbody></table></div>}
    </>}
  </div>;
}

export function DrainConfiguration({d,sim,zone,onProcessing,active}: {d:Drainage;sim:Simulation;zone:ZoneControls;onProcessing:()=>void;active:boolean}) {
  const geometry = d.validated?.data;
  const s = d.reference?.scenario;
  const [capacityFocused,setCapacityFocused] = useState(false);
  const shownCapacity = d.capacityFromResult && !capacityFocused ? capacityInputFormat.format(Number(d.capacity)) : d.capacity;
  return <section className="drain-config" hidden={!active}><h2>Propuesta de drenaje</h2>
    <div className="segments" role="group" aria-label="Modalidad de drenaje">
      <button aria-pressed={d.automatic} onClick={()=>{if (!d.automatic) {d.remove();d.setAutomatic(true);}}}>Automática</button>
      <button aria-pressed={!d.automatic} onClick={()=>{zone.cancel();d.setAutomatic(false);d.setPlannedGeometry(undefined);}}>Manual</button>
    </div>
    <label className="field">Simulación de referencia<select value={d.reference?.id ?? ''} onChange={e=>{zone.clear();d.chooseReference(e.target.value);}}>
      {!d.references.length && <option value="">Sin simulaciones guardadas</option>}
      {d.references.map(r=><option value={r.id} key={r.id}>{title(r)}</option>)}
    </select></label>
    <ManageResults sim={sim}/>
    {!s ? <p className="muted">Ejecuta primero un escenario en Simulación de inundaciones.</p> : <>
      <details className="advanced"><summary>Condiciones de referencia</summary><p className="muted">{title(d.reference!)}. Lluvia de {number(s.rain_minutes)} min, evento de {number(s.total_minutes)} min y pérdidas de {number(s.loss_pct)} %.
        {' '}Profundidad inicial {number(s.initial_m,4)} m; conductancia {number(s.k,6)} m²/s; paso {number(s.dt_s)} s; borde {s.boundary === 'stage' ? `a ${number(s.stage_m)} m` : s.boundary === 'closed' ? 'cerrado' : 'libre'}; {s.save_s ? `guardado cada ${number(s.save_s)} s` : 'solo guardado final'}.
        {d.referenceResult && ` ${d.referenceResult.grid.rows} × ${d.referenceResult.grid.cols} celdas de ${d.referenceResult.grid.cell_m} m, ${d.referenceResult.grid.crs}; umbral ${number(d.referenceResult.threshold_m)} m.`}</p></details>
      {d.needsReplay && <><p className="muted">Faltan capas para la comparación. Reproduce esta referencia con sus condiciones originales y los análisis activos.</p>
        <button className="quiet" disabled={!sim.canLaunch} onClick={()=>void d.run(true)}>Reproducir referencia con análisis</button></>}
      {d.automatic ? <SearchAlternatives d={d} sim={sim} zone={zone} onProcessing={onProcessing}/> : <>
      <div className="drain-actions">
        {!d.drawing && !d.finished && <button className="quiet" onClick={d.begin}>Dibujar drenaje</button>}
        {d.drawing === 'route' && <button className="quiet" disabled={!d.vertices.length} onClick={()=>d.setDrawing('outlet')}>Marcar descarga</button>}
        {d.drawing && <><button className="quiet" disabled={!d.vertices.length} onClick={d.undo}>Deshacer punto</button><button className="quiet" onClick={d.remove}>Cancelar dibujo</button></>}
        {d.finished && !d.drawing && <><button className="quiet" onClick={d.edit}>Editar trazado</button><button className="quiet" onClick={d.remove}>Eliminar trazado</button></>}
      </div>
      {d.finished && <label className="field">Captación<select value={d.captureEnd ?? ''} onChange={e=>{d.setAscent(false);d.setCaptureEnd(e.target.value?Number(e.target.value):null);}}>
        <option value="">Continua</option>{d.vertices.slice(1,-1).map((_,i)=><option value={i+1} key={i}>Intercepción hasta el vértice {i+2}; después, conducción</option>)}
      </select></label>}
      {d.drawing && <p className="muted" role="status">{d.drawing==='route' ? 'Marca el inicio y los puntos intermedios en el mapa. Puedes arrastrar los vértices.' : 'Marca el punto de descarga en el mapa para finalizar.'}</p>}
      <label className="field">Capacidad hipotética (m³/s)<input type="number" min="0" max="1000000" step="any" placeholder="Sin valor predefinido" value={shownCapacity}
        onFocus={()=>setCapacityFocused(true)} onBlur={()=>setCapacityFocused(false)} onChange={e=>d.updateCapacity(e.target.value)} /></label>
      {!d.validCapacity && d.capacity!=='' && <p className="form-error">Introduce una capacidad entre 0 y 1.000.000 m³/s.</p>}
      <label className="field">Tipo de descarga<select value={d.discharge} onChange={e=>d.setDischarge(e.target.value as Discharge)}><option value="internal">Dentro del dominio</option><option value="external">Fuera, por el perímetro</option></select></label>
      {d.discharge==='external' && <p className="muted">La última celda debe estar en el perímetro. El modelo no calcula efectos fuera del dominio.</p>}
      {d.validated?.error && <p className="form-error" role="alert">{d.validated.error}</p>}
      {d.finished && <label className="field">Plazo hipotético de evacuación (s)<input type="number" min="1" max="86400" value={d.evacuation || ''} onChange={e=>d.setEvacuation(e.target.valueAsNumber)}/></label>}
      {geometry && <><p className="muted">{number(geometry.length_m,1)} m · {geometry.capture_cells.length} celdas de captación · cotas {number(geometry.start_m,1)} a {number(geometry.end_m,1)} m · desnivel {number(geometry.drop_m,1)} m.</p>
        <Longitudinal g={geometry}/>
        {geometry.suggestion && <><p className="muted">{geometry.suggestion.capacity_m3_s ? `Sugerencia: ${flowRate(geometry.suggestion.capacity_m3_s)} m³/s a partir de ${number(geometry.suggestion.max_m3!,2)} m³ simultáneos.` : 'Sin capacidad sugerida: falta información o no había agua almacenada en los instantes disponibles.'} {geometry.suggestion.samples<2 && 'No hay una serie temporal suficiente.'}</p>
        {geometry.suggestion.capacity_m3_s && geometry.suggestion.capacity_m3_s<=1e6 && <button className="quiet" onClick={()=>d.updateCapacity(String(geometry.suggestion!.capacity_m3_s),true)}>Usar capacidad sugerida</button>}
        {geometry.suggestion.sample_sources_m3 && <p className="muted">Procedencia del agua almacenada en ese cuadro: {geometry.suggestion.sample_sources_m3.map((v,i)=>`${Object.values(sourceNames)[i]} ${number(v,2)} m³`).join(' · ')}.</p>}
        <p className="muted">El máximo depende de los cuadros guardados. La estimación no incluye reposición futura ni el efecto del drenaje sobre el flujo. No es capacidad constructiva.</p></>}
        {!!geometry.ascending_segments && <><p className="form-error">El DEM muestra {geometry.ascending_segments} ascensos; el mayor salto es de {number(geometry.max_step_rise_m,2)} m. El trazado no se puede interpretar como una conducción por gravedad.</p>
          <label className="base"><input type="checkbox" checked={d.ascent} onChange={e=>d.setAscent(e.target.checked)} /> Acepto simular una transferencia idealizada</label></>}
      </>}
      <label className="field">Perfil de evaluación<select value={d.profile} onChange={e=>d.setProfile(e.target.value as 'alternatives'|'complete')}><option value="alternatives">Evaluación de alternativas</option><option value="complete">Simulación completa</option></select></label>
      <details className="advanced"><summary>Recursos para la próxima evaluación</summary><ExecutionSelector sim={sim} onProcessing={onProcessing}/></details>
      {d.profile==='alternatives' && <label className="base"><input type="checkbox" checked={d.sources} onChange={e=>d.setSources(e.target.checked)}/> Conservar procedencia final (cuatro matrices más)</label>}
      <button className="primary" disabled={d.batchRunning || !sim.canLaunch || !geometry || !d.validCapacity || d.needsReplay || (!!geometry.ascending_segments && !d.ascent)} onClick={()=>void d.run(false)}>Evaluar drenaje</button>
      {geometry && <SearchAlternatives d={d} sim={sim} manual/>}</>}
      {sim.scenario && <p className="muted"><strong>Próxima evaluación:</strong> {executionLabel(sim.scenario)}.</p>}
      <details className="advanced"><summary>Alcance del modelo</summary><p className="muted">La transferencia es instantánea y tiene un límite de caudal. No estima viaje, almacenamiento ni pérdidas en la conducción. No se verifican infraestructura, predios, permisos, fronteras ni seguridad de la descarga.</p></details>
      <RunStatus sim={sim} />
    </>}
  </section>;
}

export function DrainViews({d}: {d:Drainage}) {
  const geometry=d.alternative?.drainage;
  const attempt=d.batch?.attempts.find(a=>a.id===d.alternative?.id);
  const scopes=d.alternativeResult?.assessment?.scopes;
  return <div className="scenario">
    <VisibleRun run={d.displayRun} label={d.difference?'Intervención de la comparación':'Resultado en el mapa'}/>
    {!!d.alternatives.length && <>
      <label className="field">Intervención guardada<select value={d.alternative?.id ?? ''} onChange={e=>{d.setAlternativeId(e.target.value);d.setView('intervention');}}>
        {d.alternatives.map(r=><option value={r.id} key={r.id}>{r.name || `${flowRate(r.drainage?.capacity_m3_s ?? 0)} m³/s · ${number(r.drainage?.length_m ?? 0)} m · ${r.id.slice(0,6)}`}</option>)}
      </select></label>
      <label className="field">Escenario en el mapa<select value={d.view} onChange={e=>d.setView(e.target.value as View)}><option value="reference">Referencia</option><option value="intervention">Con drenaje</option><option value="difference">Mapa de diferencias</option></select></label>
      {d.alternative?.drainage && <button className="quiet" onClick={()=>d.editSaved(d.alternative!.drainage!)}>Editar una copia de la intervención</button>}
      {d.alternative?.scenario.profile==='alternatives' && <button className="quiet" disabled={d.batchRunning} onClick={()=>void d.detail(d.alternative!.id)}>Evaluar detalladamente</button>}
      {d.view!=='reference' && geometry?.screening && <details className="advanced"><summary>Sector protegido y efectos simulados</summary>
        <RouteExplanation g={geometry}/>
        <p className="muted">{number(geometry.length_m)} m · {flowRate(geometry.capacity_m3_s)} m³/s. {attempt?.satisfies?'Cumple los criterios del lote.':attempt?.failures?.map(reason=>reason==='benefit'?'Beneficio insuficiente.':'Perjuicio excesivo.').join(' ')}</p>
        {scopes?.target && <p className="muted">Reducción neta en la zona objetivo: {number(-scopes.target.event_m2.delta)} m².</p>}
        {scopes?.domain && <p className="muted">Dominio: {number(scopes.domain.new_m2)} m² nuevos y {number(scopes.domain.aggravated_m2)} m² agravados.</p>}
        {scopes?.outlet && <p className="muted">Entorno de descarga: {number(scopes.outlet.new_m2)} m² nuevos y {number(scopes.outlet.aggravated_m2)} m² agravados.</p>}
      </details>}
    </>}
    {(d.validated?.data || d.alternative?.drainage) && <label className="base"><input type="checkbox" checked={d.showCells} onChange={e=>d.setShowCells(e.target.checked)} /> Centros de celdas de captación</label>}
    {d.difference && <>
      <label className="field">Capa de diferencias<select value={d.kind} onChange={e=>d.setKind(e.target.value as Difference)}>
        <option value="peak">Profundidad máxima del evento</option><option value="depth">Profundidad en el mismo instante</option><option value="duration">Duración de inundación</option><option value="extent">Zonas inundadas durante el evento</option>
      </select></label>
      {d.kind !== 'extent' && <label className="field">Cambio mínimo visible ({d.kind==='duration'?'s':'m'})<input type="number" min="0" max="10800" step="any" key={d.kind} defaultValue={d.cutoff} onChange={e=>{const x = e.target.valueAsNumber;if (x>=0 && x<=10800) d.setCutoff(x);}} /></label>}
      <p className="muted">{d.kind==='peak' ? 'Los máximos de cada escenario pueden ocurrir en instantes distintos.' : d.kind==='extent' ? 'Se clasifica cada celda por si alcanzó el mismo umbral en algún momento.' : 'Diferencia = intervención − referencia.'}</p>
      <div className="legend depth-legend">{(d.kind==='extent' ? [['#687c9e','Inundada en ambos'],['#208e79','Deja de inundarse'],['#dc5936','Nueva zona inundada']]
        : [['linear-gradient(90deg,#89dfd3,#08716a)','Disminución'],['linear-gradient(90deg,#ffd0a3,#b93627)','Aumento']]).map(([color,label])=><span key={label}><i style={{background:color}} />{label}</span>)}
        <small>{d.kind==='extent'?'Transparente: seca en ambos.':`Transparente: sin cambio visible. Más oscuro: cambio mayor; cortes de ${d.kind==='duration'?'60 y 300 s':'0,05 y 0,20 m'}.`}</small></div>
    </>}
  </div>;
}

function Pair({label,value,unit,scale=1,digits=3}: {label:string;value:Change;unit:string;scale?:number;digits?:number}) {
  const percentage = value.reduction_pct;
  return <tr><th scope="row">{label}</th><td>{number(value.reference*scale,digits)} {unit}</td><td>{number(value.intervention*scale,digits)} {unit}</td>
    <td>{value.delta > 0 ? '+' : ''}{number(value.delta*scale,digits)} {unit}{percentage===null ? <small>Sin porcentaje: referencia cero</small> :
      <small>{percentage<0?'Aumento':percentage>0?'Reducción':'Sin variación'} · {number(Math.abs(percentage),2)} %</small>}</td></tr>;
}

export function DrainComparison({d,frame,aoi,setAoi}: {d:Drainage;frame:number;aoi:boolean;setAoi:(v:boolean)=>void}) {
  const [state,setState] = useState<{key:string;data?:Comparison;error?:string}>();
  const actualFrame = d.view==='reference' ? (d.alternativeResult?.frames.length ?? 1)-1 : frame;
  const url = d.alternativeResult && d.alternative?.id ? `${root}/${d.alternative.id}/comparison/${actualFrame}?scope=${aoi?'aoi':'domain'}` : '';
  useEffect(()=>{
    if (!url) return;
    const abort = new AbortController();
    api<Comparison>(url,{signal:abort.signal}).then(data=>{if (!abort.signal.aborted) setState({key:url,data});})
      .catch(e=>{if (!abort.signal.aborted) setState({key:url,error:e.message});});
    return ()=>abort.abort();
  },[url]);
  if (!url) return null;
  const shown = state?.key === url ? state : undefined;
  const c = shown?.data;
  const drain = d.alternativeResult?.drainage_summary;
  const geometry = d.alternative?.drainage;
  const fb = d.alternativeResult?.frames[actualFrame], fa = d.referenceResult?.frames.find(f=>f.time_s===fb?.time_s);
  const assessment=d.alternativeResult?.assessment;
  const check=d.alternativeResult?.detailed_check;
  return <div className="result-summary">
    <div className="summary-heading"><h2>Comparación con la referencia {d.reference?.id.slice(0,6)}</h2><div className="segments" role="group" aria-label="Área de comparación"><button aria-pressed={!aoi} onClick={()=>setAoi(false)}>Dominio</button><button aria-pressed={aoi} onClick={()=>setAoi(true)}>Área de interés</button></div></div>
    {shown?.error ? <p className="form-error" role="alert">{shown.error}</p> : !c ? <p className="muted">Consultando la comparación…</p> : <>
      <dl className="indicators"><div><dt>Transferido por el drenaje</dt><dd>{drain ? `${number(drain.captured_m3,1)} m³` : '—'}</dd></div>
        <div><dt>Nuevas zonas inundadas</dt><dd>{number(c.new_m2/1e6,4)} km²</dd></div><div><dt>Zonas que dejan de inundarse</dt><dd>{number(c.relieved_m2/1e6,4)} km²</dd></div></dl>
      <div className="table-scroll"><table><thead><tr><th>Indicador</th><th>Referencia</th><th>Con drenaje</th><th>Cambio</th></tr></thead><tbody>
        <Pair label="Superficie inundada durante el evento" value={c.event_flood_m2} unit="km²" scale={1e-6} digits={4} />
        <Pair label="Profundidad máxima del evento" value={c.peak_m} unit="m" />
         {c.instant ? <><Pair label={`Superficie inundada a ${timestamp(c.time_s)}`} value={c.instant.flood_m2} unit="km²" scale={1e-6} digits={4} />
         <Pair label={`Agua almacenada a ${timestamp(c.time_s)}`} value={c.instant.stored_m3} unit="m³" /></> : <tr><th>Comparación instantánea</th><td colSpan={3}>No disponible: la referencia no guardó el mismo instante.</td></tr>}
      </tbody></table></div>
      <p className="muted">Umbral: {number(c.threshold_m)} m en ambos escenarios. La superficie del evento reúne celdas que se inundaron en cualquier paso.</p>
      <details className="balance"><summary>Indicadores y balances</summary>
        <div className="table-scroll"><table><thead><tr><th>Indicador</th><th>Referencia</th><th>Con drenaje</th><th>Cambio</th></tr></thead><tbody>
          <Pair label={c.simultaneous_exact?'Máxima superficie simultánea (pasos del motor)':'Máxima superficie simultánea (solo instantes guardados)'} value={c.simultaneous_m2} unit="km²" scale={1e-6} digits={4} />
           {c.instant && <Pair label={`Profundidad máxima a ${timestamp(c.time_s)}`} value={c.instant.max_m} unit="m" />}
          <Pair label="Mayor duración por celda" value={c.max_duration_s} unit="min" scale={1/60} />
           {c.evacuated_m3 && <Pair label="Evacuado del dominio hasta el instante" value={c.evacuated_m3} unit="m³" />}
          <tr><th scope="row">Primera llegada al umbral</th>{c.first_arrival_s.map((v,i)=><td key={i}>{v === null ? 'No se alcanza' : timestamp(v)}</td>)}<td /></tr>
          {Object.values(sourceNames).map((name,i)=><tr key={name}><th scope="row">Agua almacenada: {name}</th>{c.stored_by_source_m3.map((v,j)=><td key={j}>{v?.[i]===undefined?'Sin datos':`${number(v[i],2)} m³`}</td>)}<td /></tr>)}
        </tbody></table></div>
        <p className="muted">En ambos escenarios: {number(c.both_m2/1e6,4)} km² inundados y {number(c.dry_m2/1e6,4)} km² secos durante todo el evento.</p>
        {geometry && <p className="muted">Trazado: {number(geometry.length_m,1)} m, {geometry.capture_cells.length} celdas y desnivel de {number(geometry.drop_m,1)} m. Capacidad: {flowRate(geometry.capacity_m3_s)} m³/s. {geometry.ascending_segments ? `${geometry.ascending_segments} ascensos del DEM; transferencia idealizada.` : 'Sin ascensos detectados a la resolución del DEM.'}</p>}
        {drain && <><p className="muted">Descarga interna: {number(drain.internal_m3,2)} m³. Descarga externa: {number(drain.external_m3,2)} m³. Caudal medio del evento: {number(drain.mean_m3_s,3)} m³/s. Captación durante {timestamp(drain.active_s)}; {drain.at_capacity_steps} pasos al límite. Utilización media: {drain.utilization_pct===null?'no aplicable':`${number(drain.utilization_pct,1)} %`}.</p>
          <p className="muted">{drain.source_m3?.map((v,i)=>`${Object.values(sourceNames)[i]}: ${number(v,2)} m³`).join(' · ')}. El volumen transferido puede incluir recirculación.</p>
          <a href={`${root}/${d.alternative?.id}/drainage/series`} target="_blank" rel="noreferrer">Serie por paso del drenaje</a></>}
        {fa && <><p className="muted">Referencia</p><Balance frame={fa} /></>}{fb && <><p className="muted">Intervención</p><Balance frame={fb} /></>}
      </details>
    </>}
    {assessment && <details className="balance"><summary>Consecuencias por zona</summary>
      <p className="muted">Entorno de descarga: radio de {assessment.outlet_radius_m} m. Agravamiento en celdas ya inundadas: aumento de pico de al menos {assessment.depth_change_m} m o de duración de al menos {assessment.duration_change_s} s.</p>
      <div className="table-scroll"><table><thead><tr><th>Zona</th><th>Área del evento (m²)</th><th>Máx. simultánea (m²)</th><th>Nueva / aliviada / agravada (m²)</th><th>Cambio de pico (m)</th><th>Cambio de duración máx. (s)</th><th>Cambio de volumen final (m³)</th></tr></thead><tbody>
        {Object.entries({target:'Zona objetivo',outside:'Resto del dominio',outlet:'Entorno de descarga',domain:'Dominio'}).map(([key,label])=>{const a=assessment.scopes[key];return <tr key={key}><th>{label}</th>{a?<>
          <td>{number(a.event_m2.reference)} → {number(a.event_m2.intervention)}</td><td>{a.simultaneous_m2?<>{number(a.simultaneous_m2.reference)} → {number(a.simultaneous_m2.intervention)}{a.simultaneous_m2.samples_only && <small>Solo instantes comunes guardados</small>}</>:'No disponible'}</td><td>{[a.new_m2,a.relieved_m2,a.aggravated_m2].map(v=>number(v)).join(' / ')}</td><td>{number(a.peak_m.delta,4)}</td><td>{number(a.duration_s.delta)}</td><td>{number(a.stored_m3.delta)}</td></>:<td colSpan={6}>No disponible</td>}</tr>;})}
      </tbody></table></div>
    </details>}
    {check && <p className={Object.values(check).every(Boolean)?'muted':'form-error'}>Comparación con la corrida ligera: {Object.entries(check).map(([k,v])=>`${({peak:'pico',arrival:'llegada',duration:'duración',final:'final',captured_m3:'captación',internal_m3:'descarga interna',external_m3:'descarga externa'} as Record<string,string>)[k] ?? k} ${v?'coincide':'difiere'}`).join(' · ')}.</p>}
  </div>;
}
