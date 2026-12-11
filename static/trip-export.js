import {e} from './ui.js';
import {formatTravelCopy, markdownTravelCopy, wordTravelCopy} from './trip-export-text.js?v=export-2';

export const TRIP_EXPORT_PALETTE=Object.freeze(['#1b6b58','#ae622e','#386db3','#954b7b','#817024','#327d86','#a95449','#647c35','#735caf','#34735e','#a65d7b','#34607c','#977024','#805744','#5275a3','#a54d62','#527d7b','#876c9c','#846b37','#457d35','#6b6581']);
const WIDTH=1440,SCALE=2,LEFT=64,TEXT_X=148,LEFT_END=744,MAP_X=800,MAP_W=576;
const INK='#20382e',MUTED='#69796e',PAPER='#fbfcf8',LINE='#dfe7df';
const FONT='"Microsoft YaHei","PingFang SC",system-ui,sans-serif';
const number=value=>Number.isFinite(value);
const clock=value=>`${String(Math.floor(value/60)).padStart(2,'0')}:${String(value%60).padStart(2,'0')}`;
const clean=value=>String(value??'').replace(/\r\n?/g,'\n');
const safeName=value=>clean(value).replace(/[<>:"/\\|?*\x00-\x1f]/g,'_').replace(/[. ]+$/g,'').slice(0,90)||'旅行';
const color=index=>TRIP_EXPORT_PALETTE[index%TRIP_EXPORT_PALETTE.length];
const fee=place=>{
  if(place.price_kind==='estimated'){
    const range=place.price_estimate_range;
    const amount=Array.isArray(range)?`¥${range[0]}–${range[1]}`:number(place.cost)?`¥${place.cost.toLocaleString('zh-CN')}`:'';
    return amount?`参考费用：${amount} / 人（估算）`:'费用待确认';
  }
  return number(place.cost)?place.cost===0?'参考费用：免费（请核实）':`参考费用：¥${place.cost.toLocaleString('zh-CN')} / 人（请核实）`:'费用待确认';
};
const timing=entry=>entry.time || (number(entry.start)&&number(entry.end)?`${clock(entry.start)}–${clock(entry.end)}`:'时间待安排');

function modelOf(trip,days) {
  if(!Array.isArray(days) || days.length>21 || days.reduce((sum,day)=>sum+(day.entries?.length??0),0)>150)throw Error('导出支持最多 21 天、150 项安排，请减少范围后重试。');
  return {trip,days:days.map((day,index)=>({...day,index,color:color(index),entries:(day.entries??[]).map((entry,ordinal)=>({...entry,place:entry.place??{},ordinal,label:`D${index+1}-${ordinal+1}`,day:index,color:color(index)}))}))};
}
function legText(leg) {
  if(!leg)return '';
  const distance=number(leg.km)?`${leg.path?.length?'路线':'直线'}距离 ${leg.km<1?Math.round(leg.km*1000)+' 米':leg.km+' 公里'}`:'距离待确认';
  return [distance,number(leg.minutes)?[leg.mode,`约 ${leg.minutes} 分钟`].filter(Boolean).join(' · '):''].filter(Boolean).join(' · ');
}
function point(entry) {
  const {lat,lng}=entry.place;
  return number(lat)&&number(lng)&&Math.abs(lat)<=90&&Math.abs(lng)<=180?[lat,lng]:null;
}

export function formatTripExportText(trip,days) {
  const model=modelOf(trip,days);
  return textOf(model,model.days);
}
function textOf(model,selected,embellishments) {
  return formatTravelCopy(model.trip,selected,embellishments);
}

function font(ctx,size=18,weight=400){ctx.font=`${weight} ${size}px ${FONT}`;}
function wrap(ctx,value,width,size=18,weight=400) {
  font(ctx,size,weight);
  const result=[];
  for(const paragraph of clean(value).split('\n')){
    let line='';
    for(const char of Array.from(paragraph)){
      if(line && ctx.measureText(line+char).width>width){result.push(line);line=char;}else line+=char;
    }
    result.push(line);
  }
  return result;
}
function write(ctx,lines,x,y,{size=18,line=26,weight=400,fill=INK}={}) {
  font(ctx,size,weight);ctx.fillStyle=fill;
  lines.forEach((value,index)=>ctx.fillText(value,x,y+index*line));
  return y+lines.length*line;
}
function rounded(ctx,x,y,w,h,r=12,fill=PAPER,stroke='') {
  ctx.beginPath();ctx.roundRect(x,y,w,h,r);
  ctx.fillStyle=fill;ctx.fill();
  if(stroke){ctx.strokeStyle=stroke;ctx.lineWidth=1;ctx.stroke();}
}
function measureRow(ctx,entry,day) {
  if(!entry)return {height:68,empty:true};
  const width=LEFT_END-TEXT_X;
  const names=wrap(ctx,entry.place.name||'未命名地点',width,24,700);
  const addresses=wrap(ctx,'地址：'+(entry.place.address||'待确认'),width,17);
  const leg=entry.ordinal<day.entries.length-1?legText(day.legs?.[entry.ordinal]):'';
  const legs=leg?wrap(ctx,'至下一站：'+leg,width,15):[];
  return {names,addresses,legs,height:Math.max(126,names.length*32+28+addresses.length*24+29+legs.length*22+23)};
}
function heading(ctx,day,continued) {
  const note=!continued&&day.note?wrap(ctx,day.note,LEFT_END-LEFT,17):[];
  return {day,continued,note,height:58+note.length*24+(note.length?12:0)};
}
function longImageOf(model,selected) {
  const measure=document.createElement('canvas').getContext('2d');
  const title=wrap(measure,`${model.trip.request?.destination||'旅行'} · 旅行计划`,1100,36,750);
  const top=140+title.length*45;
  const page={blocks:[],entries:[],days:selected,top,title,cursor:top,maps:[]};
  for(const day of selected){
    const start=page.cursor,head=heading(measure,day,false);
    page.blocks.push({type:'heading',y:page.cursor,...head});page.cursor+=head.height;
    for(const entry of day.entries.length?day.entries:[null]){
      const row=measureRow(measure,entry,day);
      page.blocks.push({type:'row',y:page.cursor,day,entry,...row});
      if(entry)page.entries.push(entry);
      page.cursor+=row.height;
    }
    const mapH=Math.min(760,Math.max(340,page.cursor-start-90));
    const missing=day.entries.filter(entry=>!point(entry)).map(entry=>entry.label).join('、');
    const noteLines=wrap(measure,missing?'待定位：'+missing:'编号对应实际点位，重复地点保留各自编号。',MAP_W,14).length;
    page.maps.push({entries:day.entries,days:[day],mapY:start,mapH});
    page.cursor=Math.max(page.cursor,start+mapH+85+noteLines*21)+30;
  }
  page.height=Math.max(1000,Math.ceil(page.cursor+94));
  // Keep one image even for large trips, reducing resolution within canvas limits.
  page.scale=Math.min(SCALE,30000/page.height,Math.sqrt(24000000/(WIDTH*page.height)));
  if(page.scale<.35)throw Error('行程内容过长，请缩小导出范围或切换文字导出。');
  return page;
}

function mercator(lat){const rad=lat*Math.PI/180;return (1-Math.log(Math.tan(rad)+1/Math.cos(rad))/Math.PI)/2;}
function unwrap(points) {
  const lons=points.map(p=>(p[1]+360)%360).sort((a,b)=>a-b);
  let largest=-1,start=lons[0];
  lons.forEach((lon,index)=>{const next=index===lons.length-1?lons[0]+360:lons[index+1];if(next-lon>largest){largest=next-lon;start=next%360;}});
  return points.map(([lat,lng])=>{let lon=(lng+360)%360;if(lon<start)lon+=360;return [lat,lon];});
}
function mapGeometry(entries,width,height) {
  const located=entries.filter(point);
  if(!located.length)return {located:[],missing:entries,positions:[]};
  const coords=unwrap(located.map(point));
  const polar=coords.some(([lat])=>Math.abs(lat)>85.05112878);
  const normalized=coords.map(([lat,lng])=>[(lng+180)/360,polar?(90-lat)/180:mercator(lat)]);
  const xs=normalized.map(p=>p[0]),ys=normalized.map(p=>p[1]);
  const minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
  const dx=Math.max(maxX-minX,1e-8),dy=Math.max(maxY-minY,1e-8);
  const zoom=dx<1e-7&&dy<1e-7?14:Math.max(0,Math.min(17,Math.floor(Math.log2(Math.min((width-120)/(dx*256),(height-120)/(dy*256))))));
  const world=polar?Math.min((width-120)/dx,(height-120)/dy):256*2**zoom;
  const left=(minX+maxX)/2*world-width/2,top=(minY+maxY)/2*world-height/2;
  return {located,missing:entries.filter(entry=>!point(entry)),positions:normalized.map(([x,y])=>({x:x*world-left,y:y*world-top})),zoom,world,left,top,polar};
}

function grid(ctx,x,y,w,h,geometry) {
  ctx.strokeStyle='#dce5db';ctx.lineWidth=1;
  for(let i=1;i<5;i++){
    const gx=x+w*i/5,gy=y+h*i/5;
    ctx.beginPath();ctx.moveTo(gx,y);ctx.lineTo(gx,y+h);ctx.moveTo(x,gy);ctx.lineTo(x+w,gy);ctx.stroke();
  }
  if(!geometry.located.length)return;
  font(ctx,12);ctx.fillStyle='#89988b';
  for(let i=1;i<5;i++){
    let lng=((geometry.left+w*i/5)/geometry.world)*360-180;
    lng=((lng+180)%360+360)%360-180;
    const ny=(geometry.top+h*i/5)/geometry.world;
    const lat=geometry.polar?90-ny*180:Math.atan(Math.sinh(Math.PI*(1-2*ny)))*180/Math.PI;
    ctx.fillText(lng.toFixed(3)+'°',x+w*i/5+4,y+h-42);
    ctx.fillText(lat.toFixed(3)+'°',x+8,y+h*i/5-5);
  }
}
function overlaps(a,b){return a.x<b.x+b.w+5&&a.x+a.w+5>b.x&&a.y<b.y+b.h+5&&a.y+a.h+5>b.y;}
function markers(ctx,geometry,x,y,w,h) {
  const {located,positions}=geometry;
  // Connecting lines retain itinerary order. Missing locations break the line.
  ctx.setLineDash([7,6]);ctx.lineWidth=3;
  for(let index=1;index<located.length;index++){
    const a=located[index-1],b=located[index];
    if(a.day!==b.day || a.ordinal+1!==b.ordinal)continue;
    ctx.strokeStyle=b.color;ctx.beginPath();ctx.moveTo(x+positions[index-1].x,y+positions[index-1].y);ctx.lineTo(x+positions[index].x,y+positions[index].y);ctx.stroke();
  }
  ctx.setLineDash([]);
  const labels=[];
  located.forEach((entry,index)=>{
    const p=positions[index],actual={x:x+p.x,y:y+p.y};
    font(ctx,14,700);
    const width=Math.max(59,ctx.measureText(entry.label).width+20),height=28;
    let box;
    for(let ring=0;ring<9&&!box;ring++){
      for(const [dx,dy] of [[0,-30],[32,-14],[-32,-14],[0,30],[42,26],[-42,26],[55,-42],[-55,-42]]){
        const candidate={x:actual.x+dx*(1+ring*.55)-width/2,y:actual.y+dy*(1+ring*.55)-height/2,w:width,h:height};
        if(candidate.x<x+5||candidate.y<y+5||candidate.x+width>x+w-5||candidate.y+height>y+h-58)continue;
        if(candidate.y<y+55&&candidate.x<x+365)continue;
        if(!labels.some(previous=>overlaps(candidate,previous))){box=candidate;break;}
      }
    }
    if(!box)box={x:x+8+(index%4)*(w-16)/4,y:y+8+Math.floor(index/4)*38,w:width,h:height};
    labels.push(box);
    ctx.strokeStyle=entry.color;ctx.lineWidth=1.5;ctx.beginPath();ctx.moveTo(actual.x,actual.y);ctx.lineTo(box.x+box.w/2,box.y+box.h/2);ctx.stroke();
    const repeated=positions.slice(0,index).filter(previous=>Math.hypot(previous.x-p.x,previous.y-p.y)<.5).length;
    ctx.beginPath();ctx.arc(actual.x,actual.y,5+repeated*3,0,Math.PI*2);
    if(!repeated){ctx.fillStyle=entry.color;ctx.fill();ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.stroke();}
    else {ctx.strokeStyle='#fff';ctx.lineWidth=5;ctx.stroke();ctx.strokeStyle=entry.color;ctx.lineWidth=3;ctx.stroke();}
    rounded(ctx,box.x,box.y,box.w,box.h,8,entry.color);
    font(ctx,14,700);ctx.fillStyle='#fff';ctx.textAlign='center';ctx.fillText(entry.label,box.x+box.w/2,box.y+19);ctx.textAlign='left';
  });
}

function tileImage(blob,signal) {
  return new Promise((resolve,reject)=>{
    const url=URL.createObjectURL(blob),image=new Image();
    const done=()=>{signal.removeEventListener('abort',abort);URL.revokeObjectURL(url);};
    const abort=()=>{image.onload=null;image.onerror=null;image.src='';done();reject(Error('已停止生成'));};
    image.onload=()=>{done();resolve(image);};image.onerror=()=>{done();reject(Error('底图解码失败'));};
    signal.addEventListener('abort',abort,{once:true});
    if(signal.aborted)abort();else image.src=url;
  });
}
async function drawMap(ctx,page,{signal,cache,skipTiles=false}) {
  const x=MAP_X,y=page.mapY,w=MAP_W,h=Math.max(300,page.mapH);
  const geometry=mapGeometry(page.entries,w,h);
  rounded(ctx,x,y,w,h,18,'#edf2e9');
  ctx.save();ctx.beginPath();ctx.roundRect(x,y,w,h,18);ctx.clip();
  grid(ctx,x,y,w,h,geometry);
  let total=0,loaded=0,regional=false;
  if(geometry.located.length&&!geometry.polar&&!skipTiles){
    const z=geometry.zoom+1,n=2**z,size=128;
    const tiles=[];
    for(let ty=Math.floor(geometry.top/size);ty<=Math.floor((geometry.top+h)/size);ty++){
      if(ty<0||ty>=n)continue;
      for(let tx=Math.floor(geometry.left/size);tx<=Math.floor((geometry.left+w)/size);tx++)tiles.push({tx,ty});
    }
    total=tiles.length;
    let cursor=0;
    await Promise.all(Array.from({length:Math.min(6,total)},async()=>{
      while(cursor<tiles.length&&!signal.aborted){
        const {tx,ty}=tiles[cursor++],key=`${z}/${((tx%n)+n)%n}/${ty}`;
        try {
          let item=cache.get(key);
          if(!item){
            const response=await fetch('/api/map/tiles/osm/'+key,{signal});
            if(!response.ok)throw Error('底图未加载');
            const image=await tileImage(await response.blob(),signal);
            if(signal.aborted)break;
            item={image,detail:response.headers.get('X-Map-Detail')||'street'};
            if(cache.size>=80)cache.delete(cache.keys().next().value);
            cache.set(key,item);
          }
          if(signal.aborted)break;
          ctx.drawImage(item.image,x+tx*size-geometry.left,y+ty*size-geometry.top,size+.3,size+.3);loaded++;regional ||= item.detail!=='street';
        } catch { /* Keep the truthful coordinate grid if tiles are unavailable. */ }
      }
    }));
  }
  if(signal.aborted){ctx.restore();return null;}
  if(!geometry.located.length){
    write(ctx,['本日地点暂无坐标'],x+40,y+h/2-10,{size:24,weight:700,fill:'#637c68'});
    write(ctx,['待定位地点仅列在流程中，未放置地图标记。'],x+40,y+h/2+30,{size:16,fill:MUTED});
  }else markers(ctx,geometry,x,y,w,h);
  const complete=loaded===total&&total>0&&!regional;
  const state=!geometry.located.length?'暂无坐标':geometry.polar?'极区坐标示意图 · 无街道底图':complete?'地点地图':loaded?'坐标示意 · 部分底图未加载':'坐标示意图 · 底图未加载';
  rounded(ctx,x+14,y+14,Math.min(w-28,Math.max(180,state.length*15+28)),34,9,'#ffffffed');
  write(ctx,[state],x+27,y+37,{size:15,weight:650,fill:'#33543e'});
  if(loaded)rounded(ctx,x+10,y+h-28,w-20,22,5,'#ffffffdc');
  write(ctx,[loaded?(regional?'区域示意底图 · 街道底图未加载':'© OpenStreetMap contributors · openstreetmap.org/copyright'):'经纬度坐标网格 · 非街道导航底图'],x+17,y+h-12,{size:12,fill:MUTED});
  ctx.restore();
  let legendY=y+h+28;
  page.days.forEach((day,index)=>{
    const lx=x+(index%2)*w/2,ly=legendY+Math.floor(index/2)*28;
    rounded(ctx,lx,ly-12,12,12,4,day.color);write(ctx,[`第 ${day.index+1} 天 · ${day.date??''}`],lx+20,ly,{size:14,fill:MUTED});
  });
  legendY+=Math.ceil(page.days.length/2)*28;
  const missing=geometry.missing.map(entry=>entry.label).join('、');
  const note=missing?'待定位：'+missing:'编号引线对应实际点位，重复地点保留各自编号。';
  write(ctx,wrap(ctx,note,w,14),x,legendY+12,{size:14,line:21,fill:MUTED});
  return {state,located:geometry.located.length,missing:geometry.missing.length,tiles:loaded,total};
}

function drawFlow(ctx,page,model) {
  ctx.fillStyle=PAPER;ctx.fillRect(0,0,WIDTH,page.height);
  write(ctx,['TravelAI / 旅行手册'],LEFT,48,{size:17,weight:700,fill:'#275d42'});
  write(ctx,page.title,LEFT,102,{size:36,line:45,weight:750});
  const r=model.trip.request??{},meta=[`${page.days[0]?.date??''}${page.days.at(-1)?.date!==page.days[0]?.date?' — '+page.days.at(-1)?.date:''}`,number(r.people)?`${r.people} 人`:'',number(r.budget)?`全程计划预算 ¥${r.budget}`:''].filter(Boolean).join(' · ');
  write(ctx,[meta],LEFT,page.top-35,{size:18,fill:MUTED});
  ctx.strokeStyle=LINE;ctx.beginPath();ctx.moveTo(LEFT,page.top-17);ctx.lineTo(WIDTH-LEFT,page.top-17);ctx.stroke();
  for(const block of page.blocks){
    if(block.type==='heading'){
      write(ctx,[`第 ${block.day.index+1} 天${block.continued?'（续）':''}  /  ${block.day.date??''}`],LEFT,block.y+25,{size:23,weight:700,fill:block.day.color});
      if(block.note.length)write(ctx,block.note,LEFT,block.y+57,{size:17,line:24,fill:MUTED});
      continue;
    }
    const {entry,day,y}=block;
    if(!entry){write(ctx,['当天尚未安排，可保留自由活动时间。'],LEFT,y+24,{size:18,fill:MUTED});continue;}
    const next=page.blocks.find(other=>other.type==='row'&&other.entry?.day===entry.day&&other.entry?.ordinal===entry.ordinal+1);
    if(next){ctx.strokeStyle=entry.color;ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(95,y+32);ctx.lineTo(95,next.y);ctx.stroke();}
    rounded(ctx,LEFT,y,64,30,9,entry.color);font(ctx,14,700);ctx.textAlign='center';ctx.fillStyle='#fff';ctx.fillText(entry.label,96,y+21);ctx.textAlign='left';
    let lineY=write(ctx,block.names,TEXT_X,y+23,{size:24,line:32,weight:700});
    lineY=write(ctx,[[timing(entry),entry.place.category].filter(Boolean).join(' · ')],TEXT_X,lineY,{size:17,line:28,fill:day.color});
    lineY=write(ctx,block.addresses,TEXT_X,lineY,{size:17,line:24,fill:MUTED});
    lineY=write(ctx,[fee(entry.place)+(point(entry)?'':' · 待定位')],TEXT_X,lineY+2,{size:17,line:29,fill:MUTED});
    if(block.legs.length)write(ctx,block.legs,TEXT_X,lineY,{size:15,line:22,fill:'#8a968d'});
  }
  ctx.strokeStyle=LINE;ctx.beginPath();ctx.moveTo(LEFT,page.height-61);ctx.lineTo(WIDTH-LEFT,page.height-61);ctx.stroke();
  write(ctx,['费用标注来源参考或估算 · 同色连线为游览顺序示意，非实际导航路线'],LEFT,page.height-29,{size:15,fill:MUTED});
  write(ctx,['TravelAI'],WIDTH-160,page.height-29,{size:16,weight:700,fill:'#45634d'});
}

export function openTripExport(trip,days) {
  const opener=document.activeElement;
  const dialog=document.createElement('dialog');dialog.className='trip-export-dialog';dialog.setAttribute('aria-labelledby','trip-export-title');
  let model;
  try {model=modelOf(trip,days);}catch(error){
    dialog.innerHTML=`<header class="trip-export-head"><h2 id="trip-export-title">导出行程</h2><button type="button" data-export-close aria-label="关闭导出">×</button></header><p class="trip-export-error" role="alert">${e(error.message)}</p>`;
    document.body.append(dialog);dialog.querySelector('button').onclick=()=>dialog.close();dialog.onclose=()=>dialog.remove();dialog.showModal();return ()=>dialog.remove();
  }
  dialog.innerHTML=`<header class="trip-export-head"><div><span>TRAVELAI / EXPORT</span><h2 id="trip-export-title">导出旅行计划</h2></div><button type="button" data-export-close aria-label="关闭导出">×</button></header>
    <div class="trip-export-options"><div class="trip-export-tabs" role="group" aria-label="导出类型"><button type="button" data-export-mode="image" aria-pressed="true">图片</button><button type="button" data-export-mode="text" aria-pressed="false">文字</button></div><label>导出范围<select name="scope"><option value="all">全部行程 · ${model.days.length} 天</option>${model.days.map(day=>`<option value="${day.index}">第 ${day.index+1} 天 · ${e(day.date)}</option>`).join('')}</select></label><button type="button" class="quiet" data-export-ai hidden ${trip.id?'':'disabled'}>✦ AI 整理文案</button></div>
    <p class="trip-export-error" data-export-error role="alert" hidden></p>
    <div class="trip-export-preview" data-export-preview><div data-image-preview></div><textarea data-text-preview aria-label="旅行文案，可编辑" spellcheck="false" hidden></textarea></div>
    <footer class="trip-export-actions"><span class="trip-export-image-note" data-image-note>一张长图 · 同一天使用同一种颜色</span><button type="button" class="primary" data-export-png>生成长图…</button><button type="button" class="quiet" data-export-copy hidden>复制文案</button><div class="trip-export-text-download" data-text-download hidden><select name="format" aria-label="文字下载格式"><option value="docx">Word 文档</option><option value="md">Markdown</option><option value="txt">纯文本 TXT</option></select><button type="button" class="primary" data-export-text>下载 Word</button></div></footer>
    <span class="trip-export-sr" role="status" aria-live="polite" data-export-live></span>`;
  document.body.append(dialog);
  const controller=new AbortController(),signal=controller.signal;
  const q=selector=>dialog.querySelector(selector);
  const scope=q('[name=scope]'),preview=q('[data-image-preview]'),editor=q('[data-text-preview]'),pngButton=q('[data-export-png]');
  const error=q('[data-export-error]'),live=q('[data-export-live]'),aiButton=q('[data-export-ai]');
  const cache=new Map(),downloads=new Map(),drafts=new Map();
  let mode='image',selected=[],canvas,renderController,aiController,version=0,aiVersion=0,disposed=false;
  const selectedDays=()=>scope.value==='all'?model.days:model.days.filter(day=>day.index===Number(scope.value));
  function message(text=''){error.textContent=text;error.hidden=!text;}
  function filename(){return safeName('TravelAI_'+(trip.request?.destination||'旅行')+(scope.value==='all'?'_全行程':'_第'+(Number(scope.value)+1)+'天'));}
  function download(blob,name){
    if(disposed)return;
    const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();
    const timer=setTimeout(()=>{URL.revokeObjectURL(url);downloads.delete(url);},1500);downloads.set(url,timer);
  }
  function clearCanvas(){if(canvas){canvas.width=1;canvas.height=1;canvas=null;}}
  async function render(){
    const ownVersion=++version;renderController?.abort();renderController=new AbortController();
    const ownSignal=renderController.signal;
    let page;
    clearCanvas();
    try {
      page=longImageOf(model,selected);
      canvas=document.createElement('canvas');canvas.width=Math.floor(WIDTH*page.scale);canvas.height=Math.floor(page.height*page.scale);
      canvas.setAttribute('role','img');canvas.setAttribute('aria-label','完整行程长图，左侧旅行流程，右侧每天的地点地图');
      canvas.dataset.exportPage='1';
      const ctx=canvas.getContext('2d');if(!ctx)throw Error('浏览器无法创建长图，请切换文字导出。');
      ctx.scale(page.scale,page.scale);ctx.textBaseline='alphabetic';drawFlow(ctx,page,model);preview.replaceChildren(canvas);
      pngButton.disabled=true;pngButton.textContent='生成长图…';
      const timeout=setTimeout(()=>renderController?.signal===ownSignal&&renderController.abort(),8000);
      try {
        for(const map of page.maps){
          if(disposed||ownVersion!==version)return;
          const result=await drawMap(ctx,map,{signal:ownSignal,cache,skipTiles:ownSignal.aborted});
          if(!result)await drawMap(ctx,map,{signal:new AbortController().signal,cache,skipTiles:true});
        }
      } finally {clearTimeout(timeout);}
      if(disposed||ownVersion!==version)return;
      pngButton.disabled=false;pngButton.textContent='下载长图 PNG';live.textContent='行程长图已生成';
    } catch(err){if(disposed||ownVersion!==version)return;clearCanvas();preview.replaceChildren();message(err.message);pngButton.disabled=true;pngButton.textContent='下载长图 PNG';}
  }
  function rebuild(){
    selected=selectedDays();message();
    if(mode==='image')render();
    else {if(!drafts.has(scope.value))drafts.set(scope.value,textOf(model,selected));editor.value=drafts.get(scope.value);}
  }
  function cancelAI(){aiVersion++;aiController?.abort();aiButton.disabled=!trip.id;aiButton.textContent='✦ AI 整理文案';}
  function setMode(next){
    cancelAI();mode=next;version++;renderController?.abort();clearCanvas();preview.replaceChildren();
    dialog.dataset.mode=mode;
    dialog.querySelectorAll('[data-export-mode]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.exportMode===mode)));
    preview.hidden=mode!=='image';editor.hidden=mode!=='text';
    [pngButton,q('[data-image-note]')].forEach(node=>node.hidden=mode!=='image');
    [aiButton,q('[data-export-copy]'),q('[data-text-download]')].forEach(node=>node.hidden=mode!=='text');
    rebuild();
  }
  scope.addEventListener('change',()=>{cancelAI();rebuild();},{signal});
  dialog.querySelectorAll('[data-export-mode]').forEach(button=>button.addEventListener('click',()=>{if(mode!==button.dataset.exportMode)setMode(button.dataset.exportMode);},{signal}));
  editor.addEventListener('input',()=>{drafts.set(scope.value,editor.value);message();},{signal});
  q('[name=format]').addEventListener('change',()=>{q('[data-export-text]').textContent='下载 '+({docx:'Word',md:'Markdown',txt:'TXT'}[q('[name=format]').value]);},{signal});
  q('[data-export-text]').addEventListener('click',()=>{
    const text=editor.value,format=q('[name=format]').value;
    if(!text.trim()){message('请先填写要导出的文案。');return;}
    const blob=format==='docx'?wordTravelCopy(text):new Blob(['\ufeff'+(format==='md'?markdownTravelCopy(text):text)],{type:format==='md'?'text/markdown;charset=utf-8':'text/plain;charset=utf-8'});
    download(blob,filename()+'.'+format);
  },{signal});
  q('[data-export-copy]').addEventListener('click',async()=>{
    try {
      if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(editor.value);
      else {editor.focus();editor.select();if(!document.execCommand('copy'))throw Error();}
      live.textContent='文案已复制';q('[data-export-copy]').textContent='✓ 已复制';
      setTimeout(()=>{if(!disposed)q('[data-export-copy]').textContent='复制文案';},1800);
    } catch {editor.focus();editor.select();message('自动复制未成功，已选中文案，可按 Ctrl/Cmd+C 复制。');}
  },{signal});
  aiButton.addEventListener('click',async()=>{
    const sequence=++aiVersion,key=scope.value,before=editor.value;aiController?.abort();aiController=new AbortController();
    aiButton.disabled=true;aiButton.textContent='正在整理…';message();
    try {
      const response=await fetch('/api/trips/'+encodeURIComponent(trip.id)+'/export/copy',{method:'POST',headers:{'Content-Type':'application/json'},signal:aiController.signal,body:JSON.stringify({days:selected.map(day=>({index:day.index,date:day.date,note:day.note||'',entries:day.entries.map(entry=>({place:entry.place}))}))})});
      const result=await response.json();if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'文案整理失败，请重试。');
      if(disposed||sequence!==aiVersion||scope.value!==key)return;
      if(editor.value!==before){message('你已修改文案，本次 AI 结果未覆盖编辑内容。');return;}
      editor.value=textOf(model,selected,result);drafts.set(key,editor.value);live.textContent='AI 已整理文案，地点与时段保持原样';
    } catch(err){if(!disposed&&sequence===aiVersion&&err.name!=='AbortError')message(err.message);}
    finally {if(!disposed&&sequence===aiVersion){aiButton.disabled=!trip.id;aiButton.textContent='✦ AI 整理文案';}}
  },{signal});
  pngButton.addEventListener('click',()=>{
    if(pngButton.disabled||!canvas)return;
    pngButton.disabled=true;const current=version;
    canvas.toBlob(blob=>{if(disposed||current!==version)return;if(blob)download(blob,filename()+'.png');else message('图片保存失败，请缩小范围后重试。');pngButton.disabled=false;},'image/png');
  },{signal});
  function cleanup(){
    if(disposed)return;disposed=true;controller.abort();renderController?.abort();aiController?.abort();clearCanvas();
    cache.clear();drafts.clear();for(const [url,timer] of downloads){clearTimeout(timer);URL.revokeObjectURL(url);}downloads.clear();
    if(dialog.open)dialog.close();dialog.remove();if(opener?.isConnected)opener.focus({preventScroll:true});
  }
  q('[data-export-close]').addEventListener('click',()=>dialog.close(),{signal});dialog.addEventListener('close',cleanup,{once:true});
  dialog.showModal();setMode('image');return cleanup;
}
