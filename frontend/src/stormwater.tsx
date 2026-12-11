import { useEffect, useState, type RefObject } from 'react';
import L from 'leaflet';
import { api, ExecutionSelector, number, root, runTitle, type Result, type Simulation } from './simulation';

type XY=[number,number];
type Bounds=[number,number,number,number];
type Receiver={id:string;way:string;name:string|null;classification:string;status:'available'|'review'|'excluded';connector:XY[];distance_m:number;warnings:string[];representative:boolean};
export type Collector={id:string;edges:string[];line:XY[];length_m:number;receiver:Receiver;captures:{id:string;point:XY;station_m:number}[];
  profile:{buried_compatible:boolean;slope:number;initial_m:number;max_m:number;cover_m:number;outlet_surface_m:number;outlet_invert_m:number;problems:string[];
    samples:{from_m:number;to_m:number;elevation_m:number;invert_from_m:number;invert_to_m:number}[]};
  suggestion:{samples:number;capacity:number|null;weights:number[]};capacities:number[]};
type Catalog={receivers:Receiver[];hydro:GeoJSON.FeatureCollection;allowed:string[];server_budget:number};
type ProposalPlan={id:string;proposals:Collector[];counts:Record<string,number>;rejected:Record<string,number>;planning_s:number};
type Snap={id:string;point:XY;distance_m:number;layer:string;name?:string;junction:boolean};
type Batch={id:string;status:string;plan:string;current?:{id:string};ranking:string[];evaluations:number;
  attempts:{id?:string;proposal:string;status:string;capacity:number;eligible?:boolean;gain_m?:number;harm_m?:number;residual_harm_m2?:number;error?:string}[]};
type Trial={proposal:string;capacity:number;individual?:number[];activation_m:number;accept_review:boolean;accept_idealized:boolean};
type Diff='depth'|'peak'|'duration';
type Geo=GeoJSON.FeatureCollection<GeoJSON.Geometry,{id:string;index?:number;a?:string}>;
const latLng=([x,y]:XY):[number,number]=>[y,x];
const post=<T,>(url:string,body:unknown)=>api<T>(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});

