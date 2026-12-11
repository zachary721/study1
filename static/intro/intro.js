const gsap = window.gsap;
const ScrollTrigger = window.ScrollTrigger;
const guide = document.querySelector('.guide');
const panels = [...document.querySelectorAll('.guide-demo')];
const chapters = document.querySelector('.chapters');
const chapterLinks = [...document.querySelectorAll('[data-chapter]')];
const technology = document.querySelector('.technology');
const technologyStage = technology.querySelector('.technology-stage');
const technologyProgress = technology.querySelector('.technology-progress');
const technologySteps = [...technology.querySelectorAll('.flow-step')];
const reduce = matchMedia('(prefers-reduced-motion: reduce)');
// Measure the resting document before the browser jumps into overlapping panels.
const initialHash=location.hash;
if(initialHash && gsap && ScrollTrigger){
  history.replaceState(history.state,'',location.pathname+location.search);
  scrollTo({top:0,behavior:'instant'});
}

// Keep the resting document readable with scripts disabled or reduced motion.
const segmenter = typeof Intl.Segmenter === 'function'
  ? new Intl.Segmenter('zh-CN', {granularity:'word'}) : null;
document.querySelectorAll('.footer-meta>*').forEach(element => {
  element.dataset.reveal = '';
});
const copy = [...document.querySelectorAll('[data-reveal]')];
const desktopExtras=[...document.querySelectorAll('.hero-topline>*,.hero h1,.hero-copy h2,.footer-word')];
desktopExtras.forEach(element=>{element.dataset.desktopReveal='';});
const desktopCopy=[...new Set([...copy,...desktopExtras])];
for (const element of desktopCopy) {
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) if (walker.currentNode.data.trim()) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const fragment = document.createDocumentFragment();
    const words = segmenter ? Array.from(segmenter.segment(node.data), part => part.segment)
      : node.data.match(/[A-Za-z0-9]+|\s+|[^\s]/gu);
    for (const text of words) {
      if (!text.trim()) { fragment.append(text); continue; }
      // Keep closing punctuation with its word instead of starting a new line.
      if (/^[，。！？；：、”’）》】」』…,.!?;:%）]+$/u.test(text) && fragment.lastChild?.nodeName==='REVEAL-WORD') {
        fragment.lastChild.append(text);
        continue;
      }
      const word = document.createElement('reveal-word');
      word.textContent = text;
      fragment.append(word);
    }
    node.replaceWith(fragment);
  }
}

// Chapter controls never intercept wheel or touch scrolling.
let currentChapter = -1;
let chapterAudio;
function playChapterTick() {
  if (!window.AudioContext) return;
  chapterAudio ??= new AudioContext();
  if (chapterAudio.state === 'suspended') chapterAudio.resume().catch(() => {});
  const start = chapterAudio.currentTime;
  const tone = chapterAudio.createOscillator();
  const gain = chapterAudio.createGain();
  tone.frequency.setValueAtTime(720, start);
  tone.frequency.exponentialRampToValueAtTime(330, start + .04);
  gain.gain.setValueAtTime(.035, start);
  gain.gain.exponentialRampToValueAtTime(.001, start + .045);
  tone.connect(gain).connect(chapterAudio.destination);
  tone.start(start);
  tone.stop(start + .05);
}

function selectChapter(index, animate = false) {
  if (currentChapter === index) return;
  currentChapter = index;
  chapterLinks.forEach((link, i) => {
    const active = i === index;
    const offset = i - index;
    link.style.setProperty('--chapter-offset', offset);
    link.style.setProperty('--chapter-distance', Math.abs(offset));
    link.setAttribute('aria-selected', String(active));
    link.tabIndex = active ? 0 : -1;
    panels[i].inert = !active;
    panels[i].tabIndex = active ? 0 : -1;
    panels[i].setAttribute('aria-hidden', String(!active));
    panels[i].toggleAttribute('data-guide-motion', active && animate);
  });
  if (animate) playChapterTick();
}

