const DAY = 1440;
const STEP = 15;
const clamp = (value,min,max)=>Math.min(max,Math.max(min,value));
const snap = value=>Math.round(value/STEP)*STEP;
const clock = minute=>String(Math.floor(minute/60)).padStart(2,'0')+':'+String(minute%60).padStart(2,'0');

// The scrollable day is one CSS pixel per minute, including midnight at its lower edge.
export function timePicker(host, initialStart, initialEnd, editing=false) {
  let start=initialStart, end=initialEnd, gesture=null, selected=editing;
  host.innerHTML=`<div class="time-heading"><strong>安排时段</strong><output aria-live="polite"></output></div>
    <p class="time-hint">点击时间轴选择时段，拖动色块上下边缘调整时间。</p>
    <div class="time-scroll"><div class="time-track" role="group" tabindex="0" aria-label="选择时段，按回车使用当前时段">
    ${Array.from({length:24},(_,h)=>`<span class="hour-tick" style="top:${h*60}px">${clock(h*60)}</span>`).join('')}
    <div class="booked-layer"></div><div class="time-block"><button type="button" role="slider" data-edge="start" aria-label="开始时间" aria-orientation="vertical"></button>
    <span class="block-caption"></span><button type="button" role="slider" data-edge="end" aria-label="结束时间" aria-orientation="vertical"></button></div>
    </div></div>`;
  const track=host.querySelector('.time-track'), block=host.querySelector('.time-block');
  const scroll=host.querySelector('.time-scroll'), output=host.querySelector('output');
  const handles=Array.from(block.querySelectorAll('[data-edge]'));
  function render(){
    block.style.top=start+'px';block.style.height=(end-start)+'px';
    const label=clock(start)+'–'+clock(end);
    block.hidden=!selected;
    output.textContent=selected?label:'点选开始时间';
    block.querySelector('.block-caption').textContent=end-start>=35?label:'';
    for(const handle of handles){
      const first=handle.dataset.edge==='start';
      handle.setAttribute('aria-valuemin',first?0:Math.min(DAY,start+STEP));
      handle.setAttribute('aria-valuemax',first?Math.max(0,end-STEP):DAY);
      handle.setAttribute('aria-valuenow',first?start:end);
      handle.setAttribute('aria-valuetext',clock(first?start:end));
    }
  }
  function move(edge,value){
    if(edge==='start') start=clamp(snap(value),0,Math.max(0,end-STEP));
    else end=clamp(snap(value),Math.min(DAY,start+STEP),DAY);
    render();
  }
  track.onpointerdown=ev=>{
    if(ev.button!==0 || gesture)return;
    const edge=ev.target.closest('[data-edge]')?.dataset.edge;
    if(edge){
      gesture={id:ev.pointerId,edge,offset:ev.clientY-track.getBoundingClientRect().top-(edge==='start'?start:end)};
      track.setPointerCapture(ev.pointerId);
    }
  };
  track.onpointermove=ev=>{
    if(gesture?.id!==ev.pointerId)return;
    const bounds=scroll.getBoundingClientRect();
    if(ev.clientY<bounds.top+15)scroll.scrollTop-=12;
    if(ev.clientY>bounds.bottom-15)scroll.scrollTop+=12;
    move(gesture.edge,ev.clientY-track.getBoundingClientRect().top-gesture.offset);
  };
  track.onlostpointercapture=()=>{gesture=null;};
  let suppressClick=false;
  track.onclick=ev=>{
    if(suppressClick || ev.target.closest('.time-block'))return;
    const duration=Math.max(STEP,end-start);
    start=clamp(snap(ev.clientY-track.getBoundingClientRect().top),0,DAY-duration);
    end=start+duration;selected=true;render();
  };
  track.onkeydown=ev=>{
    if(ev.target===track && (ev.key==='Enter'||ev.key===' ')){
      ev.preventDefault();selected=true;render();handles[0].focus();
    }
  };
  // A captured drag ends on the track. Suppress its synthetic click.
  track.onpointerup=ev=>{
    if(gesture?.id!==ev.pointerId)return;
    suppressClick=true;setTimeout(()=>{suppressClick=false;},0);
  };
  for(const handle of handles)handle.onkeydown=ev=>{
    if(!['ArrowUp','ArrowDown','Home','End'].includes(ev.key))return;
    ev.preventDefault();
    const edge=handle.dataset.edge, value=edge==='start'?start:end;
    move(edge,ev.key==='Home'?0:ev.key==='End'?DAY:value+(ev.key==='ArrowUp'?-STEP:STEP));
    handle.scrollIntoView({block:'nearest'});
  };
  render();
  requestAnimationFrame(()=>{scroll.scrollTop=Math.max(0,start-65);});
  return {
    range:()=>selected?{start,end}:null,
    duration(value){end=Math.min(DAY,start+value);render();},
    busy(entries){
      const layer=host.querySelector('.booked-layer');
      layer.replaceChildren(...entries.map(entry=>{
        const slot=document.createElement('span');
        slot.style.top=entry.start+'px';slot.style.height=(entry.end-entry.start)+'px';
        slot.textContent=entry.place.name;return slot;
      }));
    }
  };
}
