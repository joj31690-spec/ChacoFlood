import { useEffect, useState } from 'react';
import { api, executionDefaults, modeName, number, rankMetric, regionNames, resourceLimits, root, runTitle } from './simulation';
import type { Mode, Rank, Run, Scenario, Simulation } from './simulation';
import { bytes, json, ManageResults } from './results';
import type { Space } from './results';

type Replay = {scenario:Scenario;grid:{rows:number;cols:number;cell_m:number};drainage?:{capacity_m3_s:number};stormwater?:{capacity_m3_s:number};reference_id?:string;source:string|null};
type Execution = Pick<Scenario,'mode'|'threads'|'ranks'>;
type Work = Record<string,unknown> & Pick<Scenario,'domain'|'rain_mm_h'|'rain_region'|'rain_minutes'|'total_minutes'|'dt_s'|'save_s'> & {steps:number;grid:Replay['grid'];drainage_capacity:number|null};
type Perf = {resources:number|null;requested:number;scope:string;kernel_s:number|null;engine_s:number|null;oversubscribed:boolean;
  scenario_hash:string|null;environment_hash:string|null;hosts:string[];environment:Record<string,unknown>|null;build:{source?:string;compiler?:string;flags?:string;variant_flags?:string};binary_sha256:string;
  experiment?:Record<string,unknown>;scientific_files?:Record<string,string>;breakdown_scope?:string};
type Row = {run:Run;performance:Perf|null;ranks:Rank[];is_baseline:boolean;time_s:number|null;
  relative:{speedup:number;efficiency_pct:number;reduction_pct:number}|null;
  comparison_status:'controlled'|'indicative'|'incompatible'|'insufficient';comparison_reason:string|null;
  work_differences:string[];environment_differences:string[];infrastructure_gaps:string[]};
type Comparison = {scenario:Work|null;rows:Row[]};
type Metric = 'kernel_s'|'engine_s';

