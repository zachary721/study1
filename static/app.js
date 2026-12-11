import {mountFootprints, showVisitForm} from './visits.js?v=globe-flags-1';
import {timePicker} from './time-picker.js';
import {createTripMap} from './trip-map.js?v=itinerary-1';
import {animateIn, e, icon} from './ui.js';
import {liveRecord, scrapedLocation} from './place-evidence.js';
import {mountFormMotion} from './ui-motion.js?v=framebase-1';
import {mountHistoryShelf} from './history-shelf.js?v=1';
import {openHistoryDetail} from './history-detail.js?v=1';
import {mountPromptBar, markdownBlocks, thoughtLine, updateThoughtLine} from './assistant-ui.js?v=paper-blue-1';
import {promptUrls} from './prompt-sources.js?v=location-direct-2';
import {assistantPlace, placePrice} from './enriched-place.js?v=locations-1';
import {openTripExport} from './trip-export.js?v=export-2';
import {budgetMarkup} from './trip-budget.js?v=1';
import {openAISettings} from './ai-settings.js?v=location-direct-2';
import {refreshControl, updateRefreshControl} from './refresh-control.js?v=recommendations-1';
import {openLocationPicker} from './location-picker.js?v=location-direct-2';

const app = document.querySelector('#app');
document.querySelectorAll('[data-icon]').forEach(el => el.innerHTML = icon(el.dataset.icon));
const preferences = ['美食','历史文化','自然风光','小众景点','拍照'];
const destinations = [['成都','街巷烟火与川味','chengdu'],['杭州','西湖山水与茶香','hangzhou'],['大理','苍山洱海与古城','dali']];
const historyCovers = [
  ['杭州','hangzhou.jpg'], ['大理','dali.jpg'], ['京都','kyoto.jpg'], ['成都','chengdu.jpg'],
  ['广州','inspiration/guangzhou.png'], ['香港','inspiration/hongkong.png'],
  ['长沙','inspiration/changsha.png'], ['威海','inspiration/weihai.png'],
  ['南昌','inspiration/nanchang.png'], ['北京','inspiration/beijing.jpg'], ['上海','inspiration/shanghai.jpg'],
];
const state = { request: {destination:'', start_date:'', days:3, people:2, budget:3000, preferences:[], notes:''}, trip:null, day:0, active:'' };
let renderId = 0;
let noticeTimer;
let disposeFootprints;
let disposePageMotion;
let disposeTripExport;
let lastHistoryTripId;
const tripMap = createTripMap(state, api);
const conversations = new Map();
const recommendations = new Map();
const tripStorageKey = 'travelai-active-trip';
function toast(message) {
  const notice = document.querySelector('#notice');
  notice.textContent = message;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => notice.textContent = '', 3500);
}
async function api(path, method='GET', body) {
  const response = await fetch('/api' + path, {method, headers: body ? {'Content-Type':'application/json'} : {}, body: body ? JSON.stringify(body) : undefined});
  if (response.status===204) return null;
  const data = await response.json();
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : data.detail?.map(x => x.msg).join('；') || '请求失败');
  return data;
}
function page(content) {
  disposeTripExport?.();
  disposeTripExport=undefined;
  disposePageMotion?.();
  disposePageMotion = undefined;
  disposeFootprints?.();
  disposeFootprints = undefined;
  tripMap.dispose();
  document.body.classList.remove('in-workspace');
  app.innerHTML = '<div class="shell">' + content + '</div>';
}
function workspace(view, content) {
  const tabs = [['recommend','探索','overview'],['route','行程','route'],['budget','预算','wallet']];
  const trip = state.trip;
  const request = trip?.request ?? state.request;
  const photo = [...destinations,['京都','','kyoto']].find(([city])=>request.destination.includes(city))?.[2];
  page(`<div class="trip-workspace">
    <aside class="trip-sidebar">
      <div class="sidebar-trip"><span>${icon('compass')}</span><strong>${e(request.destination)}</strong></div>
      ${trip ? `<a class="assistant-entry" href="#assistant" ${view==='assistant'?'aria-current="page"':''}>${icon('spark')} <span>AI 助手</span>${icon('arrow')}</a>` : ''}
      <nav aria-label="行程工作台">${tabs.map(([id,label,glyph])=>{
        const allowed = id==='recommend' || trip;
        const datesNav = id==='route' && view==='route' && trip ? `<div class="rail-days">${dates().map((day,i)=>{
          const date=new Date(day+'T12:00:00Z');
          return `<button data-day="${i}" aria-pressed="${i===state.day}"><span>${date.getUTCMonth()+1}/${date.getUTCDate()} 周${'日一二三四五六'[date.getUTCDay()]}</span></button>`;
        }).join('')}</div>` : '';
        return allowed ? `<a href="#${id}" ${id===view?'aria-current="page"':''}>${label}</a>${datesNav}`
          : `<span class="unavailable" title="正在准备行程">${icon(glyph)} ${label}</span>`;
      }).join('')}</nav>
      <div class="sidebar-settings"><span class="sidebar-section">设置</span><button type="button" data-ai-settings>${icon('settings')} AI API</button></div>
    </aside>
    <section class="trip-main">
      ${view==='recommend' ? `<div class="trip-cover ${photo?'':'no-photo'}"${photo?` data-cover="${photo}" style="--trip-image:url('/static/assets/${photo}.jpg')"`:''}>
        <div class="trip-cover-title"><h1>去${e(request.destination)}旅行</h1><div>${icon('calendar')} ${e(request.start_date)} · ${request.days} 天 <span>${icon('people')} ${request.people} 人</span></div></div>
      </div>` : ''}
      <div class="trip-content">${content}</div>
    </section>
    <aside class="map-panel trip-map" aria-label="行程地图"></aside>
  </div>`);
  document.body.classList.add('in-workspace');
}
function go(view) {
  if (location.hash === '#' + view) render();
  else location.hash = view;
}
function formField(label, name, glyph, attrs) {
  return `<label class="field">${label}<span class="input-wrap">${icon(glyph)}<input name="${name}" value="${e(state.request[name])}" ${attrs}></span></label>`;
}
function home({create=false}={}) {
  page(`<section class="home-board" aria-label="旅行规划">
    <div class="home-plan">
      <header class="home-heading"><h1 id="home-title">下一站，<br><span>去哪里旅行？</span></h1></header>
      <details id="new-trip" class="home-create" ${create?'open':''}>
        <summary class="primary trip-create-toggle"><span class="trip-create-mark" aria-hidden="true"></span> 新建旅行</summary>
        <form id="trip-form">
        <div class="input-grid">
          ${formField('目的地','destination','pin','required maxlength="60" placeholder="例如 杭州、京都"')}
          ${formField('出发日期','start_date','calendar','type="date" required')}
          ${formField('天数','days','calendar','type="number" min="1" max="21" required')}
          ${formField('人数','people','people','type="number" min="1" max="50" required')}
          ${formField('总预算（¥）','budget','wallet','type="number" min="0" max="10000000" required')}
        </div>
        <fieldset class="home-preferences"><legend>旅行偏好</legend><div class="chips">${preferences.map(x => `<button type="button" class="chip" data-pref="${x}" aria-pressed="${state.request.preferences.includes(x)}">${x}</button>`).join('')}</div></fieldset>
        <details class="supplement home-supplement" ${state.request.notes ? 'open' : ''}>
          <summary>添加补充要求</summary>
          <div class="home-supplement-body">
            <textarea aria-label="补充要求" name="notes" maxlength="1000" placeholder="例如 不想早起，希望每天留一段自由时间">${e(state.request.notes)}</textarea>
          </div>
        </details>
        <div class="home-plan-actions"><button class="primary" type="submit">开始规划 ${icon('arrow')}</button></div>
        </form>
      </details>
    </div>
    <section id="footprints" class="footprints" aria-labelledby="footprint-title"></section>
  </section>`);
  app.querySelector('.shell').classList.add('home-shell');
  const footprints=app.querySelector('#footprints');
  disposeFootprints=mountFootprints(footprints,api,toast);
  if(location.hash==='#footprints') requestAnimationFrame(()=>footprints.scrollIntoView());
  const form = document.querySelector('#trip-form');
  if (create) form.parentElement.querySelector('summary').focus({preventScroll:true});
  const stopFormMotion = mountFormMotion(form);
  const background = document.createElement('div');
  background.className = 'home-dither';
  background.setAttribute('aria-hidden','true');
  app.prepend(background);
  let stopEffects;
  let disposed = false;
  import('./dist/home-effects.js?v=4').then(({mountHomeEffects}) => {
    if (!disposed) stopEffects = mountHomeEffects(background, app.querySelector('.home-heading'));
  }).catch(() => {});
  disposePageMotion = () => {
    disposed = true;
    stopEffects?.();
    stopFormMotion();
  };
  if (!form.start_date.value) {
    const today = new Date();
    today.setDate(today.getDate() + 7);
    form.start_date.value = [today.getFullYear(),String(today.getMonth()+1).padStart(2,'0'),String(today.getDate()).padStart(2,'0')].join('-');
  }
  function readForm() {
    const values = Object.fromEntries(new FormData(form));
    state.request = {...state.request, ...values, days:+values.days, people:+values.people, budget:+values.budget};
  }
  form.addEventListener('input', readForm);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    readForm();
    const previous = state.trip;
    state.trip = null;
    state.error = '';
    state.busy = '正在查找相关地点并整理候选项目';
    go('recommend');
    try {
      const trip = await api('/trips','POST',state.request);
      sessionStorage.setItem('discovery-v2:'+trip.id,'1');
      openTrip(trip);
    } catch (error) {
      state.trip = previous;
      state.error = error.message;
    } finally {
      state.busy = '';
      if (location.hash === '#recommend') render();
    }
  });
}
function openTrip(trip) {
  trip.candidates = trip.candidates.filter(item=>liveRecord(item));
  sessionStorage.setItem(tripStorageKey,trip.id);
  Object.assign(state, {trip, request:trip.request, day:0, active:''});
}
const origins = {live:'在线采集', imported:'用户导入', mock:'演示数据'};
const recordKinds = {place:'地点', guide:'攻略', rating:'评分', review:'评论', reference:'链接留存'};
function displayEvidence(records=[], limit=6) {
  return records.slice(0,limit).map(record=>`<li><span><strong>${e(record.platform)}</strong> · ${origins[record.origin]} · ${record.kind==='reference'&&record.origin==='live'&&record.text?.length>=80?'网页正文':recordKinds[record.kind]}</span>
    ${record.rating!=null?`<strong>${record.rating}/${record.rating_scale}</strong>`:''}
    ${record.text?`<p>${e(record.text.slice(0,180))}</p>`:''}
    <small><time datetime="${e(record.collected_at)}">${e(new Date(record.collected_at).toLocaleString())}</time>${record.url?` · <a class="textbtn" href="${e(record.url)}" target="_blank" rel="noopener noreferrer">查看原始链接</a>`:''}</small></li>`).join('');
}
function evidenceDetails(records=[]) {
  if (!records.length) return '';
  const platforms = new Set(records.map(record=>record.platform));
  return `<details class="source-details"><summary>${platforms.size>1?'多平台地点匹配 · ':''}查看依据（${records.length}）</summary><ul class="evidence-list">${displayEvidence(records)}</ul></details>`;
}
function tripHeading(title, action='') {
  const r = state.trip.request;
  return `<div class="title-row"><div><h1>${e(r.destination)} · ${title}</h1><p class="muted">${icon('calendar')} ${e(r.start_date)} · ${r.days} 天 · ${r.people} 人</p></div>${action}</div>`;
}
function shelf(label,items,category) {
  const cards=items.filter(item=>item.category===category).slice(0,50);
  return `<section class="explore-shelf"><header><h3>${label}</h3>${cards.length?`<div class="shelf-arrows"><button class="shelf-random" data-random aria-label="从${label}中随机来一个">随机来一个</button>${cards.length>1?`<button data-slide="-1" aria-label="向左浏览${label}">‹</button><button data-slide="1" aria-label="向右浏览${label}">›</button>`:''}</div>`:''}</header>
    ${cards.length?`<div class="shelf-track" tabindex="0" aria-label="${label}">${cards.map(place=>{
      const {rating,features}=scrapedLocation(place);
      return `<article class="shelf-card"><button class="shelf-open" data-point="${e(place.id)}">${place.image?`<img loading="lazy" referrerpolicy="no-referrer" src="${e(place.image)}" alt="">`:''}
        <strong>${e(place.name)}</strong>${place.event_start?`<small>${e(place.event_start)}${place.event_end!==place.event_start?' 至 '+e(place.event_end):''}</small>`:''}<small>${e([rating && '★ '+rating.rating,place.cost!=null && (category==='餐厅'?'人均 ¥'+place.cost:place.cost?'门票 ¥'+place.cost+' 起':'免费'),place.event_start?place.source:features[0]].filter(Boolean).join(' · '))}</small></button>
        <button class="shelf-add" data-schedule="${e(place.id)}" aria-label="将${e(place.name)}加入行程">＋ 加入行程</button></article>`;
    }).join('')}</div>`:`<p class="muted">暂无${category}推荐，可刷新推荐重试。</p>`}</section>`;
}
function wireShelves(root=document) {
  root.querySelectorAll('.explore-shelf').forEach(section=>{
    const track=section.querySelector('.shelf-track');
    const buttons=section.querySelectorAll('[data-slide]');
    if (!track) return;
    const cards=Array.from(track.querySelectorAll('.shelf-open'));
    let last=null;
    section.querySelector('[data-random]').onclick=()=>{
      const choices=cards.length>1?cards.filter(card=>card!==last):cards;
      const card=choices[Math.floor(Math.random()*choices.length)];
      last=card;
      track.scrollLeft+=card.getBoundingClientRect().left-track.getBoundingClientRect().left;
      card.click();
    };
    if (!buttons.length) return;
    const sync=()=>{buttons[0].disabled=track.scrollLeft<2;buttons[1].disabled=track.scrollLeft+track.clientWidth>=track.scrollWidth-2;};
    for (const button of buttons) button.onclick=()=>track.scrollBy({left:(track.firstElementChild.offsetWidth+12)*Number(button.dataset.slide),
      behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
    track.addEventListener('scroll',sync,{passive:true});sync();
    const observer=new ResizeObserver(()=>{if(track.isConnected)sync();else observer.disconnect();});
    observer.observe(track);
  });
}
function explorePage() {
  if (state.busy || state.error) {
    workspace('recommend', `<section class="loading" role="status">${state.busy ? icon('spark') + '<h2>'+e(state.busy)+'</h2><p class="muted">完成后可将感兴趣的地点加入行程。</p>' : '<p class="error">'+e(state.error)+'</p><a class="quiet" href="#home/new">返回需求</a>'}</section>`);
    tripMap.draw([]);
    return;
  }
  if (!state.trip) return missing();
  const trip = state.trip;
  const items = trip.candidates;
  const recommendation=recommendationState(trip);
  workspace('recommend',`<div class="title-row explore-heading"><h2>探索${e(trip.request.destination)}</h2>${refreshControl({id:'recommendations',title:'重新获取地点、餐厅和娱乐项目推荐；更新期间保留当前内容。',busy:recommendation.busy,message:recommendation.message,tone:recommendation.tone})}</div>
    <section class="news-feed" data-news><h3>目的地资讯</h3><small role="status">正在读取当地报道…</small></section>
    ${shelf('推荐地点',items,'景点')}${shelf('推荐餐厅',items,'餐厅')}
    <div data-events aria-live="polite">${eventsMarkup(recommendation)}</div>`);
  syncRecommendationControl(trip);
  wireShelves();loadNews(trip.id);loadEvents(trip);
  drawRecommendationMap(trip);
}
function drawCandidateMap(items) {
  tripMap.draw(items.map((item,index)=>({...item, number:index+1})).filter(item=>item.keep !== false));
}
function recommendationState(trip) {
  if(!recommendations.has(trip.id))recommendations.set(trip.id,{
    snapshot:null,eventsPromise:null,refreshPromise:null,eventsAttempted:false,eventsError:'',
    revision:0,busy:false,message:'',tone:''
  });
  const entry=recommendations.get(trip.id);
  if(!entry.snapshot && trip.events_snapshot && Array.isArray(trip.events_snapshot.items)){
    entry.snapshot=trip.events_snapshot;trip.events=entry.snapshot.items;
  } else if(!entry.snapshot && trip.events?.length){
    entry.snapshot={items:trip.events,status:'',collected_at:null};
  }
  if(entry.snapshot)trip.events=entry.snapshot.items;
  return entry;
}
function rememberEvents(trip,snapshot) {
  const entry=recommendationState(trip);
  entry.snapshot=snapshot;entry.eventsError='';
  trip.events_snapshot=snapshot;trip.events=snapshot.items;
  if(state.trip?.id===trip.id){state.trip.events_snapshot=snapshot;state.trip.events=snapshot.items;}
}
function eventsRefreshNote({state,refresh_failed,preserved}) {
  if(!refresh_failed)return '';
  if(state==='partial')return preserved?'部分娱乐来源未更新，已保留对应推荐。':'部分娱乐来源暂不可用，可点击刷新推荐重试。';
  return preserved?'娱乐项目本次未能更新，已保留上次推荐。':'娱乐来源本次暂不可用，可点击刷新推荐重试。';
}
function eventsMarkup(entry) {
  if(entry.snapshot){
    const {items,status}=entry.snapshot;
    const note=eventsRefreshNote(entry.snapshot);
    const empty=typeof status==='string' && status.trim()?status:'当前来源暂无匹配旅行日期的活动。';
    return items.length?shelf('推荐娱乐项目',items,'活动')+(note?`<p class="events-snapshot-note">${e(note)}</p>`:''):
      `<section class="explore-shelf"><header><h3>推荐娱乐项目</h3></header><p class="muted">${e(note || empty)}</p></section>`;
  }
  return `<section class="explore-shelf"><header><h3>推荐娱乐项目</h3></header><p class="muted">${entry.eventsError?'活动列表暂时无法加载，请点击「刷新推荐」重试。':entry.busy?'正在更新娱乐推荐…':'正在读取娱乐推荐…'}</p></section>`;
}
function syncRecommendationControl(trip) {
  if(state.trip?.id!==trip.id || location.hash!=='#recommend')return;
  const entry=recommendationState(trip);
  updateRefreshControl(app,{id:'recommendations',busy:entry.busy,message:entry.message,tone:entry.tone,updatedAt:entry.snapshot?.collected_at});
}
function drawRecommendationMap(trip) {
  drawCandidateMap([...trip.candidates,...(recommendationState(trip).snapshot?.items??[])]);
}
function paintEvents(trip) {
  if(state.trip?.id!==trip.id || location.hash!=='#recommend')return;
  const panel=app.querySelector('[data-events]');
  if(!panel)return;
  panel.innerHTML=eventsMarkup(recommendationState(trip));wireShelves(panel);
  syncRecommendationControl(trip);drawRecommendationMap(state.trip);
}
function loadEvents(trip) {
  const entry=recommendationState(trip);
  if(entry.snapshot)return Promise.resolve(entry.snapshot);
  if(entry.refreshPromise)return entry.refreshPromise.then(()=>entry.snapshot,()=>entry.snapshot);
  if(entry.eventsPromise)return entry.eventsPromise;
  if(entry.eventsAttempted)return Promise.resolve(null);
  entry.eventsAttempted=true;
  const revision=entry.revision;
  const pending=api('/trips/'+trip.id+'/events').then(snapshot=>{
    if(!Array.isArray(snapshot?.items))throw Error('活动数据格式有误。');
    if(entry.revision===revision || !entry.snapshot)rememberEvents(trip,snapshot);
    return entry.snapshot;
  }).catch(error=>{
    if(entry.revision===revision)entry.eventsError=error.message;
    return entry.snapshot;
  }).finally(()=>{
    if(entry.eventsPromise===pending)entry.eventsPromise=null;
    paintEvents(trip);
  });
  entry.eventsPromise=pending;
  return pending;
}
async function loadNews(id) {
  const section=document.querySelector('[data-news]');
  const status=section.querySelector('small');
  try {
    const data=await api('/trips/'+id+'/news');
    if (!section.isConnected) return;
    status.textContent=data.items.length?'中国旅游新闻网':data.available?'近期暂无相关报道':'资讯来源暂时无法连接';
    if (data.items.length) {
      section.insertAdjacentHTML('beforeend',`<div class="news-strip">${data.items.map((item,index)=>
        `<a href="${e(item.url)}" target="_blank" rel="noopener noreferrer">${item.image?`<img loading="${index===0?'eager':'lazy'}" referrerpolicy="no-referrer" src="${e(item.image)}" alt="">`:''}
        <small>${e(item.date)}</small><strong>${e(item.title)}</strong></a>`).join('')}</div>`);
    }
  } catch { status.textContent='资讯来源暂时无法连接'; }
}

async function loadWeather(id) {
  const stack=document.querySelector('.day-stack');
  try {
    const forecasts=await api('/trips/'+id+'/weather');
    if (!stack.isConnected) return;
    for (const label of stack.querySelectorAll('[data-weather]')) {
      const day=forecasts[label.dataset.weather];
      if (!day) continue;
      const parts=[day.condition, day.high && '最高 '+day.high, day.low && '最低 '+day.low, day.wind, day.force, ...(day.alerts||[])];
      label.innerHTML=`<a href="${e(day.url)}" target="_blank" rel="noopener noreferrer" title="查看中国天气网预报">${e(parts.filter(Boolean).join(' · '))}</a>`;
      for (const warning of day.warnings || []) {
        const link=document.createElement('a');
        link.className='warning-link'; link.href=warning.url; link.target='_blank'; link.rel='noopener noreferrer';
        link.textContent=warning.title; label.append(link);
      }
    }
  } catch { /* Weather is optional for each date. */ }
}
const clock = value => `${String(Math.floor(value/60)).padStart(2,'0')}:${String(value%60).padStart(2,'0')}`;
const minutes = value => value.split(':').reduce((hour,minute)=>+hour*60 + +minute);
function dates() {
  const trip = state.trip.request;
  const base = Date.parse(trip.start_date+'T00:00:00Z');
  return Array.from({length:trip.days},(_,i)=>new Date(base+i*86400000).toISOString().split('T')[0]);
}
function plannedDays() {
  const {schedule,route}=state.trip;
  const manualIds=new Set(schedule.entries.map(entry=>entry.place.id));
  return dates().map((date,index)=>{
    const generated=route?.days[index];
    const manual=schedule.entries.filter(entry=>entry.day===index).map(entry=>({
      ...entry, manual:true, time:`${clock(entry.start)}–${clock(entry.end)}`
    }));
    const extras=[];
    const generatedEntries=(route?.schedule_based ? [] : generated?.stops ?? []).flatMap(place=>{
      if (manualIds.has(place.id)) return [];
      const start=/^\d{2}:\d{2}$/.test(place.time) ? minutes(place.time) : 1440;
      const end=start+place.minutes;
      if(manual.some(entry=>entry.start<end && start<entry.end)){
        extras.push(place);
        return [];
      }
      return [{id:place.id,place,start,end,time:end<=1440?`${place.time}–${clock(end)}`:place.time}];
    });
    const entries=[...manual,...generatedEntries].sort((a,b)=>a.start-b.start);
    const legs=entries.slice(1).map((next,i)=>{
      const prev=entries[i], a=prev.place, b=next.place;
      const ids={from_id:prev.id,to_id:next.id};
      const saved=generated?.legs?.find(leg=>leg.from_id===a.id && leg.to_id===b.id);
      if(saved?.km!=null) return {...saved,...ids};
      if (![a.lat,a.lng,b.lat,b.lng].every(Number.isFinite)) return {...ids,source:'缺少坐标，距离待确认'};
      const rad=Math.PI/180;
      const h=Math.sin((b.lat-a.lat)*rad/2)**2 + Math.cos(a.lat*rad)*Math.cos(b.lat*rad)*Math.sin((b.lng-a.lng)*rad/2)**2;
      return {...ids,km:Math.round(12742*Math.asin(Math.sqrt(Math.min(1,h)))*100)/100,source:'直线距离'};
    });
    return {date,entries,legs,extras,note:generated?.note};
  });
}
function routeLeg(leg, className) {
  const km = leg?.km;
  let distance = '距离待确认';
  if (Number.isFinite(km)) {
    const amount = km < 1 ? Math.round(km * 1000) + ' 米' : km.toLocaleString('zh-CN', {maximumFractionDigits:2}) + ' 公里';
    distance = (leg.path?.length ? '路线距离 ' : '直线距离 ') + amount;
  }
  const travel = Number.isFinite(leg?.minutes) ? [leg.mode, '约 ' + leg.minutes + ' 分钟'].filter(Boolean).join(' · ') : '';
  return `<div class="${className} route-leg">${icon('route')}<strong>${e(distance)}</strong>${travel ? `<small>${e(travel)}</small>` : ''}</div>`;
}

const itineraryNumber = (day, index) => `${day+1}.${index+1}`;
const itineraryPointId = (day, entryId) => `${day}:${entryId}`;

function itineraryStop(entry, index, dayIndex, leg) {
  const {place}=entry;
  const number=itineraryNumber(dayIndex,index);
  const location=`data-point="${e(itineraryPointId(dayIndex,entry.id))}" data-map-day="${dayIndex}"`;
  const price=placePrice(place);
  const description=(place.description || place.reason || place.address || '').replace(/ · (公开票价 ¥[\d.]+ 起|免费入园)$/, '').trim();
  const characters=Array.from(description);
  const preview=characters.length>100 ? characters.slice(0,99).join('').trimEnd()+'…' : description;
  return `<li class="journey-stop"><div class="stop-layout">
    <div class="stop-copy"><span class="stop-pin" aria-label="第 ${dayIndex+1} 天第 ${index+1} 站"><b>${number}</b></span>
      <h3><button class="stop-title" ${location}>${e(place.name)}</button></h3>
      <div class="stop-time">${e(entry.time)} <span>· ${e(place.category)}</span></div>
      ${preview?`<p>${e(preview)}</p>`:''}
      <div class="stop-footer">${price?`<span class="stop-price">${e(price)}</span>`:''}
        <div class="stop-actions">${entry.manual?`<button data-entry-edit="${e(entry.id)}">编辑</button><button data-entry-remove="${e(entry.id)}">移除</button>`:
          `<button data-schedule="${e(place.id)}" data-schedule-day="${dayIndex}">改时段</button>`}</div>
      </div>
    </div>
    ${place.image?`<button class="stop-photo" ${location} aria-label="查看${e(place.name)}的地图介绍"><img src="${e(place.image)}" alt="" loading="lazy" referrerpolicy="no-referrer"></button>`:''}
    </div>${leg ? routeLeg(leg,'stop-leg') : ''}</li>`;
}
function routePage() {
  const trip = state.trip;
  if (!trip) return missing();
  const days=plannedDays();
  const canSave=trip.route || trip.schedule.entries.length;
  workspace('route', tripHeading('每日行程',`<div class="record-buttons route-actions"><button class="primary route-recommend" data-recommend-route ${days.some(day=>day.entries.length || day.extras.length)?'':'disabled'}>${icon('route')} 推荐路线</button>
    ${trip.saved?'':`<button class="quiet route-save" data-save ${!canSave?'disabled':''}>保存旅行</button>`}
    <button type="button" class="quiet" data-export-trip ${days.some(day=>day.entries.length)?'':'disabled'}>导出行程 ↗</button></div>`) +
    `<div class="day-stack">${days.map((day,index)=>`<section class="board timeline-day" data-timeline="${index}">
      <div class="title-row"><div><h2>第 ${index+1} 天</h2><small>${e(day.date)}</small><span class="day-weather" data-weather="${e(day.date)}"></span></div><button class="quiet" data-schedule-day="${index}">＋ 添加安排</button></div>
      ${day.note?'<p class="muted">'+e(day.note)+'</p>':''}
      ${day.entries.length?`<ol class="journey-list">${day.entries.map((entry,i)=>itineraryStop(entry,i,index,day.legs[i])).join('')}</ol>`:'<p class="day-empty">当天还没有安排。</p>'}
      ${day.extras.length?`<details class="supplement"><summary>${day.extras.length} 个生成建议与手动安排重叠</summary><div class="item-controls">${day.extras.map(place=>`<button class="quiet" data-schedule="${e(place.id)}" data-schedule-day="${index}">为${e(place.name)}选时段</button>`).join('')}</div></details>`:''}
      </section>`).join('')}</div>`);
  for (const image of document.querySelectorAll('.stop-photo img')) {
    image.onerror=()=>image.parentElement?.remove();
    if (image.complete && !image.naturalWidth) image.parentElement.remove();
  }
  loadWeather(trip.id);
  drawRouteMap(days);
}
function previewDay(day, index, entries) {
  const stops = entries.filter(entry => entry.day === index);
  const date = new Date(day.date + 'T12:00:00').toLocaleDateString('zh-CN', {month:'long', day:'numeric', weekday:'short'});
  return `<section class="preview-day"><div class="preview-day-head"><h3>第 ${index+1} 天</h3>
    <time datetime="${e(day.date)}">${e(date)}</time>${day.weather ? `<span class="preview-weather">${e(day.weather)}</span>` : ''}</div>
    ${day.note ? `<p class="preview-note">${e(day.note)}</p>` : ''}
    ${stops.length ? `<ol class="preview-timeline">${stops.map((entry,i)=>`<li>
      <div class="preview-stop"><span class="preview-pin" aria-hidden="true">${i+1}</span><div class="preview-place">
        <div class="preview-time"><time>${clock(entry.start)}–${clock(entry.end)}</time><span>${e(entry.place.category)}</span></div>
        <strong>${e(entry.place.name)}</strong></div></div>
      ${i+1 < stops.length ? routeLeg(day.legs[i], 'preview-leg') : ''}</li>`).join('')}</ol>` : '<p class="preview-note">自由活动</p>'}</section>`;
}

function showRoutePreview() {
  const trip = state.trip;
  const dialog = document.createElement('dialog');
  dialog.className = 'route-preview';
  dialog.setAttribute('aria-labelledby','preview-title');
  dialog.innerHTML = `<header class="preview-head"><span class="preview-emblem">${icon('route')}</span>
    <div><h2 id="preview-title">推荐路线</h2><span>${e(trip.request.destination)} · ${trip.request.days} 天</span></div>
    <button class="preview-close" type="button" aria-label="关闭路线预览">×</button></header>
    <div class="preview-body"><section data-options hidden></section><p data-status role="status"></p>
      <button class="quiet" data-retry-plan hidden>重新加载</button><div data-preview></div></div>
    <div class="preview-actions"><span data-count></span><button class="primary" data-apply disabled>采用这条路线 ${icon('arrow')}</button></div>`;
  const close = dialog.querySelector('.preview-close');
  const apply = dialog.querySelector('[data-apply]');
  const preview = dialog.querySelector('[data-preview]');
  const count = dialog.querySelector('[data-count]');
  const status = dialog.querySelector('[data-status]');
  const retry = dialog.querySelector('[data-retry-plan]');
  const options = dialog.querySelector('[data-options]');
  let token, sequence = 0;
  const selected = () => [...options.querySelectorAll(':checked')].map(el=>el.value);
  const path = '/trips/'+trip.id+'/route/recommend';

  async function load() {
    const version = ++sequence;
    const ids = selected();
    token = null;
    apply.disabled = true;
    retry.hidden = true;
    count.textContent = '';
    status.textContent = preview.children.length ? '正在更新路线…' : '正在比较地点距离、用餐时段和天气…';
    preview.setAttribute('aria-busy','true');
    try {
      const plan = await api(path,'POST',{selected:ids});
      if (!dialog.open || version !== sequence) return;
      const optionKey = JSON.stringify(plan.options);
      if (options.dataset.key !== optionKey) {
        options.dataset.key = optionKey;
        options.hidden = !plan.options.length;
        options.innerHTML = '<h3>顺路加一站</h3>'+plan.options.map(o=>`<label class="preview-option">
          <input type="checkbox" value="${e(o.place.id)}" ${ids.includes(o.place.id)?'checked':''}>
          <span><strong>${e(o.place.name)}</strong><small>距${e(o.anchor)}直线 ${e(o.km<1?Math.round(o.km*1000)+' 米':o.km+' 公里')}</small></span></label>`).join('');
      }
      preview.innerHTML = plan.route.days.map((day,i)=>previewDay(day,i,plan.entries)).join('');
      status.textContent = '';
      count.textContent = '共 '+plan.entries.length+' 站';
      token = plan.token;
      apply.disabled = false;
    } catch (err) {
      if (version !== sequence || !dialog.open) return;
      preview.replaceChildren();
      status.textContent = err.message;
      retry.hidden = false;
    } finally {
      if (version === sequence) preview.removeAttribute('aria-busy');
    }
  }
  close.onclick=()=>dialog.close();
  options.onchange=load;
  retry.onclick=load;
  apply.onclick=async ()=>{
    if (!token) return;
    apply.disabled=true;
    close.disabled=true;
    apply.textContent='正在保存…';
    dialog.oncancel=event=>event.preventDefault();
    options.querySelectorAll('input').forEach(el=>el.disabled=true);
    try {
      const updated=await api(path,'POST',{selected:selected(),token});
      if (state.trip?.id===trip.id) { openTrip(updated); render(); }
      dialog.close();
      document.querySelector('[data-recommend-route]')?.focus({preventScroll:true});
      toast('推荐路线已应用到每日行程');
    } catch (err) {
      close.disabled=false;
      dialog.oncancel=null;
      apply.innerHTML='采用这条路线 '+icon('arrow');
      options.querySelectorAll('input').forEach(el=>el.disabled=false);
      status.textContent=err.message;
      retry.hidden=false;
      token=null;
    }
  };
  dialog.addEventListener('close',()=>dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  load();
}
function drawRouteMap(days=plannedDays()) {
  const stops = days.flatMap((day,dayIndex)=>day.entries.map(({id,place,time},index)=>({
    ...place,id:itineraryPointId(dayIndex,id),number:itineraryNumber(dayIndex,index),
    scheduledTime:time,placeId:place.id
  })));
  const legs = days.flatMap((day,dayIndex)=>day.legs.map(leg=>({
    ...leg,from_id:itineraryPointId(dayIndex,leg.from_id),to_id:itineraryPointId(dayIndex,leg.to_id)
  })));
  tripMap.draw(stops,legs,{itinerary:true});
}
function budgetPage() {
  if (!state.trip) return missing();
  const {request,route,candidates}=state.trip;
  workspace('budget', tripHeading('旅行预算') + budgetMarkup(request,route));
  tripMap.draw((route ? route.days.flatMap(day=>day.stops) : candidates).map((x,i)=>({...x,number:i+1})),route?.days.flatMap(day=>day.legs));
}
function thread() {
  const id=state.trip.id;
  if(!conversations.has(id)) conversations.set(id,{messages:[],busy:false,error:'',input:'',mode:'普通',crawler:'crawl4ai'});
  return conversations.get(id);
}
function answerBody(message) {
  const places=new Map((message.places??[]).map(place=>[place.name,place]));
  const names=Array.from(places.keys()).filter(Boolean).sort((a,b)=>b.length-a.length);
  const matcher=names.length?new RegExp('('+names.map(name=>name.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|')+')','g'):null;
  function inline(line){
    return line.split(/(\*\*[^*]+\*\*)/g).map(part=>{
      const bold=part.startsWith('**') && part.endsWith('**');
      const value=bold?part.slice(2,-2):part;
      const fragments=matcher?value.split(matcher):[value];
      const html=fragments.map(f=>places.has(f)?`<button class="answer-link" data-point="${e(places.get(f).id)}">${e(f)}</button>`:e(f)).join('');
      return bold?'<strong>'+html+'</strong>':html;
    }).join('');
  }
  return '<div class="answer-markdown">'+markdownBlocks(message.text,inline)+'</div>';
}
function assistantPage() {
  if (!state.trip) return missing();
  const chat=thread();
  const suggestions=chat.messages.flatMap(message=>message.places ?? []);
  const {destination,days}=state.trip.request;
  workspace('assistant',`<div class="chat-panel"><header class="chat-head"><span>${icon('spark')} AI 助手</span><h1>前往${e(destination)}的旅行</h1><button type="button" class="new-chat-icon" data-new-chat aria-label="新聊天" title="新聊天" ${chat.busy || !chat.messages.length?'disabled':''}>${icon('compose')}</button></header>
    <section class="assistant-chat"><div class="chat-scroll"><aside class="chat-note">行前请核实开放时间、票价和最新天气。</aside>
    ${chat.messages.length ? `<div class="chat-messages" aria-label="对话记录">${chat.messages.map(message=>
      `<article class="chat-message ${message.role}"><span class="chat-avatar" aria-label="${message.role==='user'?'你':'AI 助手'}">${message.role==='user'?'你':icon('spark')}</span>${message.thought?thoughtLine(message.thought):''}${message.role==='user'?'<p>'+e(message.text)+'</p>':answerBody(message)}
      ${message.role==='user'?(message.attachments??[]).map(image=>`<img class="chat-image-attachment" src="${e(image.data_url)}" alt="${e(image.name)}" loading="lazy">`).join(''):''}
      ${(message.places ?? []).map(place=>assistantPlace(place,chat.busy)).join('')}
      </article>`).join('')}</div>`
      : `<h2>不知道问什么？试试这些示例</h2><div class="assistant-prompts">${[destination+'的特色餐厅',days+'天'+destination+'行程',destination+'热门景点'].map(prompt=>`<button class="chip" data-prompt="${e(prompt)}">↪　${e(prompt)}</button>`).join('')}</div>`}
    ${chat.busy?'<div class="working-thought" aria-live="polite">'+thoughtLine(chat.thought,true)+'</div>':''}

    ${chat.error?`<p class="error" role="alert">${e(chat.error)}</p><button type="button" class="textbtn" data-ai-settings>打开 AI API 设置</button>`:''}
    ${chat.notice?`<p class="chat-notice" role="status">${e(chat.notice)}</p>`:''}
    </div><form id="assistant-form" class="prompt-island" data-placeholder="问问${e(destination)}的旅行灵感…"><div data-react-prompt></div>
    <div class="prompt-island-context"><span data-prompt-context></span><button type="button" data-ai-settings="search" aria-label="搜索设置" title="搜索服务与密钥" aria-haspopup="dialog">${icon('settings')}<span data-prompt-provider>搜索设置</span></button></div>
    <p class="prompt-feedback" data-prompt-feedback role="alert" hidden></p><div data-browser-session-slot hidden></div>
    </form><p class="prompt-hint" id="prompt-keyboard-hint">Enter 发送 · Shift + Enter 换行 · 可直接粘贴图片</p>
    </section></div>`);
  app.querySelector('[data-new-chat]').onclick=()=>{conversations.delete(state.trip.id);assistantPage();};
  const scroll=app.querySelector('.chat-scroll');
  if(chat.messages.length) scroll.scrollTop=scroll.scrollHeight;
  const unique=new Map([...state.trip.candidates,...state.trip.schedule.entries.map(entry=>entry.place),...suggestions].map(place=>[place.id,place]));
  const scheduled=new Map(plannedDays().flatMap(day=>day.entries.map((entry,index)=>[entry.place.id,index+1])));
  const visible=chat.visibleExternalIds??new Set();
  tripMap.draw([...unique.values()].filter(place=>!place.external||visible.has(place.id)).map((place,i)=>({...place,number:place.external?scheduled.get(place.id):i+1,hideNumber:place.external&&!scheduled.has(place.id)})));
  const form=document.querySelector('#assistant-form');
  disposePageMotion=mountPromptBar(form,chat);
  app.querySelectorAll('.chat-place-photo').forEach(image=>{image.onerror=()=>image.remove();});
  form.addEventListener('prompt-send',async event=>{
    const {message:question,attachments=[],effort,model,enrich_places=false}=event.detail;
    if ((!question && !attachments.length) || chat.busy) return;
    chat.crawler=model?.key??chat.crawler;
    const searchOptions={external_search:effort!=='普通',fetch_pages:effort==='网站抓取',enrich_places:effort!=='普通'&&enrich_places,
      crawler:effort==='网站抓取' && promptUrls(question).length?chat.crawler:'auto'};
    const tripId=state.trip.id;
    const history=chat.messages.slice(-8).map(({role,text})=>({role,text}));
    chat.messages.push({role:'user',text:question||'[图片附件]',attachments});
    chat.busy=true; chat.error=''; chat.notice=''; chat.input='';
    chat.thought={started:Date.now(),steps:['正在读取目的地资料'],elapsed:0};
    chat.controller=new AbortController();
    assistantPage();
    try {
      const response=await fetch('/api/trips/'+tripId+'/assistant/stream',{method:'POST',signal:chat.controller.signal,
        headers:{'Content-Type':'application/json'},body:JSON.stringify({message:question,history,attachments,...searchOptions})});
      if(!response.ok){const data=await response.json();throw Error(typeof data.detail==='string'?data.detail:'请求失败');}
      const reader=response.body.getReader(),decoder=new TextDecoder();
      let buffer='',result;
      while(true){
        const {value,done}=await reader.read();
        buffer+=decoder.decode(value??new Uint8Array(),{stream:!done});
        const events=buffer.split('\n\n');buffer=events.pop();
        for(const packet of events){
          const line=packet.split('\n').find(line=>line.startsWith('data: '));
          if(!line)continue;
          const data=JSON.parse(line.slice(6));
          if(data.type==='error')throw Error(data.message);
          if(data.type==='result')result=data;
          if(data.type==='progress' && chat.thought.steps.at(-1)!==data.label){
            chat.thought.steps.push(data.label);
            if(state.trip?.id===tripId && location.hash==='#assistant')updateThoughtLine(app.querySelector('.working-thought'),chat.thought);
          }
        }
        if(done)break;
      }
      if(!result)throw Error('连接提前结束，请重试。');
      chat.thought.elapsed=(Date.now()-chat.thought.started)/1000;
      chat.messages.push({role:'assistant',text:result.reply,places:result.places,sources:result.sources,thought:chat.thought});
      if(result.enrichment_status)chat.notice=result.enrichment_status;
      if(state.trip?.id===tripId && location.hash==='#assistant')chat.visibleExternalIds=new Set((result.places??[]).filter(place=>place.external).map(place=>place.id));
    } catch (error) {
      chat.controller.abort();
      if(chat.messages.at(-1)?.role==='user')chat.messages.pop();
      if (!chat.input) chat.input=question;
      if(error.name==='AbortError')chat.notice='已停止，可修改问题后重新发送。';
      else chat.error=error.message;
    } finally {
      chat.busy=false;
      if (state.trip?.id===tripId && location.hash==='#assistant') assistantPage();
    }
  });
}
function availablePlaces() {
  const {candidates,route,schedule}=state.trip;
  return new Map([
    ...candidates,...(state.trip.events??[]),...(route?.days ?? []).flatMap(day=>day.stops),
    ...schedule.entries.map(entry=>entry.place),...thread().messages.flatMap(message=>message.places ?? []),
  ].map(place=>[place.id,place]));
}
async function saveSchedule(entries) {
  const trip=state.trip;
  const schedule=await api('/trips/'+trip.id+'/schedule','PUT',{entries,revision:trip.schedule.revision});
  if (state.trip?.id===trip.id) state.trip.schedule=schedule;
}
function locationFields(value) {
  return {lat:value.lat,lng:value.lng,coordinate_datum:'WGS84',location_source:value.location_source||value.source||'地图选点',
    ...(value.address?{address:value.address}:{}),...(value.location_url||value.url?{location_url:value.location_url||value.url}:{})};
}
async function locatePlace(place) {
  const trip=state.trip;
  const result=await openLocationPicker({place,trip,api,onConfirm:async value=>{
    const saved=await api('/trips/'+trip.id+'/places/location','POST',{place_id:place.id,lat:value.lat,lng:value.lng,address:value.address||'',source:value.source||'地图选点',...(value.url?{url:value.url}:{})});
    const refreshed=await api('/trips/'+trip.id);
    if(state.trip?.id===trip.id)state.trip=refreshed;
    const chat=conversations.get(trip.id);
    chat?.messages.forEach(message=>{message.places?.forEach(item=>{if(item.id===place.id)Object.assign(item,saved);});});
    return saved;
  }});
  if(!result||state.trip?.id!==trip.id)return;
  if(location.hash==='#assistant'){
    thread().visibleExternalIds=new Set([place.id]);state.active=place.id;assistantPage();
  }else if(location.hash==='#route')routePage();
  else render();
}
function scheduleDialog(preselected, dayIndex=state.day, existing) {
  const trip=state.trip;
  const places=availablePlaces();
  const dialog=document.createElement('dialog');
  dialog.className='schedule-dialog';
  dialog.setAttribute('aria-labelledby','schedule-title');
  const dayList=dates();
  const selectedDay=Math.min(Math.max(dayIndex,0),dayList.length-1);
  const defaultStart=existing?.start ?? 9*60;
  const defaultEnd=existing?.end ?? defaultStart+(preselected?.minutes ?? 60);
  dialog.innerHTML=`<form><h2 id="schedule-title">${existing?'编辑安排':'加入行程'}</h2>${preselected?`<p>${e(preselected.name)}</p>`:''}
    <div class="modal-fields">
    ${preselected?'':`<label class="field">选一个地点<select name="place_id"><option value="">手动添加地点或活动</option>${[...places.values()].filter(place=>place.keep!==false).map(place=>`<option value="${e(place.id)}">${e(place.name)}</option>`).join('')}</select></label>
    <div data-custom class="modal-fields custom-place"><label class="field">地点或活动名称<input class="plain-input" name="name" maxlength="120" required></label>
    <label class="field">类别<select name="category"><option>景点</option><option>餐厅</option><option>活动</option></select></label>
    <label class="field">备注<input class="plain-input" name="note" maxlength="400" placeholder="选填"></label></div>`}
    <div class="schedule-location"><div><strong>地图位置</strong><button type="button" class="quiet" data-schedule-location>设置位置</button></div><p data-location-summary></p></div>
    <label class="field">日期<select name="day">${dayList.map((date,i)=>`<option value="${i}" ${i===selectedDay?'selected':''}>第 ${i+1} 天 · ${e(date)}</option>`).join('')}</select></label>
    <div data-time-picker></div></div>
    <p class="error" role="alert"></p><div class="settings-actions"><button type="button" data-cancel class="quiet">取消</button><button class="primary" type="submit">保存安排</button></div></form>`;
  const form=dialog.querySelector('form');
  const entryId=existing?.id??crypto.randomUUID(),customId=crypto.randomUUID();
  let pickedLocation;
  const chosenPlace=()=>preselected??places.get(form.place_id?.value);
  const currentLocation=()=>pickedLocation??chosenPlace();
  function reflectLocation(){
    const place=currentLocation(),ready=Number.isFinite(place?.lat)&&Number.isFinite(place?.lng);
    form.querySelector('[data-schedule-location]').textContent=ready?'调整位置':'设置位置';
    form.querySelector('[data-location-summary]').textContent=ready?(place.address||'已选择地图位置'):'请查找或在地图标注位置，保存后将显示在地图上。';
  }
  form.querySelector('[data-schedule-location]').onclick=async()=>{
    const base=chosenPlace()??{name:form.elements.name.value.trim(),category:form.category.value};
    const result=await openLocationPicker({place:{...base,...pickedLocation},trip,api});
    if(!result||!dialog.isConnected)return;
    pickedLocation=locationFields(result);
    if(!chosenPlace()&&!form.elements.name.value.trim())form.elements.name.value=result.name||'';
    reflectLocation();
  };
  reflectLocation();
  const picker=timePicker(form.querySelector('[data-time-picker]'),defaultStart,Math.min(1440,defaultEnd),Boolean(existing));
  const days=plannedDays();
  const updateBusy=()=>picker.busy((days[Number(form.day.value)]?.entries||[]).filter(row=>row.id!==existing?.id));
  form.day.onchange=updateBusy;
  function limitEventDates(place) {
    for(const option of form.day.options){
      const day=dayList[Number(option.value)];
      option.disabled=Boolean(place?.event_start && (day<place.event_start || day>(place.event_end||place.event_start)));
    }
    if(form.day.selectedOptions[0]?.disabled)form.day.value=Array.from(form.day.options).find(o=>!o.disabled)?.value??'';
    updateBusy();
  }
  limitEventDates(preselected);
  if(form.place_id) {
    form.place_id.onchange=()=>{
      pickedLocation=undefined;reflectLocation();
      const selected=places.get(form.place_id.value);
      limitEventDates(selected);
      form.querySelector('[data-custom]').hidden=Boolean(selected);
      form.elements.name.required=!selected;
      if (selected) picker.duration(selected.minutes);
    };
  }
  form.querySelector('[data-cancel]').onclick=()=>dialog.close();
  form.onsubmit=async event=>{
    event.preventDefault();
    const button=form.querySelector('button[type=submit]');
    const error=form.querySelector('.error');
    const range=picker.range();
    if(!range){error.textContent='请先在时间轴上点选时段。';return;}
    const {start,end}=range;
    if (end<=start) { error.textContent='结束时间须晚于开始时间。'; return; }
    const place={...(chosenPlace()??{
      id:customId,name:form.elements.name.value.trim(),category:form.category.value,external:true,
      reason:form.note.value.trim(),source:'手动添加',minutes:Math.max(15,Math.min(600,end-start))
    }),...pickedLocation};
    if(!place.name) { error.textContent='请填写地点或活动名称。'; return; }
    if(!Number.isFinite(place.lat)||!Number.isFinite(place.lng)){error.textContent='请先设置地图位置，再保存安排。';form.querySelector('[data-schedule-location]').focus();return;}
    if(form.day.value===''){ error.textContent='活动日期与行程不匹配。'; return; }
    const entry={id:entryId,day:+form.day.value,start,end,place};
    const entries=[...trip.schedule.entries.filter(item=>item.id!==entry.id),entry];
    button.disabled=true; error.textContent='';
    try {
      await saveSchedule(entries);
      state.day=entry.day;
      dialog.close();
      toast(`已保存到第 ${entry.day+1} 天 · ${clock(start)}–${clock(end)}`);
      if(location.hash==='#route') routePage();
      else if(location.hash==='#assistant'){thread().visibleExternalIds??=new Set();thread().visibleExternalIds.add(place.id);assistantPage();}
    } catch (err) {
      error.textContent=err.message;
    } finally {
      button.disabled=false;
    }
  };
  dialog.addEventListener('close',()=>dialog.remove());
  document.body.append(dialog); dialog.showModal();
}
function missing() { page('<section class="empty"><h1>这里还没有行程</h1><p>新建一次旅行，或者打开已保存的记录。</p><div class="review-actions"><a class="quiet" href="#history">我的旅行</a><a class="primary" href="#home/new">新建旅行</a></div></section>'); }
function historyTape(trip, index) {
  const image = trip.image;
  const name = e(trip.destination);
  const date = e(trip.start_date);
  return `<button type="button" class="history-tape" data-history-tape data-tape-color="${index % 6}" aria-label="${name} · ${date}">
    <span class="history-tape-spine" aria-hidden="true">
      <img class="history-spine-photo" src="${image}" alt="" draggable="false">
      <span class="history-spine-title">${name}</span>
      <span class="history-spine-year">${date.slice(0,4)}</span>
      <span class="history-spine-format">VHS</span>
    </span>
    <span class="history-tape-cover" aria-hidden="true">
      <span class="history-cover-label">TRAVELAI</span>
      <span class="history-cover-title">${name}</span>
      <img class="history-cover-image" src="${image}" alt="" draggable="false">
      <span class="history-cover-meta"><span>${date}</span><span>${trip.days} 天</span></span>
    </span>
  </button>`;
}
function changeHistoryCaption(line, content, direction) {
  const previous = line.firstElementChild;
  const next = document.createElement('span');
  next.textContent = content;
  line.replaceChildren(next);
  if (!previous?.textContent || !direction || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  previous.getAnimations().forEach(animation => animation.cancel());
  previous.setAttribute('aria-hidden','true');
  previous.style.cssText = 'position:absolute;inset:0;pointer-events:none';
  line.append(previous);
  const timing = {duration:490, easing:'cubic-bezier(.2,.8,.2,1)', fill:'both'};
  next.animate([{transform:`translateY(${direction * 105}%)`}, {transform:'translateY(0)'}], timing);
  previous.animate([{transform:'translateY(0)'}, {transform:`translateY(${-direction * 105}%)`}], timing)
    .finished.then(() => previous.remove(), () => previous.remove());
}
function mountSavedTrips(root, trips, id) {
  const filters = root.querySelector('.history-filters');
  const indicator = filters.querySelector('.history-filter-indicator');
  const slot = root.querySelector('[data-history-content]');
  const pendingFavorites = new Set();
  let filter = 'all';
  let currentTrip;
  let stopShelf;
  let stopDetail;

  function positionFilterIndicator() {
    const selected = filters.querySelector('[aria-pressed="true"]');
    indicator.style.transform = `translate(${selected.offsetLeft}px,${selected.offsetTop}px)`;
    indicator.style.width = selected.offsetWidth+'px';
    indicator.style.height = selected.offsetHeight+'px';
  }
  const filterWidth = new ResizeObserver(positionFilterIndicator);
  filterWidth.observe(filters);
  positionFilterIndicator();
  filters.dataset.ready = '';

  function syncFavorite(button, trip) {
    button.textContent = trip.favorite ? '取消收藏' : '收藏';
    button.setAttribute('aria-pressed', String(trip.favorite));
    button.disabled = pendingFavorites.has(trip.id);
  }
  function paintShelf() {
    stopShelf?.();
    stopShelf = undefined;
    const visible = trips.filter(trip => filter === 'all' ||
      (filter === 'favorites' ? trip.favorite : trip.start_date.startsWith(filter)));
    if (!visible.length) {
      currentTrip = undefined;
      slot.innerHTML = '<p class="history-state">还没有收藏的旅行</p>';
      return;
    }
    slot.innerHTML = `<section class="history-shelf" aria-label="旅行影带架">
      <div class="history-viewport"><div class="history-stage">${visible.map(historyTape).join('')}</div>
        <button type="button" class="history-play" data-history-open aria-label="查看选中的旅行"><span aria-hidden="true">▶</span></button>
      </div>
      <div class="history-caption">
        <button type="button" class="history-arrow history-prev" data-history-prev aria-label="上一段旅行">←</button>
        <div class="history-caption-copy" aria-live="polite" aria-atomic="true">
          <h2 class="history-caption-title"><span></span></h2>
          <p class="history-caption-meta"><span></span></p>
        </div>
        <button type="button" class="history-arrow history-next" data-history-next aria-label="下一段旅行">→</button>
        <div class="history-caption-actions">
          <button type="button" class="history-open" data-history-open>查看行程 <span aria-hidden="true">↗</span></button>
          <button type="button" class="quiet" data-history-favorite>收藏</button>
          <button type="button" class="quiet" data-history-versions>修改记录</button>
        </div>
      </div>
    </section>`;
    const shelf = slot.querySelector('.history-shelf');
    const title = shelf.querySelector('.history-caption-title');
    const meta = shelf.querySelector('.history-caption-meta');
    const favorite = shelf.querySelector('[data-history-favorite]');
    const versionButton = shelf.querySelector('[data-history-versions]');
    const initialIndex = Math.max(0, visible.findIndex(trip => trip.id === lastHistoryTripId));
    stopShelf = mountHistoryShelf(shelf, {
      initialIndex,
      onSelect(index, direction) {
        currentTrip = visible[index];
        lastHistoryTripId = currentTrip.id;
        changeHistoryCaption(title, currentTrip.destination, direction);
        changeHistoryCaption(meta, `${currentTrip.start_date} · ${currentTrip.days} 天 · ${currentTrip.version_count} 个版本`, direction);
        syncFavorite(favorite, currentTrip);
        versionButton.hidden = !currentTrip.version_count;
      },
      onOpen(index, source) {
        const trip = visible[index];
        stopDetail?.();
        stopDetail = openHistoryDetail({
          trip, image: trip.image, source,
          openTrip: async signal => {
            const fullTrip = await api('/trips/'+encodeURIComponent(trip.id));
            if (signal?.aborted || id!==renderId) return;
            openTrip(fullTrip);
            go('route');
          },
        });
      },
    });
  }
  filters.addEventListener('click', event => {
    const button = event.target.closest('[data-history-filter]');
    if (!button || button.dataset.historyFilter === filter) return;
    filter = button.dataset.historyFilter;
    filters.querySelectorAll('button').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    positionFilterIndicator();
    paintShelf();
  });
  slot.addEventListener('click', async event => {
    const button = event.target.closest('[data-history-favorite], [data-history-versions]');
    const trip = currentTrip;
    if (!button || !trip) return;
    if ('historyVersions' in button.dataset) {
      button.disabled = true;
      try { await versions(encodeURIComponent(trip.id), id); }
      catch (error) { toast(error.message); }
      finally { button.disabled = false; }
      return;
    }
    if (pendingFavorites.has(trip.id)) return;
    pendingFavorites.add(trip.id);
    syncFavorite(button, trip);
    try {
      const updated = await api('/trips/'+encodeURIComponent(trip.id)+'/favorite','POST');
      trip.favorite = updated.favorite;
      if (state.trip?.id===updated.id) state.trip = updated;
      toast(trip.favorite?'已收藏旅行':'已取消收藏');
      if (root.isConnected && filter === 'favorites' && !trip.favorite) {
        paintShelf();
        filters.querySelector('[aria-pressed="true"]')?.focus();
      }
    } catch (error) { toast(error.message); }
    finally {
      pendingFavorites.delete(trip.id);
      const favorite = slot.querySelector('[data-history-favorite]');
      if (favorite && currentTrip) syncFavorite(favorite, currentTrip);
    }
  });
  paintShelf();
  return () => {
    filterWidth.disconnect();
    stopShelf?.();
    stopDetail?.();
  };
}
async function historyPage(id) {
  const showHistory = content => page(`<section class="history-view history-shell" aria-labelledby="history-title">
    <div class="history-heading"><h1 id="history-title">我的旅行</h1>
      <a class="primary history-new" href="#home/new">＋ 新建旅行</a></div>
    ${content}
  </section>`);
  showHistory('<p class="history-state loading" role="status">正在加载旅行记录…</p>');
  try {
    const trips = await api('/trips');
    if (id!==renderId) return;
    if (!trips.length) {
      showHistory('<section class="history-state empty"><h2>还没有保存的旅行</h2><p>添加安排后即可保存旅行。</p></section>');
      return;
    }
    for (const trip of trips) {
      const cover = historyCovers.find(([city]) => trip.destination.includes(city))?.[1];
      trip.image = '/static/assets/'+(cover || 'regional-map.webp');
    }
    const years = [...new Set(trips.map(trip => trip.start_date.slice(0,4)))].sort().reverse();
    showHistory(`<nav class="history-filters" aria-label="筛选旅行">
      <span class="history-filter-indicator" aria-hidden="true"></span>
      <button type="button" data-history-filter="all" aria-pressed="true">全部</button>
      ${years.map(year => `<button type="button" data-history-filter="${e(year)}" aria-pressed="false">${e(year)} 年</button>`).join('')}
      <button type="button" data-history-filter="favorites" aria-pressed="false">已收藏</button>
    </nav><div data-history-content></div>`);
    disposePageMotion = mountSavedTrips(app.querySelector('.history-view'), trips, id);
  } catch(error) {
    if (id===renderId) showHistory(`<div class="history-state empty"><p class="error" role="alert">${e(error.message)}</p><button type="button" class="quiet" data-retry>重试</button></div>`);
  }
}
async function versions(id, viewId = renderId) {
  const entries=await api('/trips/'+id+'/versions');
  if (viewId!==renderId) return;
  const dialog=document.createElement('dialog');
  dialog.innerHTML=`<h2>修改记录</h2><ol class="versions">${entries.map(v=>`<li><strong>版本 ${v.number}</strong> · ${e(new Date(v.created_at).toLocaleString())}<br>${e(v.summary)}<br><button class="textbtn" data-version="${v.number}">查看行程</button></li>`).join('')}</ol><button class="quiet" data-close>关闭</button>`;
  dialog.querySelector('[data-close]').onclick=()=>dialog.close();
  dialog.addEventListener('close',()=>dialog.remove());
  dialog.querySelectorAll('[data-version]').forEach(btn=>btn.onclick=async()=>{
    btn.disabled=true;
    try {
      const version=await api('/trips/'+id+'/versions/'+btn.dataset.version);
      const detail=document.createElement('dialog');
      detail.innerHTML=`<h2>版本 ${version.number} · ${e(version.request.destination)}</h2><p class="muted">${e(version.review.feedback || '无补充要求')}</p><ol class="versions">${version.route.days.map(day=>`<li><strong>${e(day.date)}</strong> · ${day.stops.map(x=>e(x.name)+'（'+x.minutes+' 分钟）').join('、') || '自由活动'}</li>`).join('')}</ol><button class="quiet">关闭</button>`;
      document.body.append(detail);
      detail.querySelector('button').onclick=()=>detail.close();
      detail.addEventListener('close',()=>detail.remove());
      detail.showModal();
    } catch(error) { toast(error.message); } finally { btn.disabled=false; }
  });
  document.body.append(dialog); dialog.showModal();
}
async function showAISettings(trigger,initialView='model') {
  return openAISettings(trigger,initialView,{api,toast});
}

function refreshSources() {
  const trip = state.trip;
  const entry=recommendationState(trip);
  if(entry.refreshPromise)return entry.refreshPromise;
  entry.revision++;entry.busy=true;entry.tone='';entry.message='更新期间可继续浏览当前推荐。';
  syncRecommendationControl(trip);
  const pending=api('/trips/'+trip.id+'/sources/refresh','POST').then(data=>{
    if(!Array.isArray(data?.candidates) || !Array.isArray(data.events_snapshot?.items))throw Error('推荐数据暂不可用，请重试。');
    trip.candidates=data.candidates;trip.analysis=data.analysis;
    if(state.trip?.id===trip.id){state.trip.candidates=data.candidates;state.trip.analysis=data.analysis;}
    rememberEvents(trip,data.events_snapshot);
    const snapshot=data.events_snapshot;
    entry.tone=data.refresh_failed || snapshot.refresh_failed?'error':'success';
    const placesMessage=data.refresh_failed?'地点和餐厅未能更新，已保留原推荐':'地点和餐厅已更新';
    entry.message=entry.tone==='error'?placesMessage+'；'+(eventsRefreshNote(snapshot) || '娱乐项目已更新。'):`已更新 ${data.candidates.length} 个地点和餐厅 · ${snapshot.items.length} 项娱乐。`;
    if(state.trip?.id===trip.id && location.hash==='#recommend')render();
    return data;
  }).catch(error=>{
    entry.tone='error';entry.message='刷新失败，已保留当前推荐。';
    if(!entry.snapshot)entry.eventsError=error.message;
    throw error;
  }).finally(()=>{
    entry.busy=false;
    if(entry.refreshPromise===pending)entry.refreshPromise=null;
    syncRecommendationControl(trip);paintEvents(trip);
  });
  entry.refreshPromise=pending;
  return pending;
}
function render() {
  if (location.hash==='#review') history.replaceState(null,'','#route');
  const view=location.hash.slice(1)||'home';
  const id=++renderId;
  document.querySelectorAll('[data-nav]').forEach(el=>{
    if (el.dataset.nav===(['history','footprints'].includes(view)?view:'home')) el.setAttribute('aria-current','page');
    else el.removeAttribute('aria-current');
  });
  if (['recommend','route','budget','assistant'].includes(view) && !state.trip&&!state.busy&&!state.error) {
    const tripId=sessionStorage.getItem(tripStorageKey);
    if (tripId) {
      page('<section class="loading" role="status">正在打开行程…</section>');
      api('/trips/'+encodeURIComponent(tripId)).then(trip=>{
        if(id===renderId){openTrip(trip);render();}
      }).catch(()=>{
        if(id===renderId){sessionStorage.removeItem(tripStorageKey);missing();}
      });
      return;
    }
  }
  if (view==='history') historyPage(id);
  else if (view==='recommend') explorePage();
  else if (view==='route') routePage();
  else if (view==='budget') budgetPage();
  else if (view==='assistant') assistantPage();
  else home({create:view==='home/new'});
}
app.addEventListener('click',async event=>{
  const btn=event.target.closest('button');
  if (!btn) return;
  const d=btn.dataset;
  try {
    if ('exportTrip' in d) {disposeTripExport?.();disposeTripExport=openTripExport(state.trip,plannedDays());}
    else if (d.locatePlace) {
      const place=availablePlaces().get(d.locatePlace);
      if(place)await locatePlace(place);
    }
    else if (d.enrichPlace) {
      const tripId=state.trip.id, chat=thread();
      const place=chat.messages.flatMap(message=>message.places??[]).find(item=>item.id===d.enrichPlace);
      if(!place || chat.busy)return;
      btn.disabled=true;btn.textContent='补充中…';
      try {
        const result=await api('/trips/'+tripId+'/places/enrich','POST',{places:[place]});
        const enriched=result.places?.[0];
        if(!enriched)throw Error('暂无可用的补充资料。');
        chat.messages.forEach(message=>{if(message.places)message.places=message.places.map(item=>item.id===place.id?enriched:item);});
        chat.notice=enriched.enrichment_message || '补充资料已整理，未确认的信息仍待核实。';
        if(state.trip?.id===tripId && location.hash==='#assistant'){chat.visibleExternalIds=new Set([place.id]);assistantPage();}
      } catch(error){toast(error.message);}
      finally {if(btn.isConnected){btn.disabled=false;btn.textContent='联网补充';}}
    }
    else if ('recommendRoute' in d) showRoutePreview();
    else if ('aiSettings' in d) await showAISettings(btn,d.aiSettings==='search'?'search':'model');
    else if (d.visitPlace) {
      const place=tripMap.data.items.find(item=>item.id===d.visitPlace);
      if(place) showVisitForm(api,place,()=>toast('已记录到首页旅行足迹'));
    }
    else if (d.refreshTrigger==='recommendations') {
      if(recommendationState(state.trip).busy)return;
      try {await refreshSources();}
      catch { /* The refresh control reports failure beside the retained list. */ }
    }
    else if (d.prompt) {
      const form=document.querySelector('#assistant-form');
      if (!thread().busy) { thread().input=d.prompt;form.dispatchEvent(new Event('prompt-draft-change'));form.requestSubmit(); }
    } else if (d.schedule || d.scheduleDay!==undefined || d.entryEdit) {
      const existing=state.trip.schedule.entries.find(entry=>entry.id===d.entryEdit);
      const place=existing?.place ?? availablePlaces().get(d.schedule);
      scheduleDialog(place,existing?.day ?? (d.scheduleDay===undefined?state.day:+d.scheduleDay),existing);
    } else if (d.entryRemove) {
      btn.disabled=true;
      try {
        await saveSchedule(state.trip.schedule.entries.filter(entry=>entry.id!==d.entryRemove));
        if(location.hash==='#route') routePage();
        toast('安排已移除');
      } finally { btn.disabled=false; }
    } else if ('dismissPlace' in d) {
      if (location.hash==='#route') tripMap.clearItinerary();
      else {
        state.active='';
        tripMap.draw(tripMap.data.items,tripMap.data.legs);
      }
    }
    else if (d.pref) {
      const selected=btn.getAttribute('aria-pressed')==='true';
      state.request.preferences=selected?state.request.preferences.filter(x=>x!==d.pref):[...state.request.preferences,d.pref];
      btn.setAttribute('aria-pressed',String(!selected));
    } else if(d.day!==undefined) {
      state.day=+d.day; state.active='';
      app.querySelectorAll('[data-day]').forEach(day=>day.setAttribute('aria-pressed',String(+day.dataset.day===state.day)));
      tripMap.clearItinerary();
      app.querySelector(`[data-timeline="${state.day}"]`).scrollIntoView({block:'start'});
    }
    else if(d.point) {
      const mapPlace=tripMap.data.items.find(place=>place.id===d.point);
      const place=mapPlace?.placeId ? {...mapPlace,id:mapPlace.placeId} : availablePlaces().get(d.point)??mapPlace;
      if(place&&(!Number.isFinite(place.lat)||!Number.isFinite(place.lng))){await locatePlace(place);return;}
      state.active=d.point;
      if(d.mapDay!==undefined){
        state.day=+d.mapDay;
        app.querySelectorAll('[data-day]').forEach(day=>day.setAttribute('aria-pressed',String(+day.dataset.day===state.day)));
        tripMap.focusItinerary(d.point);
      } else if(location.hash==='#assistant'&&place?.external){
        thread().visibleExternalIds=new Set([place.id]);assistantPage();
      } else {
        tripMap.draw(tripMap.data.items,tripMap.data.legs);
      }
      if(d.point && !btn.classList.contains('map-point')) {
        const panel=document.querySelector('.map-panel');
        if(matchMedia('(max-width:760px)').matches) panel.scrollIntoView({block:'nearest'});
      }
    } else if('save' in d) {
      btn.disabled=true;
      openTrip(await api('/trips/'+state.trip.id+'/save','POST'));
      toast('旅行已保存');
      render();
    } else if('retry' in d) render();
  } catch(error) { toast(error.message); }
  finally { if('save' in d) btn.disabled=false; }
});
window.addEventListener('hashchange',()=>{
  for(const chat of conversations.values())chat.visibleExternalIds?.clear();
  state.active='';
  window.scrollTo(0,0);
  render();
});
window.addEventListener('pagehide',()=>{for(const chat of conversations.values())chat.visibleExternalIds?.clear();});
window.addEventListener('pageshow',event=>{
  if(event.persisted&&location.hash==='#assistant'&&state.trip){state.active='';assistantPage();}
});
let resizeTimer;
window.addEventListener('resize',()=>{ if(!document.querySelector('.plot'))return; clearTimeout(resizeTimer); resizeTimer=setTimeout(render,120); });
render();
