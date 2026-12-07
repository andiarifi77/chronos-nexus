const icons = {
  expand:"M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5",
  plus:"M5 12h14M12 5v14", minus:"M5 12h14",
  focus:"M12 2v4m0 12v4M2 12h4m12 0h4M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M14 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
  close:"M5 5l14 14M19 5L5 19", back:"M5 5v14M19 5L8 12l11 7Z",
  next:"M19 5v14M5 5l11 7-11 7Z", play:"M7 4L20 12 7 20Z",
  pause:"M6 5h4v14H6ZM14 5h4v14h-4Z",
  restart:"M3 5v6h6M3 11a9 9 0 1 1 2 7",
  heart:"M12 21L4 13C-3 5 7 0 12 7 17 0 27 5 20 13Z",
  check:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M7 12l3 3 7-7",
  fuel:"M4 21V4h10v17M2 21h14M4 11h10M14 14h2q2 0 2 2v2a2 2 0 0 0 4 0V9l-4-4",
  box:"M3 7l9-5 9 5v10l-9 5-9-5ZM3 7l9 5 9-5m-9 5v10M8 5l9 5",
  signal:"M2 12h5l3-8 4 16 3-8h5",
  alert:"M12 3L2 21h20ZM12 10v4m0 3v.3",
  ship:"M3 10L21 3l-7 18-3-8ZM11 13L21 3",
  building:"M3 21h18M5 21V8l7-5v18m0-11h7v11M8 10v1m0 4v1m7-2v1",
  route:"M4 19h11a4 4 0 0 0 0-8H9a3 3 0 0 1 0-6h11M16 2l4 3-4 3",
  time:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2"
};
function icon(name) {
  const filled=["pause","play","back","next"].includes(name);
  return '<svg viewBox="0 0 24 24" aria-hidden="true" fill="'+(filled?"currentColor":"none")+
    '" stroke="currentColor" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round"><path d="'+icons[name]+'"/></svg>';
}
for (const button of document.querySelectorAll("[data-icon]")) button.innerHTML=icon(button.dataset.icon);
const frames=recording.frames;
let current=frames[0], minute=0, playing=false, selected=null, tab="log";
const end=frames[frames.length-1].time;
const format=n=>n.toLocaleString("en-US",{maximumFractionDigits:1});
const precise=n=>n.toLocaleString("en-US",{maximumSignificantDigits:5});
const pretty=s=>s.replaceAll("_"," ").replace(/^./,c=>c.toUpperCase());
const pad=n=>String(n).padStart(2,"0");
const clock=t=>pad(Math.floor(t/60))+":"+pad(Math.floor(t%60));
const events=frames.flatMap(f=>f.events.map(e=>({...e,time:f.time})));
const eventTimes=frames.filter(f=>f.events.length).map(f=>f.time);
const kinds={
  dispatch:["ship","blue"], travel:["ship","blue"], request:["signal","gold"],
  disruption:["alert","red"], failure:["alert","red"], recovery:["check","mint"],
  reroute:["route","gold"], delivery:["box","mint"], construction:["building","violet"],
  shortage:["alert","gold"], invalidation:["route","red"], update:["signal","blue"]
};
const metrics=[
  ["survival","Survival","heart","mint"], ["completed","Missions done","check","blue"],
  ["fuel","Fuel used","fuel","gold"], ["shortages","Shortage units","alert","red"],
  ["delivered","Units delivered","box","violet"], ["events","World events","signal","blue"]
];
function element(tag,parent,content,cls) {
  const node=document.createElement(tag);
  if (content!==undefined) node.textContent=content;
  if (cls) node.className=cls;
  parent.append(node);
  return node;
}
for (const [key,label,glyph,tint] of metrics) {
  const cell=element("div",$("metrics"),undefined,"metric");
  cell.style.setProperty("--tint","var(--"+tint+")");
  element("label",cell).innerHTML=icon(glyph)+label;
  element("strong",cell).id="stat-"+key;
}
function drawScore() {
  const {metrics:m}=current;
  $("score").textContent=m.score.toFixed(3);
  for (const [key] of metrics) {
    $("stat-"+key).textContent=key==="survival" ? format(100*m[key])+"%" : format(m[key]);
  }
  const canvas=$("trend"), w=canvas.clientWidth, h=canvas.clientHeight;
  const ctx=fitCanvas(canvas,w,h);
  const past=frames.slice(0,frames.indexOf(current)+1);
  const values=past.map(f=>f.metrics.score);
  const min=Math.min(...values)-.1, max=Math.max(...values)+.1;
  const height=value=>4+(h-8)*(max-value)/(max-min);
  const y=height(m.score);
  ctx.strokeStyle="#304056";
  ctx.setLineDash([2,4]);
  ctx.beginPath();
  ctx.moveTo(0,h/2);
  ctx.lineTo(w,h/2);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.beginPath();
  ctx.moveTo(2,height(values[0]));
  past.forEach((frame,i)=>ctx.lineTo(2+(w-6)*frame.time/Math.max(1,current.time),height(values[i])));
  ctx.lineTo(w-4,y);
  ctx.lineWidth=2;
  ctx.strokeStyle="#61ead0";
  ctx.stroke();
  ctx.lineTo(w-4,h);
  ctx.lineTo(2,h);
  const fill=ctx.createLinearGradient(0,0,0,h);
  fill.addColorStop(0,"#61ead04a");
  fill.addColorStop(1,"#61ead000");
  ctx.fillStyle=fill;
  ctx.fill();
  ctx.fillStyle="#61ead0";
  ctx.beginPath();
  ctx.arc(w-4,y,3,0,Math.PI*2);
  ctx.fill();
}
function row(title, detail, glyph, tint, action, stamp) {
  const button=element("button",$("feed"),undefined,"row");
  const badge=element("span",button,undefined,"icon");
  badge.innerHTML=icon(glyph);
  badge.style.setProperty("--tint","var(--"+tint+")");
  const label=element("div",button);
  element("strong",label,title);
  element("small",label,detail);
  if (stamp!==undefined) element("time",button,clock(stamp));
  button.onclick=action;
}
function populate() {
  const feed=$("feed");
  feed.replaceChildren();
  if (tab==="log") {
    for (const e of events.filter(e=>e.time<=current.time).reverse().slice(0,150)) {
      row(e.title,e.detail,...kinds[e.kind],()=>{
        jump(e.time);
        if (e.kind==="reroute" || e.kind==="failure" || e.kind==="dispatch") inspect("mission",e.target);
        else if (e.kind==="delivery" || e.kind==="shortage") inspect("planet",e.target);
        else if (current.ships.some(s=>s.id===e.target)) inspect("vessel",e.target);
        else inspect(null);
      },e.time);
    }
  } else if (tab==="fleet") {
    for (const ship of current.ships) {
      const edge=edges.get(ship.route);
      const place=edge ? edge.origin+" → "+edge.destination : ship.location;
      row(ship.id,pretty(ship.state)+" · "+place,"ship",ship.state==="paused" ? "red":"blue",()=>inspect("vessel",ship.id));
    }
  } else {
    for (const m of current.missions) {
      const done=m.status==="completed",failed=m.status==="failed";
      row(m.id,pretty(m.status)+" · "+m.origin+" → "+m.destination,
        done?"check":failed?"alert":"box",done?"mint":failed?"red":"blue",()=>inspect("mission",m.id));
    }
  }
  if (!feed.children.length) element("p",feed,tab==="log"?"No events yet.":"No entries at this minute.","muted");
}
function inspect(type,id) {
  selected=type ? {type,id} : null;
  layoutWorld(current);
  showDetails();
}
function showDetails() {
  const panel=$("inspect"), body=$("details");
  panel.hidden=!selected;
  if (!selected) return;
  const {type,id}=selected;
  const list=type==="planet" ? current.sites : type==="vessel" ? current.ships : current.missions;
  const item=list.find(x=>x.id===id);
  if (!item) {inspect(null);return;}
  body.replaceChildren();
  element("h2",body,id);
  const note=text=>element("div",body,text,"muted");
  const pair=(key,value)=>{
    const line=element("div",body,undefined,"pair");
    element("span",line,key);
    element("strong",line,value);
  };
  if (type==="planet") {
    note(pretty(item.kind)+" · "+format(item.population)+" residents");
    for (const w of item.shortages) element("div",body,pretty(w.resource)+" shortage forecast · "+clock(w.time),"warning-text");
    for (const p of item.incoming) {
      const eta=p.arrival===null ? "Arrival unknown" : "Expected "+clock(p.arrival);
      note(eta+" · "+format(p.amount)+" "+p.resource+" ("+p.mission+")");
    }
    for (const [key,v] of Object.entries(item.stock)) {
      pair(pretty(key),format(v.amount)+" / "+format(v.capacity));
      const bar=element("div",body,undefined,"bar");
      const fill=element("div",bar);
      fill.style.width=(v.capacity ? 100*v.amount/v.capacity : 0)+"%";
      if (!v.available || item.shortages.some(s=>s.resource===key)) fill.style.background="var(--gold)";
      if (!v.available) note("Currently unavailable");
      else if (v.consumption || v.production) note("Per min · +"+precise(v.production)+" produced / −"+precise(v.consumption)+" used");
    }
    note("Inventory at "+clock(current.time));
  } else if (type==="vessel") {
    const edge=edges.get(item.route);
    note(pretty(item.state)+" · "+(edge ? edge.origin+" → "+edge.destination : item.location));
    pair("Fuel",format(item.fuel)+" / "+format(item.fuel_capacity));
    pair("Mission",item.mission||"—");
    pair("Cargo",Object.entries(item.cargo).map(([r,n])=>format(n)+" "+r).join(", ")||"Empty");
    if (edge) {
      pair("Route capacity",format(edge.capacity)+" volume units");
      pair("Base travel time",format(edge.travel_time)+" min");
      pair("Route reliability",precise(100*edge.reliability)+"%");
      pair("Route risk",precise(edge.risk));
    }
  } else {
    note(pretty(item.status)+" · "+item.origin+" → "+item.destination);
    if (item.relief) note("Proactive supply request");
    pair("Ship",item.ship||"Unassigned");
    pair("Priority",format(item.priority));
    pair("Cargo",format(item.cargo_amount)+" "+item.cargo_type);
    pair("Deadline",clock(item.deadline));
    if (item.planned_start!==null) pair("Planned loading",clock(item.planned_start));
    if (["scheduled","in_progress"].includes(item.status)) pair("Expected arrival",item.eta===null?"Unknown":clock(item.eta));
    if (item.path.length) note([item.origin,...item.path.map(k=>edges.get(k)?.destination)].join(" → "));
  }
}
for (const name of ["log","fleet","missions"]) {
  $(name).onclick=()=>{
    $(tab).setAttribute("aria-pressed","false");
    tab=name;
    $(tab).setAttribute("aria-pressed","true");
    populate();
    $("feed").scrollTop=0;
  };
}
$("close").onclick=()=>inspect(null);
function buildReport() {
  const groups=[
    ["Civilization",["civilization_score","population_survival_rate","completed_missions","failed_missions"]],
    ["Search and events",["graph_nodes_explored","candidate_solutions_evaluated","states_explored",
      "dynamic_events_handled","search_space_reduction_percent"]],
    ["Transport",["distance_travelled","fuel_consumed","transportation_cost","total_risk"]],
    ["Computation",["average_replanning_seconds","execution_seconds","peak_memory_bytes"]],
    ["Resources by type",["resources_delivered","resource_shortages","resource_waste"]]
  ];
  const suffix={distance_travelled:" units",fuel_consumed:" units",transportation_cost:" credits",
    total_risk:" risk × ship-min",search_space_reduction_percent:"%"};
  $("coverage").textContent=pretty(recording.scheduler)+" scheduler · "+pretty(recording.status)+
    " · Recorded through minute "+end+" of "+recording.horizon+". These totals cover the entire recording.";
  for (const [name,keys] of groups) {
    const section=element("section",$("results"));
    element("h3",section,name);
    const list=element("dl",section);
    for (const key of keys) {
      const {value,reason}=recording.statistics[key];
      const line=element("div",list);
      element("dt",line,pretty(key.replace(/_(bytes|seconds|percent)$/,"")));
      const output=element("dd",line);
      if (value===null) {
        line.className="unavailable";
        output.textContent="Unavailable · "+reason;
      } else if (typeof value==="object") {
        for (const [resource,amount] of Object.entries(value)) {
          element("span",output,pretty(resource)+" "+precise(amount));
        }
        if (!output.children.length) output.textContent="0 units";
      } else if (key==="population_survival_rate") output.textContent=precise(value*100)+"%";
      else if (key==="peak_memory_bytes") output.textContent=precise(value/1048576)+" MiB";
      else if (key==="average_replanning_seconds") output.textContent=precise(value*1000)+" ms / call";
      else if (key==="execution_seconds") output.textContent=precise(value)+" s";
      else if (key==="civilization_score") output.textContent=value.toFixed(3)+" pts";
      else output.textContent=(Number.isInteger(value)?format(value):precise(value))+(suffix[key]||"");
    }
  }
}
$("report").onclick=()=>{
  pause();
  if (!$("results").children.length) buildReport();
  $("summary").showModal();
  $("summary").scrollTop=0;
};
$("policy").textContent=pretty(recording.scheduler)+" scheduler"+(recording.status==="completed"?"":" · Partial run");
$("end").textContent=clock(end);
$("seek").max=end;
$("seek").disabled=end===0;
$("play").disabled=end===0;

