import {e} from './ui.js';

const CRAWLERS=['auto','crawl4ai','scrapling'];
const CRAWLER_NAMES={auto:'自动',crawl4ai:'Crawl4AI',scrapling:'Scrapling'};
const CONFIG_EVENT='travelai:search-config';
let publicConfig;
let pendingConfig;
let configRevision=0;
let readerSessions;
let pendingSessions;
let readerRevision=0;

export function updateSearchConfig(config) {
  if(!config || typeof config!=='object')return;
  // Keep only public capability flags in the input bar's shared state.
  publicConfig={
    search_provider:config.search_provider==='deepseek'?'deepseek':'serper',
    has_serper_key:Boolean(config.has_serper_key??config.has_search_key),
    has_deepseek_search_key:Boolean(config.has_deepseek_search_key),
    search_key_source:config.search_key_source,
    deepseek_search_key_source:config.deepseek_search_key_source,
    can_reuse_deepseek_model_key:Boolean(config.can_reuse_deepseek_model_key)
  };
  configRevision++;
  window.dispatchEvent(new Event(CONFIG_EVENT));
  return publicConfig;
}

function searchState(config,provider=config?.search_provider) {
  provider=provider==='deepseek'?'deepseek':'serper';
  const source=provider==='deepseek'?(config?.deepseek_search_key_source || (config?.search_provider==='deepseek'?config?.search_key_source:'')):'';
  const reused=provider==='deepseek' && (source==='model' || (!config?.has_deepseek_search_key && config?.can_reuse_deepseek_model_key));
  return {provider,name:provider==='deepseek'?'DeepSeek':'Serper',known:Boolean(config),reused,
    ready:provider==='deepseek'?Boolean(config?.has_deepseek_search_key || reused):Boolean(config?.has_serper_key??config?.has_search_key)};
}

export async function readSearchConfig() {
  if(publicConfig)return publicConfig;
  if(!pendingConfig){
    const revision=configRevision;
    pendingConfig=(async()=>{
      const response=await fetch('/api/settings/ai');
      if(!response.ok)throw Error('搜索设置暂时不可用');
      const config=await response.json();
      return revision===configRevision?updateSearchConfig(config):publicConfig;
    })().finally(()=>{pendingConfig=undefined;});
  }
  return pendingConfig;
}

function completeUrl(match) {
  const {hostname}=new URL(match.url);
  return hostname==='localhost' || hostname.includes(':') || /\.[a-z\d-]{2,}$/i.test(hostname);
}

function socialLinks(urls) {
  const links=new Map();
  for(const {url} of urls){
    const host=new URL(url).hostname.toLowerCase();
    if(/(^|\.)(xiaohongshu\.com|xhslink\.com)$/.test(host) && !links.has('xiaohongshu'))links.set('xiaohongshu',{key:'xiaohongshu',name:'小红书',url});
    if(/(^|\.)(dianping\.com|dpurl\.cn)$/.test(host) && !links.has('dianping'))links.set('dianping',{key:'dianping',name:'大众点评',url});
  }
  return [...links.values()];
}

async function loadReaderSessions(refresh=false) {
  if(readerSessions && !refresh)return readerSessions;
  if(!pendingSessions){
    const revision=readerRevision;
    pendingSessions=(async()=>{
      const response=await fetch('/api/readers/sessions');
      if(!response.ok)throw Error('暂时无法读取独立会话状态');
      const result=await response.json();
      if(revision===readerRevision)readerSessions=result;
      return readerSessions;
    })().finally(()=>{pendingSessions=undefined;});
  }
  return pendingSessions;
}

