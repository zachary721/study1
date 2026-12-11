import {e} from './ui.js';

const symbol='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 7v5h-5M4 17v-5h5"/><path d="M6.1 7a7 7 0 0 1 11.6-1L20 9M4 15l2.3 3A7 7 0 0 0 17.9 17"/></svg>';

export function refreshControl({id,label='刷新推荐',title='',busy=false,message='',tone='',updatedAt=''}={}) {
  return `<div class="refresh-control" data-refresh-control="${e(id)}" data-state="${busy?'busy':e(tone)}"><button type="button" class="refresh-control-button" data-refresh-trigger="${e(id)}" title="${e(title)}" aria-busy="${busy}" ${busy?'disabled':''}><span class="refresh-control-icon">${symbol}</span><span data-refresh-label>${busy?'更新中…':e(label)}</span></button><small class="refresh-control-status" data-refresh-status role="status" aria-live="polite" ${message?'':'hidden'}>${e(message)}</small><time class="refresh-control-time" data-refresh-time ${updatedAt?'':'hidden'}></time></div>`;
}

export function updateRefreshControl(root,{id,busy=false,message='',tone='',updatedAt=''}={}) {
  const control=[...root.querySelectorAll('[data-refresh-control]')].find(node=>node.dataset.refreshControl===id);
  if(!control)return;
  control.dataset.state=busy?'busy':tone;
  const button=control.querySelector('button');
  button.disabled=busy;
  button.setAttribute('aria-busy',String(busy));
  control.querySelector('[data-refresh-label]').textContent=busy?'更新中…':tone==='error'?'重试刷新':'刷新推荐';
  const status=control.querySelector('[data-refresh-status]');
  status.textContent=message;status.hidden=!message;
  const time=control.querySelector('[data-refresh-time]');
  const date=updatedAt?new Date(updatedAt):null;
  time.hidden=!date || !Number.isFinite(date.getTime());
  if(!time.hidden){
    time.dateTime=date.toISOString();
    time.title=date.toLocaleString('zh-CN');
    time.textContent='更新于 '+date.toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
  }
}