export function useStormwater(sim:Simulation,active:boolean) {
  const [ref,setReference]=useState(''),[run,setRun]=useState(''),[view,setView]=useState<'reference'|'result'|Diff|'residual'>('reference');
  const [mode,setMode]=useState<'automatic'|'manual'>('automatic');
  const [plan,setPlan]=useState<ProposalPlan>(),[pick,setPick]=useState(''),[batch,setBatch]=useState<Batch>();
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[catalog,setCatalog]=useState<Catalog>();
  const [catalogError,setCatalogError]=useState('');
  const [bounds,setBounds]=useState<Bounds>(),[streets,setStreets]=useState<string[]>([]);
  const [receiver,setReceiver]=useState(''),[explore,setExplore]=useState(false),[captures,setCaptures]=useState<string[]>([]),[via,setVia]=useState<string[]>([]);
  const [pathEdges,setPathEdges]=useState<string[]>([]);
  const [role,setRole]=useState<'capture'|'via'|'street'>(),[snaps,setSnaps]=useState<Snap[]>([]);
  const [hydro,setHydro]=useState(false),[restrictions,setRestrictions]=useState(false);
  const [settings,setSettings]=useState({routes:3,preliminary:20,shown:3,capCount:3,budget:9,length_m:1800,margin_m:60,connector_m:60,slope:.005,
    initial_m:1.5,depth_m:5,exterior_m:0,cover_m:.3,evacuation_s:300,snap_m:20,family:true,objective:'balanced',min_reduction_m:0,max_new_m:0,max_new_residual_m2:0});
  const [trials,setTrials]=useState<Trial[]>([]),[capacity,setCapacity]=useState(''),[individual,setIndividual]=useState<string[]>([]);
  const [acceptReview,setReview]=useState(false),[acceptIdealized,setIdealized]=useState(false),[activation,setActivation]=useState(0);
  const [complete,setComplete]=useState(false),[estimate,setEstimate]=useState<{estimate:number;usable:number;max_job_seconds:number}>();
  const [factors,setFactors]=useState('');
  const references=sim.history.filter(r=>r.scenario.urban&&r.scenario.temporal&&!r.reference_id&&!r.stormwater);
  const reference=references.find(r=>r.id===ref)??references[0];
  const runs=sim.history.filter(r=>r.reference_id===reference?.id&&r.stormwater);
  const alternative=runs.find(r=>r.id===run);
  const displayRun=view==='reference'?reference:alternative;
  const [loaded,setLoaded]=useState<{id:string;data:Result}>();
  const result=loaded?.id===displayRun?.id?loaded?.data:undefined;
  const proposal=plan?.proposals.find(x=>x.id===pick)??plan?.proposals[0];
  const url=reference?`${root}/${reference.id}/stormwater`:'';
  const [geo,setGeo]=useState<{id:string;data:Geo}>();
  const [delta,setDelta]=useState<{key:string;data:(number|null)[]}>();
  const diffUrl=alternative && (view==='depth'||view==='peak'||view==='duration') ? `${root}/${alternative.id}/stormwater/differences/${view}` : '';
  const difference=diffUrl&&delta?.key===diffUrl?delta.data:undefined;
  useEffect(()=>{
    if(!active||!url) return;
    const d=new AbortController(); setCatalog(undefined);setCatalogError('');
    api<Catalog>(`${url}/catalogue?margin_m=${settings.margin_m}&connector_m=${settings.connector_m}`,{signal:d.signal})
      .then(data=>{if(!d.signal.aborted)setCatalog(data);}).catch(e=>{
        if(!d.signal.aborted)setCatalogError(e.message==='Not Found'
          ? 'El servidor no ofrece el catálogo pluvial. Reinicia ChacoFlood con ./scripts/dev.sh y vuelve a cargar la página.'
          : `No se pudo cargar el catálogo pluvial. ${e.message}`);
      });
    return ()=>d.abort();
  },[active,url,settings.margin_m,settings.connector_m]);
  useEffect(()=>{
    if(!active||!reference) return;
    const d=new AbortController(); const id=reference.id;
    api<Geo>(`${root}/${id}/urban/geometry`,{signal:d.signal}).then(data=>setGeo({id,data}))
      .catch(e=>{if(!d.signal.aborted)setError(e.message);});
    return ()=>d.abort();
  },[active,reference?.id]);
  useEffect(()=>{
    if(!active||!displayRun) return;
    const id=displayRun.id,d=new AbortController();
    api<Result>(`${root}/${id}/result`,{signal:d.signal}).then(data=>setLoaded({id,data}))
      .catch(e=>{if(!d.signal.aborted)setError(e.message);});
    return ()=>d.abort();
  },[active,displayRun?.id]);
  useEffect(()=>{
    if(!active||!diffUrl) return;
    const d=new AbortController();
    api<(number|null)[]>(diffUrl,{signal:d.signal}).then(data=>setDelta({key:diffUrl,data}))
      .catch(e=>{if(!d.signal.aborted)setError(e.message);});
    return ()=>d.abort();
  },[active,diffUrl]);
  useEffect(()=>{
    if(!active||!url||!catalog) return;
    const d=new AbortController();
    api<Batch|null>(`${url}/latest`,{signal:d.signal}).then(data=>{if(data)setBatch(data);})
      .catch(e=>{if(!d.signal.aborted)setError(e.message);});
    return ()=>d.abort();
  },[active,url,!!catalog]);
  useEffect(()=>{
    if(!batch||batch.status!=='running'||!url) return;
    const t=window.setTimeout(()=>api<Batch>(`${url}/batch/${batch.id}`).then(next=>{
      setBatch(next); if(next.status!=='running')void sim.refreshCatalog().catch(e=>setError(e.message));
    }).catch(e=>setError(e.message)),1200);
    return ()=>clearTimeout(t);
  },[url,batch]);
  function resetPlan(){setPlan(undefined);setTrials([]);setEstimate(undefined);setPick('');setReview(false);setIdealized(false);setSnaps([]);}
  function chooseReference(id:string){setReference(id);setReceiver('');setBounds(undefined);setStreets([]);setCaptures([]);setVia([]);setPathEdges([]);setRun('');setView('reference');setBatch(undefined);resetPlan();}
  function pickProposal(p:Collector){setPick(p.id);setCapacity(p.suggestion.capacity?.toPrecision(6)??'');setIndividual([]);setReview(false);setIdealized(false);}
  function update<K extends keyof typeof settings>(k:K,v:(typeof settings)[K]){resetPlan();setSettings({...settings,[k]:v});}
  async function action(fn:()=>Promise<void>){setBusy(true);setError('');try{await fn();}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  async function search(){
    const {capCount,...options}=settings;
    if(mode==='manual'&&(!captures.length||!receiver)){setError('Selecciona al menos un sumidero y un receptor.');return;}
    await action(async()=>{
      resetPlan();
      const multipliers=factors.trim()?factors.trim().split(/\s+/).map(x=>Number(x.replace(',','.'))):capCount===1?[1]:capCount===2?[.5,1]:[.5,1,2];
      if(multipliers.length!==capCount||multipliers.some(x=>!Number.isFinite(x)||x<=0||x>100))
        throw Error(`Introduce ${capCount} factores positivos de hasta 100, separados por espacios.`);
      const p=await post<ProposalPlan>(`${url}/plan`,{...options,budget:Math.min(options.budget,catalog?.server_budget??9),
        bounds,streets,receiver:receiver||null,explore_review:explore,factors:multipliers,
        ...(mode==='manual'?{captures,via,path_edges:pathEdges}:{})});
      setPlan(p); if(p.proposals[0])pickProposal(p.proposals[0]);
    });
  }
  async function snap(point:XY){
    await action(async()=>{
      const out=await post<Snap[]>(`${url}/snap`,{point,margin_m:settings.margin_m,snap_m:settings.snap_m});
      setSnaps(out.filter(x=>role!=='street'||!x.junction));
      if(!out.length) setError('No hay calles elegibles dentro de la tolerancia.');
    });
  }
  function pickSnap(x:Snap){
    resetPlan();
    if(role==='street'){setBounds(undefined);setStreets([...new Set([...streets,x.id])]);}
    else if(role==='via'){setPathEdges([]);setVia([...new Set([...via,x.id])]);}
    else if(!captures.includes(x.id)){setPathEdges([]);setCaptures([...captures,x.id]);}
  }
  function adopt(p:Collector){resetPlan();setMode('manual');setReceiver(p.receiver.id);setCaptures(p.captures.map(x=>x.id));setVia([]);setPathEdges(p.edges);setView('reference');}
  function queue(q:number){
    if(!proposal||!Number.isFinite(q)||q<0||q>1000){setError('Introduce una capacidad de 0 a 1.000 m³/s.');return;}
    if(proposal.receiver.status==='review'&&!acceptReview||!proposal.profile.buried_compatible&&!acceptIdealized){setError('Confirma las advertencias de esta propuesta.');return;}
    if(trials.some(x=>x.proposal===proposal.id&&x.capacity===q))return;
    if(trials.length>=Math.min(settings.budget,catalog?.server_budget??9)||trials.filter(x=>x.proposal===proposal.id).length>=settings.capCount||
      new Set([...trials.map(x=>x.proposal),proposal.id]).size>settings.routes){setError('Se alcanzó el límite de recorridos, capacidades o evaluaciones.');return;}
    const values=individual.length?proposal.captures.map((_,i)=>individual[i]?.trim()?Number(individual[i]):q*proposal.suggestion.weights[i]):undefined;
    setTrials([...trials,{proposal:proposal.id,capacity:q,individual:values,activation_m:activation,accept_review:acceptReview,accept_idealized:acceptIdealized}]);
    setEstimate(undefined);setError('');
  }
  function body(){const s=sim.scenario??reference?.scenario;return {plan:plan?.id,trials,profile:complete?'complete':'alternatives',sources:true,
    execution:s?{mode:s.mode,ranks:s.ranks,threads:s.threads}:undefined};}
  function preflight(){return action(async()=>setEstimate(await post(`${url}/estimate`,body())));}
  function start(){return action(async()=>{setBatch(await post(`${url}/start`,body()));setEstimate(undefined);});}
  function detail(){const execution=body().execution;if(alternative&&execution)void action(async()=>{
    await post(`${root}/${alternative.id}/stormwater/detail`,execution);
    await sim.refreshCatalog();
  });}
  return {reference,references,chooseReference,runs,alternative,displayRun,result,setRun,view,setView,mode,setMode,plan,batch,busy,error,catalog,catalogError,proposal,pickProposal,
    bounds,setBounds,streets,setStreets,receiver,setReceiver,explore,setExplore,captures,setCaptures,via,setVia,setPathEdges,role,setRole,snaps,snap,pickSnap,
    settings,update,resetPlan,search,adopt,geo:geo?.id===reference?.id?geo?.data:undefined,difference,hydro,setHydro,restrictions,setRestrictions,
    trials,setTrials,capacity,setCapacity,individual,setIndividual,acceptReview,setReview,acceptIdealized,setIdealized,activation,setActivation,
    complete,setComplete,estimate,setEstimate,queue,preflight,start,detail,factors,setFactors};
}

export type Stormwater = ReturnType<typeof useStormwater>;

function Profile({p}:{p:Collector}) {
  const profile=p.profile,s=profile.samples,w=360,h=120,left=45,top=8;
  const lo=Math.min(...s.map(x=>Math.min(x.elevation_m,x.invert_to_m))),hi=Math.max(...s.map(x=>x.elevation_m));
  const x=(v:number)=>left+v/p.length_m*(w-left-12), y=(v:number)=>top+(hi-v)/Math.max(.01,hi-lo)*(h-28);
  const terrain=s.flatMap(z=>[[x(z.from_m),y(z.elevation_m)],[x(z.to_m),y(z.elevation_m)]]).join(' ');
  return <figure className="storm-profile"><figcaption>Perfil longitudinal hipotético</figcaption>
    <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label="Cota superficial, fondo y progresiva de los sumideros">
      <polyline points={terrain} fill="none" stroke="#36566b" strokeWidth="2"/>
      <line x1={x(0)} x2={x(p.length_m)} y1={y(s[0].invert_from_m)} y2={y(profile.outlet_invert_m)} stroke="#8c4a80" strokeWidth="2" strokeDasharray="5 3"/>
      {p.captures.map(i=><circle key={i.id} cx={x(i.station_m)} cy={y(s[0].invert_from_m-i.station_m*profile.slope)} r="3" fill="#007872"/>)}
      <text x="0" y="12">{number(hi,1)} m</text><text x="0" y={h-17}>{number(lo,1)} m</text>
      <text x={left} y={h-2}>0</text><text textAnchor="end" x={w-8} y={h-2}>{number(p.length_m,1)} m</text>
    </svg>
    <small>Azul: superficie ANADEM. Violeta: fondo. Puntos: progresivas de captación.</small>
    <p>{profile.buried_compatible?'Tramo enterrado compatible con los supuestos. Descarga indeterminada.':'Perfil incompatible con los supuestos.'} Pendiente {number(profile.slope*100,2)} %, profundidad máxima {number(profile.max_m,2)} m. Superficie del receptor: {number(profile.outlet_surface_m,2)} m.</p>
    {profile.problems.map(x=><p key={x} className="form-error">{x}</p>)}
  </figure>;
}

const labels={review:'Requiere revisión',available:'Exploratorio',excluded:'Excluido'};
export function StormwaterPanel({s,sim,onProcessing,map,drawZone}:{s:Stormwater;sim:Simulation;onProcessing:()=>void;map:RefObject<L.Map|null>;drawZone:()=>void}) {
  const p=s.proposal;const active=s.busy||s.batch?.status==='running';
  const [expanded,setExpanded]=useState(false);
  const n=(label:string,key:keyof typeof s.settings,min:number,max:number,step:number|string='any')=>
    <label className="field" key={key}>{label}<input type="number" min={min} max={max} step={step} value={String(s.settings[key])}
      onChange={e=>{const x=e.target.valueAsNumber;if(Number.isFinite(x))s.update(key,x);}} /></label>;
  const fit=(line:XY[])=>map.current?.fitBounds(L.latLngBounds(line.map(latLng)),{padding:[34,34],maxZoom:17});
  return <section className="storm-panel" aria-label="Alcantarillado pluvial urbano">
    <label className="field">Modalidad<select value={s.mode} onChange={e=>{s.resetPlan();s.setRole(undefined);s.setMode(e.target.value as Stormwater['mode']);}}><option value="automatic">Automática</option><option value="manual">Manual</option></select></label>
    <label className="field">Simulación vial de referencia<select value={s.reference?.id??''} disabled={active} onChange={e=>s.chooseReference(e.target.value)}>
      {!s.references.length&&<option value="">No hay referencias viales con indicadores</option>}
      {s.references.map(r=><option key={r.id} value={r.id}>{runTitle(r)}</option>)}</select></label>
    {s.reference&&<><h3>Zona protegida</h3>
      <p className="muted">{s.bounds?'Sector delimitado':s.streets.length?`${s.streets.length} calles seleccionadas`:'Red urbana boliviana permitida'}. La lluvia no cambia esta zona.</p>
      <div className="storm-actions"><button type="button" onClick={()=>{const b=map.current?.getBounds();if(b){s.resetPlan();s.setStreets([]);s.setBounds([b.getWest(),b.getSouth(),b.getEast(),b.getNorth()]);s.setRole(undefined);}}}>Usar sector visible</button>
      <button type="button" onClick={drawZone}>Dibujar sector</button>
      <button type="button" aria-pressed={s.role==='street'} onClick={()=>s.setRole(s.role==='street'?undefined:'street')}>Elegir calles</button>
      {(s.bounds||!!s.streets.length)&&<button type="button" onClick={()=>{s.resetPlan();s.setBounds(undefined);s.setStreets([]);}}>Usar toda la zona</button>}</div>
      {s.mode==='automatic'&&<label className="field">Objetivo<select value={s.settings.objective} onChange={e=>s.update('objective',e.target.value)}><option value="balanced">Equilibrada</option><option value="protection">Mayor protección</option><option value="minimal">Menor intervención</option></select></label>}
      <label className="field">Receptor<select value={s.receiver} onChange={e=>{s.resetPlan();s.setPathEdges([]);s.setReceiver(e.target.value);}}>
        <option value="">{s.mode==='automatic'?'Buscar receptores elegibles':'Selecciona un receptor'}</option>
        {s.catalog?.receivers.slice().sort((a,b)=>Number(b.representative)-Number(a.representative)||a.id.localeCompare(b.id)).map(r=><option disabled={r.status==='excluded'} key={r.id} value={r.id}>
          {r.name??r.way} · {number(r.distance_m)} m · {labels[r.status]} · {r.id.split('@')[1]}</option>)}</select></label>
      {!s.receiver&&s.mode==='automatic'&&<label className="base"><input type="checkbox" checked={s.explore} onChange={e=>{s.resetPlan();s.setExplore(e.target.checked);}}/> Incluir receptores en revisión en la vista previa</label>}
      {s.mode==='manual'&&<><div className="storm-actions">
        <button type="button" aria-pressed={s.role==='capture'} onClick={()=>s.setRole(s.role==='capture'?undefined:'capture')}>Marcar sumideros</button>
        <button type="button" aria-pressed={s.role==='via'} onClick={()=>s.setRole(s.role==='via'?undefined:'via')}>Marcar pasos del colector</button>
        <button type="button" onClick={()=>{s.resetPlan();s.setCaptures([]);s.setVia([]);s.setPathEdges([]);s.setRole(undefined);}}>Eliminar recorrido</button></div>
        {[...s.captures.map((id,i)=>({id,action:()=>s.setCaptures(s.captures.filter(x=>x!==id)),label:`Sumidero ${i+1}`})),
          ...s.via.map((id,i)=>({id,action:()=>s.setVia(s.via.filter(x=>x!==id)),label:`Paso ${i+1}`}))].map(q=>
          <div className="storm-row" key={q.label}><small title={q.id}>{q.label}: {q.id}</small><button type="button" onClick={()=>{s.resetPlan();q.action();}}>Quitar</button></div>)}
      </>}
      {s.role&&<p className="muted" role="status">Haz clic en el mapa y confirma la calle o intersección. <button type="button" className="quiet" onClick={()=>s.setRole(undefined)}>Terminar selección</button></p>}
      {s.role&&s.snaps.map(x=><button type="button" className="storm-snap" key={x.id} onClick={()=>s.pickSnap(x)}>{x.name??x.id} · {x.junction?'intersección':'segmento'} · nivel {x.layer} · {number(x.distance_m,1)} m</button>)}
      {s.mode==='automatic'&&n('Máximo de recorridos a evaluar','routes',1,9,1)}
      <details><summary>Parámetros de planificación y criterios</summary><div className="storm-grid">
        {([['Recorridos preliminares','preliminary',1,60,1],['Mostrar al inicio','shown',1,9,1],['Capacidades por recorrido','capCount',1,3,1],['Presupuesto del lote','budget',1,s.catalog?.server_budget??9,1],
          ['Longitud máxima (m)','length_m',30,4000],['Margen fronterizo (m)','margin_m',30,150],['Conector máximo (m)','connector_m',1,60],['Ajuste a la red (m)','snap_m',1,60],
          ['Pendiente (fracción)','slope',.0001,.1],['Profundidad inicial (m)','initial_m',.01,15],['Profundidad máxima (m)','depth_m',.01,20],['Diámetro exterior (m)','exterior_m',0,3],
          ['Recubrimiento (m)','cover_m',0,5],['Plazo hipotético (s)','evacuation_s',1,86400],['Reducción exigida (m)','min_reduction_m',0,100000],['Perjuicio vial permitido (m)','max_new_m',0,100000],['Perjuicio residual permitido (m²)','max_new_residual_m2',0,1e9]] as const)
          .map(([label,key,min,max,step])=>n(label,key,min,max,step))}</div>
        <label className="base"><input type="checkbox" checked={s.settings.family} onChange={e=>s.update('family',e.target.checked)}/> Ensayar una familia acotada de rasantes</label>
        <label className="field">Factores sobre capacidad sugerida<input value={s.factors} placeholder={s.settings.capCount===1?'1':s.settings.capCount===2?'0,5 1':'0,5 1 2'} onChange={e=>{s.resetPlan();s.setFactors(e.target.value);}} /></label>
      </details>
      <div className="storm-actions"><button type="button" disabled={active||!s.catalog} onClick={()=>void s.search()}>{s.mode==='manual'?'Previsualizar recorrido':'Buscar alternativas'}</button></div>
      {!s.catalog&&<p role={s.catalogError?'alert':'status'} className={s.catalogError?'form-error':'muted'}>{s.catalogError||'Cargando el catálogo de receptores…'}</p>}
      <label className="base"><input type="checkbox" checked={s.hydro} onChange={e=>s.setHydro(e.target.checked)}/> Hidrografía OSM</label>
      <label className="base"><input type="checkbox" checked={s.restrictions} onChange={e=>s.setRestrictions(e.target.checked)}/> Aristas excluidas por la máscara</label>
    </>}
    {s.plan&&<><h3>Vista previa sin simulación</h3><p>{s.plan.counts.generated??0} recorridos generados · {s.plan.proposals.length} previsualizaciones · {number(s.plan.planning_s,2)} s.</p>
      <details><summary>Motivos de descarte y revisión</summary><ul>{Object.entries(s.plan.rejected).map(([k,v])=><li key={k}>{v}: {k}</li>)}
        {!!s.plan.counts.needs_idealized&&<li>{s.plan.counts.needs_idealized}: perfiles que requieren aceptar transferencia idealizada.</li>}
        {!!s.plan.counts.preliminary_limit_reached&&<li>Se alcanzó el máximo de recorridos preliminares.</li>}</ul></details>
      {s.plan.proposals.length>0&&<div className="storm-options" aria-label="Propuestas planificadas">
        {s.plan.proposals.slice(0,expanded?undefined:s.settings.shown).map((q,i)=><button type="button" aria-pressed={p?.id===q.id} key={q.id} onClick={()=>s.pickProposal(q)}>
          {i+1}. {q.receiver.name??q.receiver.way} · {number(q.length_m,0)} m · {q.captures.length} sumideros</button>)}
        {s.plan.proposals.length>s.settings.shown&&<button type="button" onClick={()=>setExpanded(!expanded)}>{expanded?'Mostrar menos':'Mostrar todas las propuestas'}</button>}
      </div>}
    </>}
    {p&&<><div className="storm-actions"><button type="button" onClick={()=>fit([...p.line,...p.receiver.connector])}>Centrar propuesta</button>
      <button type="button" onClick={()=>fit(p.captures.map(x=>x.point))}>Localizar sumideros</button>
      <button type="button" onClick={()=>fit(p.receiver.connector.slice(-1))}>Localizar receptor</button>
      {s.mode==='automatic'&&<button type="button" onClick={()=>s.adopt(p)}>Adoptar y editar</button>}</div>
      <Profile p={p}/><p className="muted">Conector: {number(p.receiver.distance_m,2)} m. {labels[p.receiver.status]}. {p.receiver.warnings.join(' ')}</p>
      {p.receiver.status==='review'&&<label className="base"><input type="checkbox" checked={s.acceptReview} onChange={e=>s.setReview(e.target.checked)}/> Acepto evaluar este receptor en revisión sin autorización de descarga</label>}
      {!p.profile.buried_compatible&&<label className="base"><input type="checkbox" checked={s.acceptIdealized} onChange={e=>s.setIdealized(e.target.checked)}/> Acepto una transferencia idealizada sin interpretación por gravedad</label>}
      <label className="field">Capacidad compartida (m³/s)<input type="number" min="0" max="1000" step="any" value={s.capacity} onChange={e=>s.setCapacity(e.target.value)}/></label>
      <small>{p.suggestion.capacity===null?'No hay serie suficiente o almacenamiento positivo para sugerir capacidad. Introduce un valor manual.':`Sugerida: ${number(p.suggestion.capacity,5)} m³/s, según ${p.suggestion.samples} cuadros guardados.`}</small>
      <details><summary>Capacidades individuales y activación</summary><p className="muted">Vacío: reparto según el almacenamiento simultáneo de referencia. El umbral activa la captación; no retiene una lámina.</p>
      {p.captures.map((x,i)=><label className="field" key={x.id}>Sumidero {i+1} (m³/s)<input type="number" min="0" max="1000" step="any" placeholder={number(Number(s.capacity)*p.suggestion.weights[i],5)}
        value={s.individual[i]??''} onChange={e=>{const q=[...s.individual];q[i]=e.target.value;s.setIndividual(q);}} /></label>)}
      <label className="field">Umbral de activación (m)<input type="number" min="0" max="10" step="any" value={s.activation} onChange={e=>s.setActivation(Number(e.target.value))}/></label></details>
      <div className="storm-actions"><button type="button" disabled={active||s.capacity.trim()===''} onClick={()=>s.queue(Number(s.capacity))}>Seleccionar para evaluar</button>
        {p.capacities.filter(q=>q!==p.suggestion.capacity).map(q=><button type="button" key={q} disabled={active} onClick={()=>s.queue(q)}>Añadir {number(q,5)} m³/s</button>)}</div>
    </>}
    {!!s.trials.length&&<><h3>Evaluación sucesiva</h3>{s.trials.map((x,i)=><div className="storm-row" key={`${x.proposal}-${x.capacity}`}>
      Propuesta {(s.plan?.proposals.findIndex(p=>p.id===x.proposal)??-1)+1}: {number(x.capacity,5)} m³/s <button type="button" onClick={()=>{s.setTrials(s.trials.filter((_,k)=>k!==i));s.setEstimate(undefined);}}>Quitar ensayo</button></div>)}
      <ExecutionSelector sim={sim} onProcessing={onProcessing}/><label className="base"><input type="checkbox" checked={s.complete} onChange={e=>{s.setEstimate(undefined);s.setComplete(e.target.checked);}}/> Guardar animación, corrientes y cuadros completos</label>
      <div className="storm-actions"><button type="button" disabled={active} onClick={()=>void s.preflight()}>Estimar espacio</button>
      <button type="button" disabled={active||!s.estimate||s.estimate.estimate>s.estimate.usable} onClick={()=>void s.start()}>Evaluar alternativas seleccionadas</button></div>
      {s.estimate&&<p>{s.trials.length} ensayos · {number(s.estimate.estimate/1048576,1)} MiB estimados · {number(s.estimate.usable/1048576,1)} MiB utilizables · límite {s.estimate.max_job_seconds} s por ensayo.</p>}</>}
    {s.batch&&<section aria-live="polite"><h3>Estado del lote</h3><p>{s.batch.status==='running'?'En ejecución':s.batch.status==='complete'?'Finalizado':s.batch.status} · {s.batch.attempts.length}/{s.batch.evaluations}</p>
      {s.batch.attempts.map((a,i)=><p key={i}>{number(a.capacity,5)} m³/s · {a.status==='complete'?(a.eligible?'Cumple los criterios':'No cumple los criterios'):`Falló: ${a.error??'sin detalle'}`}
        {a.gain_m!==undefined&&` · reducción neta ${number(a.gain_m,1)} m · perjuicio vial exterior ${number(a.harm_m??0,1)} m · perjuicio residual ${number(a.residual_harm_m2??0,1)} m²`}</p>)}
      {!!s.batch.attempts.length&&(s.batch.ranking[0]?<button type="button" onClick={()=>{s.setRun(s.batch!.ranking[0]);s.setView('result');}}>Mejor alternativa ensayada según el objetivo seleccionado</button>:
        s.batch.status==='complete'&&<p>Ninguna propuesta cumple los criterios.</p>)}</section>}
    {!!s.runs.length&&<><label className="field">Resultado urbano guardado<select value={s.alternative?.id??''} onChange={e=>{s.setRun(e.target.value);s.setView(e.target.value?'result':'reference');}}><option value="">Selecciona una intervención</option>
      {s.runs.map(r=><option key={r.id} value={r.id}>{runTitle(r)}</option>)}</select></label>
      {s.alternative&&<><label className="field">Vista de comparación<select value={s.view} onChange={e=>s.setView(e.target.value as Stormwater['view'])}>
        <option value="reference">Referencia sin intervención</option><option value="result">Con intervención</option><option value="depth">Diferencia vial de profundidad final</option>
        <option value="peak">Diferencia vial de profundidad máxima</option><option value="duration">Diferencia vial de duración</option><option value="residual">Diferencia de profundidad máxima residual</option>
      </select></label><button type="button" disabled={active} onClick={s.detail}>Reejecutar con perfil completo</button></>}</>}
    {s.error&&<p role="alert" className="form-error">{s.error}</p>}
  </section>;
}

export function StormwaterMap({s,map,active,ready}:{s:Stormwater;map:RefObject<L.Map|null>;active:boolean;ready:boolean}) {
  const p=s.view==='reference'?s.proposal??s.alternative?.stormwater:s.alternative?.stormwater??s.proposal;
  const editable=s.mode==='manual'||s.role==='street';
  useEffect(()=>{
    if(!active||!map.current||!ready)return;
    const group=L.layerGroup().addTo(map.current);const style={pane:'drainage',interactive:false};
    const r=L.canvas({pane:'drainage'}).addTo(group);
    if(s.bounds){const [w,b,e,n]=s.bounds;L.rectangle([[b,w],[n,e]],{...style,renderer:r,color:'#007872',fillOpacity:.07,weight:2}).addTo(group);}
    if(s.hydro&&s.catalog)L.geoJSON(s.catalog.hydro,{...style,style:{...style,renderer:r,color:'#24818f',opacity:.85,weight:2}}).addTo(group);
    const allowed=new Set(s.catalog?.allowed);const streets=new Set(s.streets);
    if(s.geo&&s.catalog&&(s.restrictions||s.difference||editable||streets.size)){
      for(const f of s.geo.features){const k=f.properties.id;if(!f.properties.a||f.geometry.type!=='LineString')continue;
        const dx=f.properties.index===undefined?null:s.difference?.[f.properties.index];
        const threshold=s.view==='duration'?10:.01;
        const delta=typeof dx==='number'&&Math.abs(dx)>=threshold;
        const marked=streets.has(k); const veto=s.restrictions&&!allowed.has(k);
        if(delta||marked||veto||editable&&allowed.has(k)) L.polyline((f.geometry.coordinates as XY[]).map(latLng),{...style,renderer:r,
          color:delta?(dx!>0?'#a44726':'#007872'):marked?'#007872':veto?'#8a5b50':'#627483',opacity:delta||marked?.95:veto?.42:.25,weight:delta||marked?4:2}).addTo(group);
      }
      if(s.difference)for(const f of s.geo.features){const i=f.properties.index;if(i===undefined||f.geometry.type!=='Point')continue;
        const d=s.difference[i];if(typeof d==='number'&&Math.abs(d)>=(s.view==='duration'?10:.01))L.circleMarker(latLng(f.geometry.coordinates as XY),{...style,renderer:r,radius:3,weight:1,color:d>0?'#a44726':'#007872',fillOpacity:.9}).addTo(group);
      }
    }
    if(p){
      L.polyline(p.line.map(latLng),{...style,renderer:r,color:'#fff',weight:7}).addTo(group);
      L.polyline(p.line.map(latLng),{...style,renderer:r,color:'#77426d',weight:4,dashArray:'8 5'}).addTo(group);
      L.polyline(p.receiver.connector.map(latLng),{...style,renderer:r,color:'#b46113',weight:4,dashArray:'2 5'}).addTo(group);
      p.captures.forEach((q,i)=>L.circleMarker(latLng(q.point),{...style,renderer:r,interactive:!s.role,bubblingMouseEvents:false,color:'#fff',weight:1.5,fillColor:'#007872',fillOpacity:1,radius:4})
        .bindTooltip(`Sumidero ${i+1} · ${number(q.station_m,1)} m`).addTo(group));
      L.circleMarker(latLng(p.receiver.connector.at(-1)!),{...style,renderer:r,color:'#fff',weight:2,fillColor:'#b46113',fillOpacity:1,radius:6}).addTo(group);
    }
    return ()=>{group.remove();};
  },[ready,active,p,map,s.catalog,s.hydro,s.restrictions,s.bounds,s.streets,s.geo,s.difference,s.view,s.role,editable]);
  return null;
}

export type StormAssessment={protected:{event_m:number[];final_m:number[];event_pct:number[];mean_peak_m:number[];mean_duration_s:number[];segments:number[];junctions:number[];
  relieved_m:number;reference_simultaneous_sampled_m:number;intervention_simultaneous_exact_m:number};other_roads:{new_m:number;aggravated_m:number};
  residual:{new_m2:number;aggravated_m2:number;final_volume_m3:number[]};receiver:{new_m2:number;aggravated_m2:number;max_depth_m:number[];reference_simultaneous_sampled_m2:number;intervention_simultaneous_exact_m2:number};
  surface_return_to_roads_m3:number[];mass_residual_m3:number;source_residual_m3:number[]};
export function StormwaterResults({result}:{result:Result}) {
  const a=result.stormwater_assessment,summary=result.stormwater_summary;if(!a||!summary)return null;
  const pair=(x:number[])=>x.map(v=>number(v,3)).join(' → ');
  return <section className="storm-results"><h2>Comparación vial y residual</h2><p className="muted">Referencia → intervención. Umbral de inundación: 0,05 m.</p>
    <dl className="sample"><div><dt>Longitud protegida afectada</dt><dd>{pair(a.protected.event_m)} m</dd></div><div><dt>Longitud protegida inundada al final</dt><dd>{pair(a.protected.final_m)} m</dd></div>
      <div><dt>Red afectada</dt><dd>{pair(a.protected.event_pct)} %</dd></div><div><dt>Profundidad máxima media por tramo</dt><dd>{pair(a.protected.mean_peak_m)} m</dd></div>
      <div><dt>Duración media por tramo</dt><dd>{pair(a.protected.mean_duration_s)} s</dd></div><div><dt>Segmentos afectados</dt><dd>{pair(a.protected.segments)}</dd></div><div><dt>Intersecciones afectadas</dt><dd>{pair(a.protected.junctions)}</dd></div>
      <div><dt>Longitud que deja de inundarse</dt><dd>{number(a.protected.relieved_m)} m</dd></div><div><dt>Máximo simultáneo vial (referencia muestreada)</dt><dd>{number(a.protected.reference_simultaneous_sampled_m)} m</dd></div>
      <div><dt>Máximo simultáneo vial (intervención, subpasos)</dt><dd>{number(a.protected.intervention_simultaneous_exact_m)} m</dd></div>
      <div><dt>Fuera de zona: longitud nueva / agravada</dt><dd>{number(a.other_roads.new_m)} / {number(a.other_roads.aggravated_m)} m</dd></div>
      <div><dt>Terreno residual: área nueva / agravada</dt><dd>{number(a.residual.new_m2)} / {number(a.residual.aggravated_m2)} m²</dd></div>
      <div><dt>Radio de descarga de 150 m: área nueva / agravada</dt><dd>{number(a.receiver.new_m2)} / {number(a.receiver.aggravated_m2)} m²</dd></div>
      <div><dt>Profundidad máxima en el entorno receptor</dt><dd>{pair(a.receiver.max_depth_m)} m</dd></div>
      <div><dt>Volumen residual final</dt><dd>{pair(a.residual.final_volume_m3)} m³</dd></div>
      <div><dt>Captación acumulada / depósito interno</dt><dd>{number(summary.captured_m3)} / {number(summary.deposited_m3)} m³</dd></div>
      <div><dt>Residuo global de masa</dt><dd>{a.mass_residual_m3.toExponential(2)} m³</dd></div></dl>
    <details><summary>Capacidad y procedencia</summary><dl className="sample">
      <div><dt>Capacidad acumulada no aprovechada</dt><dd>{number(summary.unused_capacity_m3)} m³</dd></div>
      {summary.inlets.map((x,i)=><div key={i}><dt>Captado por sumidero {i+1}</dt><dd>{number(x.captured_m3,4)} m³</dd></div>)}
      {summary.captured_by_source_m3?.map((x,i)=><div key={i}><dt>{['Serranía','Lluvia urbana','Resto del dominio','Agua inicial'][i]}</dt>
        <dd>{number(x,4)} m³ captados · residuo {a.source_residual_m3[i]?.toExponential(2)} m³</dd></div>)}
    </dl></details>
    <p className="muted">El agua transferida puede volver a las calles y captarse de nuevo. El flujo superficial de terreno a calles fue {pair(a.surface_return_to_roads_m3)} m³. Esta comparación no descarta efectos fuera del dominio o después del evento.</p>
  </section>;
}