export function ReplaySaved({sim}: {sim:Simulation}) {
  const [open,setOpen] = useState(false);
  const [data,setData] = useState<Replay>();
  const [selection,setSelection] = useState<Execution>();
  const [space,setSpace] = useState<Space>();
  const [error,setError] = useState('');
  const [estimateError,setEstimateError] = useState('');
  const id = sim.viewed?.id;
  useEffect(()=>{
    setData(undefined);setSelection(undefined);setError('');
    if (!open || !id) return;
    const abort = new AbortController();
    api<Replay>(`${root}/${id}/configuration`,{signal:abort.signal}).then(d=>{
      if (!abort.signal.aborted) {const {mode,ranks,threads}=d.scenario;setData(d);setSelection({mode,ranks,threads});}
    }).catch(e=>{if (!abort.signal.aborted) setError(e.message);});
    return ()=>abort.abort();
  },[id,open]);
  useEffect(()=>{setSpace(undefined);setEstimateError('');},[id,selection,sim.history,sim.run?.status]);
  const limits = resourceLimits(sim.config,data && selection ? {...data.scenario,...selection} : undefined,data?.grid.rows);
  const disabled = !limits || !!limits.problem || sim.pending || sim.run?.status==='running' || sim.run?.status==='processing' ||
     !sim.config?.modes.find(m=>m.id===selection?.mode)?.available;
  const path = `${root}/${id}/replay`;
  return <details className="balance" onToggle={e=>setOpen(e.currentTarget.open)}><summary>Reproducir un resultado</summary>
    {!id ? <p>Selecciona un resultado guardado.</p> : error ? <p role="alert">{error}</p> : data && selection ? <>
      <p className="muted">Se conservan las entradas guardadas. La nueva ejecución tendrá otro identificador.</p>
      <dl className="sample">{[
        ['Dominio',`${data.scenario.domain} · ${data.grid.rows} × ${data.grid.cols} · ${data.grid.cell_m} m`],
        ['Lluvia',`${regionNames[data.scenario.rain_region]} · ${data.scenario.rain_mm_h} mm/h · ${data.scenario.rain_minutes} min`],
        ['Simulación',`${data.scenario.total_minutes} min · paso solicitado de ${data.scenario.urban?.max_dt_s ?? data.scenario.dt_s} s`],
        ['Intervención',data.stormwater ? `Alcantarillado pluvial urbano · ${data.stormwater.capacity_m3_s} m³/s` : data.drainage ? `Drenaje territorial · ${data.drainage.capacity_m3_s} m³/s` : 'Sin intervención'],
      ].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      <details><summary>Configuración guardada</summary><dl className="sample">{Object.entries(data.scenario).filter(([k])=>!['ranks','threads','mode'].includes(k)).map(([k,v])=><div key={k}><dt>{label(k)}</dt><dd>{typeof v==='boolean'?(v?'Sí':'No'):String(v)}</dd></div>)}</dl></details>
      {!data.source && <p className="muted">No se conoce la versión original del motor. La copia usará el motor instalado.</p>}
      <form className="scenario" onSubmit={e=>{e.preventDefault();void sim.launch(path,selection);}}>
        <label className="field">Modalidad de la copia<select value={selection.mode} onChange={e=>setSelection(executionDefaults(e.target.value as Mode,limits?.ranks))}>
          {sim.config?.modes.map(m=><option key={m.id} value={m.id} disabled={!m.available}>{m.label}</option>)}</select></label>
        {['mpi','hybrid'].includes(selection.mode) && <label className="field">Ranks de la copia<input type="number" required min={2} max={limits?.ranks} value={Number.isNaN(selection.ranks)?'':selection.ranks} onChange={e=>setSelection({...selection,ranks:e.target.valueAsNumber})}/></label>}
        {['openmp','hybrid'].includes(selection.mode) && <label className="field">Hilos por rank de la copia<input type="number" required min={2} max={limits?.threads} value={Number.isNaN(selection.threads)?'':selection.threads} onChange={e=>setSelection({...selection,threads:e.target.valueAsNumber})}/></label>}
        <p>{selection.ranks} ranks × {selection.threads} hilos = {selection.ranks*selection.threads} hilos de cálculo.</p>
        {limits?.problem && <p className="form-error" role="alert">{limits.problem}</p>}
        <button type="button" disabled={disabled} onClick={async()=>{setEstimateError('');try {setSpace(await api<Space>(`${path}/estimate`,json(selection)));} catch(e) {setEstimateError((e as Error).message);}}}>Estimar espacio de la copia</button>
        {space?.estimate != null && <p>Estimación: {bytes(space.estimate)} · utilizable: {bytes(space.usable)}.</p>}
        {space?.estimate != null && space.estimate>space.usable && <ManageResults sim={sim}/>}
        {estimateError && <p className="form-error" role="alert">{estimateError}</p>}
        <button className="primary" disabled={disabled}>Ejecutar copia</button>
      </form>
    </> : open && <p>Consultando la configuración…</p>}
  </details>;
}

const labels:Record<string,string> = {domain:'Dominio', rain_mm_h:'Intensidad de lluvia',rain_minutes:'Duración de lluvia',rain_region:'Región de lluvia',
  total_minutes:'Duración total',loss_pct:'Pérdidas hipotéticas',initial_m:'Profundidad inicial',k:'Conductancia',dt_s:'Paso temporal',save_s:'Intervalo de guardado',profile:'Perfil de ejecución',
  boundary:'Condición de borde',stage_m:'Cota exterior',vectors:'Corrientes',transit:'Flujo acumulado',temporal:'Indicadores temporales',sources:'Procedencia',
  images:'Imágenes bajo demanda',engine_source:'Versión del motor y modelo',grid:'Grilla, CRS o resolución',terrain:'Terreno',rain_mask:'Máscara de lluvia',
  aoi_mask:'Máscara del área de interés',aoi_ring:'Geometría del área de interés',threshold_m:'Umbral de inundación',steps:'Número de pasos',frames_s:'Instantes guardados',
  drainage_geometry:'Geometría del drenaje',drainage_capacity:'Capacidad del drenaje',drainage_outlet:'Descarga del drenaje',drainage_contract:'Contrato del drenaje',
  service_host:'Equipo del servicio',hosts:'Hosts de los ranks',cpu_model:'Modelo de CPU',cpu_logical:'CPU lógicas',cpu_affinity:'Afinidad del servicio',cpu_quota:'Cuota de CPU',
  compiler:'Compilador',flags:'Opciones de compilación',launcher_mpi:'Lanzador MPI',machine:'Arquitectura',kernel:'Kernel del sistema',policy:'Política de afinidad',threading_environment:'Entorno OpenMP',
  deployment:'Tipo de despliegue',cpu_budget:'Presupuesto de CPU',node_limits:'Límites de los nodos participantes',
  nodes:'Inventario y configuración de nodos',engines:'Motores y bibliotecas',shared_cpu_cap:'Presupuesto compartido configurado',rank_limit:'Límite de ranks',
  boot_fingerprint:'Identidad del anfitrión durante el arranque registrado',affinity:'Afinidad disponible',node_cpus:'CPU efectivas del nodo',
  mpi_version:'Versión de OpenMPI',threads_limit:'Límite de hilos',memory_limit:'Límite de memoria',memory_total:'Memoria del equipo',slots:'Slots MPI',
  legacy_infrastructure:'Identidad del anfitrión, inventario completo de nodos y bibliotecas de los motores',
  node_inventory:'Inventario de nodos',build:'Compilación del motor',build_family:'Familia de ejecutables',
  model:'Modelo hidráulico', temporal_contract:'Contrato temporal', network_contract:'Contrato de red',
  intervention:'Tipo de intervención',intervention_contract:'Contrato de intervención',stormwater_identity:'Contrato consumido de alcantarillado'};
const label = (k:string) => {
  const [section,name,field] = k.split(':');
  if (section==='nodes' && field) return `${name}: ${labels[field] ?? field}`;
  if (section==='node') return `configuración de ${name}`;
  if (section==='engines' || section==='runtime') return `motor y bibliotecas de ${name}`;
  return labels[k] ?? k;
};
const reading = (v:number|null|undefined,digits=3) => v == null ? '—' : number(v,digits);
const seconds = (v:number|null|undefined) => v == null ? 'No medido' : `${reading(v,6)} s`;

function comparability(row:Row) {
  if (row.comparison_status==='controlled') return row.is_baseline?'Referencia secuencial · Controlada':'Controlada';
  if (row.comparison_status==='indicative') {
    const gaps = row.infrastructure_gaps.filter(x=>x!=='different_partition_policy').map(label).join(', ');
    return `${row.is_baseline?'Referencia secuencial · ':''}Orientativa. ${row.infrastructure_gaps.includes('different_partition_policy')?'Distinta política de partición. ':''}${gaps?`Sin verificar: ${gaps}.`:''}`;
  }
  if (row.comparison_reason==='different_work') return `Escenarios incompatibles: ${row.work_differences.map(label).join(', ')}.`;
  if (row.comparison_reason==='different_infrastructure') return `Infraestructura incompatible: ${row.environment_differences.map(label).join(', ')}.`;
  if (row.comparison_reason==='different_scope') return 'Mediciones incompatibles: distinto alcance temporal.';
  if (row.comparison_reason==='no_reference') return 'Sin referencia secuencial.';
  const reference = row.comparison_reason?.startsWith('reference_');
  const reasons:Record<string,string> = {missing_work:'No se puede verificar que el trabajo sea el mismo.',
    missing_scope:'Falta el alcance temporal de una de las mediciones.', invalid_time_or_resources:'Falta un tiempo positivo o un valor válido de recursos.',
    oversubscribed:'Se registró sobresuscripción.',allocation_unverified:'No se pudo verificar la asignación de recursos.',
    allocation_inconsistent:'Los ranks, hilos o recursos registrados no coinciden con la configuración.'};
  const code = row.comparison_reason?.replace(/^reference_/,'') ?? '';
  return `Información insuficiente${reference?' en la referencia':''}. ${reasons[code] ?? ''}`;
}

function Bars({title,rows,value,unit,relative=false}: {title:string;rows:Row[];value:(r:Row)=>number|null|undefined;unit:string;relative?:boolean}) {
  const items = rows.flatMap(r=>{const n=value(r);return n!=null ? [{r,n}] : [];});
  const max = Math.max(0,...items.map(x=>x.n));
  return <figure className="perf-chart"><figcaption>{title}</figcaption>{max>0 ? <ul>{items.map(({r,n})=><li key={r.run.id}>
    <span title={runTitle(r.run)}>{r.run.name || `${modeName(r.run.scenario.mode)} ${r.run.scenario.ranks}×${r.run.scenario.threads} · ${r.run.id.slice(0,6)}`}</span>
    <div className="perf-track" aria-hidden="true"><span style={{width:`${100*n/max}%`}}/></div><span>{reading(n,6)} {unit}{relative && r.comparison_status==='indicative' && ' · Orientativa'}</span>
  </li>)}</ul> : <p className="muted">Sin datos comparables para este gráfico.</p>}</figure>;
}

export function PerformanceComparison({sim}: {sim:Simulation}) {
  const [baseline,setBaseline] = useState('');
  const [selected,setSelected] = useState<string[]>([]);
  const [metric,setMetric] = useState<Metric>('kernel_s');
  const [response,setResponse] = useState<{key:string;data?:Comparison;error?:string}>();
  const ids = selected.filter(id=>sim.history.some(r=>r.id===id));
  const sequential = sim.history.filter(r=>r.scenario.mode==='sequential');
  const base = sequential.some(r=>r.id===baseline) ? baseline : '';
  const key = JSON.stringify({baseline:base || null,ids,metric});
  useEffect(()=>{
    const body = JSON.parse(key);
    if (!body.baseline && !body.ids.length) return;
    const abort = new AbortController();
    api<Comparison>(`${root}/performance/compare`,{...json(body),signal:abort.signal})
      .then(data=>{if (!abort.signal.aborted) setResponse({key,data});}).catch(e=>{if (!abort.signal.aborted) setResponse({key,error:e.message});});
    return ()=>abort.abort();
  },[key]);
  const current = response?.key===key ? response : undefined;
  const rows = current?.data?.rows ?? [];
  const work = current?.data?.scenario;
  const urban = work?.urban_input as {effective_dt_s?:number;substeps?:number}|undefined;
  const requested = (work?.urban as {max_dt_s?:number}|undefined)?.max_dt_s ?? work?.dt_s;
  const named = (r:Run) => sim.history.find(x=>x.id===r.id) ?? r;
  const displayRows = rows.map(r=>({...r,run:named(r.run)}));
  return <section className="map-card performance"><h2>Comparación de rendimiento</h2>
    <p>Selecciona ejecuciones guardadas con el mismo trabajo y alcance temporal. Una comparación controlada requiere verificar la infraestructura experimental: el equipo, los nodos disponibles, sus límites, los motores y sus bibliotecas. Los ranks, hilos y nodos utilizados en cada ejecución pueden variar.</p>
    <div className="manager-controls"><label className="field">Referencia secuencial<select value={base} onChange={e=>setBaseline(e.target.value)}><option value="">Sin referencia</option>
      {sequential.map(r=><option key={r.id} value={r.id}>{runTitle(r)}</option>)}</select></label>
      <label className="field">Alcance del tiempo<select value={metric} onChange={e=>setMetric(e.target.value as Metric)}><option value="kernel_s">Núcleo computacional</option><option value="engine_s">Total instrumentado del motor</option></select></label></div>
    <fieldset className="perf-choices"><legend>Ejecuciones comparadas</legend>
      {sim.history.length ? sim.history.map(r=><label key={r.id}><input type="checkbox" checked={r.id===base || ids.includes(r.id)} disabled={r.id===base}
        onChange={e=>setSelected(all=>e.target.checked?[...all,r.id]:all.filter(i=>i!==r.id))}/> {runTitle(r)} · {r.scenario.ranks}×{r.scenario.threads}</label>) : <p>No hay resultados guardados.</p>}
    </fieldset>
    {work && <p><strong>Escenario de referencia:</strong> {urban?'Vial':'Territorial'} · {work.intervention==='stormwater' || work.stormwater_identity?'Alcantarillado pluvial urbano':work.drainage_capacity!=null?'Drenaje territorial':'Sin intervención'} · {work.domain}, {work.grid.rows} × {work.grid.cols} a {work.grid.cell_m} m · {regionNames[work.rain_region]} · {work.rain_mm_h} mm/h durante {work.rain_minutes} min · {number(work.total_minutes,4)} min · Paso solicitado: {reading(requested,6)} s · Paso efectivo nominal: {reading(urban?.effective_dt_s ?? (!urban ? work.dt_s : undefined),6)} s · {urban?.substeps ?? work.steps} {urban ? urban.substeps===1?'subpaso':'subpasos' : work.steps===1?'paso':'pasos'} · Perfil: {String(work.profile ?? 'No disponible')}.</p>}
    {current?.error && <p className="form-error" role="alert">{current.error}</p>}
    {(base || !!ids.length) && !current && <p role="status">Consultando las mediciones…</p>}
    {!!rows.length && <>
      {rows.some(r=>r.comparison_status==='indicative') && <p role="status"><strong>Comparación orientativa.</strong> Las métricas marcadas como orientativas no son resultados de un experimento controlado. Para obtenerlos, registra una nueva referencia y nuevas ejecuciones en la misma infraestructura verificable.</p>}
      <div className="table-scroll"><table><thead><tr>{['Resultado','Modalidad','Ranks','Hilos por rank','Recursos efectivos','Tiempo (s)','Speedup','Eficiencia (%)','Reducción (%)','Comparabilidad'].map(h=><th key={h} scope="col">{h}</th>)}</tr></thead><tbody>
        {displayRows.map(r=><tr key={r.run.id}><th scope="row">{runTitle(r.run)}</th><td>{modeName(r.run.scenario.mode)}</td><td>{r.ranks.length}</td><td>{[...new Set(r.ranks.map(x=>x.threads))].join(', ')}</td>
          <td>{reading(r.performance?.resources)}</td><td>{reading(r.time_s,6)}</td><td>{reading(r.relative?.speedup,4)}</td><td>{reading(r.relative?.efficiency_pct,2)}</td>
          <td>{r.relative ? rankMetric(r.relative.reduction_pct,true,2) : '—'}{(r.relative?.reduction_pct ?? 0)<0 && ' (aumento)'}</td><td>{comparability(r)}</td></tr>)}
      </tbody></table></div>
      <div className="perf-charts"><Bars title={metric==='kernel_s'?'Tiempos del núcleo computacional':'Tiempos del total instrumentado del motor'} rows={displayRows} value={r=>r.time_s} unit="s"/><Bars title="Speedup" rows={displayRows} value={r=>r.relative?.speedup} unit="×" relative/><Bars title="Eficiencia" rows={displayRows} value={r=>r.relative?.efficiency_pct} unit="%" relative/></div>
      <details><summary>Mediciones y entorno por ejecución</summary>{displayRows.map(r=><details key={r.run.id}><summary>{runTitle(r.run)}</summary>
        <p>FastAPI: {seconds(r.run.application_s)} · P solicitados: {r.run.scenario.ranks*r.run.scenario.threads} · Sobresuscripción: {r.performance ? r.performance.oversubscribed?'Sí':'No':'No registrada'}.</p>
        <p>Compilación: {r.performance?.build.compiler || 'No registrada'} {r.performance?.build.flags && `· ${r.performance.build.flags}`} {r.performance?.build.variant_flags}.</p>
        <p>Fuente: <code>{r.performance?.build.source ?? 'No disponible'}</code>. Desglose: {r.performance?.breakdown_scope ?? 'Histórico'}.</p>
        {r.performance?.experiment && <details><summary>Política experimental y fuentes</summary><pre>{JSON.stringify({experiment:r.performance.experiment,scientific_files:r.performance.scientific_files},null,2)}</pre></details>}
        <p title={r.performance?.scenario_hash ?? ''}>ID del escenario: {r.performance?.scenario_hash?.slice(0,12) ?? 'No registrado'}. Tráfico MPI en bytes: No medido.</p>
        {r.performance?.environment && <details><summary>Entorno registrado</summary><dl className="sample">{Object.entries(r.performance.environment).map(([k,v])=><div key={k}><dt>{label(k)}</dt><dd>{v==null?'No registrado':typeof v==='object'?JSON.stringify(v):String(v)}</dd></div>)}</dl></details>}
        <ul>{r.ranks.map(rank=><li key={rank.rank}>Rank {rank.rank} ({rank.rank===0?'principal':'participante'}), {rank.host}: afinidad {rank.affinity?.join(', ') || 'no registrada'}; RSS pico individual {rankMetric(rank.rss_kib,true,0)}{rank.rss_kib!=null?' KiB':''}; reunión {seconds(rank.gather_s)}; escritura y estadísticas {seconds(rank.write_s)}.{rank.road_controls!=null&&` ${rank.cells} celdas, ${rank.road_controls} controles viales, ${rank.directed_arcs} arcos dirigidos, ${rank.cross_rank_arcs} posiciones de intercambio en frontera.`}</li>)}</ul>
      </details>)}</details>
    </>}
    <details className="balance"><summary>Cómo se miden los tiempos y la eficiencia</summary>
      <p>Núcleo: ventanas de pasos numéricos y sus comunicaciones, sin consolidación ni escritura de instantáneas. En MPI se toma el máximo de cada ventana coordinada; las ventanas no se solapan. Total del motor: desde el inicio del cálculo instrumentado tras inicializar MPI hasta guardar las salidas. Excluye el arranque del lanzador y el cierre de MPI. FastAPI incluye preparación, lanzamiento y publicación.</p>
      <p>La eficiencia divide la aceleración por los hilos de cálculo efectivos. No mide utilización de CPU y puede superar el 100 %. El RSS es el máximo local de cada proceso, sin agregación simultánea.</p>
    </details>
  </section>;
}
