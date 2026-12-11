// GooeyNav's pill, droplets and spring motion adapted to the site's native links.
// SVG blends the background shapes, keeping labels and keyboard focus crisp.
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
const svgNS = 'http://www.w3.org/2000/svg';

function mountGooeyNav(nav, index) {
  const links = [...nav.querySelectorAll('a[data-nav]')];
  const gsap = window.gsap;
  const filterId = 'nav-liquid-' + index;
  const svg = document.createElementNS(svgNS, 'svg');
  svg.classList.add('gn-liquid');
  svg.setAttribute('aria-hidden', 'true');
  svg.innerHTML = `<defs><filter id="${filterId}" x="-50%" y="-100%" width="200%" height="300%" color-interpolation-filters="sRGB">
    <feGaussianBlur in="SourceGraphic" stdDeviation="5" result="blur"/>
    <feColorMatrix in="blur" type="matrix" values="1 0 0 0 0 0 1 0 0 0 0 0 1 0 0 0 0 0 20 -8"/>
  </filter></defs><g filter="url(#${filterId})"></g>`;
  const group = svg.querySelector('g');
  const pill = document.createElementNS(svgNS, 'rect');
  group.append(pill);
  nav.prepend(svg);
  let active = null;
  let timeline;
  let box = null;
  function measure(link) {
    const parent = nav.getBoundingClientRect();
    const rect = link.getBoundingClientRect();
    return {x:rect.left-parent.left, y:rect.top-parent.top, width:rect.width, height:rect.height, rx:rect.height/2};
  }
  function settle(link) {
    timeline?.kill();
    group.querySelectorAll('circle').forEach(drop => drop.remove());
    box = measure(link);
    Object.entries(box).forEach(([key,value]) => pill.setAttribute(key, value));
  }
  function select(link, animate = true) {
    if (!link) return;
    const previous = box;
    active = link;
    const target = measure(link);
    svg.setAttribute('width', nav.clientWidth);
    svg.setAttribute('height', nav.clientHeight);
    nav.classList.add('gn-ready');
    timeline?.kill();
    group.querySelectorAll('circle').forEach(drop => drop.remove());
    if (!animate || reducedMotion.matches || !gsap || !previous) {
      settle(link);
      return;
    }
    box = target;
    const start = {x:previous.x+previous.width/2, y:previous.y+previous.height/2};
    const end = {x:target.x+target.width/2, y:target.y+target.height/2};
    timeline = gsap.timeline();
    timeline.to(pill, {attr:target, duration:.6, ease:'back.out(1.35)'}, 0);
    for (let i=0;i<15;i++) {
      const drop = document.createElementNS(svgNS, 'circle');
      drop.setAttribute('cx', start.x);
      drop.setAttribute('cy', start.y);
      drop.setAttribute('r', 3 + Math.random()*4);
      group.append(drop);
      const side = i%2 ? 1 : -1;
      const delay = Math.random()*.07;
      timeline.to(drop, {attr:{
        cx:start.x+(end.x-start.x)*(.25+Math.random()*.45),
        cy:start.y+side*(10+Math.random()*18), r:4+Math.random()*3
      }, duration:.22, ease:'power2.out'}, delay);
      timeline.to(drop, {attr:{cx:end.x, cy:end.y, r:0}, duration:.35,
        ease:'power2.inOut', onComplete:() => drop.remove()}, delay+.22);
    }
  }
  function currentLink() {
    return links.find(link => link.getAttribute('aria-current') === 'page') || links[0];
  }
  const mutation = new MutationObserver(() => {
    const link = currentLink();
    if (link !== active) select(link);
  });
  mutation.observe(nav, {subtree:true, attributes:true, attributeFilter:['aria-current']});
  const resize = new ResizeObserver(() => select(currentLink(), false));
  resize.observe(nav);
  reducedMotion.addEventListener('change', () => {
    select(currentLink(), false);
  });
  nav.addEventListener('keydown', event => {
    const index = links.indexOf(document.activeElement);
    if (index < 0) return;
    const next = {ArrowRight:(index+1)%links.length, ArrowLeft:(index+links.length-1)%links.length, Home:0, End:links.length-1}[event.key];
    if (next === undefined) return;
    event.preventDefault();
    links[next].focus();
  });
  select(currentLink(), false);
  document.fonts.ready.then(() => select(currentLink(), false));
  // BFCache can restore a page while its cross-page transition was in flight.
  window.addEventListener('pageshow', () => {
    if (location.pathname !== '/about') {
      const key = location.hash === '#history' ? 'history' : 'home';
      links.forEach(link => {
        if (link.dataset.nav === key) link.setAttribute('aria-current','page');
        else link.removeAttribute('aria-current');
      });
    }
    select(currentLink(), false);
  });
}

function initPageTransitions() {
  // Native cross-document transitions preserve normal links and browser history.
  const nativeTransitions = 'onpageswap' in window && CSS.supports('view-transition-name', 'root');
  const root = document.documentElement;
  const storageKey = 'travelai-page-transition';
  let timer;
  let pending;
  function reset() {
    clearTimeout(timer);
    pending = null;
    root.classList.remove('page-leaving', 'page-entering');
  }
  function navigate() {
    const url = pending;
    if (!url) return;
    pending = null;
    try {
      sessionStorage.setItem(storageKey, JSON.stringify({path:url.pathname, at:Date.now()}));
    } catch {}
    location.assign(url.href);
  }
  if (!nativeTransitions && !reducedMotion.matches) {
    try {
      const entry = JSON.parse(sessionStorage.getItem(storageKey) || 'null');
      sessionStorage.removeItem(storageKey);
      if (entry?.path === location.pathname && Date.now() - entry.at < 10000) {
        root.classList.add('page-entering');
        timer = setTimeout(reset, 300);
      }
    } catch {}
  }
  document.addEventListener('click', event => {
    const link = event.target.closest('a[href]');
    if (!link || event.defaultPrevented || event.button !== 0 ||
        event.ctrlKey || event.metaKey || event.shiftKey || event.altKey ||
        link.hasAttribute('download') || (link.target && link.target !== '_self')) return;
    const url = new URL(link.href, location.href);
    if (url.origin !== location.origin || !['/', '/about'].includes(url.pathname)) return;
    reset();
    if (url.pathname === location.pathname || nativeTransitions || reducedMotion.matches) return;
    event.preventDefault();
    pending = url;
    root.classList.add('page-leaving');
    timer = setTimeout(navigate, 180);
  });
  reducedMotion.addEventListener('change', () => {
    if (pending && reducedMotion.matches) navigate();
    else if (reducedMotion.matches) reset();
  });
  window.addEventListener('pageshow', event => {
    if (event.persisted) reset();
  });
  window.addEventListener('pagehide', reset);
}

document.querySelectorAll('.gooey-nav').forEach(mountGooeyNav);
initPageTransitions();