export function mountReaderSessions(form,signal) {
  const slot=form.querySelector('[data-browser-session-slot]');
  if(!slot)return {update(){},dispose(){}};
  slot.innerHTML=`<div class="prompt-session-head"><span>独立登录 / 验证</span><button type="button" data-reader-refresh>刷新状态</button></div>${[['xiaohongshu','小红书'],['dianping','大众点评']].map(([key,name])=>`<div class="prompt-session-row" data-reader-platform="${key}" hidden><div><strong>${name}</strong><span data-reader-state></span></div><button type="button" data-open-reader="${key}">打开登录/验证窗口 ↗</button></div>`).join('')}<p class="prompt-session-help">将在专用 Edge 窗口中打开，请手动登录或验证。保存会话不代表已登录。</p><p class="prompt-session-notice" data-reader-notice role="status" hidden></p>`;
  const notice=slot.querySelector('[data-reader-notice]');
  const refreshButton=slot.querySelector('[data-reader-refresh]');
  const busy=new Set();
  let active=[];
  let networking=false;
  let loading=false;
  let attempted=false;
  function render() {
    if(signal.aborted)return;
    slot.hidden=!active.length;
    refreshButton.disabled=!networking || loading;
    slot.querySelectorAll('[data-reader-platform]').forEach(row=>{
      const platform=row.dataset.readerPlatform;
      row.hidden=!active.some(link=>link.key===platform);
      const status=readerSessions?.[platform];
      const text=row.querySelector('[data-reader-state]');
      text.textContent=loading && !status?'读取会话状态…':!status?'状态待确认':status.message || (status.open?'独立窗口已打开':status.saved?'已保存会话，登录状态待页面确认':'尚未保存独立会话');
      text.title=status?.updated_at?`上次保存：${new Date(status.updated_at).toLocaleString()}`:'';
      const button=row.querySelector('[data-open-reader]');
      button.disabled=!networking || busy.has(platform);
      button.textContent=busy.has(platform)?'正在打开窗口…':status?.open?'查看窗口状态':'打开登录/验证窗口 ↗';
    });
  }
  async function refresh() {
    if(!active.length || !networking || loading)return;
    loading=true;notice.hidden=true;
    render();
    try {await loadReaderSessions(true);}
    catch(error){if(!signal.aborted){notice.textContent=error.message;notice.hidden=false;}}
    finally {loading=false;render();}
  }
  slot.addEventListener('mousedown',event=>{
    if(event.button===0 && document.activeElement===form.question && event.target.closest('button'))event.preventDefault();
  },{signal});
  slot.addEventListener('click',async event=>{
    if(event.target.closest('[data-reader-refresh]')){await refresh();return;}
    const button=event.target.closest('[data-open-reader]');
    if(!button || !networking)return;
    const platform=button.dataset.openReader;
    const link=active.find(item=>item.key===platform);
    if(!link || busy.has(platform))return;
    busy.add(platform);notice.hidden=true;render();
    try {
      // Only an explicit click opens the dedicated visible browser. Preserve
      // the original sharing URL, including every query parameter.
      const response=await fetch(`/api/readers/sessions/${platform}/open`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:link.url})});
      const data=await response.json();
      if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'暂时无法打开独立窗口');
      readerSessions={...readerSessions,[platform]:data[platform]??data};
      readerRevision++;
      if(!signal.aborted){
        notice.textContent=data.message || '正在打开专用 Edge 窗口，请在窗口中手动登录或验证。';
        notice.hidden=false;
      }
    } catch(error){if(!signal.aborted){notice.textContent=error.message;notice.hidden=false;}}
    finally {busy.delete(platform);render();}
  },{signal});
  window.addEventListener('focus',()=>{if(active.length)refresh();},{signal});
  return {
    update(urls,enabled){
      const next=socialLinks(urls);
      if(next.map(link=>link.key).join()!==active.map(link=>link.key).join())notice.hidden=true;
      active=next;networking=enabled;render();
      if(active.length && networking && !readerSessions && !loading && !attempted){
        attempted=true;loading=true;render();
        loadReaderSessions().catch(error=>{
          if(!signal.aborted){notice.textContent=error.message;notice.hidden=false;}
        }).finally(()=>{loading=false;render();});
      }
    },
    dispose(){slot.replaceChildren();}
  };
}

