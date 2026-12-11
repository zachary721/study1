import {e} from './ui.js';
import {attachBasemap} from './street-basemap.js';
import {presets} from './visits.js';

const located=place=>Number.isFinite(place?.lat)&&Number.isFinite(place?.lng);

export function openLocationPicker({place={},trip,api,onConfirm,search=true}) {
  return new Promise(resolve=>{
    const opener=document.activeElement,controller=new AbortController(),{signal}=controller;
    const dialog=document.createElement('dialog');dialog.className='location-dialog';
    dialog.setAttribute('aria-labelledby','location-title');
    dialog.innerHTML=`<header class="location-head"><div><small>地点位置</small><h2 id="location-title">${e(place.name||'在地图上标注位置')}</h2></div><button type="button" data-close aria-label="关闭位置选择">×</button></header>
      <div class="location-body"><label class="field">地点名称、地址或分享文字<textarea class="plain-input" data-query rows="2" maxlength="2000" placeholder="粘贴店名、详细地址、地图分享链接或经纬度">${e([place.name,place.address||[place.description,place.reason].filter(Boolean).join(' ')].filter(Boolean).join('\n').slice(0,2000))}</textarea></label>
      <div class="location-tools"><button type="button" class="quiet" data-search>联网搜索位置</button><button type="button" class="quiet" data-parse>识别粘贴文字</button><button type="button" class="textbtn" data-pick>地图选点 ↓</button></div>
      <p class="location-message" data-message role="status">也可以直接点击地图，并拖动标记微调位置。</p><div class="location-results" data-results aria-label="位置搜索结果"></div>
      <details class="location-coordinates"><summary><span>直接填写经纬度</span><small>可选</small></summary><div class="location-coordinate-fields"><label class="field">纬度<input class="plain-input" data-lat type="number" min="-90" max="90" step="any" placeholder="30.250000"></label><label class="field">经度<input class="plain-input" data-lng type="number" min="-180" max="180" step="any" placeholder="120.150000"></label><label class="field">坐标来源<select data-datum><option value="WGS84">GPS / WGS84</option><option value="GCJ02">高德 / 腾讯</option><option value="BD09">百度</option></select></label><button type="button" class="quiet" data-apply>应用坐标</button></div></details>
      <div class="location-map" data-map role="application" aria-label="点击或拖动标记选择地点位置"></div><p class="location-map-caption" data-map-caption></p>
      <label class="field">详细地址 <small>选填</small><input class="plain-input" data-address maxlength="400" value="${e(place.address||'')}" placeholder="可填写门牌号或补充入口说明"></label><p class="location-selection" data-selection>尚未选择位置</p><p class="error" data-error role="alert" hidden></p></div>
      <footer class="location-actions"><button type="button" class="quiet" data-close>取消</button><button type="button" class="primary" data-confirm disabled>使用此位置</button></footer>`;
    document.body.append(dialog);dialog.showModal();
    const q=selector=>dialog.querySelector(selector),confirm=q('[data-confirm]'),address=q('[data-address]');
    const candidate=trip.candidates?.find(located),preset=presets.find(([name])=>trip.request.destination.includes(name));
    const center=located(place)?[place.lat,place.lng]:candidate?[candidate.lat,candidate.lng]:preset?.slice(1)??[35,105];
    const map=L.map(q('[data-map]'),{maxZoom:19,scrollWheelZoom:true}).setView(center,preset||candidate||located(place)?12:4);
    map.attributionControl.setPrefix(false);L.control.scale({imperial:false}).addTo(map);
    let marker,selected,datum='WGS84',disposed=false,saving=false,switching=false,lookupVersion=0,pointVersion=0,viewVersion=0,autoTimer;
    const initialQuery=q('[data-query]').value.trim();
    const addressPattern=/(?:路|街|巷|里|弄|道)[^\n，。；]{0,24}\d+(?:-\d+)?号/;
    const error=text=>{q('[data-error]').textContent=text;q('[data-error]').hidden=!text;};
    const convert=(lat,lng,type)=>api('/map/location/normalize','POST',{lat,lng,datum:type});
    async function projected(value,type=datum) {
      if(type!=='GCJ02')return [value.lat,value.lng];
      const result=await api('/map/coordinates','POST',{destination:trip.request.destination,points:[[value.lat,value.lng]]});
      return result.points[0];
    }
    async function paint(focus=false) {
      if(!selected||disposed)return;
      const current=selected,view=viewVersion,position=await projected(current);
      if(disposed||selected!==current||view!==viewVersion)return;
      if(marker)marker.setLatLng(position);
      else {marker=L.marker(position,{draggable:true,title:'拖动以微调位置',icon:L.divIcon({className:'location-picked-pin',html:'',iconSize:[22,22]})}).addTo(map);marker.on('dragend',()=>chooseMapPoint(marker.getLatLng()));}
      if(focus)map.setView(position,16,{animate:false});
    }
    async function choose(value,focus=true) {
      if(disposed)return;
      if(!located(value))throw Error('该结果未提供可用位置，请选择其他地点。');
      selected={...value};error('');
      if(value.address)address.value=value.address;
      confirm.disabled=false;
      q('[data-selection]').textContent=`已选：${value.name||place.name||'地图选点'} · ${value.source||'手动定位'}`;
      q('[data-lat]').value=value.lat.toFixed(6);q('[data-lng]').value=value.lng.toFixed(6);q('[data-datum]').value='WGS84';
      q('[data-results]').querySelectorAll('[data-candidate]').forEach(button=>button.setAttribute('aria-pressed',String(Number(button.dataset.candidate)===value.resultIndex)));
      await paint(focus);
    }
    async function chooseMapPoint(position) {
      if(switching||saving||disposed)return;
      clearTimeout(autoTimer);lookupVersion++;q('[data-search]').disabled=false;
      q('[data-message]').textContent='已在地图选点，可拖动标记微调。';
      const sequence=++pointVersion;
      try {
        const value=await convert(position.lat,position.lng,datum);
        if(disposed||sequence!==pointVersion)return;
        await choose({...value,name:place.name||'地图选点',source:'地图选点'},false);
      } catch(err){if(!disposed)error(err.message);}
    }
    map.on('click',event=>chooseMapPoint(event.latlng));
    async function changeDatum(target) {
      const next=target==='domestic'?'GCJ02':'WGS84',sequence=++viewVersion;
      if(next===datum){switching=false;return;}
      const current=map.getCenter();switching=true;
      try {
        const world=await convert(current.lat,current.lng,datum);
        if(disposed||sequence!==viewVersion)return;
        const position=await projected(world,next);
        if(disposed||sequence!==viewVersion)return;
        datum=next;
        map.panTo(position,{animate:false});await paint();
      } catch(err){if(!disposed)error('底图切换未成功，请重试或直接填写坐标。');}
      finally {if(sequence===viewVersion)switching=false;}
    }
    api('/map/coordinates','POST',{destination:trip.request.destination,points:[center]}).then(result=>{
      if(disposed)return;
      attachBasemap(map,q('[data-map-caption]'),result.domestic?['amap','osm','carto']:['osm','carto'],changeDatum,'点击地图选择位置');
    }).catch(()=>{if(!disposed)attachBasemap(map,q('[data-map-caption]'),['osm','carto'],changeDatum,'点击地图选择位置');});
    async function lookup(network,query=q('[data-query]').value.trim()) {
      clearTimeout(autoTimer);
      if(!query){error('请先填写店名、地址或经纬度。');return;}
      const addressBefore=address.value;
      const sequence=++lookupVersion;q('[data-search]').disabled=true;q('[data-message]').textContent=network?'正在查找真实位置…':'正在识别粘贴内容…';error('');
      try {
        const result=await api('/trips/'+trip.id+'/places/lookup-location','POST',{query,network,datum:q('[data-datum]').value,name:place.name||''});
        if(disposed||sequence!==lookupVersion)return;
        if(address.value===addressBefore&&result.address)address.value=result.address;
        if(result.address&&(q('[data-query]').value.trim()===query||address.value===result.address))q('[data-query]').value=[place.name,result.address].filter(Boolean).join('\n');
        q('[data-message]').textContent=result.message;
        q('[data-results]').innerHTML=(result.candidates??[]).map((item,index)=>`<button type="button" data-candidate="${index}" aria-pressed="false"><strong>${e(item.name||place.name||'识别到的位置')}</strong><span>${e(item.address||item.source||'请核对位置')}</span></button>`).join('');
        const chooseResult=index=>choose({...result.candidates[index],resultIndex:index});
        q('[data-results]').querySelectorAll('[data-candidate]').forEach(button=>button.onclick=()=>chooseResult(Number(button.dataset.candidate)).catch(err=>error(err.message)));
        const automatic=Number.isInteger(result.auto_select_index)?result.auto_select_index:result.strong_match&&result.candidates?.length===1?0:!network&&result.candidates?.length===1?0:-1;
        if(automatic>=0&&result.candidates?.[automatic]){
          await chooseResult(automatic);
          if(!disposed&&sequence===lookupVersion)q('[data-message]').textContent='已匹配位置并在地图显示，可直接使用或拖动微调。';
        }else if(!network&&result.address&&!result.candidates?.length){
          return await lookup(true,place.name?[place.name,result.address].join(' '):result.address);
        }
      } catch(err){if(!disposed&&sequence===lookupVersion)error(err.message);}
      finally {if(!disposed&&sequence===lookupVersion)q('[data-search]').disabled=false;}
    }
    function inputChanged(query,composing=false) {
      clearTimeout(autoTimer);lookupVersion++;pointVersion++;selected=undefined;marker?.remove();marker=undefined;confirm.disabled=true;
      q('[data-results]').replaceChildren();q('[data-selection]').textContent='正在编辑位置';q('[data-search]').disabled=false;error('');
      if(composing)return;
      const text=query.trim();
      if(addressPattern.test(text)||(text.length>=4&&text.length<=120)){
        q('[data-message]').textContent='输入完成后将自动查找位置…';autoTimer=setTimeout(()=>lookup(true,text),800);
      }
    }
    q('[data-search]').onclick=()=>lookup(true);q('[data-parse]').onclick=()=>lookup(false);
    q('[data-query]').addEventListener('input',event=>inputChanged(event.target.value,event.isComposing),{signal});
    q('[data-query]').addEventListener('compositionend',event=>inputChanged(event.target.value),{signal});
    address.addEventListener('input',event=>inputChanged(event.target.value,event.isComposing),{signal});
    address.addEventListener('compositionend',event=>inputChanged(event.target.value),{signal});
    q('[data-query]').addEventListener('paste',()=>setTimeout(()=>{if(!disposed)lookup(false);},0),{signal});
    q('[data-pick]').onclick=()=>{q('[data-map]').scrollIntoView({block:'center'});map.getContainer().focus();};
    q('[data-apply]').onclick=async()=>{
      if(!q('[data-lat]').value||!q('[data-lng]').value){error('请填写纬度和经度。');return;}
      clearTimeout(autoTimer);lookupVersion++;q('[data-search]').disabled=false;
      const sequence=++pointVersion;
      try {const value=await convert(Number(q('[data-lat]').value),Number(q('[data-lng]').value),q('[data-datum]').value);if(!disposed&&sequence===pointVersion){await choose({...value,name:place.name||'输入坐标',source:'经纬度输入'});q('[data-message]').textContent='已应用输入坐标，可在地图预览。';}}
      catch(err){if(!disposed)error(err.message);}
    };
    function finish(value=null) {
      if(disposed)return;disposed=true;controller.abort();clearTimeout(autoTimer);lookupVersion++;pointVersion++;viewVersion++;
      map.remove();if(dialog.open)dialog.close();dialog.remove();if(opener?.isConnected)opener.focus({preventScroll:true});resolve(value);
    }
    confirm.onclick=async()=>{
      if(!selected||saving)return;saving=true;confirm.disabled=true;error('');
      try {const value={...selected,address:address.value.trim()};const saved=await onConfirm?.(value);finish(saved??value);}
      catch(err){error(err.message);saving=false;confirm.disabled=false;}
    };
    dialog.querySelectorAll('[data-close]').forEach(button=>button.onclick=()=>{if(!saving)finish();});
    dialog.addEventListener('cancel',event=>{event.preventDefault();if(!saving)finish();},{signal});
    window.addEventListener('hashchange',()=>finish(),{signal});
    if(located(place)){
      const sequence=pointVersion;
      convert(place.lat,place.lng,place.source==='高德地图'&&place.coordinate_datum!=='WGS84'?'GCJ02':'WGS84').then(value=>{if(!disposed&&sequence===pointVersion)return choose({...place,...value,source:place.location_source||'已保存位置'},false);}).catch(err=>{if(!disposed)error(err.message);});
      if(place.address)api('/trips/'+trip.id+'/places/lookup-location','POST',{query:initialQuery,network:false,name:place.name||''}).then(result=>{
        if(!disposed&&lookupVersion===0&&result.address){address.value=result.address;q('[data-query]').value=[place.name,result.address].filter(Boolean).join('\n');}
      }).catch(()=>{});
    }
    else if(search&&place.name)lookup(true);
    requestAnimationFrame(()=>{if(!disposed)map.invalidateSize();});
  });
}
