// Generate the sky and globe surfaces once. Only positions and route overlays animate.
function seeded(seed) {
  return () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
}
const random = seeded(814);
const grid = Float32Array.from({length: 65536}, random);
function noise(x, y) {
  const i = Math.floor(x), j = Math.floor(y);
  const smooth = u => u * u * (3 - 2 * u);
  const a = smooth(x - i), b = smooth(y - j);
  const at = (u,v) => grid[(u & 255) + 256 * (v & 255)];
  return (at(i,j) * (1-a) + at(i+1,j) * a) * (1-b) +
         (at(i,j+1) * (1-a) + at(i+1,j+1) * a) * b;
}
function clouds(x, y) {
  let sum = 0;
  for (let weight = .52; weight > .015; weight *= .5) {
    sum += weight * noise(x,y);
    x = x * 2.12 + 1.7;
    y = y * 2.04 + .65;
  }
  return sum;
}
function fitCanvas(el, width, height) {
  const dpr = Math.min(devicePixelRatio, 2);
  el.width = Math.round(width*dpr);
  el.height = Math.round(height*dpr);
  const ctx = el.getContext("2d");
  ctx.scale(dpr,dpr);
  return ctx;
}
function paintSky(width,height) {
  const ctx = fitCanvas($("sky"),width,height);
  const dust = document.createElement("canvas");
  dust.width = 560;
  dust.height = 360;
  const brush = dust.getContext("2d");
  const cloud = brush.createImageData(dust.width,dust.height);
  for (let j=0; j<dust.height; j++) {
    for (let i=0; i<dust.width; i++) {
      const x = i/dust.width, y = j/dust.height;
      const drift = clouds(x*4+25,y*4);
      const band = Math.exp(-10*(y + .68*x - .84 + .45*(drift-.5))**2);
      const n = band * clouds(9*x+drift,9*y) ** 2;
      const p = 4*(j*dust.width+i);
      cloud.data[p] = 5 + n*(29+54*x);
      cloud.data[p+1] = 11 + n*(68-24*x);
      cloud.data[p+2] = 24 + n*117;
      cloud.data[p+3] = 255;
    }
  }
  brush.putImageData(cloud,0,0);
  ctx.drawImage(dust,0,0,width,height);
  const rand = seeded(312);
  for (let i=0; i<width*height/205; i++) {
    const x = rand()*width, y = rand()*height, size = .25 + rand()**5 * 1.1;
    ctx.fillStyle = "rgba(199,220,255,"+(.12+rand()**3*.74)+")";
    ctx.beginPath();
    ctx.arc(x,y,size*.68,0,Math.PI*2);
    ctx.fill();
    if (rand() < .009) {
      ctx.fillRect(x-2,y-.3,4,.6);
      ctx.fillRect(x-.3,y-2,.6,4);
    }
  }
}

