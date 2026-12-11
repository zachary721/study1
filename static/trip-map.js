import {attachBasemap} from './street-basemap.js?v=itinerary-1';
import {presets} from './visits.js';
import {animateIn, e, icon} from './ui.js';
import {scrapedLocation} from './place-evidence.js';
import {placePrice} from './enriched-place.js?v=locations-1';
import {itineraryDetailZoom, itineraryIcon, itineraryMapControls} from './itinerary-map.js?v=1';

export function createTripMap(state, api) {
  let mapView, itineraryView;
  let mapData = {items: [], legs: []};

  function dispose() {
    const previous = mapView;
    mapView = undefined;
    itineraryView = undefined;
    previous?.remove();
  }

  function showMapInfo(panel, place) {
    panel.querySelector('.map-info')?.remove();
    if (!place) return;
    const info=document.createElement('article');
    info.className='map-info';
    info.setAttribute('aria-label','地点介绍');
    const {record,rating,features}=scrapedLocation(place);
    let data={}, photos=place.image?[place.image]:[], showingPhotos=false;
    function paint() {
      const title=place.name;
      const facts=[
        ['评分',rating?`${rating.rating} / ${rating.rating_scale}`:''],
        ['地址',data.address || place.address],
        ['开放时间',data.opening],
        [place.price_kind==='estimated'?'估算参考价':place.category==='餐厅'?'人均消费':'参考费用',placePrice(place)]
      ].filter(([,value])=>value);
      info.innerHTML=`<div class="poi-bar"><div class="poi-tabs"><button data-about aria-pressed="${!showingPhotos}">关于</button>
        ${photos.length?`<button data-photos aria-pressed="${showingPhotos}">照片</button>`:''}</div><button class="icon-btn" data-dismiss-place aria-label="关闭地点介绍">×</button></div>
        <div class="poi-body">${showingPhotos?`<div class="poi-gallery">${photos.map((url,i)=>`<img loading="lazy" src="${e(url)}" alt="${e(title)}照片 ${i+1}" referrerpolicy="no-referrer">`).join('')}</div>`:`
        ${photos.length?`<button class="poi-thumb" data-photos aria-label="查看地点照片"><img src="${e(photos[0])}" referrerpolicy="no-referrer" alt=""></button>`:''}
        <h3>${icon('pin')} ${e(title)}</h3>
        <p>${e(data.description || place.description || record?.text || place.reason || '暂无公开采集的地点介绍。')}</p>
        ${place.price_kind==='estimated'&&place.price_basis?`<p class="muted">估算依据：${e(place.price_basis)}</p>`:''}
        <div class="map-info-actions">${place.scheduledTime?`<small>${e(place.scheduledTime)}</small>`:`<button class="quiet" data-schedule="${e(place.placeId ?? place.id)}">＋ 加入行程</button>`}
        <button class="quiet" data-locate-place="${e(place.placeId ?? place.id)}">${Number.isFinite(place.lat)&&Number.isFinite(place.lng)?'调整位置':'设置地图位置'}</button>
        ${Number.isFinite(place.lat)&&Number.isFinite(place.lng)?`<button class="quiet" data-visit-place="${e(place.id)}">记为去过</button>`:''}</div>
        ${facts.length?`<dl class="poi-facts">${facts.map(([key,value])=>`<div><dt>${key}</dt><dd>${e(value)}</dd></div>`).join('')}</dl>`:''}
        ${features.length && !place.event_start?`<section class="poi-highlights"><h4>${place.category==='餐厅'?'推荐菜':'为什么要去'}</h4><ul>${features.map(f=>`<li>${e(f)}</li>`).join('')}</ul></section>`:''}
        ${data.facilities?.length?`<section class="poi-tips"><h4>出发前须知</h4>${data.facilities.map(f=>`<p><strong>${e(f.name)}</strong> · ${e(f.description)}</p>`).join('')}</section>`:''}
        ${record?.url?`<a class="textbtn" target="_blank" rel="noopener noreferrer" href="${e(record.url)}">${e(record.platform)}原页 ↗</a>`:''}`}</div>`;
      info.querySelector('[data-about]').onclick=()=>{showingPhotos=false;paint();};
      info.querySelectorAll('[data-photos]').forEach(button=>button.onclick=()=>{showingPhotos=true;paint();});
    }
    paint(); panel.querySelector('.plot').append(info);animateIn(info);
    if (record?.platform==='携程旅行') {
      const id=place.placeId ?? place.id;
      api('/trips/'+state.trip.id+'/places/'+encodeURIComponent(id)+'/detail').then(result=>{
        if (!info.isConnected) return;
        data=result; photos=data.photos?.length?data.photos:photos; paint();
      }).catch(()=>{});
    }
  }
  async function drawMap(items, legs=[], options={}) {
    const panel = document.querySelector('.map-panel');
    const {itinerary=false} = options;
    mapData = {items, legs};
    dispose();
    const located = items.filter(p=>Number.isFinite(p.lat) && Number.isFinite(p.lng));
    const destination = state.trip?.request.destination || state.request.destination;
    const known = state.trip?.candidates.find(p=>Number.isFinite(p.lat) && Number.isFinite(p.lng));
    const preset = presets.find(([name])=>destination.includes(name));
    const center = known ? [known.lat, known.lng] : preset?.slice(1);
    const geo = located.map(p=>[p.lat,p.lng]);
    if (!geo.length && center) geo.push(center);
    panel.classList.toggle('itinerary-map', itinerary);
    panel.innerHTML = `<h2>${itinerary?'整程地图':'地点地图'}</h2>
      ${itinerary?'<button class="itinerary-overview" type="button" data-map-overview>查看全程</button>':''}
      <div class="plot"><div class="tile-map tiles-ready" aria-label="地点与路线地图"></div></div><p class="map-caption" role="status"></p>`;
    const caption = panel.querySelector('.map-caption');
    const motion = matchMedia('(prefers-reduced-motion: reduce)');
    const map = window.L.map(panel.querySelector('.tile-map'), {scrollWheelZoom:true, maxZoom:19,
      ...(itinerary && {wheelDebounceTime:55, wheelPxPerZoomLevel:90,
        zoomAnimation:!motion.matches, fadeAnimation:!motion.matches, markerZoomAnimation:!motion.matches})});
    mapView = map;
    map.attributionControl.setPrefix(false);
    const features = window.L.layerGroup().addTo(map);
    if (!itinerary) window.L.control.scale({imperial:false}).addTo(map);
    const active = items.find(p=>p.id===state.active);
    const positions = new Map();
    const markers = new Map();
    const placeById = new Map(items.map(place=>[place.id,place]));
    let refreshLabels = () => {};
    showMapInfo(panel,active);

    function select(place) {
      state.active = place?.id ?? '';
      for (const [id, marker] of markers) {
        marker.setZIndexOffset(id === state.active ? 1000 : 0);
        marker.getElement()?.setAttribute('aria-pressed', String(id === state.active));
      }
      showMapInfo(panel,place);
      refreshLabels();
    }

    function overview(coords, animate=false) {
      if (located.length) {
        const bounds = window.L.latLngBounds(coords);
        const maxZoom = itineraryDetailZoom(map, bounds.getCenter());
        const padding = Math.min(62, Math.floor(map.getSize().x / 5));
        const options = {paddingTopLeft:[padding,86],paddingBottomRight:[padding,38],maxZoom};
        if (animate && !motion.matches) map.flyToBounds(bounds,{...options,duration:.45});
        else map.fitBounds(bounds,{...options,animate:false});
      } else map.setView(coords[0] || [25,15], coords.length ? 12 : 2, {animate:false});
    }

    function drawPoints(coords) {
      features.clearLayers();
      positions.clear();
      markers.clear();
      located.forEach((place,i)=>{
        positions.set(place.id,coords[i]);
        const color=place.external?' pin-external':place.category==='餐厅'?' pin-restaurant':'';
        const unnumbered=place.external&&place.hideNumber;
        const pin = itinerary ? itineraryIcon(place,color) :
          window.L.divIcon({className:'tile-pin'+color+(unnumbered?' pin-unnumbered':''),html:unnumbered?'':String(place.number ?? i+1),iconSize:unnumbered?[18,18]:[28,28]});
        const marker=window.L.marker(coords[i],{icon:pin,title:place.name,alt:place.name}).addTo(features);
        if (itinerary) {
          markers.set(place.id,marker);
          const element = marker.getElement();
          element.setAttribute('aria-label', `${place.number} ${place.name}`);
          element.setAttribute('aria-pressed', String(place.id === state.active));
          if (place.id === state.active) marker.setZIndexOffset(1000);
          marker.on('click',()=>select(place));
          return;
        }
        marker.bindTooltip(e(place.name));
        marker.on('click',()=>{state.active=place.id;showMapInfo(panel,place);});
        if (active?.id===place.id) marker.openTooltip();
      });
      for (const leg of legs) {
        const from=positions.get(leg.from_id), to=positions.get(leg.to_id);
        if (from && to) window.L.polyline([from,to],{color:'#266b69',dashArray:'6 5',weight:3,interactive:!itinerary}).addTo(features);
      }
      refreshLabels();
    }
    if (itinerary) overview(geo);
    else if (active && located.includes(active)) map.setView([active.lat,active.lng],16,{animate:false});
    else if (located.length) map.fitBounds(window.L.latLngBounds(geo),{padding:[32,32],maxZoom:15});
    else map.setView(geo[0] || [25,15], geo.length ? 12 : 2);
    drawPoints(geo);
    const pending = items.length - located.length;
    const status = itinerary ? [located.length+' 站已定位',pending ? pending+' 站待定位' : ''].filter(Boolean).join(' · ') :
      located.length ? (located.length+' 个已定位地点'+(pending?' · 部分地点待定位':'')) : '当前安排暂无已定位地点';
    let currentCoords = geo;
    if (itinerary) {
      refreshLabels = itineraryMapControls(map,markers,()=>state.active);
      const overviewButton = panel.querySelector('[data-map-overview]');
      overviewButton.disabled = !located.length;
      overviewButton.onclick = () => {
        select();
        map.stop();
        overview(currentCoords,true);
      };
      itineraryView = {
        clear: () => select(),
        focus(id) {
          const position = positions.get(id);
          if (!position) return;
          select(placeById.get(id));
          map.stop();
          const zoom = Math.max(map.getZoom(), itineraryDetailZoom(map,position));
          if (motion.matches) map.setView(position,zoom,{animate:false});
          else if (zoom === map.getZoom()) map.panTo(position,{animate:true,duration:.3});
          else map.flyTo(position,zoom,{duration:.5});
        }
      };
    }
    caption.textContent=itinerary ? status+' · 正在加载街道底图…' : '正在加载街道底图…';
    let projection;
    try {
      projection = await api('/map/coordinates','POST',{destination,points:geo});
    } catch { projection = {domestic:false,points:geo}; }
    if (mapView!==map) return;
    const sources = projection.domestic && geo.length ? ['amap','osm','carto'] : ['osm','carto'];
    const position = datum => {
      const next = datum === 'domestic' ? projection.points : geo;
      if (next === currentCoords) return;
      const center = map.getCenter();
      if (next.length) {
        map.panTo([center.lat + next[0][0] - currentCoords[0][0],
          center.lng + next[0][1] - currentCoords[0][1]], {animate:false});
      }
      currentCoords = next;
      drawPoints(next);
    };
    attachBasemap(map, caption, sources, position, status, {preserveViewport:itinerary});
    const resize = new ResizeObserver(() => {if (mapView===map) map.invalidateSize({pan:false});});
    resize.observe(map.getContainer());
    map.once('unload',()=>resize.disconnect());
  }

  return {draw: drawMap, dispose, focusItinerary: id=>itineraryView?.focus(id),
    clearItinerary: ()=>itineraryView?.clear(), get data() { return mapData; }};
}
