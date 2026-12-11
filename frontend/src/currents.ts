import L from 'leaflet';
import { api } from './simulation';

type Arrow = [number,number,number,number,number,number];
const spacing = {low:64,normal:44,detailed:26};
export type Density = keyof typeof spacing;
export const motionSpeeds = {slow:16,normal:30,fast:48}; // screen pixels per second
export type Speed = keyof typeof motionSpeeds;
export type DirectionOptions = {density:Density; arrows:boolean; animate:boolean; speed:Speed};
export type Track = {points:L.Point[]; strength:number; stationary?:boolean};

function prepare({points,strength,stationary}:Track) {
  const distances=[0];
  for(let i=1;i<points.length;i++) distances.push(distances[i-1]+points[i-1].distanceTo(points[i]));
  const length=distances[distances.length-1];
  function at(distance:number) {
    if(!length)return {p:points[0],angle:0};
    let i=1;
    while(i<points.length-1 && (distances[i]<distance || distances[i]===distances[i-1]))i++;
    const a=points[i-1], d=points[i].subtract(a), t=(distance-distances[i-1])/(distances[i]-distances[i-1]||1);
    return {p:a.add(d.multiplyBy(t)),angle:Math.atan2(d.y,d.x)};
  }
  return {at,length,strength,stationary,center:at(length/2).p};
}

export function projector(map:L.Map) {
  const origin=map.getPixelOrigin().subtract(map.layerPointToContainerPoint([0,0]));
  return (p:L.LatLngExpression)=>map.project(p).subtract(origin);
}

// Both models use one canvas. Projection, selection and path lengths are rebuilt
// only when the data or viewport changes, never in the animation callback.
export function directionCanvas(map:L.Map) {
  const canvas=document.createElement('canvas');
  canvas.className='current-canvas';
  canvas.setAttribute('aria-hidden','true');
  canvas.hidden=true;
  map.getContainer().append(canvas);
  const ctx=canvas.getContext('2d');
  let options:DirectionOptions|undefined, tracks:ReturnType<typeof prepare>[]=[];
  let raf=0, width=0,height=0, epoch=0;
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const stop=()=>{cancelAnimationFrame(raf);raf=0;};
  function draw(now:number) {
    raf=0;
    if(!ctx || !options || canvas.hidden)return;
    ctx.clearRect(0,0,width,height);
    ctx.lineCap='round';ctx.lineJoin='round';
    const motion=options.animate&&!reduced.matches;
    const stroke=(color:string,inner:number,outer:number)=>{
      ctx.strokeStyle='#f2f9f7';ctx.lineWidth=outer;ctx.stroke();
      ctx.strokeStyle=color;ctx.lineWidth=inner;ctx.stroke();
    };
    if(options.arrows) {
      ctx.beginPath();
      for(const track of tracks) {
        const {p,angle}=track.at(track.length/2), len=4+4*track.strength;
        if(track.stationary) {ctx.moveTo(p.x+2.4,p.y);ctx.arc(p.x,p.y,2.4,0,2*Math.PI);continue;}
        ctx.save();ctx.translate(p.x,p.y);ctx.rotate(angle);
        ctx.moveTo(-len,0);ctx.lineTo(len,0);
        ctx.moveTo(len-4,-3);ctx.lineTo(len,0);ctx.lineTo(len-4,3);
        ctx.restore();
      }
      stroke('#162139',1.55,3.25);
    }
    if(motion) {
      let active=false;
      ctx.beginPath();
      for(const track of tracks) {
        if(track.stationary)continue;
        active=true;
        if(track.length<6) {
          // At overview zoom the track is smaller than a readable moving mark.
          // Pulse a fixed bearing glyph rather than extending its travel.
          const {p,angle}=track.at(track.length/2);
          const len=3+2*Math.sin((now-epoch)*motionSpeeds[options.speed]/4000);
          ctx.save();ctx.translate(p.x,p.y);ctx.rotate(angle);
          ctx.moveTo(-len,-2.5);ctx.lineTo(0,0);ctx.lineTo(-len,2.5);ctx.restore();
          continue;
        }
        const distance=((now-epoch)*motionSpeeds[options.speed]/1000+track.length*.48)%(track.length+10);
        if(distance>track.length)continue;
        const tail=Math.max(0,distance-5), first=track.at(tail).p;
        ctx.moveTo(first.x,first.y);
        // Sample the short mark along the stored path, including around bends.
        for(let d=tail+1;d<distance;d++){const {p}=track.at(d);ctx.lineTo(p.x,p.y);}
        const {p,angle}=track.at(distance);ctx.lineTo(p.x,p.y);
        ctx.save();ctx.translate(p.x,p.y);ctx.rotate(angle);
        const wing=Math.min(2.5,distance/2,(track.length-distance+1)/2);
        ctx.moveTo(-wing,-wing);ctx.lineTo(0,0);ctx.lineTo(-wing,wing);
        ctx.restore();
      }
      stroke('#176e68',2,3.5);
      if(active&&!document.hidden)raf=requestAnimationFrame(draw);
    }
  }
  const redraw=()=>{stop();draw(performance.now());};
  reduced.addEventListener('change',redraw);
  const visibility=()=>{if(document.hidden)stop();else redraw();};
  document.addEventListener('visibilitychange',visibility);
  return {
    set(data:Track[], next:DirectionOptions) {
      const size=map.getSize(), scale=Math.min(2,window.devicePixelRatio||1);
      width=size.x;height=size.y;
      canvas.width=Math.round(width*scale);canvas.height=Math.round(height*scale);
      canvas.style.width=`${width}px`;canvas.style.height=`${height}px`;
      ctx?.scale(scale,scale);
      const occupied=new Map<string,L.Point>(), cell=spacing[next.density];
      tracks=[];
      for(const track of data) {
        if(!next.arrows&&track.stationary)continue;
        const candidate=prepare(track), p=candidate.center;
        if(p.x<0||p.x>=width||p.y<0||p.y>=height||(!track.stationary&&!candidate.length))continue;
        const x=Math.floor(p.x/cell),y=Math.floor(p.y/cell);
        let crowded=false;
        for(let j=y-1;j<=y+1;j++)for(let i=x-1;i<=x+1;i++){
          const neighbor=occupied.get(`${i}:${j}`);
          if(neighbor&&(i===x&&j===y||p.distanceTo(neighbor)<cell*.82))crowded=true;
        }
        if(crowded)continue;
        occupied.set(`${x}:${y}`,p);tracks.push(candidate);
        if(tracks.length>=850)break;
      }
      canvas.dataset.count=String(tracks.length);
      canvas.dataset.density=next.density;
      options=next;epoch=performance.now();canvas.hidden=false;redraw();
    },
    options(next:DirectionOptions) {options=next;redraw();},
    hide() {stop();canvas.hidden=true;tracks=[];},
    remove() {stop();reduced.removeEventListener('change',redraw);document.removeEventListener('visibilitychange',visibility);canvas.remove();},
  };
}

