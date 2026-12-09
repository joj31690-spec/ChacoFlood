import L from 'leaflet';
import { api } from './simulation';

type CurrentResponse = { arrows: [number,number,number,number,number,number][] };

export const currentSpacing = { low:60, normal:40, detailed:22 };
export type Density = keyof typeof currentSpacing;

export function currents(map: L.Map, status: (error: boolean, key: string) => void) {
  const canvas = document.createElement('canvas');
  canvas.className = 'current-canvas';
  canvas.setAttribute('aria-hidden','true');
  map.getContainer().append(canvas);
  canvas.hidden = true;
  let request: AbortController | undefined;
  let settings: {url:string; threshold:number; density:Density; key:string} | undefined;
  let moving = false;
  const hide = () => { request?.abort(); canvas.hidden = true; };
  const update = async () => {
    request?.abort();
    if (!settings || moving) return;
    const {url, threshold, density, key} = settings;
    const abort = new AbortController();
    request = abort;
    const size = map.getSize();
    if (!size.x || !size.y) return;
    const bounds = map.getBounds();
    const center = map.getCenter();
    const px = map.latLngToContainerPoint(center);
    const separation = currentSpacing[density];
    const spacing = map.distance(center,map.containerPointToLatLng(px.add([separation*.65,0])));
    try {
      const { arrows } = await api<CurrentResponse>(`${url}/vectors?${new URLSearchParams({
        west:String(Math.max(-180,bounds.getWest())), east:String(Math.min(180,bounds.getEast())),
        south:String(Math.max(-85,bounds.getSouth())), north:String(Math.min(85,bounds.getNorth())),
        spacing_m:String(Math.min(1e7,Math.max(1,spacing))), threshold:String(threshold),
      })}`, {signal:abort.signal});
      if (abort.signal.aborted) return;
      const scale = Math.min(2,window.devicePixelRatio || 1);
      canvas.width = Math.round(size.x*scale); canvas.height = Math.round(size.y*scale);
      canvas.style.width = `${size.x}px`; canvas.style.height = `${size.y}px`;
      const ctx = canvas.getContext('2d');
      if (!ctx) { hide(); status(true,key); return; }
      ctx.scale(scale,scale);
      ctx.lineCap = 'round'; ctx.lineJoin = 'round';
      const origin = map.getPixelOrigin();
      const offset = map.layerPointToContainerPoint([0,0]);
      const occupied = new Map<string,L.Point>();
      let count = 0;
      for (const [lat,lon,lat2,lon2,activity,magnitude] of arrows.sort((a,b) => b[4]-a[4])) {
        // Use unrounded projected points to preserve bearings when a cell is smaller than one pixel.
        const start = map.project([lat,lon]);
        const p = start.subtract(origin).add(offset);
        if (p.x < 0 || p.y < 0 || p.x >= size.x || p.y >= size.y) continue;
        const x = Math.floor(p.x/separation), y = Math.floor(p.y/separation);
        let crowded = false;
        for (let j=y-1;j<=y+1;j++) for (let i=x-1;i<=x+1;i++) {
          const neighbor = occupied.get(`${i}:${j}`);
          if (neighbor && (i === x && j === y || p.distanceTo(neighbor) < separation)) crowded = true;
        }
        if (crowded) continue;
        occupied.set(`${x}:${y}`,p); count++;
        const delta = map.project([lat2,lon2]).subtract(start);
        const q = Math.hypot(delta.x,delta.y);
        const strength = Math.min(1,Math.log10(1+activity/.001)/3);
        const length = Math.min(separation-5,7+17*strength);
        ctx.globalAlpha = .48+.52*strength;
        ctx.beginPath();
        if (!q || magnitude < .12*activity) {
          ctx.arc(p.x,p.y,Math.max(2,length/6),0,2*Math.PI);
        } else {
          ctx.save(); ctx.translate(p.x,p.y); ctx.rotate(Math.atan2(delta.y,delta.x));
          ctx.moveTo(-length/2,0); ctx.lineTo(length/2,0);
          ctx.moveTo(length/2-4,-3.3);ctx.lineTo(length/2,0);ctx.lineTo(length/2-4,3.3);
          ctx.restore();
        }
        ctx.strokeStyle = '#fff'; ctx.lineWidth = 2.8+1.3*strength; ctx.stroke();
        ctx.strokeStyle = '#162139'; ctx.lineWidth = 1.2+strength; ctx.stroke();
      }
      canvas.dataset.count = String(count);
      canvas.dataset.density = density;
      canvas.hidden = false;
      status(false,key);
    } catch { if (!abort.signal.aborted) { hide(); status(true,key); } }
  };
  const start = () => { moving = true; hide(); };
  const end = () => { moving = false; void update(); };
  map.on('movestart zoomstart',start).on('moveend resize',end);
  return {
    set(next: typeof settings) { settings = next; if (next) void update(); else hide(); },
    remove() { hide(); map.off('movestart zoomstart',start).off('moveend resize',end); canvas.remove(); },
  };
}
