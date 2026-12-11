import {icon} from './ui.js';
import {mountSearchSettings, updateSearchConfig} from './prompt-sources.js?v=location-direct-2';

const KIND_LABEL = {text:'文字模型', image:'图片模型'};

export async function openAISettings(trigger, initialView, {api, toast}) {
  trigger.disabled=true;
  let config;
  try { config=await api('/settings/ai'); }
  finally { trigger.disabled=false; }
  if(!trigger.isConnected)return;
  const dialog=document.createElement('dialog');
  dialog.className='ai-dialog ai-model-dialog';
  dialog.setAttribute('aria-labelledby','ai-settings-title');
  dialog.innerHTML=`<form>
    <header class="ai-settings-head"><div class="ai-settings-heading"><span class="ai-settings-symbol" aria-hidden="true">${icon('settings')}</span><h2 id="ai-settings-title">模型设置</h2></div><button type="button" class="ai-settings-close" data-close aria-label="关闭设置">×</button></header>
    <nav class="ai-settings-switch" aria-label="设置分类"><button type="button" data-settings-view="model">模型服务</button><button type="button" data-settings-view="search">联网搜索</button><button type="button" data-settings-view="location">地点定位</button></nav>
    <div class="ai-settings-body">
      <section data-settings-section="model" aria-label="AI 模型">
        <div data-model-overview>
          <div class="ai-section-title"><h3>你的模型 <span data-model-count></span></h3><span class="ai-model-legend">文字 / 图片识别</span></div>
          <div class="ai-model-list-shell"><div data-model-list></div><p class="ai-model-empty" hidden>添加一个模型，开始旅行对话。</p></div>
          <p class="ai-model-environment" hidden></p>
          <div class="ai-model-overview-foot"><p class="ai-model-routing">文字与图片分别使用各自的默认模型。</p><button type="button" class="ai-model-reset" data-reset-models hidden>恢复环境配置</button></div>
          <div class="ai-model-confirm" role="alertdialog" aria-labelledby="ai-model-reset-title" data-reset-confirm hidden><p id="ai-model-reset-title">恢复环境配置会移除本地模型、搜索和定位设置。</p><div><button type="button" class="quiet" data-keep-settings>保留设置</button><button type="button" class="ai-model-delete" data-confirm-reset>恢复配置</button></div></div>
          <button type="button" class="ai-model-add" data-add-model><span aria-hidden="true">＋</span>添加模型</button>
        </div>
        <div data-model-editor hidden>
          <button type="button" class="ai-model-back" data-back>← 所有模型</button>
          <div class="ai-model-editor-heading"><h3 data-editor-title>添加模型</h3><span class="config-status" data-model-ready></span></div>
          <fieldset class="ai-model-types"><legend class="prompt-sr-only">模型类型</legend><label><input type="radio" name="kind" value="text" checked><span><b aria-hidden="true">Aa</b>文字模型</span></label><label><input type="radio" name="kind" value="image"><span><b aria-hidden="true">◫</b>图片模型</span></label></fieldset>
          <div class="modal-fields">
            <label class="field">显示名称<input class="plain-input" name="name" maxlength="80" placeholder="例如 我的旅行助手" required></label>
            <label class="field">模型名称<input class="plain-input" name="model" maxlength="120" placeholder="服务商提供的模型 ID" spellcheck="false" required></label>
            <label class="field">基础地址<input class="plain-input" type="url" name="base_url" maxlength="400" placeholder="https://api.example.com/v1" spellcheck="false" required></label>
            <label class="field">API 密钥<input class="plain-input" type="password" name="api_key" maxlength="2048" autocomplete="new-password" spellcheck="false" placeholder="输入 API 密钥"></label>
          </div>
          <p class="ai-model-kind-hint"></p>
          <div class="ai-model-manage"><button type="button" class="ai-model-default" data-activate>设为默认文字模型</button><button type="button" class="ai-model-delete" data-remove>删除模型</button></div>
          <div class="ai-model-confirm" role="alertdialog" aria-labelledby="ai-model-remove-title" data-remove-confirm hidden><p id="ai-model-remove-title"></p><div><button type="button" class="quiet" data-keep>保留</button><button type="button" class="ai-model-delete" data-confirm-remove>删除模型</button></div></div>
        </div>
      </section>
      <section class="ai-search-section" data-settings-section="search" aria-labelledby="ai-search-title"><div class="ai-section-title"><h3 id="ai-search-title">搜索公开网页</h3><span class="config-status" data-search-status></span></div>
        <fieldset class="search-providers"><legend class="prompt-sr-only">搜索服务</legend><label><input type="radio" name="search_provider" value="deepseek" ${config.search_provider==='deepseek'?'checked':''}><span>DeepSeek Search API<small data-provider-state="deepseek"></small></span></label><label><input type="radio" name="search_provider" value="serper" ${config.search_provider!=='deepseek'?'checked':''}><span>Serper<small data-provider-state="serper"></small></span></label></fieldset>
        <label class="field" data-search-provider="deepseek"><span>DeepSeek Search API 密钥 <small class="field-optional">选填</small></span><input class="plain-input" name="deepseek_search_api_key" type="password" autocomplete="new-password" spellcheck="false" placeholder="输入 DeepSeek Search API 密钥" maxlength="2048"></label>
        <label class="field" data-search-provider="serper"><span>Serper API 密钥 <small class="field-optional">选填</small></span><input class="plain-input" name="search_api_key" type="password" autocomplete="new-password" spellcheck="false" placeholder="输入 Serper API 密钥" maxlength="2048"></label>
      </section>
      <section class="ai-location-section" data-settings-section="location" aria-labelledby="ai-location-title"><div class="ai-section-title"><h3 id="ai-location-title">高德 Web 服务</h3><span class="config-status" data-location-status></span></div>
        <label class="field ai-map-key"><span>Web 服务 Key <small class="field-optional">选填</small></span><input class="plain-input" name="amap_web_key" type="password" autocomplete="new-password" spellcheck="false" maxlength="2048" placeholder="输入高德 Web 服务 Key"></label>
      </section>
      <p class="error" role="alert"></p>
    </div>
    <div class="settings-actions"><button type="button" class="quiet" data-editor-cancel>取消</button><button type="submit" class="primary">保存模型</button></div>
  </form>`;
  const form=dialog.querySelector('form');
  const q=selector=>form.querySelector(selector);
  const error=q('.error'), overview=q('[data-model-overview]'), editor=q('[data-model-editor]');
  const footer=q('.settings-actions'), submit=q('[type="submit"]');
  let editing=null, editingId=null, busy=false, listMount, listModule, disposed=false, search;
  const editorInputs=()=>[...editor.querySelectorAll('input')];
  const models=()=>Array.isArray(config.models)?config.models:[];
  const activeId=kind=>kind==='image'?config.active_image_model_id:config.active_text_model_id;
  function editorState() {
    const view=search.getView(),isModel=view==='model';
    overview.hidden=Boolean(editing);
    editor.hidden=!editing;
    editorInputs().forEach(input=>input.disabled=!isModel || !editing || busy);
    footer.hidden=isModel && !editing;
    submit.textContent=isModel?'保存模型':view==='location'?'保存定位设置':'保存搜索设置';
    q('[data-editor-cancel]').textContent=isModel?'取消':'关闭';
    q('[data-model-editor]').dataset.kind=form.elements.kind.value;
    if(editing) {
      const kind=form.elements.kind.value;
      const active=editingId && activeId(kind)===editingId && editing.kind===kind;
      q('.ai-model-kind-hint').textContent=kind==='image'?'用于理解上传的图片；请使用支持图片输入与工具调用的模型。':'用于旅行对话、推荐和路线规划。';
      q('[data-activate]').hidden=!editingId;
      q('[data-activate]').disabled=busy || Boolean(active) || editing.kind!==kind;
      q('[data-activate]').textContent=active?`默认${KIND_LABEL[kind]}`:editing.kind!==kind?'保存类型后可设为默认':`设为默认${KIND_LABEL[kind]}`;
      q('[data-remove]').hidden=!editingId;
      q('.ai-model-manage').hidden=!editingId;
    }
  }
  function back({focus=true}={}) {
    editing=null;editingId=null;
    editorInputs().forEach(input=>{if(input.type==='password')input.value='';});
    q('[data-confirm-remove]').disabled=false;
    q('[data-remove-confirm]').hidden=true;
    q('[data-reset-confirm]').hidden=true;
    error.textContent='';editorState();
    if(focus)q('[data-add-model]').focus();
  }
  function edit(item=null) {
    editing=item?{...item}:{};editingId=item?.id??null;
    form.elements.name.value=item?.name??'';
    form.elements.model.value=item?.model??'';
    form.elements.base_url.value=item?.base_url??'https://api.openai.com/v1';
    form.elements.kind.value=item?.kind==='image'?'image':'text';
    form.elements.api_key.value='';
    form.elements.api_key.placeholder=item?.has_key?'已保存，同地址留空保留':'输入 API 密钥';
    q('[data-editor-title]').textContent=item?'编辑模型':'添加模型';
    q('[data-model-ready]').textContent=item?.has_key?'已配置':'待配置';
    q('[data-model-ready]').dataset.ready=String(Boolean(item?.has_key));
    q('[data-remove-confirm]').hidden=true;error.textContent='';editorState();
    form.elements.name.focus();
  }
  async function renderModels() {
    q('[data-model-count]').textContent=`${models().length} 个`;
    q('[data-reset-models]').hidden=config.source!=='local' && !models().length;
    const host=q('[data-model-list]');
    q('.ai-model-empty').hidden=models().length>0;
    const environment=q('.ai-model-environment');
    environment.hidden=!(config.source==='environment' && config.has_key && config.model);
    environment.textContent=environment.hidden?'':`环境默认 · 文字模型 · ${config.model}`;
    host.hidden=!models().length;
    if(!models().length && !listMount)return;
    try {
      listModule??=import('./dist/animated-list.js?v=models-1');
      const {mountAnimatedList}=await listModule;
      if(disposed)return;
      const items=models().map(item=>({...item,title:item.name || item.model,
        description:`${item.model} · ${new URL(item.base_url).host}`,
        meta:`${KIND_LABEL[item.kind]??KIND_LABEL.text}${activeId(item.kind)===item.id?' · 默认':''}`}));
      const props={items,onItemSelect:item=>{if(!busy)edit(item);},animation:'fade',theme:'light',width:10000,
        stagger:.04,frame:false,displayScrollbar:false,ariaLabel:'已保存的 AI 模型',className:'ai-model-list'};
      if(listMount)listMount.update(props);
      else listMount=mountAnimatedList(host,props);
    } catch {if(!disposed)error.textContent='模型列表加载失败，请刷新页面重试。';}
  }
  async function mutate(path, method, body, message) {
    if(busy)return;
    busy=true;error.textContent='';
    form.setAttribute('aria-busy','true');
    [...form.querySelectorAll('button')].forEach(button=>button.disabled=true);
    editorState();
    try {
      const saved=await api(path,method,body);
      if(disposed)return;
      config=saved || await api('/settings/ai');
      if(path==='/settings/ai' && method==='DELETE') {
        form.elements.search_provider.value=config.search_provider==='deepseek'?'deepseek':'serper';
        form.elements.search_api_key.value='';
        form.elements.deepseek_search_api_key.value='';
        form.elements.amap_web_key.value='';
      }
      updateSearchConfig(config);
      search.update(config);
      if(search.getView()!=='model'){dialog.close();toast(message);return;}
      back({focus:false});
      await renderModels();toast(message);
    } catch(err) {if(!disposed)error.textContent=err.message;}
    finally {
      busy=false;
      if(!disposed){form.removeAttribute('aria-busy');[...form.querySelectorAll('button')].forEach(button=>button.disabled=false);editorState();if(!editing && search.getView()==='model')q('[data-add-model]').focus();}
    }
  }
  search=mountSearchSettings(form,config,initialView);
  form.querySelectorAll('[data-settings-view]').forEach(button=>button.addEventListener('click',()=>{error.textContent='';editorState();}));
  q('[data-add-model]').onclick=()=>edit();
  q('[data-reset-models]').onclick=()=>{q('[data-reset-confirm]').hidden=false;q('[data-keep-settings]').focus();};
  q('[data-keep-settings]').onclick=()=>{q('[data-reset-confirm]').hidden=true;q('[data-reset-models]').focus();};
  q('[data-confirm-reset]').onclick=()=>mutate('/settings/ai','DELETE',undefined,'已恢复环境配置');
  q('[data-back]').onclick=()=>back();
  q('[data-close]').onclick=()=>dialog.close();
  q('[data-editor-cancel]').onclick=()=>search.getView()==='model'?back():dialog.close();
  editor.querySelectorAll('[name="kind"]').forEach(input=>input.addEventListener('change',editorState));
  q('[data-activate]').onclick=()=>mutate(`/settings/ai/models/${encodeURIComponent(editingId)}/activate`,'PUT',undefined,'默认模型已更新');
  q('[data-remove]').onclick=()=>{
    q('[data-remove-confirm]').hidden=false;
    q('#ai-model-remove-title').textContent=`删除「${editing.name || editing.model}」？`;
    q('[data-keep]').focus();
  };
  q('[data-keep]').onclick=()=>{q('[data-remove-confirm]').hidden=true;q('[data-remove]').focus();};
  q('[data-confirm-remove]').onclick=()=>mutate(`/settings/ai/models/${encodeURIComponent(editingId)}`,'DELETE',undefined,'模型已删除');
  form.onsubmit=event=>{
    event.preventDefault();
    const values=Object.fromEntries(new FormData(form));
    if(search.getView()==='search') {
      const {search_provider,search_api_key,deepseek_search_api_key}=values;
      mutate('/settings/ai','PUT',{search_provider,search_api_key,deepseek_search_api_key},'搜索设置已保存');
    } else if(search.getView()==='location') {
      mutate('/settings/ai','PUT',{amap_web_key:values.amap_web_key},'定位设置已保存');
    } else if(editing) {
      const {name,kind,model,base_url,api_key}=values;
      mutate(editingId?`/settings/ai/models/${encodeURIComponent(editingId)}`:'/settings/ai/models',editingId?'PUT':'POST',
        {name,kind,model,base_url,api_key},editingId?'模型已保存':'模型已添加');
    }
  };
  dialog.addEventListener('cancel',event=>{if(busy)event.preventDefault();});
  dialog.addEventListener('close',()=>{disposed=true;listMount?.unmount();form.reset();dialog.remove();if(trigger.isConnected)trigger.focus({preventScroll:true});},{once:true});
  document.body.append(dialog);dialog.showModal();editorState();renderModels();
}
