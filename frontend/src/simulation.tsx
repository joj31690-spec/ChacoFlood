import { useEffect, useRef, useState } from 'react';
import { bytes, json, ManageResults } from './results';
import type { Space } from './results';
import { PerformanceComparison, ReplaySaved } from './performance';
import {urbanDefaults} from './urban';
import type {UrbanOptions, UrbanResult} from './urban';

export type Mode = 'sequential' | 'openmp' | 'mpi' | 'hybrid';
type Execution = Pick<Scenario,'mode'|'ranks'|'threads'>;
const executionKey = 'chacoflood.local-resources';
function rememberedResources(): Partial<Record<Mode,Execution>> {
  try { return JSON.parse(localStorage.getItem(executionKey) ?? '{}') ?? {}; } catch { return {}; }
}
export type Scenario = {
  profile?: 'custom' | 'complete' | 'performance' | 'alternatives';
  rain_mm_h: number; rain_minutes: number; total_minutes: number; loss_pct: number;
  initial_m: number; k: number; dt_s: number; save_s: number; stage_m: number;
  boundary: 'free' | 'closed' | 'stage'; domain: string; mode: Mode; ranks: number; threads: number;
  rain_region: 'all' | 'highlands' | 'urban'; vectors: boolean; transit: boolean; temporal: boolean; sources: boolean; images: boolean;
  urban?:UrbanOptions|null;
};
type Option<T> = { id: T; label: string; available: boolean };
type Deployment = 'native'|'compose'|'multi-vm';
const deploymentNames:Record<Deployment,string> = {native:'Entorno nativo local',compose:'Contenedores en una sola máquina', 'multi-vm':'Despliegue configurado para máquinas independientes'};
type Resources = { logical_cpus:number; affinity:number[]; cpu_quota:number|null; recommended:number; mpi_slots:number|null; rank_limit:number; threads_limit:number; app_max_ranks:number; app_max_threads:number; memory_available:number|null; deployment?:Deployment; mpi_error?:string|null };
type NodeStatus = {host:string;slots:number;status:'ready'|'unavailable';error?:string;resources?:{node_cpus:number}};
type Config = { domains: (Option<string>&{rows:number|null})[]; modes: Option<Mode>[]; defaults: Scenario; visible_cpus: number; threshold_m: number; resources:Resources;urban_available?:boolean };
export type Run = { id: string; status: 'running' | 'processing' | 'complete' | 'failed'; scenario: Scenario; name?:string; created_at?:string; application_s?:number; error?: string; reference_id?:string; replay_of?:string; drainage?:import('./drainage').Geometry; stormwater?:import('./stormwater').Collector };
type Metrics = { max_m: number; flood_m2: number; stored_m3: number; rain_m3: number; source_m3?: number[] };
export type Frame = Metrics & { time_s: number; initial_m3: number; infiltration_m3: number; external_m3: number;
  boundary_m3: number; residual_m3: number; mpi_crossing_m3: number; aoi: Metrics | null };
export type Rank = { rank: number; role: string; host: string; start_row: number; rows: number; cols: number; cells: number;
  threads: number; steps: number; compute_s: number; load_s: number; prepare_s: number; halo_s: number; gather_s: number; write_s: number; crossing_m3: number; drain_comm_s?:number; rss_kib?:number|null; affinity?:number[];road_controls?:number;directed_arcs?:number;cross_rank_arcs?:number;
  flow_exchange_s?:number; indicator_comm_s?:number; intervention_compute_s?:number; infrastructure_crossing_m3?:number };

export const rankMetric = (value: number|null|undefined, applies=true, digits=4) =>
  !applies ? 'No aplica' : value===undefined ? 'No disponible' : value===null || !Number.isFinite(value) ? 'No medido' :
  value!==0 && Math.abs(value)<10**-digits ? value.toExponential(2) : number(value,digits);
export type Result = { frames: Frame[]; ranks: Rank[]; bounds: [number,number,number,number];
  deployment?:Deployment;
  urban?:UrbanResult;
  assessment?: import('./drainage').Assessment;
  stormwater_assessment?: import('./stormwater').StormAssessment;
  stormwater_summary?: {captured_m3:number;deposited_m3:number;captured_by_source_m3:number[]|null;unused_capacity_m3:number;inlets:{gid:number;captured_m3:number}[]};
  detailed_check?: Record<string,boolean>;
  domain_ring: [number,number][]; threshold_m: number; palette: string[]; breaks_m: number[];
  analysis?: { vectors:boolean; sources:boolean; temporal:boolean; transit:boolean; images?:boolean };
  layers?: Partial<Record<Exclude<ResultLayer,'depth'>,{unit:string; method:string; breaks:number[]; palette:string[]}>>;
  rain?: { region:Scenario['rain_region']; area_m2:number; gross_m3:number; effective_m3:number; losses_m3:number };
  drainage_summary?: { captured_m3:number; internal_m3:number; external_m3:number; mean_m3_s:number; active_s:number; utilization_pct:number|null; at_capacity_steps:number; source_m3:number[]|null };
  grid: { rows: number; cols: number; cell_m: number; valid_cells: number; crs: string } };
