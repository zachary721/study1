export const presets = [
  ['成都',30.5723,104.0665],['杭州',30.2741,120.1551],['大理',25.6065,100.2676],
  ['北京',39.9042,116.4074],['上海',31.2304,121.4737],['西安',34.3416,108.9398],
  ['京都',35.0116,135.7681],['东京',35.6762,139.6503],['伦敦',51.5072,-0.1276],
  ['巴黎',48.8566,2.3522],['纽约',40.7128,-74.0060],['悉尼',-33.8688,151.2093],
];
const texture = '/static/assets/earth-blue-marble.jpg';
let globeLibrary;

function loadGlobe() {
  if (!globeLibrary) {
    globeLibrary = new Promise((resolve,reject)=>{
      const script=document.createElement('script');
      script.src='/static/vendor/globe.gl.min.js';
      script.onload=()=>window.Globe ? resolve(window.Globe) : reject(Error('无法初始化地球'));
      script.onerror=()=>reject(Error('无法加载地球'));
      document.head.append(script);
    });
  }
  return globeLibrary;
}

export function showVisitForm(api, initial={}, onSave=()=>{}) {
  const dialog=document.createElement('dialog');
  dialog.className='visit-dialog';
  dialog.setAttribute('aria-labelledby','visit-title');
  dialog.innerHTML=`<form>
    <h2 id="visit-title">记录去过的地方</h2>
    <div class="modal-fields">
      <label class="field">地点<input class="plain-input" name="name" required maxlength="120" list="visit-place-options" placeholder="例如 成都、京都"></label>
      <datalist id="visit-place-options"></datalist>
      <button type="button" class="quiet" data-lookup>查找坐标</button>
      <div class="visit-matches" aria-live="polite"></div>
      <div class="slot-fields">
        <label class="field">纬度<input class="plain-input" name="lat" type="number" min="-90" max="90" step="any" required></label>
        <label class="field">经度<input class="plain-input" name="lng" type="number" min="-180" max="180" step="any" required></label>
      </div>
      <label class="field">到访日期（选填）<input class="plain-input" name="visited_on" type="date"></label>
    </div>
    <p class="error" role="alert"></p>
    <div class="settings-actions"><button type="button" class="quiet" data-cancel>取消</button><button class="primary">保存足迹</button></div>
  </form>`;
  const form=dialog.querySelector('form');
  const fields=form.elements;
  const error=form.querySelector('.error');
  const lookup=form.querySelector('[data-lookup]');
  const matches=form.querySelector('.visit-matches');
  for (const [name] of presets) {
    const option=document.createElement('option');
    option.value=name;
    form.querySelector('datalist').append(option);
  }
  for (const key of ['name','lat','lng']) fields.namedItem(key).value=initial[key] ?? '';
  function choose(lat,lng) {
    fields.lat.value=Number(lat).toFixed(6);
    fields.lng.value=Number(lng).toFixed(6);
  }
  function preset() {
    const name=fields.name.value.trim().replace(/市$/,'');
    return presets.find(place=>place[0]===name);
  }
  fields.name.onchange=()=>{
    if(fields.lat.value || fields.lng.value) return;
    const match=preset();
    if(match) choose(match[1],match[2]);
  };
  lookup.onclick=async()=>{
    error.textContent=''; matches.replaceChildren();
    const match=preset();
    if (match) { choose(match[1],match[2]); return; }
    const name=fields.name.value.trim();
    if(name.length<2) { error.textContent='请输入至少两个字的地点名称。'; return; }
    lookup.disabled=true;
    try {
      const places=await api('/visits/lookup?name='+encodeURIComponent(name));
      if (!places.length) { error.textContent='常用城市和已保存足迹中没有匹配项，可在地球上选点或填写坐标。'; return; }
      for (const place of places) {
        const selection=document.createElement('button');
        selection.className='quiet';
        selection.type='button';
        selection.textContent=place.name;
        selection.onclick=()=>{ choose(place.lat,place.lng); matches.replaceChildren(); };
        matches.append(selection);
      }
    } catch(err) { error.textContent=err.message; }
    finally { lookup.disabled=false; }
  };
  form.querySelector('[data-cancel]').onclick=()=>dialog.close();
  form.onsubmit=async event=>{
    event.preventDefault();
    const button=form.querySelector('.primary');
    const data=Object.fromEntries(new FormData(form));
    button.disabled=true; error.textContent='';
    try {
      const visit=await api('/visits','POST',{name:data.name,lat:Number(data.lat),lng:Number(data.lng),visited_on:data.visited_on||null});
      dialog.close();
      onSave(visit);
    } catch(err) { error.textContent=err.message; }
    finally { button.disabled=false; }
  };
  dialog.addEventListener('close',()=>dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

export function mountFootprints(root, api, toast) {
  root.innerHTML=`<div class="footprint-world">
    <i class="footprint-orbit" aria-hidden="true"></i>
    <i class="footprint-orbit" aria-hidden="true"></i>
    <i class="footprint-orbit" aria-hidden="true"></i>
    <div class="globe-stage" aria-label="旅行足迹地球"></div>
    <div class="globe-caption">拖动旋转 · 点击地球选择位置 <button type="button" data-globe-motion aria-pressed="false">暂停自转</button></div>
  </div><header class="footprint-content">
    <div class="footprint-title"><h2 id="footprint-title">旅行足迹</h2><p class="footprint-count" aria-live="polite">正在读取本机足迹…</p></div>
    <button type="button" class="footprint-action" data-add-visit>＋ 记录足迹</button>
  </header><div class="footprint-records">
    <ul class="visit-list" aria-label="已记录的足迹"></ul>
    <p class="footprint-error" role="alert"></p>
  </div>`;
  const stage=root.querySelector('.globe-stage');
  const caption=root.querySelector('.globe-caption');
  const count=root.querySelector('.footprint-count');
  const list=root.querySelector('.visit-list');
  const error=root.querySelector('.footprint-error');
  const motion=matchMedia('(prefers-reduced-motion: reduce)');
  let reduced=motion.matches;
  let rotationPaused=false;
  let interacting=false;
  let resumeRotation;
  const motionButton=root.querySelector('[data-globe-motion]');
  const globeAltitude=1.63;
  let visits=[];
  let selected='';
  let globe;
  let disposed=false;
  let visible=false;
  let started=false;
  let press;
  function syncRotation() {
    if(!globe)return;
    globe.controls().autoRotate = !reduced && !rotationPaused && !interacting && visible && !document.hidden;
    motionButton.textContent=rotationPaused || reduced ? '开启自转' : '暂停自转';
    motionButton.setAttribute('aria-pressed',String(rotationPaused || reduced));
  }
  function pauseForInteraction() {
    clearTimeout(resumeRotation);
    interacting=true;
    syncRotation();
  }
  function resumeAfterInteraction() {
    clearTimeout(resumeRotation);
    resumeRotation=setTimeout(()=>{interacting=false;syncRotation();},4500);
  }
  function updateMotion() { reduced=motion.matches;syncRotation(); }
  function updateVisibility() { syncRotation(); }
  motionButton.onclick=()=>{rotationPaused=!rotationPaused;syncRotation();};
  motion.addEventListener('change',updateMotion);
  document.addEventListener('visibilitychange',updateVisibility);

  function syncMarkers() {
    for (const marker of stage.querySelectorAll('[data-globe-visit]')) {
      marker.toggleAttribute('data-selected',marker.dataset.globeVisit===selected);
    }
  }
  function visitMarker(visit) {
    const anchor=document.createElement('div');
    anchor.className='globe-visit-anchor';
    const marker=document.createElement('button');
    marker.type='button';
    marker.className='globe-visit-pin';
    marker.dataset.globeVisit=visit.id;
    marker.toggleAttribute('data-selected',visit.id===selected);
    marker.setAttribute('aria-label',`定位${visit.name}`);
    // The footprint list already provides the keyboard controls for these markers.
    marker.tabIndex=-1;
    marker.innerHTML='<span class="globe-visit-mast" aria-hidden="true"></span><span class="globe-visit-flag" aria-hidden="true"></span><span class="globe-visit-name"></span>';
    marker.lastElementChild.textContent=visit.name;
    marker.addEventListener('pointerdown',event=>event.stopPropagation());
    marker.addEventListener('click',event=>{
      event.stopPropagation();
      locate(visit);
    });
    anchor.append(marker);
    return anchor;
  }

  function locate(visit) {
    pauseForInteraction();
    resumeAfterInteraction();
    selected=visit.id;
    for(const button of list.querySelectorAll('[data-visit]')) {
      button.setAttribute('aria-pressed',String(button.dataset.visit===selected));
    }
    syncMarkers();
    globe?.pointOfView({lat:visit.lat,lng:visit.lng,altitude:globeAltitude},reduced?0:650);
  }
  function renderVisits() {
    list.replaceChildren();
    count.textContent=visits.length ? `已记录 ${visits.length} 条足迹` : '还没有记录。添加你的第一站。';
    for (const visit of visits) {
      const row=document.createElement('li');
      const name=document.createElement('button');
      name.className='visit-name';
      name.type='button';
      name.dataset.visit=visit.id;
      name.setAttribute('aria-pressed',String(visit.id===selected));
      const label=document.createElement('strong');
      label.textContent=visit.name;
      const date=document.createElement('small');
      date.textContent=visit.visited_on ?? `${visit.lat.toFixed(2)}°, ${visit.lng.toFixed(2)}°`;
      name.append(label,date);
      name.onclick=()=>locate(visit);
      const remove=document.createElement('button');
      remove.className='visit-remove';
      remove.type='button';
      remove.textContent='×';
      remove.setAttribute('aria-label',`移除${visit.name}的足迹`);
      remove.onclick=async()=>{
        if (!window.confirm(`移除「${visit.name}」这条足迹？`)) return;
        remove.disabled=true;
        try {
          await api('/visits/'+encodeURIComponent(visit.id),'DELETE');
          if(selected===visit.id) selected='';
          await refresh();
          toast('足迹已移除');
        } catch(err) { error.textContent=err.message; }
        finally { remove.disabled=false; }
      };
      row.append(name,remove); list.append(row);
    }
    globe?.htmlElementsData(visits);
  }
  async function refresh(focus) {
    try {
      const records=await api('/visits');
      if(disposed) return;
      visits=records;
      error.textContent='';
      renderVisits();
      if(focus) locate(focus);
    } catch(err) { if(!disposed) error.textContent=err.message; }
  }
  function add(initial={}) {
    showVisitForm(api,initial,visit=>{refresh(visit);toast('足迹已保存');});
  }
  root.querySelector('[data-add-visit]').onclick=()=>add();
  stage.addEventListener('pointerdown',event=>{
    press={x:event.clientX,y:event.clientY};
  });
  stage.addEventListener('click',event=>{
    if (!globe || !press || Math.hypot(event.clientX-press.x,event.clientY-press.y)>6) return;
    press=undefined;
    const rect=stage.getBoundingClientRect();
    const x=event.clientX-rect.left, y=event.clientY-rect.top;
    requestAnimationFrame(()=>{
      if (disposed || document.querySelector('dialog[open]')) return;
      const coords=globe.toGlobeCoords(x,y);
      if (coords) add({lat:Number(coords.lat.toFixed(6)),lng:Number(coords.lng.toFixed(6))});
    });
  });

  function resize() {
    if (!globe || !stage.clientWidth || !stage.clientHeight) return;
    globe.width(stage.clientWidth).height(stage.clientHeight);
  }
  const sizing=new ResizeObserver(resize);
  sizing.observe(stage);
  const observer=new IntersectionObserver(async ([entry])=>{
    visible=entry.isIntersecting;
    syncRotation();
    if(!visible){globe?.pauseAnimation();return;}
    if(globe){globe.resumeAnimation();return;}
    if(started)return;
    started=true;
    try {
      const Globe=await loadGlobe();
      if(disposed)return;
      globe=new Globe(stage,{animateIn:false,rendererConfig:{antialias:true,alpha:true}});
      globe.backgroundColor('rgba(0,0,0,0)').globeImageUrl(texture)
        .atmosphereColor('#8eb8f3').atmosphereAltitude(.10)
        .htmlAltitude(.006).htmlTransitionDuration(0)
        .htmlElement(visitMarker).htmlElementsData(visits);
      const focused=visits.find(visit=>visit.id===selected);
      globe.pointOfView({lat:focused?.lat ?? 28,lng:focused?.lng ?? 116,altitude:globeAltitude},0);
      globe.controls().enableZoom=false;
      globe.controls().enablePan=false;
      globe.controls().autoRotateSpeed=.32;
      globe.controls().enableDamping=true;
      globe.controls().dampingFactor=.07;
      globe.controls().addEventListener('start',pauseForInteraction);
      globe.controls().addEventListener('end',resumeAfterInteraction);
      syncRotation();
      stage.querySelector('.scene-container')?.removeAttribute('title');
      globe.renderer().setPixelRatio(Math.min(window.devicePixelRatio||1,1.5));
      stage.classList.add('active-globe');
      resize();
      if(!visible)globe.pauseAnimation();
    } catch {
      stage.classList.add('static-globe');
      caption.textContent='可通过「记录足迹」查找或输入坐标';
    }
  },{threshold:.01});
  observer.observe(stage);
  refresh();
  return ()=>{
    disposed=true;
    clearTimeout(resumeRotation);
    motion.removeEventListener('change',updateMotion);
    document.removeEventListener('visibilitychange',updateVisibility);
    observer.disconnect(); sizing.disconnect();
    if(globe){
      globe.pauseAnimation();
      globe._destructor?.();
    }
  };
}
