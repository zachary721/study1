import {createRoot} from 'react-dom/client';
import {flushSync} from 'react-dom';
import {Attachment01Icon, Globe02Icon, File02Icon} from '@hugeicons/core-free-icons';
import PromptBar from './components/PromptBar.jsx';
import './styles/prompt-integration.css';
import {mountReaderSessions, promptUrls, readSearchConfig} from '/static/prompt-sources.js?v=location-direct-2';

export {PromptBar};

// A small React island keeps the existing router, chat stream and dialogs.
export function mountPromptBar(host, props={}) {
  const root=createRoot(host);
  let current={...props};
  flushSync(()=>root.render(<PromptBar {...current}/>));
  return {
    update(next){current={...current,...next};flushSync(()=>root.render(<PromptBar {...current}/>));},
    setDraft(text){
      const input=host.querySelector('textarea');
      if(!input)return;
      flushSync(()=>{
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(input,text);
        input.dispatchEvent(new Event('input',{bubbles:true}));
      });
    },
    unmount(){root.unmount();}
  };
}

const MODES=['普通','联网搜索','联网补充','网站抓取'];
const CRAWLERS=[{key:'crawl4ai',name:'Crawl4AI',tag:'轻量'}, {key:'scrapling',name:'Scrapling',tag:'深度'}];
const MAX_IMAGE=3*1024*1024;
const IMAGE_TYPES=new Set(['image/png','image/jpeg','image/webp','image/gif']);

function readImage(file) {
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onerror=()=>reject(Error('图片读取失败，请重新添加。'));
    reader.onload=()=>resolve({name:file.name.slice(0,160),mime_type:file.type,data_url:reader.result});
    reader.readAsDataURL(file);
  });
}