export type ResultLayer = 'depth' | 'peak' | 'transit' | 'origin' | 'arrival' | 'duration';
export const layerNames: Record<ResultLayer,string> = {depth:'Profundidad de agua',peak:'Profundidad máxima',transit:'Flujo acumulado',
  origin:'Procedencia del agua: serranía',arrival:'Tiempo de llegada',duration:'Duración de la inundación'};
export const regionNames = {all:'Todo el dominio',highlands:'Serranía',urban:'Área urbana'};
export const sourceNames = {highlands:'Serranía',urban:'Lluvia urbana',other:'Resto del dominio',initial:'Agua inicial'};

export const root = '/api/simulations';
export const number = (v: number, digits = 2) => new Intl.NumberFormat('es-BO', { maximumFractionDigits: digits }).format(v);
export const timestamp = (s: number) => `${number(s/60, 2)} min`;
export const modeName = (m: Mode) => ({ sequential:'Secuencial', openmp:'OpenMP', mpi:'OpenMPI', hybrid:'Híbrida' }[m]);
export const runTitle = (r:Run) => r.name ? `${r.scenario.urban?'Calles urbanas · ':''}${r.name}` : `${r.stormwater?'Alcantarillado pluvial · ':r.drainage ? 'Drenaje · ' : r.scenario.urban?'Calles urbanas · ':''}${modeName(r.scenario.mode)} · ${regionNames[r.scenario.rain_region ?? 'all']} · ${number(r.scenario.rain_mm_h)} mm/h · ${r.id.slice(0,6)}`;
const busy = (run?: Run) => run?.status === 'running' || run?.status === 'processing';
export function resourceLimits(config:Config|undefined,s:Scenario|undefined,rows?:number) {
  if (!config || !s) return;
  const r = config.resources;
  const ranks = Math.min(r.rank_limit,rows ?? config.domains.find(d=>d.id===s.domain)?.rows ?? r.rank_limit);
  const valid = Number.isInteger(s.ranks) && Number.isInteger(s.threads) && s.ranks>=1 && s.threads>=1 &&
    (s.mode==='hybrid' ? s.ranks>=2 && s.threads>=2 : s.mode==='mpi' ? s.ranks>=2 && s.threads===1 :
      s.mode==='openmp' ? s.ranks===1 && s.threads>=2 : s.ranks===1 && s.threads===1);
  const problem = (s.ranks>1 && r.mpi_error) || (s.ranks*s.threads>r.recommended ? `Sobresuscripción: se solicitan ${s.ranks*s.threads} hilos y el límite total es ${r.recommended}.` :
    !valid || s.ranks>ranks || s.threads>r.threads_limit ? 'La combinación de ranks e hilos no es válida para esta modalidad, dominio o entorno.' : '');
  return {ranks,threads:r.threads_limit,problem};
}

export async function api<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (res.ok) return res.json();
  const body = await res.json().catch(() => ({}));
  const detail = body.detail;
  if (typeof detail?.message === 'string') throw Object.assign(Error(detail.message),{status:res.status});
  if (typeof detail === 'string') throw Error(detail);
  if (Array.isArray(detail)) {
    const validation = detail.find(e => typeof e.msg === 'string' && e.msg.startsWith('Value error, '));
    throw Error(validation?.msg.slice(13) ?? 'Revisa los campos y los límites del escenario.');
  }
  throw Error('No se pudo consultar el servicio de simulación. Comprueba que esté en marcha.');
}