guide.classList.add('guide-interactive');
chapters.setAttribute('role', 'tablist');
chapters.setAttribute('aria-orientation', 'vertical');
chapterLinks.forEach((link, index) => {
  link.id = 'chapter-link-' + index;
  link.setAttribute('role', 'tab');
  link.setAttribute('aria-controls', panels[index].id);
  panels[index].setAttribute('role', 'tabpanel');
  panels[index].setAttribute('aria-labelledby', link.id);
  link.addEventListener('click', event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    selectChapter(index, true);
    history.replaceState(history.state, '', link.hash);
  });
  link.addEventListener('keydown', event => {
    if (event.key === ' ') {
      event.preventDefault();
      link.click();
      return;
    }
    const last = chapterLinks.length - 1;
    const next = {ArrowUp:Math.max(0,index-1), ArrowLeft:Math.max(0,index-1),
      ArrowDown:Math.min(last,index+1), ArrowRight:Math.min(last,index+1), Home:0, End:last}[event.key];
    if (next === undefined) return;
    event.preventDefault();
    chapterLinks[next].focus({preventScroll:true});
  });
});
const initialChapter = panels.findIndex(panel => '#' + panel.id === initialHash);
selectChapter(Math.max(0, initialChapter));

if (gsap && ScrollTrigger) {
  gsap.registerPlugin(ScrollTrigger);
  let technologyTrigger;

  function mountTechnology(canPin) {
    technologyProgress.hidden = false;
    technology.classList.toggle('technology-pinned', canPin);

    function reset() {
      technology.classList.remove('technology-pinned');
      technologyProgress.hidden = true;
      technologyProgress.value = 0;
      technologySteps.forEach(step => {
        step.classList.remove('is-revealed');
        step.removeAttribute('aria-current');
      });
      technologyTrigger = null;
    }

    if (!canPin || technologyStage.scrollHeight > innerHeight + 2) {
      technology.classList.remove('technology-pinned');
      function updateProgress({progress}) {
        technologyProgress.value = progress;
      }
      ScrollTrigger.create({
        id:'travel-technology-reading',
        trigger:technology,
        start:'top 60%',
        end:'bottom bottom',
        onUpdate:updateProgress,
        onRefresh:updateProgress
      });
      return reset;
    }

    let active = -1;
    function synchronize({progress}) {
      technologyProgress.value = progress;
      const current = Math.min(technologySteps.length - 1, Math.floor(progress * technologySteps.length));
      if (active === current) return;
      technologySteps.forEach((step, index) => {
        step.classList.toggle('is-revealed', index <= current);
        if (index === current) step.setAttribute('aria-current', 'step');
        else step.removeAttribute('aria-current');
      });
      active = current;
    }

    synchronize({progress:0});
    technologyTrigger = ScrollTrigger.create({
      id:'travel-technology',
      trigger:technology,
      pin:technologyStage,
      start:'top top',
      end:() => '+=' + innerHeight * technologySteps.length * .55,
      onUpdate:synchronize,
      onRefresh:synchronize
    });
    return reset;
  }

  let media;
  let heroAnimated=false;
  function mountMotion() {
    media=gsap.matchMedia();
    media.add({
    motion:'(prefers-reduced-motion: no-preference)',
    tall:'(min-height:650px)',
    // A narrow desktop browser pane still uses desktop reading order.
    desktop:'(hover:hover) and (pointer:fine), (min-width:1001px) and (orientation:landscape)'
  }, context => {
    const {motion,tall,desktop} = context.conditions;
    const desktopText=desktop&&window.TravelDesktopText;
    if (!motion) return;
    const cleanup = [];

    gsap.from('.concept-copy p',{
      opacity:0,y:14,duration:.45,stagger:.6,ease:'power2.out',
      scrollTrigger:{trigger:'.concept-copy',start:'top 83%',toggleActions:'play none none reset'}
    });

    cleanup.push(mountTechnology(tall));

    if(desktopText){
      cleanup.push(desktopText.mount(desktopCopy,{gsap}));
    } else {
      copy.forEach(element => {
        gsap.from(element.querySelectorAll('reveal-word'), {
          opacity:.1,filter:'blur(6px)',y:8,stagger:{amount:.3},duration:.7,ease:'none',
          scrollTrigger:{trigger:element,start:'top 94%',end:'clamp(bottom 67%)',scrub:.45,
            invalidateOnRefresh:true}
        });
      });
    }
    if(!heroAnimated&&!desktopText){
      heroAnimated=true;
      gsap.from('.hero h1',{yPercent:25,opacity:0,duration:1,ease:'power3.out',clearProps:'transform,opacity'});
      gsap.from('.hero-copy',{y:24,opacity:0,duration:.85,delay:.15,ease:'power2.out',clearProps:'transform,opacity'});
    }
    return () => {
      cleanup.forEach(dispose => dispose());
    };
    });
  }
  mountMotion();
  let refreshFrame;
  function refresh() {
    cancelAnimationFrame(refreshFrame);
    refreshFrame=requestAnimationFrame(() => ScrollTrigger.refresh());
  }
  function restoreAnchor() {
    const id=location.hash.slice(1);
    const panel=id==='guide'?0:panels.findIndex(panel=>panel.id===id);
    if(panel>=0) {
      selectChapter(panel);
      guide.scrollIntoView({block:'start',behavior:'instant'});
    }
    else if(id)document.getElementById(id)?.scrollIntoView({block:'start',behavior:'instant'});
  }
  const pageLoaded = document.readyState === 'complete' ? Promise.resolve() :
    new Promise(resolve => window.addEventListener('load',resolve,{once:true}));
  Promise.all([document.fonts.ready,pageLoaded]).then(()=>{
    ScrollTrigger.refresh();
    requestAnimationFrame(()=>{
      if(initialHash)history.replaceState(history.state,'',location.pathname+location.search+initialHash);
      restoreAnchor();
    });
  });
  window.addEventListener('hashchange',restoreAnchor);
  document.addEventListener('click',event=>{
    const link=event.target.closest('a[href^="#"]');
    if(!link || event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)return;
    const id=link.getAttribute('href').slice(1);
    const target=document.getElementById(id);
    if(!target)return;
    event.preventDefault();
    history.replaceState(history.state,'','#'+id);
    const index=id==='guide'?0:panels.findIndex(panel=>panel.id===id);
    if(index>=0) {
      selectChapter(index);
      guide.scrollIntoView({block:'start',behavior:reduce.matches?'instant':'smooth'});
    }
    else target.scrollIntoView({block:'start',behavior:reduce.matches?'instant':'smooth'});
  });
  let resizeTimer;
  window.addEventListener('resize',()=>{
    clearTimeout(resizeTimer);
    resizeTimer=setTimeout(()=>{
      const trigger=technologyTrigger;
      const wasPinned=trigger && scrollY>=trigger.start && scrollY<=trigger.end;
      const progress=trigger?.progress;
      const target=technology.querySelector('[aria-current="step"]');
      media.revert();
      media.kill();
      mountMotion();
      ScrollTrigger.refresh();
      if(wasPinned){
        const updated=technologyTrigger;
        if(updated)scrollTo({top:updated.start+progress*(updated.end-updated.start),behavior:'instant'});
        else target?.scrollIntoView({block:'start',behavior:'instant'});
      }
    },160);
  });
  document.querySelectorAll('img').forEach(img => {
    if (!img.complete) img.addEventListener('load',refresh,{once:true});
  });
  document.querySelectorAll('.answers details').forEach(details => details.addEventListener('toggle',refresh));
  window.addEventListener('pageshow',refresh);
}