export function mountTravelPromptBar(form,chat) {
  const controller=new AbortController(), {signal}=controller;
  const host=form.querySelector('[data-react-prompt]');
  const note=form.querySelector('[data-prompt-feedback]');
  const context=form.querySelector('[data-prompt-context]');
  const readers=mountReaderSessions(form,signal);
  const pickers=new Set();
  let serializing=false, recognition, mount, draftTimer, sendSequence=0;
  chat.mode=MODES.includes(chat.mode)?chat.mode:'普通';
  function feedback(text=''){note.textContent=text;note.hidden=!text;}
  function reflect() {
    if(signal.aborted)return;
    const urls=promptUrls(chat.input??'');
    form.dataset.mode=chat.mode;
    readers.update(urls,chat.mode!=='普通');
    context.textContent=chat.mode==='普通'?'仅使用当前行程资料':chat.mode==='网站抓取'?
      (urls.length?`将读取 ${Math.min(urls.length,3)} 个网页并补充地点信息`:'粘贴链接后可选择爬虫'):chat.mode==='联网补充'?'搜索并补充地点信息':'搜索公开网页';
  }
  function syncDraft(){
    if(signal.aborted)return;
    chat.input=host.querySelector('textarea')?.value??'';
    reflect();
  }
  function deferDraftSync(){clearTimeout(draftTimer);draftTimer=setTimeout(syncDraft,0);}
  function pickImages(){
    return new Promise(resolve=>{
      const picker=document.createElement('input');
      picker.type='file';picker.accept='image/png,image/jpeg,image/webp,image/gif';picker.multiple=true;picker.hidden=true;
      const finish=files=>{pickers.delete(cancel);picker.remove();resolve(files);};
      const cancel=()=>finish([]);
      pickers.add(cancel);
      picker.addEventListener('change',()=>finish([...picker.files]),{once:true});
      picker.addEventListener('cancel',cancel,{once:true});
      document.body.append(picker);picker.click();
    });
  }
  async function send(text,meta) {
    if(serializing || chat.busy || signal.aborted)return;
    const files=meta.attachments.filter(item=>item && typeof item==='object' && item.file instanceof File).map(item=>item.file);
    if(files.length>4 || files.some(file=>!IMAGE_TYPES.has(file.type) || file.size>MAX_IMAGE) || files.reduce((sum,file)=>sum+file.size,0)>6*1024*1024){
      feedback('请添加 PNG、JPEG、WebP 或 GIF 图片：最多 4 张，每张不超过 3 MB，合计不超过 6 MB。');
      return;
    }
    const sequence=++sendSequence;
    serializing=true;feedback();
    mount.update({busy:true});
    try {
      const attachments=await Promise.all(files.map(readImage));
      if(signal.aborted || sequence!==sendSequence)return;
      form.dispatchEvent(new CustomEvent('prompt-send',{detail:{message:text,attachments,
        effort:meta.effort,model:meta.model,enrich_places:meta.effort==='联网补充' || meta.effort==='网站抓取'}}));
    } catch(error){if(!signal.aborted && sequence===sendSequence)feedback(error.message);}
    finally {if(sequence===sendSequence){serializing=false;if(!signal.aborted)mount.update({busy:chat.busy});}}
  }
  const Recognition=window.SpeechRecognition??window.webkitSpeechRecognition;
  function dictate(){
    return new Promise((resolve,reject)=>{
      recognition=new Recognition();recognition.lang='zh-CN';recognition.interimResults=false;
      recognition.onresult=event=>{resolve([...event.results].map(row=>row[0].transcript).join(''));deferDraftSync();};
      recognition.onerror=()=>reject(Error('未能完成语音输入'));
      recognition.onend=()=>resolve('');recognition.start();
    });
  }
  mount=mountPromptBar(host,{
    placeholder:form.dataset.placeholder,
    background:'var(--paper, #fafbfd)',color:'var(--ink, #111318)',
    menuBackground:'var(--white, #fff)',sparkColor:'#9271e0',
    width:10000,radius:20,maxRows:5,defaultEffort:chat.mode,defaultModel:chat.crawler,
    models:CRAWLERS,efforts:MODES,busy:chat.busy,
    sources:[{key:'files',name:'图片附件',description:'选择图片，或直接粘贴',icon:Attachment01Icon,attach:true},
      {key:'trip',name:'当前行程',description:'结合已添加的安排',icon:File02Icon},
      {key:'web',name:'网页资料',description:'输入链接，读取原文',icon:Globe02Icon}],
    commands:[{key:'summarize',name:'/summarize',description:'整理当前旅行建议'},
      {key:'compare',name:'/compare',description:'比较两个旅行选择'},
      {key:'route',name:'/route',description:'结合每日行程安排'}],
    onEffortChange(mode){chat.mode=mode;reflect();deferDraftSync();},
    onSend:send,onStop:()=>{
      if(serializing){sendSequence++;serializing=false;mount.update({busy:false});feedback('已停止发送。');}
      else chat.controller?.abort();
    },onAttach:pickImages,
    ...(Recognition?{onDictate:dictate}:{})
  });
  host.querySelector('textarea').maxLength=1000;
  host.querySelector('textarea').setAttribute('aria-label','询问旅行问题');
  host.querySelector('textarea').setAttribute('aria-describedby','prompt-keyboard-hint');
  form.addEventListener('input',event=>{
    if(event.target.matches('.prompt-bar__input')){chat.input=event.target.value;feedback();reflect();}
  },{signal});
  // React also updates the draft after mixed pastes, source picks and dictation.
  // Read it after the event commits, while leaving all editing inside PromptBar.
  form.addEventListener('paste',deferDraftSync,{signal});
  form.addEventListener('click',deferDraftSync,{signal});
  form.addEventListener('prompt-draft-change',()=>{mount.setDraft(chat.input);reflect();},{signal});
  form.addEventListener('submit',event=>{
    event.preventDefault();
    form.querySelector('.prompt-bar__send')?.click();
  },{signal});
  const renderProvider=async()=>{
    try {
      const config=await readSearchConfig();if(signal.aborted)return;
      const service=form.querySelector('[data-prompt-provider]');
      service.textContent=config.search_provider==='deepseek'?'DeepSeek':'Serper';
    } catch {if(!signal.aborted)feedback('搜索配置暂不可用，可在搜索设置中重试。');}
  };
  window.addEventListener('travelai:search-config',renderProvider,{signal});
  renderProvider();
  if(chat.input)mount.setDraft(chat.input);
  reflect();
  return ()=>{controller.abort();clearTimeout(draftTimer);recognition?.abort();for(const cancel of pickers)cancel();readers.dispose();mount.unmount();};
}