export function useSimulation() {
  const [config, setConfig] = useState<Config>();
  const [scenario, setScenario] = useState<Scenario>();
  const [run, setRun] = useState<Run>();
  const [history, setHistory] = useState<Run[]>([]);
  const [viewed, setViewed] = useState<Run>();
  const [loaded, setLoaded] = useState<{id:string; data:Result}>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [resultError, setResultError] = useState('');
  const [manageOpen,setManageOpen] = useState(false);
  const [spaceError,setSpaceError] = useState(false);
  const [submitted,setSubmitted] = useState<Scenario>();
  const resources = useRef(rememberedResources());
  async function refreshCatalog() {
    const items = await api<Run[]>(root);
    const complete = items.filter(x=>x.status==='complete');
    setHistory(complete);
    setViewed(current=>complete.find(x=>x.id===current?.id) ?? complete[0]);
    setRun(current=>busy(current) ? current : items.find(x=>x.id===current?.id) ?? items.find(busy) ?? items[0]);
  }

  useEffect(() => {
    const abort = new AbortController();
    const init = { signal: abort.signal };
    api<Config>(`${root}/config`, init).then(c => { setConfig(c); setScenario({...c.defaults,...resources.current[c.defaults.mode]}); })
      .catch(e => { if (!abort.signal.aborted) setError(e.message); });
    api<Run[]>(root, init).then(items => {
      setHistory(items.filter(x => x.status === 'complete'));
      setViewed(items.find(x => x.status === 'complete'));
      setRun(items.find(x => busy(x)) ?? items[0]);
    }).catch(e => { if (!abort.signal.aborted) setError(e.message); });
    return () => abort.abort();
  }, []);

  const runningId = busy(run) ? run?.id : undefined;
  useEffect(() => {
    if (!runningId) return;
    const abort = new AbortController();
    let timer: number | undefined;
    const poll = async () => {
      try {
        const next = await api<Run>(`${root}/${runningId}`, { signal: abort.signal });
        if (abort.signal.aborted) return;
        setError('');
        setRun(next);
        if (next.status === 'complete') {
          setHistory(all => [next, ...all.filter(x => x.id !== next.id)]);
          setViewed(next);
        }
        if (busy(next)) timer = window.setTimeout(poll, 900);
      } catch (e) {
        if (abort.signal.aborted) return;
        setError(e instanceof Error ? e.message : 'No se pudo consultar el estado.');
        timer = window.setTimeout(poll, 2000);
      }
    };
    timer = window.setTimeout(poll, 600);
    return () => { abort.abort(); window.clearTimeout(timer); };
  }, [runningId]);

  const viewedId = viewed?.id;
  useEffect(() => {
    setLoaded(undefined);
    if (!viewedId) {setResultError('');return;}
    const abort = new AbortController();
    setResultError('');
    api<Result>(`${root}/${viewedId}/result`, { signal: abort.signal }).then(data => {
      if (!abort.signal.aborted) setLoaded({id:viewedId,data});
    })
      .catch(e => { if (!abort.signal.aborted) setResultError(e.message); });
    return () => abort.abort();
  }, [viewedId]);

  async function launch(path=root, body:unknown=scenario) {
    if (!scenario || busy(run) || pending) return;
    setError('');
    setSpaceError(false);
    setPending(true);
    try {
      const next = await api<Run>(path, { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body) });
      setRun(next);
      if (path===root) setSubmitted(next.scenario);
      return next;
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo iniciar la simulación.');
      setSpaceError((e as {status?:number})?.status===507);
    } finally {
      setPending(false);
    }
  }

  function chooseMode(mode: Mode) {
    const saved = resources.current[mode];
    const defaults = config?.defaults;
    const fallback = defaults?.mode===mode ? {mode,ranks:defaults.ranks,threads:defaults.threads} : executionDefaults(mode,config?.resources.rank_limit);
    setScenario(s => s && s.mode!==mode ? {...s,...(saved ?? fallback)} : s);
  }
  function setResource(name:'ranks'|'threads',value:number) {
    if (!scenario) return;
    const {mode,ranks,threads}=scenario;
    setScenario(s=>s && {...s,[name]:value});
    if (Number.isInteger(value) && value>=2) {
      const previous=resources.current[mode] ?? executionDefaults(mode,config?.resources.rank_limit);
      resources.current[mode]={mode,ranks:Number.isInteger(ranks)?ranks:previous.ranks,threads:Number.isInteger(threads)?threads:previous.threads,[name]:value};
      try { localStorage.setItem(executionKey,JSON.stringify(resources.current)); } catch { /* keep session state */ }
    }
  }
  const resourceProblem = resourceLimits(config,scenario)?.problem;
  const canLaunch = !pending && !busy(run) && !!scenario && !resourceProblem && !!config?.modes.find(x => x.id === scenario.mode)?.available;
  const result = loaded?.id === viewedId ? loaded?.data : undefined;
  const baseline = submitted ?? history.find(r=>!r.drainage && !r.replay_of)?.scenario ?? config?.defaults;
  const edited = !!scenario && !!baseline && scenarioSignature(scenario)!==scenarioSignature(baseline);
  return { config, scenario, setScenario, chooseMode, setResource, edited, run, history, viewed, setViewed, result, resultError, launch, canLaunch, pending, error, manageOpen,setManageOpen,refreshCatalog,spaceError };
}

function scenarioSignature(s:Scenario) {
  const profile=s.profile ?? 'custom';
  const reduced=profile==='performance' || profile==='alternatives';
  const full=profile==='complete';
  const effective={...s,profile,stage_m:s.boundary==='stage'?s.stage_m:0,
    save_s:reduced?0:full && !s.save_s?Math.max(120,Math.ceil(s.dt_s)):s.save_s,
    vectors:!reduced && (full || s.vectors),transit:!reduced && (full || s.transit),
    temporal:full || profile==='alternatives' || (!reduced && s.temporal),
    images:full || profile==='alternatives' || (!reduced && s.images),sources:full || (profile!=='performance' && s.sources)};
  return JSON.stringify(Object.entries(effective).sort(([a],[b])=>a.localeCompare(b)));
}

export type Simulation = ReturnType<typeof useSimulation>;
export const executionDefaults = (mode:Mode, rankLimit=3) => ({mode,ranks:mode==='mpi'?Math.max(2,Math.min(3,rankLimit)):mode==='hybrid'?2:1,
  threads:mode==='openmp'||mode==='hybrid'?2:1});
type NumberField = { [K in keyof Scenario]-?: Scenario[K] extends number ? K : never }[keyof Scenario];

function Numeric({sim, name, label, min, max, step='any'}: { sim:Simulation; name:NumberField; label:string; min:number; max?:number; step?:number|'any' }) {
  const value = sim.scenario?.[name];
  return <label className="field">{label}<input name={name} type="number" min={min} max={max} step={step} required
    value={value === undefined || Number.isNaN(value) ? '' : value}
    onChange={e => { const x = e.target.valueAsNumber; if (name==='ranks' || name==='threads') sim.setResource(name,x); else sim.setScenario(s => s && ({ ...s,[name]:x })); }} /></label>;
}