// Ocean, mineral and gas worlds use different noise scales and color ramps.
const palettes = [
  ["#624539","#d18a55","#ffdda6"], ["#404d72","#8ba3c4","#e9faff"],
  ["#603d96","#af8be8","#edd8ff"], ["#642b33","#d55a44","#ffb686"],
  ["#0d4f95","#3da88e","#d1faff"], ["#304579","#4c8ef3","#d1e8ff"],
  ["#226068","#4ec1bb","#e3f9e2"], ["#84543e","#daa261","#fff0bb"],
  ["#345c6d","#7da0c8","#c1f5ff"], ["#a14c22","#f3933c","#ffe397"]
];
function globe(index) {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  canvas.width = canvas.height = 256;
  const colors = palettes[index%palettes.length];
  const rgb = colors.map(c => [1,3,5].map(i => parseInt(c.slice(i,i+2),16)));
  const rings = index===7 || index===2;
  const radius = 62;
  const glow = ctx.createRadialGradient(128,128,60,128,128,120);
  glow.addColorStop(0, colors[1]+"62");
  glow.addColorStop(.3,colors[1]+"1e");
  glow.addColorStop(1,colors[1]+"00");
  ctx.fillStyle = glow;
  ctx.fillRect(0,0,256,256);
  function ring(start) {
    ctx.save();
    ctx.translate(128,128);
    ctx.rotate(index===7 ? -.34 : .31);
    for (let r=77; r<118; r++) {
      if (r>101 && r<106) continue;
      ctx.beginPath();
      ctx.ellipse(0,0,r,r*.22,0,start,start+Math.PI);
      ctx.strokeStyle = colors[2];
      ctx.globalAlpha = (.2 + noise(r*.5,3)*.64)*(r<94 ? .86 : .53);
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
    ctx.restore();
  }
  if (rings) ring(Math.PI);
  const image = ctx.getImageData(0,0,256,256);
  for (let j=-radius; j<=radius; j++) {
    for (let i=-radius; i<=radius; i++) {
      const x=i/radius, y=j/radius;
      if (x*x+y*y>1) continue;
      const z=Math.sqrt(1-x*x-y*y);
      const u=Math.atan2(x,z)+27*index, v=Math.asin(y);
      const terrain=clouds(4*u,4*v+index);
      const bands=clouds(u*.95, 14*(v + x*.23 + terrain*.07));
      let t = rings || index===9 ? bands : terrain;
      if (index===4) t=terrain<.5 ? .1 : terrain;
      t=Math.max(0,Math.min(1,(t-.25)*1.95));
      const layer=t<.5 ? 0 : 1;
      const light=Math.max(.06, .23 - .62*x - .58*y + .35*z);
      const rim=(1-z)**3;
      const vapor = Math.max(0,clouds(10*u+terrain,13*v)-.52)*330;
      const p=4*((128+j)*256+128+i);
      for (let k=0;k<3;k++) {
        const color = rgb[layer][k] + (rgb[layer+1][k]-rgb[layer][k])*(2*t-layer);
        image.data[p+k] = (color + vapor)*light + rgb[2][k]*rim*(.32+.36*light) + 5;
      }
      image.data[p+3]=255;
    }
  }
  ctx.putImageData(image,0,0);
  if (rings) ring(0);
  return canvas;
}

const scene = $("map");
const mapView = {width:0, height:0, zoom:1, dx:0, dy:0};
const siteNodes = new Map(), shipNodes = new Map();
const surfaces = new Map();
let routeContext, positions, edges;
function makeObject(id,type) {
  const button=document.createElement("button");
  button.className=type;
  button.setAttribute("aria-label","Inspect "+id);
  button.title=id;
  button.onclick=() => { if (!moved) inspect(type,id); };
  $("objects").append(button);
  return button;
}
function place(node, point) {
  node.style.left=point.x+"px";
  node.style.top=point.y+"px";
}
function layoutWorld(frame) {
  const {width:w,height:h,zoom,dx,dy}=mapView;
  const xs=frame.sites.map(s=>s.x), ys=frame.sites.map(s=>s.y);
  const minX=Math.min(...xs), minY=Math.min(...ys);
  const spanX=Math.max(...xs)-minX, spanY=Math.max(...ys)-minY;
  const scale=Math.min(1.12,w/920,h/540) * Math.sqrt(zoom);
  const factor=Math.min(1,Math.sqrt(12/frame.sites.length));
  positions=new Map();
  edges=new Map(frame.routes.map(e=>[e.id,e]));
  for (const node of siteNodes.values()) node.hidden=true;
  frame.sites.forEach((s,i)=>{
    const nx=spanX ? (s.x-minX)/spanX-.5 : 0;
    const ny=spanY ? (s.y-minY)/spanY-.5 : 0;
    const size=Math.max(6,Math.max(w<600 ? 21 : 27,[48,33,45,42,65,36,34,48,40,52][i%10]*scale)*factor);
    const pos={
      x:w/2+nx*(w-Math.max(102,w*.19))*zoom+dx,
      y:h/2+ny*(h-Math.max(195,h*.32))*zoom+dy,
      r:size/2
    };
    positions.set(s.id,pos);
    if (!siteNodes.has(s.id)) {
      const node=makeObject(s.id,"planet");
      const label=document.createElement("span");
      label.className="name";
      label.textContent=s.id;
      const variant=i%10;
      if (!surfaces.has(variant)) surfaces.set(variant,globe(variant).toDataURL());
      const surface=document.createElement("img");
      surface.alt="";
      surface.draggable=false;
      surface.src=surfaces.get(variant);
      node.append(surface,label);
      siteNodes.set(s.id,node);
    }
    const node=siteNodes.get(s.id);
    node.hidden=false;
    place(node,pos);
    node.style.width=node.style.height=size+"px";
    node.firstChild.style.width=size*2.06+"px";
    node.lastChild.hidden=frame.sites.length>25 && zoom<1.5 && selected?.id!==s.id;
    node.classList.toggle("warning",s.shortages.length>0);
    node.classList.toggle("selected",selected?.type==="planet" && selected.id===s.id);
    node.title=s.id+" · "+format(s.population)+" residents";
  });
  const assigned=new Set(frame.missions.filter(m=>["scheduled","in_progress"].includes(m.status)).flatMap(m=>m.path));
  for (const ship of frame.ships) if (ship.route) assigned.add(ship.route);
  const rerouted=new Set(frame.events.filter(e=>e.kind==="reroute").flatMap(e=>e.path));
  const highlighted=frame.missions.find(m=>selected?.type==="mission" && m.id===selected.id);
  const ctx=routeContext;
  ctx.clearRect(0,0,w,h);
  const layer=e=>!e.available ? 4 : rerouted.has(e.id) || highlighted?.path.includes(e.id) ? 3 :
    assigned.has(e.id) ? 2 : e.wormhole ? 1 : 0;
  for (const edge of [...frame.routes].sort((a,b)=>layer(a)-layer(b))) {
    const a=positions.get(edge.origin), b=positions.get(edge.destination);
    const level=layer(edge);
    const color=["#40577a","#ae8aff","#50d9c4","#fff1a6","#ff6e7b"][level];
    ctx.save();
    ctx.lineWidth=[1.25,2,2,3,2][level];
    ctx.strokeStyle=color;
    if (level>=2) { ctx.shadowColor=color; ctx.shadowBlur=level===3 ? 12 : 5; }
    if (!edge.available || edge.wormhole) ctx.setLineDash(edge.available?[4,6]:[8,6]);
    ctx.beginPath();
    ctx.moveTo(a.x,a.y);
    ctx.lineTo(b.x,b.y);
    ctx.stroke();
    ctx.restore();
    // Direction of travel along each one-way corridor.
    if (edge.available && Math.hypot(b.x-a.x,b.y-a.y)>a.r+b.r+36) {
      ctx.save();
      ctx.translate((a.x+b.x)/2,(a.y+b.y)/2);
      ctx.rotate(Math.atan2(b.y-a.y,b.x-a.x));
      ctx.strokeStyle=color;
      ctx.lineWidth=2;
      ctx.beginPath();
      ctx.moveTo(-4,-4);
      ctx.lineTo(1,0);
      ctx.lineTo(-4,4);
      ctx.stroke();
      ctx.restore();
    }
    if (!edge.available) {
      ctx.save();
      ctx.translate((a.x+b.x)/2,(a.y+b.y)/2);
      ctx.beginPath();
      ctx.arc(0,0,9,0,2*Math.PI);
      ctx.fillStyle="#451d32";
      ctx.fill();
      ctx.strokeStyle=color;
      ctx.lineWidth=2;
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(-4,0);
      ctx.lineTo(4,0);
      ctx.stroke();
      ctx.restore();
    }
  }
  for (const ship of frame.ships) {
    if (!shipNodes.has(ship.id)) {
      const node=makeObject(ship.id,"vessel");
      node.innerHTML='<svg viewBox="-16 -16 32 32"><path d="M-7 -3L-16 0 -7 3" fill="#3bdacb"/><path d="M13 0L-9 -8 -5 0 -9 8Z" fill="#f2fffd" stroke="#123c59" stroke-width="1.3"/><path d="M6 0L-6 -1 -6 1Z" fill="#579db6"/></svg>';
      shipNodes.set(ship.id,node);
    }
    const node=shipNodes.get(ship.id);
    node.hidden=ship.state==="destroyed";
    node.title=ship.id+" · "+ship.state;
    node.classList.toggle("paused",ship.state==="paused");
    node.classList.toggle("selected",selected?.type==="vessel" && selected.id===ship.id);
    node.style.opacity=ship.route ? 1 : .9;
    node.style.width=node.style.height=(ship.route ? 30 : 22)+"px";
  }
  moveFleet(frame);
}
function moveFleet(frame) {
  const docked=new Map();
  for (const ship of frame.ships) {
    if (ship.state==="destroyed") continue;
    const node=shipNodes.get(ship.id);
    const edge=edges.get(ship.route);
    let angle,point;
    if (edge) {
      const a=positions.get(edge.origin), b=positions.get(edge.destination);
      const advance=ship.state==="travel" ? (minute-frame.time)/ship.duration : 0;
      const fraction=Math.min(1,ship.progress+advance);
      const length=Math.hypot(b.x-a.x,b.y-a.y);
      const offset=Math.min(length*.4,a.r+9);
      const remaining=Math.max(0,length-offset-Math.min(length*.4,b.r+9));
      const t=(offset+remaining*fraction)/Math.max(1,length);
      point={x:a.x+(b.x-a.x)*t,y:a.y+(b.y-a.y)*t};
      angle=Math.atan2(b.y-a.y,b.x-a.x);
    } else {
      const base=positions.get(ship.location);
      const index=docked.get(ship.location)||0;
      docked.set(ship.location,index+1);
      angle=-.75-index*.67;
      point={x:base.x+Math.cos(angle)*(base.r+13),y:base.y+Math.sin(angle)*(base.r+13)};
    }
    place(node,point);
    node.firstChild.style.transform="rotate("+angle+"rad)";
  }
}
function zoomTo(factor) {
  const next=Math.max(1,Math.min(3,mapView.zoom*factor));
  const ratio=next/mapView.zoom;
  mapView.dx*=ratio;
  mapView.dy*=ratio;
  mapView.zoom=next;
  if (next===1) mapView.dx=mapView.dy=0;
  $("plus").disabled=next===3;
  $("minus").disabled=next===1;
  layoutWorld(current);
}
$("plus").onclick=()=>zoomTo(1.3);
$("minus").onclick=()=>zoomTo(1/1.3);
$("center").onclick=()=>zoomTo(0);
let drag, moved=false;
scene.addEventListener("pointerdown", e=>{
  moved=false;
  if (e.target.closest("button,#inspect") || mapView.zoom===1) return;
  drag={x:e.clientX-mapView.dx,y:e.clientY-mapView.dy};
  scene.setPointerCapture(e.pointerId);
  scene.classList.add("dragging");
});
scene.addEventListener("pointermove",e=>{
  if (!drag) return;
  moved=true;
  const limit=(n,size)=>Math.max(-size,Math.min(size,n));
  mapView.dx=limit(e.clientX-drag.x,mapView.width*(mapView.zoom-1)/2);
  mapView.dy=limit(e.clientY-drag.y,mapView.height*(mapView.zoom-1)/2);
  layoutWorld(current);
});
scene.addEventListener("lostpointercapture",()=>{
  drag=null;
  scene.classList.remove("dragging");
});
