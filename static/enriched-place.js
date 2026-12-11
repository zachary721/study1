import {e,icon} from './ui.js';

export function placePrice(place) {
  const range=place.price_estimate_range;
  if(place.price_kind==='estimated'){
    const amount=Array.isArray(range)?`¥${range[0]}–${range[1]}`:Number.isFinite(place.cost)?`¥${place.cost}`:'';
    return amount?`${amount} / 人 · 估算`:'均价待核实';
  }
  if(!Number.isFinite(place.cost))return '';
  if(place.cost===0)return '免费';
  return place.category==='餐厅'?`参考人均 ¥${place.cost}`:`参考费用 ¥${place.cost} / 人`;
}

export function assistantPlace(place,busy=false) {
  const located=Number.isFinite(place.lat)&&Number.isFinite(place.lng);
  const price=placePrice(place);
  const status=place.enrichment_status;
  const supplemented=status && status!=='not_requested';
  const missing=[!located&&'定位',!place.description&&'介绍',!place.image&&'实体图片',!Number.isFinite(place.cost)&&!place.price_estimate_range&&'价格'].filter(Boolean);
  const message=located&&place.location_source?(missing.length?missing.join('、')+'待核实':'已补充可核实资料'):place.enrichment_message;
  return `<div class="chat-place ${place.external?'external-place':''}">
    ${place.image?`<img class="chat-place-photo" src="${e(place.image)}" alt="${e(place.name)}" loading="lazy" referrerpolicy="no-referrer">`:''}
    <div class="chat-place-copy"><button class="place-name" data-point="${e(place.id)}">${e(place.name)}</button>
    <small>${place.external?'扩展推荐 · ':''}${e(place.category)} · ${e(place.source)} · ${located?'已定位':'待定位'}</small>
    <p>${e(place.description || place.reason)}</p>
    ${place.address?`<p class="chat-place-address">${icon('pin')}${e(place.address)}</p>`:''}
    ${price?`<p class="chat-place-price" title="${e(place.price_basis||'来源价格仅供出行前参考')}">${e(price)}</p>`:''}
    ${supplemented?`<small class="chat-place-enrichment">${e(message|| (status==='complete'?'补充资料已整理':status==='partial'?'部分信息待核实':'暂无可靠补充资料'))}</small>`:''}
    <div class="chat-place-links">${place.url?`<a class="place-source" href="${e(place.url)}" target="_blank" rel="noopener noreferrer">查看原页 ↗</a>`:''}
    ${place.price_source_url?`<a class="place-source" href="${e(place.price_source_url)}" target="_blank" rel="noopener noreferrer">价格依据 ↗</a>`:''}</div>
    ${place.enrichment_sources?.length?`<details class="chat-place-sources"><summary>补充来源（${place.enrichment_sources.length}）</summary>${place.enrichment_sources.map(url=>`<a class="place-source" href="${e(url)}" target="_blank" rel="noopener noreferrer">${e(new URL(url).hostname)} ↗</a>`).join('')}</details>`:''}</div>
    <div class="chat-place-actions"><button type="button" class="quiet" data-schedule="${e(place.id)}">＋ 加入行程</button>
    <button type="button" class="textbtn" data-enrich-place="${e(place.id)}" title="联网补充此项目的位置、介绍、图片和参考价格" ${busy?'disabled':''}>联网补充</button>
    <button type="button" class="textbtn" data-locate-place="${e(place.id)}">${located?'调整位置':'设置地图位置'}</button></div></div>`;
}