export function Help({label,children}:{label:string;children:React.ReactNode}) {
  return <details className="context-help"><summary>Sobre {label}</summary><p className="muted">{children}</p></details>;
}

export const executionLabel = (s:Execution) => `${modeName(s.mode)} · ${Number.isFinite(s.ranks)?s.ranks:'—'} ${s.ranks===1?'proceso':'procesos'} × ${Number.isFinite(s.threads)?s.threads:'—'} ${s.threads===1?'hilo':'hilos'}`;

export function ExecutionSelector({sim,onProcessing}:{sim:Simulation;onProcessing?:()=>void}) {
  const {scenario:s,config}=sim;
  if (!s || !config) return null;
  const problem=resourceLimits(config,s)?.problem;
  return <div className="execution-selector">
    <label className="field">Modalidad de procesamiento<select value={s.mode} onChange={e=>sim.chooseMode(e.target.value as Mode)}>
      {config.modes.map(m=><option key={m.id} value={m.id} disabled={!m.available}>{m.label}{!m.available?' (no disponible)':''}</option>)}
    </select></label>
    {onProcessing && <><p className="muted">{executionLabel(s)}</p>{problem && <p className="form-error">{problem}</p>}
      <button type="button" className="quiet" onClick={onProcessing}>Configurar recursos en Procesamiento</button></>}
  </div>;
}

export function VisibleRun({run,label='Resultado seleccionado'}:{run?:Run;label?:string}) {
  return run && <p className="muted run-context"><strong>{label}:</strong> {runTitle(run)}<br /><span>Ejecutado en {modeName(run.scenario.mode)}</span></p>;
}

const profileInfo = {
  complete:'Guarda la evolución temporal y activa todos los análisis y las imágenes. El perfil fija estas salidas; puedes ajustar el intervalo de guardado.',
  performance:'Guarda solo el estado final en FP64 y las métricas del motor. El perfil desactiva los cuadros intermedios, los análisis y las imágenes para reducir las salidas.',
  alternatives:'Guarda el estado final en FP64, los indicadores del evento y sus imágenes. El perfil omite cuadros intermedios, corrientes y flujo acumulado. La procedencia final es opcional.',
  custom:'Elige qué análisis calcular, qué resultados guardar y si quieres generar imágenes.',
};

export function RunStatus({sim}: {sim:Simulation}) {
  const status = sim.pending ? 'Enviando escenario…' : sim.run?.status;
  const text = status === 'running' ? 'El motor está calculando el escenario.' : status === 'processing' ? 'Preparando los resultados.'
    : status === 'complete' ? 'Simulación terminada.' : status === 'failed' ? 'La simulación no terminó.' : status;
  return <div className="run-status" aria-live="polite">
    {text && <p className="muted"><span className={`status-dot ${status}`} />{text}</p>}
    {(sim.error || sim.run?.error) && <p className="form-error" role="alert">{sim.error || sim.run?.error}</p>}
    {sim.spaceError && <ManageResults sim={sim} />}
  </div>;
}

