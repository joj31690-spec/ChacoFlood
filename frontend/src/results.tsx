import { useEffect, useRef, useState } from 'react';
import { api, modeName, number, regionNames, root, runTitle } from './simulation';
import type { Run, Simulation } from './simulation';

type Entry = Run & { bytes:number; temporary_bytes:number };
export type Space = { disk_total:number; disk_free:number; quota_used:number; quota_limit:number; quota_min:number; quota_max:number; reserved:number; usable:number; estimate:number|null };
type Inventory = Space & { results_bytes:number; temporary_bytes:number; count:number; items:Entry[]; unknown:{name:string;bytes:number}[]; shared_urban_bytes?:number|null };
type Plan = { selected:Run[]; dependents:Run[]; blocked:string[]; estimated_bytes:number };
export const bytes = (v:number) => v >= 1024**3 ? `${number(v/1024**3)} GiB` : v >= 1024**2 ? `${number(v/1024**2)} MiB` : `${number(v/1024)} KiB`;
export const json = (body:unknown, method='POST') => ({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});

export function ManageResults({sim}: {sim:Simulation}) {
  return <button type="button" className="quiet" onClick={()=>sim.setManageOpen(true)}>Gestionar resultados</button>;
}

export function ResultManager({sim}: {sim:Simulation}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [data,setData] = useState<Inventory>();
  const [selected,setSelected] = useState<string[]>([]);
  const [mode,setMode] = useState('');
  const [drain,setDrain] = useState('');
  const [sort,setSort] = useState('date');
  const [name,setName] = useState<{id:string;value:string}>();
  const [plan,setPlan] = useState<Plan>();
  const [working,setWorking] = useState(false);
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const [quota,setQuota] = useState('');
  const refresh = async () => setData(await api<Inventory>(`${root}/storage`));
  useEffect(()=>{
    if (!sim.manageOpen) return;
    dialog.current?.showModal();
    return () => dialog.current?.close();
  },[sim.manageOpen]);
  useEffect(()=>{
    if (!sim.manageOpen) return;
    const abort = new AbortController();
    api<Inventory>(`${root}/storage`,{signal:abort.signal}).then(setData).catch(e=>{if (!abort.signal.aborted) setError(e.message);});
    return () => abort.abort();
  },[sim.manageOpen,sim.run?.id,sim.run?.status]);
  const close = () => {if (!working) {setPlan(undefined);setSelected([]);setName(undefined);setError('');setNotice('');setData(undefined);sim.setManageOpen(false);}};
  async function action(fn:()=>Promise<void>, mutate=false) {
    setWorking(true);setError('');setNotice('');
    try {await fn();} catch (e) {setError((e as Error).message);}
    finally {
      if (mutate) {
        const outcomes = await Promise.allSettled([sim.refreshCatalog(),refresh()]);
        if (outcomes.some(o=>o.status==='rejected')) setError(previous=>`${previous ? previous+' ' : ''}No se pudo actualizar el catálogo.`);
      }
      setWorking(false);
    }
  }
  const items = (data?.items ?? []).filter(r=>(!mode || mode===r.scenario.mode) && (!drain || (drain==='yes')===!!r.drainage));
  if (sort==='size') items.sort((a,b)=>b.bytes-a.bytes);
  if (sort==='name') items.sort((a,b)=>runTitle(a).localeCompare(runTitle(b),'es'));
  const preview = (ids:string[]) => void action(async()=>setPlan(await api<Plan>(`${root}/deletion/preview`,json({ids}))));
  return <dialog ref={dialog} className="result-manager" aria-labelledby="manager-title" onCancel={e=>{e.preventDefault();close();}}>
    <header className="manager-heading"><h2 id="manager-title">Gestionar resultados</h2><button type="button" onClick={close} disabled={working}>Cerrar</button></header>
    {error && <p className="form-error" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {data ? <>
      <div className="storage-line"><strong>{bytes(data.results_bytes)} en el directorio de resultados</strong><span>{data.count} simulaciones completas · {bytes(data.temporary_bytes)} en temporales de corridas</span>
        <label>Cuota: {bytes(data.quota_used)} de {bytes(data.quota_limit)}<progress max={data.quota_limit} value={data.quota_used}/></label>
        <span>Disco: {bytes(data.disk_free)} libres de {bytes(data.disk_total)} · Reserva: {bytes(data.reserved)} · Utilizable: {bytes(data.usable)}</span>
        {data.quota_used>data.quota_limit && <span className="form-error">El uso lógico supera la cuota. No se pueden iniciar más corridas.</span>}
        {Math.max(0,data.quota_limit-data.quota_used)>data.usable && <span className="muted">El espacio libre tras la reserva es menor que el margen de cuota.</span>}
      </div>
      <details><summary>Configurar cuota</summary>
        <p className="muted">La cuota no reserva disco ni elimina resultados. Límites: {bytes(data.quota_min)} a {bytes(data.quota_max)}.</p>
        <form className="manager-controls" onSubmit={e=>{e.preventDefault();void action(async()=>{
          const value = Math.round(Number(quota || data.quota_limit/1024**3)*1024**3);
          const request = json({max_results_bytes:value},'PATCH');
          setData(await api<Inventory>(`${root}/storage/quota`,{...request,headers:{...request.headers,'X-ChacoFlood-Local':'quota'}}));
          setQuota('');setNotice('Cuota guardada.');
        });}}>
          <label className="field">Cuota lógica (GiB)<input type="number" required min={data.quota_min/1024**3} max={data.quota_max/1024**3} step="any" value={quota || data.quota_limit/1024**3} onChange={e=>setQuota(e.target.value)}/></label>
          <button disabled={working || !!plan || data.items.some(r=>r.status==='running' || r.status==='processing')}>Guardar cuota</button>
        </form>
      </details>
      {data.shared_urban_bytes!=null && <p>Datos compartidos de la red vial: {bytes(data.shared_urban_bytes)}. Incluidos en el almacenamiento; no se eliminan desde aquí.</p>}
      {data.unknown.length>0 && <details><summary>Archivos sin resultado verificable ({data.unknown.length})</summary><p>Se conservan para revisión manual.</p><ul>{data.unknown.map(x=><li key={x.name}>{x.name}: {bytes(x.bytes)}</li>)}</ul></details>}
      {plan ? <div className="delete-panel">
        <h3>Confirmar eliminación definitiva</h3>
        <p>{plan.selected.length + plan.dependents.length} resultados · {bytes(plan.estimated_bytes)} recuperables, aproximadamente. Esta acción es irreversible.</p>
        <ul>{[...plan.selected,...plan.dependents].map(r=><li key={r.id}>{runTitle(r)} ({r.id}){r.reference_id && ` · depende de ${r.reference_id}`}</li>)}</ul>
        {plan.blocked.length>0 && <p className="form-error">Espera a que terminen las ejecuciones activas. Protegidos: {plan.blocked.join(', ')}.</p>}
        {plan.dependents.length>0 && <p>La referencia no se puede eliminar sola. Revisa e incluye sus dependientes para continuar.</p>}
        <button type="button" disabled={working} onClick={()=>{setPlan(undefined);setError('');}}>Cancelar eliminación</button>{' '}
        {plan.dependents.length ? <button type="button" disabled={working || !!plan.blocked.length} onClick={()=>preview([...plan.selected,...plan.dependents].map(r=>r.id))}>Incluir dependientes</button> :
          <button type="button" className="danger" disabled={working || !!plan.blocked.length} onClick={()=>void action(async()=>{
            try {
              const result = await api<{deleted:string[];disk_free:number}>(`${root}/deletion`,json({ids:plan.selected.map(r=>r.id),confirmed:true}));
              setNotice(`Se eliminaron ${result.deleted.length} resultados. Espacio libre en disco: ${bytes(result.disk_free)}.`);
            } finally {setSelected([]);setPlan(undefined);}
          },true)}>Eliminar definitivamente</button>}
      </div> : <>
        <div className="manager-controls">
          <label className="field">Modalidad<select value={mode} onChange={e=>setMode(e.target.value)}><option value="">Todas</option>{(['sequential','openmp','mpi','hybrid'] as const).map(m=><option key={m} value={m}>{modeName(m)}</option>)}</select></label>
          <label className="field">Drenaje<select value={drain} onChange={e=>setDrain(e.target.value)}><option value="">Todos</option><option value="yes">Con drenaje</option><option value="no">Sin drenaje</option></select></label>
          <label className="field">Ordenar por<select value={sort} onChange={e=>setSort(e.target.value)}><option value="date">Fecha reciente</option><option value="size">Mayor tamaño</option><option value="name">Nombre</option></select></label>
        </div>
        <div className="manager-controls"><button type="button" disabled={working || !data.items.length} onClick={()=>setSelected(data.items.map(r=>r.id))}>Seleccionar todos los resultados</button>
          <button type="button" disabled={!selected.length || working} onClick={()=>setSelected([])}>Limpiar selección</button>
          <button type="button" disabled={!selected.length || working} onClick={()=>preview(selected)}>Revisar eliminación ({selected.length})</button></div>
        {!items.length && <p>No hay resultados para estos filtros.</p>}
        <ul className="manager-list">{items.map(r=><li key={r.id}>
          <div className="manager-row"><label><input type="checkbox" checked={selected.includes(r.id)} onChange={e=>setSelected(all=>e.target.checked ? [...all,r.id] : all.filter(i=>i!==r.id))}/> {runTitle(r)}</label>
            <span>{bytes(r.bytes)} · {{complete:'Completa',failed:'Fallida o incompleta',running:'En cálculo',processing:'En escritura'}[r.status]}</span>
            <button type="button" disabled={working || r.status==='running' || r.status==='processing'} onClick={()=>setName({id:r.id,value:r.name ?? ''})}>Renombrar</button>
            <button type="button" disabled={working} onClick={()=>preview([r.id])}>Eliminar</button></div>
          {name?.id===r.id && <form className="manager-controls" onSubmit={e=>{e.preventDefault();void action(async()=>{await api(`${root}/${r.id}/name`,json({name:name.value},'PATCH'));setName(undefined);setNotice('Nombre guardado.');},true);}}>
            <label className="field">Nombre<input value={name.value} maxLength={100} onChange={e=>setName({id:r.id,value:e.target.value})}/></label>
            <button disabled={working}>Guardar nombre</button><button type="button" disabled={working} onClick={()=>setName(undefined)}>Cancelar</button></form>}
          <details><summary>Detalles · {modeName(r.scenario.mode)} · {r.created_at ? new Date(r.created_at).toLocaleString('es-BO') : 'Fecha no disponible'}</summary>
            <p>{r.id} · {r.scenario.ranks} ranks × {r.scenario.threads} hilos · {r.scenario.domain} · {r.drainage ? 'Con drenaje' : 'Sin drenaje'}</p>
            <p>{regionNames[r.scenario.rain_region ?? 'all']} · {r.scenario.rain_mm_h} mm/h · lluvia de {r.scenario.rain_minutes} min · total {r.scenario.total_minutes} min</p>
            {r.error && <p>{r.error}</p>}{r.temporary_bytes>0 && <p>Temporales: {bytes(r.temporary_bytes)}</p>}</details>
        </li>)}</ul>
      </>}
    </> : !error && <p>Consultando el almacenamiento…</p>}
  </dialog>;
}