// Mark notable moments in the finished trace. Jumping always pauses for inspection.
for (const {time,events:batch} of frames) {
  const notable=batch.filter(e=>["disruption","reroute","request","recovery","shortage"].includes(e.kind));
  if (!notable.length) continue;
  const marker=element("button",$("markers"));
  const primary=notable.find(e=>e.kind==="reroute")||notable[0];
  marker.title=clock(time)+" · "+notable.map(e=>e.title).join(" / ");
  marker.setAttribute("aria-label",marker.title);
  marker.style.left=(100*time/Math.max(1,end))+"%";
  marker.style.setProperty("--tint","var(--"+kinds[primary.kind][1]+")");
  marker.onclick=()=>{
    jump(time);
    inspect(null);
    $("log").click();
  };
}
function refresh() {
  $("counts").textContent=current.sites.length+" locations  ·  "+current.routes.length+" routes  ·  "+current.ships.length+" ships";
  layoutWorld(current);
  showDetails();
  drawScore();
  populate();
  if (tab==="log") $("feed").scrollTop=0;
}
function seek(t) {
  minute=Math.max(0,Math.min(t,end));
  const frame=frames.findLast(f=>f.time<=minute)||frames[0];
  if (frame!==current) {current=frame;refresh();}
  else moveFleet(current);
  $("seek").value=minute;
  $("seek").style.setProperty("--p",100*minute/Math.max(1,end)+"%");
  $("now").textContent=clock(minute);
  $("seek").setAttribute("aria-valuetext",Math.floor(minute)+" minutes");
  $("back").disabled=minute===0;
  $("next").disabled=minute>=end;
  if (minute>=end && playing) pause();
}
let request,previous;
function animate(now) {
  seek(minute+Math.min(.25,(now-previous)/1000)*Number($("speed").value));
  previous=now;
  if (playing) request=requestAnimationFrame(animate);
}
function setPlay(active) {
  playing=active;
  const label=active ? "Pause" : "Play";
  $("play").innerHTML=icon(active?"pause":"play");
  $("play").title=label+" (Space)";
  $("play").setAttribute("aria-label",label);
}
function pause() {
  cancelAnimationFrame(request);
  setPlay(false);
}
function jump(t) {
  pause();
  seek(t);
}
$("play").onclick=()=>{
  if (playing) {pause();return;}
  if (minute>=end) seek(0);
  setPlay(true);
  previous=performance.now();
  request=requestAnimationFrame(animate);
};
$("back").onclick=()=>jump(eventTimes.findLast(t=>t<minute)??0);
$("next").onclick=()=>jump(eventTimes.find(t=>t>minute)??end);
$("restart").onclick=()=>{jump(0);inspect(null);};
$("seek").oninput=e=>jump(Number(e.target.value));
$("wide").hidden=!document.fullscreenEnabled;
$("wide").onclick=()=>document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
document.addEventListener("fullscreenchange",()=>{
  $("wide").title=document.fullscreenElement?"Exit full screen":"Full screen";
  $("wide").setAttribute("aria-label",$("wide").title);
});
document.addEventListener("keydown",e=>{
  if ($("summary").open) return;
  if (e.key==="Escape") inspect(null);
  if (e.target.matches("select, input") || e.altKey || e.ctrlKey || e.metaKey) return;
  if (e.code==="Space" && !e.target.closest("button")) {e.preventDefault();$("play").click();}
  if (e.key==="ArrowLeft") $("back").click();
  if (e.key==="ArrowRight") $("next").click();
});
new ResizeObserver(()=>{
  mapView.width=scene.clientWidth;
  mapView.height=scene.clientHeight;
  paintSky(mapView.width,mapView.height);
  routeContext=fitCanvas($("routes"),mapView.width,mapView.height);
  $("minus").disabled=mapView.zoom===1;
  refresh();
  seek(minute);
}).observe(scene);