export function ScenarioForm({sim,onProcessing}: {sim:Simulation;onProcessing:()=>void}) {
  const { scenario: s, config } = sim;
  const remembered=useRef(urbanDefaults);
  function alter<K extends keyof UrbanOptions>(key:K,value:UrbanOptions[K]) {
    if(!s?.urban)return;
    remembered.current={...s.urban,[key]:value};
    sim.setScenario({...s,urban:remembered.current});
  }
  return <section><h2>Escenario de lluvia para ejecutar</h2>{s && config ?
    <form className="scenario" onSubmit={e => { e.preventDefault(); void sim.launch(); }}>
      <label className="field">Modelo de circulación<select value={s.urban?'urban':'territorial'} onChange={e=>sim.setScenario({...s,urban:e.target.value==='urban'?remembered.current:null})}>
        <option value="territorial">Territorial</option><option value="urban" disabled={!config.urban_available}>Calles urbanas</option>
      </select></label>
      {!config.urban_available&&<p className="muted">La red vial no está preparada en este entorno.</p>}
      <Numeric sim={sim} name="rain_mm_h" label="Intensidad (mm/h)" min={0} max={500} />
      <Numeric sim={sim} name="rain_minutes" label="Duración de lluvia (min)" min={0} max={180} />
      <Numeric sim={sim} name="total_minutes" label="Duración total (min)" min={.001} max={180} />
      <Numeric sim={sim} name="loss_pct" label="Pérdidas hipotéticas (%)" min={0} max={100} />
      <label className="field">Región de lluvia<select value={s.rain_region} onChange={e => sim.setScenario({...s,rain_region:e.target.value as Scenario['rain_region']})}>
        {Object.entries(regionNames).map(([id,label]) => <option key={id} value={id}>{label}</option>)}
      </select></label>
      <label className="field">Perfil de ejecución<select value={s.profile ?? 'custom'} onChange={e=>{
        const profile = e.target.value as Scenario['profile'];
        sim.setScenario({...s,profile,sources:profile==='complete'});
       }}><option value="complete">Simulación completa</option><option value="performance">Rendimiento</option><option value="alternatives">{s.urban?'Evaluación ligera':'Evaluación de alternativas'}</option><option value="custom">Personalizado</option></select></label>
      <p className="muted" aria-live="polite">{profileInfo[s.profile ?? 'custom']}</p>
      {s.profile==='alternatives' && <label className="base"><input type="checkbox" checked={s.sources} onChange={e=>sim.setScenario({...s,sources:e.target.checked})}/> Conservar procedencia final (cuatro matrices adicionales)</label>}
      <details className="advanced"><summary>Parámetros avanzados</summary>
        <ExecutionSelector sim={sim} onProcessing={onProcessing} />
        <label className="field">Dominio<select value={s.domain} onChange={e => { const domain=e.target.value; sim.setScenario({...s,domain}); }}>
          {config.domains.map(x => <option key={x.id} value={x.id} disabled={!x.available}>{x.label}</option>)}</select></label>
        <Help label="el dominio">Es toda la malla en la que el modelo calcula el movimiento del agua. La región de lluvia indica solo dónde cae la precipitación.</Help>
        <Numeric sim={sim} name="initial_m" label="Profundidad inicial (m)" min={0} max={5} />
        <Help label="la profundidad inicial">Es la lámina de agua con la que empiezan las celdas válidas, antes de aplicar la lluvia.</Help>
        <Numeric sim={sim} name="k" label="Conductancia (m²/s)" min={.000001} max={100} />
        <Help label="la conductancia">Regula el intercambio de agua entre celdas. Es un parámetro experimental del modelo, no una propiedad hidráulica local calibrada.</Help>
         {s.urban?<><label className="field">Fracción efectiva del ancho<select value={s.urban.width} onChange={e=>alter('width',Number(e.target.value) as UrbanOptions['width'])}><option value="0.5">0,50</option><option value="0.7">0,70</option><option value="0.9">0,90</option></select></label>
           {([['dv','Conductancia vial (m²/s)',.001,10],['dx','Conductancia de intercambio (m²/s)',.001,10],['max_dt_s','Paso máximo solicitado (s)',.01,300]] as const).map(([k,label,min,max])=><label key={k} className="field">{label}<input type="number" min={min} max={max} step="any" required value={s.urban?.[k]} onChange={e=>alter(k,e.target.valueAsNumber)}/></label>)}
           <label className="field">Elevación vial<select value={s.urban.elevation} onChange={e=>alter('elevation',e.target.value as UrbanOptions['elevation'])}><option value="length">Media por longitud</option><option value="bilinear">Interpolación bilineal</option></select></label>
           <label className="base"><input type="checkbox" checked={s.urban.limited_contacts} onChange={e=>alter('limited_contacts',e.target.checked)}/> Restringir contactos en celdas con edificios registrados</label>
           <p className="muted">Anchos y conductancias son supuestos. El motor calcula el subpaso estable; el guardado no cambia la integración.</p></>:<><Numeric sim={sim} name="dt_s" label="Paso temporal (s)" min={.1} max={300} />
           <Help label="el paso temporal">Es el intervalo que usa el motor para actualizar numéricamente la simulación.</Help></>}
        {(!s.profile || s.profile==='custom' || s.profile==='complete') && <Numeric sim={sim} name="save_s" label="Guardar cada (s; 0 = solo final en personalizado)" min={0} max={10800} step={1} />}
        <Help label="la frecuencia de guardado">Indica cada cuántos segundos se conservan resultados para visualizar. Guardar menos instantes no implica ejecutar menos pasos numéricos. En Simulación completa, 0 usa el intervalo automático; Rendimiento y Evaluación de alternativas guardan solo el estado final.</Help>
        <label className="field">Borde del dominio<select value={s.boundary} onChange={e => sim.setScenario({...s,boundary:e.target.value as Scenario['boundary']})}>
          <option value="free">Salida libre, sin entrada</option><option value="closed">Cerrado</option><option value="stage">Cota exterior, sin entrada</option></select></label>
        <Help label="el borde">Cerrado impide la salida. En salida libre, la cota exterior coincide con el terreno de cada celda de borde. Con cota exterior puedes fijar una altura. Ninguna opción añade agua por el borde.</Help>
        {s.boundary === 'stage' && <Numeric sim={sim} name="stage_m" label="Cota exterior (m)" min={-10000} max={10000} />}
        <details className="context-help"><summary>Sobre los análisis y las imágenes</summary><dl>
          <dt>Corrientes</dt><dd>Guarda el flujo promedio entre instantes para consultar su dirección y magnitud.</dd>
          <dt>Flujo acumulado</dt><dd>Suma el tránsito de agua por cada celda durante el evento. No equivale al agua almacenada.</dd>
          <dt>Indicadores temporales</dt><dd>Calcula la profundidad máxima, el primer instante en alcanzarla, la llegada al umbral y la duración sobre el umbral.</dd>
          <dt>Procedencia</dt><dd>Sigue la contribución de las regiones de lluvia y del agua inicial mediante mezcla proporcional.</dd>
          <dt>Imágenes</dt><dd>Genera las imágenes de las capas disponibles al consultarlas en el mapa.</dd>
        </dl></details>
        {(!s.profile || s.profile==='custom') && ([['vectors','Calcular y guardar corrientes'],['transit','Calcular flujo acumulado'],['temporal','Calcular indicadores temporales'],
          ['sources','Seguir procedencia'],['images','Generar imágenes al consultar']] as const).map(([key,label]) =>
          <label className="base" key={key}><input type="checkbox" checked={s[key]} onChange={e => sim.setScenario({...s,[key]:e.target.checked})} /> {label}</label>)}
        <p className="muted">Las pérdidas descuentan una fracción de la lluvia; no representan infiltración medida.</p>
       </details>
      <StorageEstimate sim={sim} />
      <button type="submit" className="primary" disabled={!sim.canLaunch}>Ejecutar simulación</button>
      <p className="muted"><strong>Próxima ejecución:</strong> {executionLabel(s)}.</p>
      {sim.edited && <p className="muted draft-note">Hay cambios pendientes de ejecutar.</p>}
      {resourceLimits(config,s)?.problem && <p className="form-error">{resourceLimits(config,s)?.problem}</p>}
    </form> : <p className="muted">Configuración no disponible por ahora.</p>}
    <RunStatus sim={sim} />
  </section>;
}