type Settings = DirectionOptions & {url:string; threshold:number; key:string};

export function currents(map:L.Map, status:(error:boolean,key:string)=>void) {
  const canvas=directionCanvas(map);
  const cache=new Map<string,Arrow[]>();
  let request:AbortController|undefined, settings:Settings|undefined, moving=false;
  let data:Arrow[]|undefined;
  function render() {
    if(!settings||!data||moving)return;
    const project=projector(map);
    canvas.set(data.map(([lat,lon,lat2,lon2,activity,magnitude])=>{
      const p=project([lat,lon]), delta=project([lat2,lon2]).subtract(p);
      // The endpoint encodes bearing one cell away. Keep marks within the
      // originating cell; their length does not imply a travel distance.
      const short=delta.multiplyBy(Math.min(.35,17/(Math.hypot(delta.x,delta.y)||1)));
      const stationary=!(magnitude>0)||magnitude<.12*activity;
      return {points:[p.subtract(short),p.add(short)],stationary,strength:Math.min(1,Math.log10(1+activity/.001)/3)};
    }),settings);
  }
  async function update() {
    request?.abort();data=undefined;canvas.hide();
    if(!settings||moving)return;
    const {url,threshold,density,key}=settings;
    const size=map.getSize();if(!size.x||!size.y)return;
    const bounds=map.getBounds(), center=map.getCenter(), px=map.latLngToContainerPoint(center);
    const step=map.distance(center,map.containerPointToLatLng(px.add([spacing[density]*.65,0])));
    const params=new URLSearchParams({
      west:String(Math.max(-180,bounds.getWest())),east:String(Math.min(180,bounds.getEast())),
      south:String(Math.max(-85,bounds.getSouth())),north:String(Math.min(85,bounds.getNorth())),
      spacing_m:String(Math.min(1e7,Math.max(1,step))),threshold:String(threshold),
    });
    const path=`${url}/vectors?${params}`;
    const abort=new AbortController();request=abort;
    try {
      let arrows=cache.get(path);
      if(!arrows){
        arrows=(await api<{arrows:Arrow[]}>(path,{signal:abort.signal})).arrows;
        if(abort.signal.aborted)return;
        arrows.sort((a,b)=>b[4]-a[4]);
        cache.set(path,arrows);
        if(cache.size>12)cache.delete(cache.keys().next().value!);
      }
      data=arrows;render();status(false,key);
    } catch {if(!abort.signal.aborted)status(true,key);}
  }
  const start=()=>{moving=true;request?.abort();canvas.hide();};
  const end=()=>{moving=false;void update();};
  map.on('movestart zoomstart',start).on('moveend resize',end);
  return {
    set(next:Settings|undefined) {
      const previous=settings;settings=next;
      if(next&&previous?.key===next.key) {
        if(previous.arrows!==next.arrows)render();else canvas.options(next);
      } else void update();
    },
    remove() {request?.abort();map.off('movestart zoomstart',start).off('moveend resize',end);canvas.remove();},
  };
}
