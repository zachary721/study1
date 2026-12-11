import {e, icon} from './ui.js';
import {mountTravelPromptBar} from './dist/prompt-bar.js?v=paper-blue-1';

// Some tool-call responses double-escape line breaks. Decode those prose blocks
// while preserving literal escapes inside code and URLs.
export function normalizeMarkdown(text) {
  const source=String(text??'').replace(/\r\n?/g,'\n');
  if(!/\\n(?:\\n)*\s*(?:[-*+]\s+|#{1,6}\s+|\d+[.)、]\s*)/.test(source))return source;
  return source.split(/(```[\s\S]*?```|`[^`\n]*`|https?:\/\/[^\s<>\\)]+)/g).map((part,index)=>
    index%2 ? part : part.replace(/\\r\\n|\\n/g,'\n')
  ).join('');
}

export function markdownBlocks(text, inline) {
  const source=normalizeMarkdown(text);
  if(!window.marked || !window.DOMPurify)return '<p>'+e(source).replace(/\n/g,'<br>')+'</p>';
  const fragment=window.DOMPurify.sanitize(window.marked.parse(source,{gfm:true,breaks:true}),{
    RETURN_DOM_FRAGMENT:true,
    ALLOWED_TAGS:['p','br','strong','em','del','h1','h2','h3','h4','h5','h6','ul','ol','li','blockquote','pre','code','hr','a','table','thead','tbody','tr','th','td'],
    ALLOWED_ATTR:['href','title','start','align']
  });
  const walker=document.createTreeWalker(fragment,NodeFilter.SHOW_TEXT);
  const nodes=[];
  while(walker.nextNode()){
    const node=walker.currentNode;
    if(!node.parentElement?.closest('a,code,pre'))nodes.push(node);
  }
  for(const node of nodes){
    const template=document.createElement('template');
    template.innerHTML=inline(node.data);
    node.replaceWith(template.content);
  }
  fragment.querySelectorAll('a[href]').forEach(link=>{
    link.target='_blank';
    link.rel='noopener noreferrer';
  });
  fragment.querySelectorAll('table').forEach(table=>{
    const wrapper=document.createElement('div');
    wrapper.className='markdown-table';
    table.replaceWith(wrapper);
    wrapper.append(table);
  });
  const wrapper=document.createElement('div');
  wrapper.append(fragment);
  return wrapper.innerHTML;
}

export function thoughtLine(thought, working=false) {
  const seconds = working ? (Date.now()-thought.started)/1000 : thought.elapsed;
  return `<details class="thought-line" ${working?'open data-working':''}>
    <summary><span class="thought-glyph" aria-hidden="true">${icon('spark')}</span>
    <span class="thought-label">${working?'正在整理旅行建议':'已整理建议'}</span>
    <time>${Number(seconds||0).toFixed(1)} 秒</time><span class="thought-chevron" aria-hidden="true">⌄</span></summary>
    <ol>${thought.steps.map((step,i)=>`<li ${working&&i===thought.steps.length-1?'data-current':''}><span aria-hidden="true">${working&&i===thought.steps.length-1?'•':'✓'}</span>${e(step)}</li>`).join('')}</ol></details>`;
}

export function updateThoughtLine(root, thought) {
  if (!root) return;
  const open = root.querySelector('details')?.open ?? true;
  root.innerHTML=thoughtLine(thought,true);
  root.querySelector('details').open=open;
}

export function mountPromptBar(form, chat) {
  const dispose=mountTravelPromptBar(form,chat);
  const timer=chat.busy?setInterval(()=>{
    const time=document.querySelector('.working-thought time');
    if(time)time.textContent=((Date.now()-chat.thought.started)/1000).toFixed(1)+' 秒';
  },100):null;
  return ()=>{dispose();clearInterval(timer);};
}