function StorageEstimate({sim}: {sim:Simulation}) {
  const [space,setSpace] = useState<Space>();
  const [error,setError] = useState('');
  const [requested,setRequested] = useState('');
  const key = JSON.stringify([sim.scenario,sim.history.map(r=>r.id),sim.run?.status]);
  return <div className="estimate"><button type="button" className="quiet" onClick={async()=>{
    setRequested(key);setSpace(undefined);setError('');
    try {setSpace(await api<Space>(`${root}/estimate`,json(sim.scenario)));} catch(e) {setError((e as Error).message);}
  }}>Estimar almacenamiento</button>
    {requested===key && (space?.estimate != null ? <p className={space.estimate>space.usable?'form-error':'muted'}>Estimación: {bytes(space.estimate)} · utilizable: {bytes(space.usable)}.</p> : error && <p className="form-error">{error}</p>)}
    {requested===key && space?.estimate != null && space.estimate>space.usable && <ManageResults sim={sim}/>}
  </div>;
}

export function Balance({frame}: {frame:Frame}) {
  const items = [['Agua inicial', frame.initial_m3], ['Precipitación bruta',frame.rain_m3],
    ['Pérdidas modeladas',frame.infiltration_m3], ['Extracción externa',frame.external_m3],
    ['Salida del dominio',frame.boundary_m3], ['Agua almacenada', frame.stored_m3]] as const;
  return <details className="balance"><summary>Balance de masa del dominio</summary>
    <dl className="sample">{items.map(([label,value]) => <div key={label}><dt>{label}</dt><dd>{number(value,3)} m³</dd></div>)}
      <div><dt>Residuo numérico</dt><dd>{frame.residual_m3.toExponential(3)} m³</dd></div>
      <div><dt>Transferido entre bloques</dt><dd>{number(frame.mpi_crossing_m3,3)} m³</dd></div></dl>
  </details>;
}

export function RunPicker({sim}: {sim:Simulation}) {
  return <><label className="field">Resultados guardados<select value={sim.viewed?.id ?? ''} onChange={e => sim.setViewed(sim.history.find(r => r.id === e.target.value))}>
    {!sim.history.length && <option value="">Sin simulaciones guardadas</option>}
    {sim.history.map(r => <option value={r.id} key={r.id}>{runTitle(r)}</option>)}
    </select></label><VisibleRun run={sim.viewed}/><ManageResults sim={sim}/></>;
}

