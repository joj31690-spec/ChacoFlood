// Match ACTIVITY_BREAKS / ACTIVITY_COLORS in backend/simulations.py.
export const flowBreaks = [0, .01, .1, 1, 10];
export const flowColors = ['#a8d6cb','#7cbdaf','#509f93','#2c8077','#155d57'];
export const roadWidths = [1.25, 1.55, 1.85, 2.2, 2.65];

export function flowClass(q:number) {
  for(let i=flowBreaks.length-1;i>0;i--) if(q>=flowBreaks[i]) return i;
  return 0;
}

export function FlowLegend({urban}:{urban:boolean}) {
  const ranges = ['> 0 a < 0,01','0,01 a < 0,1','0,1 a < 1','1 a < 10','10 o más'];
  return <div className="legend depth-legend flow-legend" aria-label="Escala de intensidad">
    <strong>Intensidad de corriente · m³/s</strong>
    <small>{urban?'Magnitud del caudal neto medio por conexión.':'Actividad media por celda: mitad de entradas más salidas por segundo.'}</small>
    {ranges.map((r,i)=><span key={r}><i style={{background:flowColors[i],height:urban?roadWidths[i]:undefined}} /> {r}</span>)}
    <small>Escala visual fija para comparar resultados del mismo modelo. No clasifica peligro.</small>
  </div>;
}