// Keep the original offsets so highlighting never changes the editable draft.
export function promptUrls(value) {
  const text=String(value??'');
  const matches=[];
  const pattern=/(?<![\w@.])(?:https?:\/\/|www\.)[^\s<>"'`，。！？、；：「」『』【】《》“”‘’]+/giu;
  for(const match of text.matchAll(pattern)){
    let url=match[0].replace(/[.,!?;:]+$/g,'');
    for(const [opening,closing] of [['(',')'],['[',']'],['{','}']]){
      while(url.endsWith(closing) && url.split(closing).length>url.split(opening).length)url=url.slice(0,-1);
    }
    try {
      const parsed=new URL(/^www\./i.test(url)?'https://'+url:url);
      if(!parsed.hostname || !['http:','https:'].includes(parsed.protocol))continue;
    } catch {continue;}
    matches.push({url:/^www\./i.test(url)?'https://'+url:url,start:match.index,end:match.index+url.length});
  }
  return matches;
}

export function promptSearchOptions(form,chat,text=form.question?.value??chat.input??'') {
  const mode=chat.mode??'普通';
  const externalSearch=mode!=='普通';
  const fetchPages=mode==='网站抓取';
  return {
    external_search:externalSearch,
    fetch_pages:fetchPages,
    crawler:fetchPages && promptUrls(text).length && CRAWLERS.includes(chat.crawler)?chat.crawler:'auto'
  };
}

export function mountPromptSources(form,chat,signal) {
  const input=form.question;
  const editor=form.querySelector('.prompt-editor');
  const highlight=form.querySelector('[data-prompt-highlight]');
  const painted=highlight?.firstElementChild;
  const panel=form.querySelector('[data-fetch-panel]');
  const toggle=form.querySelector('[data-fetch-toggle]');
  const choices=form.querySelector('[data-fetch-choices]');
  const hint=form.querySelector('[data-fetch-hint]');
  const enable=form.querySelector('[data-enable-fetch]');
  const status=form.querySelector('[data-fetch-status]');
  const service=form.querySelector('[data-search-service]');
  const mode=form.querySelector('[data-prompt-mode]');
  const explanation=form.querySelector('[data-search-explanation]');
  const accessNote=form.querySelector('[data-access-note]');
  if(!input || !editor || !painted || !panel)return ()=>{};
  const seen=chat.urlPromptOrigins??(chat.urlPromptOrigins=new Set());
  const readers=mountReaderSessions(form,signal);
  chat.crawler=CRAWLERS.includes(chat.crawler)?chat.crawler:'auto';
  let lastAnnouncement='';
  let promptTimer;
  let composing=false;
  let configUnavailable=false;

  function syncScroll() {
    highlight.style.width=input.clientWidth+'px';
    highlight.style.height=input.clientHeight+'px';
    painted.style.transform=`translate(${-input.scrollLeft}px,${-input.scrollTop}px)`;
  }

  function refresh({offer=false,immediate=false}={}) {
    clearTimeout(promptTimer);
    const text=input.value;
    const urls=promptUrls(text);
    const complete=urls.filter(completeUrl);
    let previous=0;
    painted.innerHTML=urls.map(match=>{
      const part=e(text.slice(previous,match.start))+'<span class="prompt-url">'+e(text.slice(match.start,match.end))+'</span>';
      previous=match.end;
      return part;
    }).join('')+e(text.slice(previous))+(text.endsWith('\n')?'\n':'');
    syncScroll();
    panel.hidden=urls.length===0;
    if(!urls.length){chat.fetchPromptOpen=false;chat.crawler='auto';}
    const networking=form.external_search.checked;
    const fetching=form.fetch_pages.checked;
    form.fetch_pages.disabled=!networking;
    // Wait for a settled address, then offer once per origin. Extending a path
    // or editing a sharing token must not repeatedly reopen a dismissed hint.
    if(offer && !composing && networking && complete.some(match=>!seen.has(new URL(match.url).origin))){
      const reveal=()=>{
        if(signal.aborted || composing || !form.external_search.checked)return;
        complete.forEach(match=>seen.add(new URL(match.url).origin));
        chat.fetchPromptOpen=true;
        refresh();
      };
      if(immediate)queueMicrotask(reveal);
      else promptTimer=setTimeout(reveal,750);
    }
    const open=Boolean(chat.fetchPromptOpen && urls.length && networking);
    choices.hidden=!open;
    toggle.disabled=!networking;
    toggle.setAttribute('aria-expanded',String(open));
    toggle.querySelector('[data-fetch-label]').textContent=open?'收起方式':`读取方式 · ${CRAWLER_NAMES[chat.crawler]}`;
    hint.textContent=!networking?'联网已关闭，不读取链接':!complete.length?'网址输入完成后可选择读取方式':!fetching?`发现 ${urls.length} 个链接，尚未读取`:`将读取 ${Math.min(urls.length,3)} 个链接${urls.length>3?'（本次最多 3 个）':''}`;
    enable.hidden=fetching || !networking || !complete.length;
    enable.disabled=!networking;
    choices.querySelectorAll('[data-crawler]').forEach(button=>{
      const selected=button.dataset.crawler===chat.crawler;
      button.setAttribute('aria-checked',String(selected));
      button.tabIndex=selected?0:-1;
      button.disabled=!networking;
    });
    const search=searchState(publicConfig);
    const direct=Boolean(urls.length && fetching);
    if(service){
      service.textContent=search.known?`${search.name} · ${search.ready?(search.reused?'复用模型密钥':'已配置'):'未配置'}`:configUnavailable?'搜索配置暂不可用':'读取搜索配置…';
      service.dataset.ready=String(search.ready);
      service.dataset.required=String(networking && !urls.length);
    }
    if(mode)mode.textContent=!networking?'本次：仅用行程资料':direct?`本次：读取链接 · ${CRAWLER_NAMES[chat.crawler]}`:urls.length?'本次：链接尚未读取 · 开启网页抓取':fetching?'本次：搜索并读取网页 · 自动':'本次：联网搜索';
    if(explanation){
      explanation.textContent=!networking?'联网搜索和网页抓取均已关闭。':urls.length?(fetching?'读取指定链接不需要搜索 API 密钥。':'开启网页抓取即可读取链接，不需要搜索 API 密钥。'):search.known && !search.ready?'联网搜索尚未配置密钥，可在搜索设置中填写。':fetching?'搜索公开网页，再自动读取相关内容。':'';
      explanation.hidden=!explanation.textContent;
    }
    if(accessNote){
      const names=socialLinks(urls).map(link=>link.name);
      const automatic=networking && fetching && chat.crawler==='auto';
      accessNote.textContent=names.length?`${names.join(' / ')}：分享链接及参数原样保留。${automatic?'自动模式优先用浏览器打开列表并等待内容；':''}仅提取可访问内容。`:'';
      accessNote.hidden=!names.length;
    }
    readers.update(urls,networking);
    const announcement=urls.length?hint.textContent:'';
    if(announcement!==lastAnnouncement){
      status.textContent=announcement;
      lastAnnouncement=announcement;
    }
  }

  function selectCrawler(value) {
    if(!form.external_search.checked)return;
    chat.crawler=CRAWLERS.includes(value)?value:'auto';
    chat.fetchPages=true;
    form.fetch_pages.checked=true;
    promptUrls(input.value).filter(completeUrl).forEach(match=>seen.add(new URL(match.url).origin));
    refresh();
  }

  input.addEventListener('input',event=>refresh({offer:true,immediate:event.inputType==='insertFromPaste'}),{signal});
  input.addEventListener('scroll',syncScroll,{signal,passive:true});
  input.addEventListener('compositionstart',()=>{composing=true;clearTimeout(promptTimer);editor.dataset.composing='true';},{signal});
  input.addEventListener('compositionend',()=>{composing=false;delete editor.dataset.composing;refresh({offer:true});},{signal});
  input.addEventListener('keydown',event=>{
    if(event.altKey && event.key==='ArrowDown' && !panel.hidden && form.external_search.checked && !event.isComposing){
      event.preventDefault();
      chat.fetchPromptOpen=true;
      refresh();
      choices.querySelector('[aria-checked="true"]').focus({preventScroll:true});
    }
  },{signal});
  form.external_search.addEventListener('change',()=>{
    chat.externalSearch=form.external_search.checked;
    refresh({offer:true,immediate:true});
  },{signal});
  form.fetch_pages.addEventListener('change',()=>{
    chat.fetchPages=form.fetch_pages.checked;
    refresh({offer:true,immediate:true});
  },{signal});
  panel.addEventListener('mousedown',event=>{
    // Pointer choices leave the caret where it was. Tab and arrow keys still
    // reach every control through their normal keyboard interaction.
    if(event.button===0 && document.activeElement===input && event.target.closest('button'))event.preventDefault();
  },{signal});
  toggle.addEventListener('click',()=>{chat.fetchPromptOpen=!chat.fetchPromptOpen;refresh();},{signal});
  enable.addEventListener('click',()=>{chat.fetchPromptOpen=true;selectCrawler(chat.crawler);},{signal});
  choices.addEventListener('click',event=>{
    const button=event.target.closest('[data-crawler]');
    if(button)selectCrawler(button.dataset.crawler);
  },{signal});
  choices.addEventListener('keydown',event=>{
    const index=CRAWLERS.indexOf(event.target.dataset.crawler);
    if(index<0)return;
    let next;
    if(event.key==='ArrowRight' || event.key==='ArrowDown')next=(index+1)%CRAWLERS.length;
    if(event.key==='ArrowLeft' || event.key==='ArrowUp')next=(index+CRAWLERS.length-1)%CRAWLERS.length;
    if(event.key==='Home')next=0;
    if(event.key==='End')next=CRAWLERS.length-1;
    if(next!=null){
      event.preventDefault();
      selectCrawler(CRAWLERS[next]);
      choices.querySelector(`[data-crawler="${CRAWLERS[next]}"]`).focus({preventScroll:true});
    }
  },{signal});
  panel.addEventListener('keydown',event=>{
    if(event.key==='Escape'){
      event.preventDefault();
      chat.fetchPromptOpen=false;
      refresh();
      input.focus({preventScroll:true});
    }
  },{signal});
  // Programmatic draft shortcuts use the same input path as typing and paste.
  form.addEventListener('prompt-draft-change',()=>refresh({offer:true,immediate:true}),{signal});
  window.addEventListener(CONFIG_EVENT,()=>refresh({offer:true}),{signal});
  const observer=typeof ResizeObserver==='function'?new ResizeObserver(syncScroll):null;
  observer?.observe(input);
  refresh({offer:true});
  readSearchConfig().catch(()=>{
    if(signal.aborted)return;
    configUnavailable=true;
    refresh();
  });
  return ()=>{clearTimeout(promptTimer);observer?.disconnect();readers.dispose();};
}

export function mountSearchSettings(form,config,initialView='model') {
  updateSearchConfig(config);
  const status=form.querySelector('[data-search-status]');
  const locationStatus=form.querySelector('[data-location-status]');
  const views={model:['模型设置','保存模型设置'],search:['搜索设置','保存搜索设置'],location:['地点定位','保存定位设置']};
  let currentView=Object.hasOwn(views,initialView)?initialView:'model';
  function refresh() {
    const provider=form.elements.search_provider.value;
    const search=searchState(config,provider);
    form.querySelectorAll('[data-search-provider]').forEach(field=>{field.hidden=field.dataset.searchProvider!==provider;});
    status.dataset.ready=String(search.ready);
    status.textContent=search.ready?(search.reused?'复用模型密钥':'已配置独立密钥'):'未配置';
    const deepseek=searchState(config,'deepseek'),serper=searchState(config,'serper');
    if(form.elements.deepseek_search_api_key)form.elements.deepseek_search_api_key.placeholder=deepseek.ready?(deepseek.reused?'已保存模型密钥，留空复用':'已保存，留空保留'):'输入 DeepSeek Search API 密钥';
    if(form.elements.search_api_key)form.elements.search_api_key.placeholder=serper.ready?'已保存，留空保留':'输入 Serper API 密钥';
    if(form.elements.amap_web_key)form.elements.amap_web_key.placeholder=config.has_amap_key?'已保存，留空保留':'输入高德 Web 服务 Key';
    if(locationStatus){locationStatus.dataset.ready=String(Boolean(config.has_amap_key));locationStatus.textContent=config.has_amap_key?'已配置':'未配置';}
    form.querySelectorAll('[data-provider-state]').forEach(node=>{
      const state=searchState(config,node.dataset.providerState);
      node.textContent=state.ready?(state.reused?'复用模型密钥':'已配置'):'未配置';
      node.dataset.ready=String(state.ready);
    });
  }
  function setView(view) {
    currentView=Object.hasOwn(views,view)?view:'model';
    form.querySelectorAll('[data-settings-section]').forEach(section=>{
      const active=section.dataset.settingsSection===currentView;
      section.hidden=!active;
      section.querySelectorAll('input').forEach(input=>{input.disabled=!active;});
    });
    form.querySelectorAll('[data-settings-view]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.settingsView===currentView)));
    form.querySelector('#ai-settings-title').textContent=views[currentView][0];
    form.querySelector('[type="submit"]').textContent=views[currentView][1];
  }
  form.querySelectorAll('[name="search_provider"]').forEach(radio=>radio.addEventListener('change',refresh));
  form.querySelectorAll('[data-settings-view]').forEach(button=>button.addEventListener('click',()=>setView(button.dataset.settingsView)));
  refresh();
  setView(currentView);
  return {getView:()=>currentView,update(next){config=next;refresh();}};
}