export function Indicators({frame, result, run, aoi, setAoi}: {frame:Frame; result:Result; run:Run; aoi:boolean; setAoi:(v:boolean)=>void}) {
  const stats = aoi && frame.aoi ? frame.aoi : frame;
  const rainMm = run.scenario.rain_mm_h*Math.min(frame.time_s/60, run.scenario.rain_minutes)/60;
  const values = [
    ['Precipitación acumulada', `${number(rainMm,3)} mm`], ['Superficie potencialmente inundada', `${number(stats.flood_m2/1e6,3)} km²`],
    ['Profundidad máxima', `${number(stats.max_m,3)} m`], ['Volumen almacenado', `${number(stats.stored_m3,1)} m³`],
    ['Agua evacuada del dominio', `${number(frame.boundary_m3,1)} m³`],
  ];
  return <div className="result-summary">
    <div className="summary-heading"><h2>Indicadores a los {timestamp(frame.time_s)}</h2>
      <div className="segments" role="group" aria-label="Área de las estadísticas"><button aria-pressed={!aoi} onClick={() => setAoi(false)}>Dominio</button>
        <button aria-pressed={aoi && !!frame.aoi} disabled={!frame.aoi} onClick={() => setAoi(true)}>Área de interés</button></div></div>
    <dl className="indicators">{values.map(([label,value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <p className="muted">Superficie calculada con profundidades de {number(result.threshold_m)} m o más. La salida se mide en el borde del dominio. {result.urban && (aoi?'Los indicadores del área de interés corresponden al terreno residual.':'La superficie y la profundidad de esta tabla corresponden al terreno residual. El balance incluye el volumen vial.')}</p>
    {aoi && frame.aoi?.source_m3 && (() => {
      const volumes = frame.aoi.source_m3;
      const total = volumes.reduce((sum,v) => sum+v,0);
      return total >= 1e-6 && <p className="muted">Procedencia del agua almacenada en {result.urban?'el terreno residual del área de interés':'el área de interés'}: {Object.values(sourceNames).map((name,i) => `${name} ${number(100*volumes[i]/total,1)} %`).join(' · ')}.</p>;
    })()}
    {result.rain && <details className="balance"><summary>Precipitación del evento</summary>
      <p>{regionNames[result.rain.region]} · {number(result.rain.area_m2/1e6,3)} km² expuestos.</p>
      <p>{number(result.rain.gross_m3,2)} m³ brutos · {number(result.rain.losses_m3,2)} m³ de pérdidas · {number(result.rain.effective_m3,2)} m³ efectivos.</p>
      <p className="muted">A igual intensidad y duración, regiones de distinta superficie reciben volúmenes distintos. La diferencia no mide por sí sola el peligro.</p>
    </details>}
    <Balance frame={frame} />
  </div>;
}

export function Processing({sim}: {sim:Simulation}) {
  const { scenario:s, config, result, viewed } = sim;
  const frame = result?.frames.at(-1);
  const limits = resourceLimits(config,s);
  const deployment = config?.resources.deployment ?? 'native';
  const [nodeCheck,setNodeCheck] = useState<{nodes:NodeStatus[];error?:string}>();
  return <><div className="process-layout">
    <aside><section><h2>Recursos para la próxima ejecución</h2>{s && config && <form className="scenario" onSubmit={e => { e.preventDefault(); void sim.launch(); }}>
      <ExecutionSelector sim={sim}/>
      {(s.mode === 'mpi' || s.mode === 'hybrid') && <Numeric sim={sim} name="ranks" label={deployment==='native'?'Ranks locales':'Ranks MPI'} min={2} max={limits?.ranks} step={1} />}
      {(s.mode === 'openmp' || s.mode === 'hybrid') && <Numeric sim={sim} name="threads" label="Hilos por rank" min={2} max={limits?.threads} step={1} />}
      <p>{s.ranks} ranks × {s.threads} hilos por rank = <strong>{s.ranks*s.threads} hilos de cálculo</strong>.</p>
      {limits?.problem && <p className="form-error" role="alert">{limits.problem}</p>}
      <p className="muted">{deploymentNames[deployment]}. Master: {config.resources.logical_cpus} CPU lógicas; {config.visible_cpus} visibles por afinidad. Presupuesto: {config.resources.recommended} hilos totales, hasta {limits?.ranks} ranks y {limits?.threads} hilos por rank.</p>
      <details><summary>Recursos y modalidades</summary>
        <p>Un rank MPI es un proceso con una parte del dominio. Un hilo OpenMP trabaja dentro de un proceso y comparte su memoria. La modalidad híbrida usa varios ranks y varios hilos por rank.</p>
        <p>El servicio rechaza solicitudes que superan el presupuesto de CPU. En Compose, los contenedores comparten los recursos de una sola máquina.</p>
        <p>Afinidad del servicio: {config.resources.affinity.join(', ')}. Slots MPI detectados: {config.resources.mpi_slots ?? 'no verificados'}. Cuota de CPU: {config.resources.cpu_quota ?? 'sin cuota detectada'}. Tope de aplicación por campo: {config.resources.app_max_ranks} ranks y {config.resources.app_max_threads} hilos.</p>
        {config.resources.memory_available != null && <p>Memoria disponible al consultar: {bytes(config.resources.memory_available)}.</p>}
        {deployment!=='native' && <><button type="button" onClick={()=>void api<{nodes:NodeStatus[];error?:string}>(`${root}/nodes`).then(setNodeCheck).catch(e=>setNodeCheck({nodes:[],error:e.message}))}>Comprobar nodos MPI</button>
          {nodeCheck?.error && <p role="alert">{nodeCheck.error}</p>}
          {!!nodeCheck?.nodes.length && <ul>{nodeCheck.nodes.map(node=><li key={node.host}>{node.host}: {node.status==='ready'?`preparado, ${node.slots} slots, ${node.resources?.node_cpus ?? '—'} CPU disponibles` : node.error}</li>)}</ul>}
        </>}
      </details>
      <StorageEstimate sim={sim} />
      <button className="primary" type="submit" disabled={!sim.canLaunch}>Ejecutar simulación</button>
      <p className="muted">Usa el escenario configurado en Simulación de inundaciones.</p>
      {sim.edited && <p className="muted draft-note">Hay cambios pendientes de ejecutar.</p>}
    </form>}<RunStatus sim={sim} /></section><section><RunPicker sim={sim} /><ReplaySaved sim={sim}/></section></aside>
    <section className="map-card rank-card"><h2>Procesos del resultado seleccionado</h2>
      {sim.resultError && <p className="form-error" role="alert">{sim.resultError}</p>}
      {result && viewed && frame ? <>
        <p className="muted">{modeName(viewed.scenario.mode)} · {result.ranks.length} {result.ranks.length === 1 ? 'proceso' : 'procesos'} · {number(result.grid.rows)} × {number(result.grid.cols)} celdas · {timestamp(frame.time_s)} simulados</p>
        <p className="muted">{result.deployment ? deploymentNames[result.deployment] : 'Entorno no registrado'}.</p>
        <div className="table-scroll"><table><thead><tr>{rankHelp.map(([title,help])=><th key={title} title={help}>{title}</th>)}</tr></thead>
          <tbody>{result.ranks.map(r => {
            const distributed = viewed.scenario.mode==='mpi' || viewed.scenario.mode==='hybrid';
            const v2 = r.indicator_comm_s!=null && r.drain_comm_s!=null;
            return <tr key={r.rank}><th scope="row">{r.role}<small>Rank {r.rank}</small></th><td>{r.host}</td><td>{r.start_row}</td>
            <td>{r.rows} × {r.cols}</td><td>{number(r.cells,0)}</td><td>{rankMetric(r.road_controls,!!viewed.scenario.urban,0)}</td><td>{r.threads}</td><td>{r.steps}</td>
            <td>{rankMetric(r.compute_s)}</td><td>{rankMetric(v2 && r.halo_s!=null ? r.halo_s+r.indicator_comm_s!+r.drain_comm_s! : r.halo_s,distributed)}</td>
            <td>{rankMetric(r.crossing_m3,distributed)}</td><td>{rankMetric(r.infrastructure_crossing_m3,distributed && !!(result.drainage_summary || result.stormwater_summary))}</td></tr>;
          })}</tbody></table></div>
        <details className="balance"><summary>Qué significa cada columna</summary><dl className="sample">{rankHelp.map(([title,help])=><div key={title}><dt>{title}</dt><dd>{help}</dd></div>)}</dl></details>
        <details className="balance"><summary>Tiempos por fase</summary>
          <p>Carga mide la lectura del terreno. Preparación incluye el reparto y la inicialización. Los tiempos son locales y no se suman entre ranks. La comunicación incluye espera. No se miden bytes MPI.</p>
          <div className="table-scroll"><table><thead><tr><th>Rank</th><th>Carga (s)</th><th>Preparación (s)</th><th>Consolidación (s)</th><th>Escritura y estadísticas (s)</th></tr></thead><tbody>
            {result.ranks.map(r => <tr key={r.rank}><th scope="row">{r.rank}</th>{[r.load_s,r.prepare_s,r.gather_s,r.write_s].map((t,i) => <td key={i}>{rankMetric(t)}</td>)}</tr>)}</tbody></table></div>
          <ul>{result.ranks.map(r => <li key={r.rank}>Rank {r.rank}: flujo confirmado {rankMetric(r.flow_exchange_s,result.ranks.length>1 && !!viewed.scenario.urban)} s (parte de comunicación superficial); colectivas de indicadores {rankMetric(r.indicator_comm_s,result.ranks.length>1 && !!viewed.scenario.urban)} s; captación y descarga local {rankMetric(r.intervention_compute_s,!!(result.drainage_summary || result.stormwater_summary))} s.</li>)}</ul>
          </details>
        <p className="muted">Simulación terminada. Profundidad máxima: {number(frame.max_m,3)} m.</p>
        {result.drainage_summary && <details className="balance"><summary>Transferencia mediante drenaje</summary><p>{number(result.drainage_summary.captured_m3,2)} m³ captados · referencia {viewed.reference_id?.slice(0,6)}.</p>
          <dl className="sample">{result.ranks.map(r => <div key={r.rank}><dt>Rank {r.rank}: reducciones MPI para la captación y descarga (s)</dt><dd>{rankMetric(r.drain_comm_s,result.ranks.length>1,6)}</dd></div>)}</dl></details>}
        <Balance frame={frame} />
      </> : <p className="muted">Los bloques, tiempos y resultados aparecen cuando termina una ejecución.</p>}
    </section>
  </div><PerformanceComparison sim={sim}/></>;
}

const rankHelp = [
  ['Proceso','Participante de la ejecución, identificado por su rank.'],['Host','Equipo que ejecutó el proceso.'],
  ['Fila inicial','Primera fila del dominio asignada al proceso, desde cero.'],['Bloque','Filas por columnas del subdominio.'],
  ['Celdas','Celdas territoriales asignadas al proceso.'],['Controles viales','Controles propios, sin contar fantasmas.'],['Hilos','Hilos observados al inicializar OpenMP.'],
  ['Pasos/subpasos','Iteraciones temporales ejecutadas.'],['Cálculo (s)','Tiempo local restante del paso, con indicadores locales. En resultados antiguos puede incluir colectivas de indicadores.'],
  ['Comunicación (s)','Intercambios y colectivas por paso, con espera. En resultados antiguos sólo se muestran halos.'],
  ['Superficial entre ranks (m³)','Volumen bruto enviado a otro rank, contado en el donante. Un retorno puede volver a contar.'],
  ['Infraestructura entre ranks (m³)','Descarga interna de donantes cuyo receptor pertenece a otro rank. No equivale a la captación total.'],
];
