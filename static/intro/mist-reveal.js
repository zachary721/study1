// FadeContent's mist mask, driven by an external GSAP timeline.
// Each instance owns one SVG filter and restores the target's inline styles.
(() => {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const LEVELS = Array.from({length:33}, (_, index) =>
    1 / (1 + Math.exp(-10.8 * (index / 32 - .5))));
  const EDGE = .35;
  let maskCount = 0;

  const clamp01 = value => Math.min(Math.max(value, 0), 1);
  function smoothstep(from, to, value) {
    const progress = clamp01((value - from) / (to - from));
    return progress * progress * (3 - 2 * progress);
  }

  function create(target, {floor=0, extraBlur=0, seed} = {}) {
    if (!target?.style || typeof target.getBoundingClientRect !== 'function') {
      throw new TypeError('TravelMist.create requires a styled DOM element.');
    }
    const document = target.ownerDocument;
    const original = ['filter', 'visibility'].map(property => ({
      property,
      value:target.style.getPropertyValue(property),
      priority:target.style.getPropertyPriority(property)
    }));
    const opacityFloor = Number.isFinite(floor) ? clamp01(floor) : 0;
    const blurFrom = 10 + (Number.isFinite(extraBlur) ? Math.max(0, extraBlur) : 0);
    const box = target.getBoundingClientRect();
    const size = Math.sqrt(Math.max(box.width * box.height, 1));
    const frequency = Math.min(Math.max(4 / size, .004), .02);

    function node(name, attributes, parent) {
      const child = document.createElementNS(SVG_NS, name);
      Object.entries(attributes).forEach(([key, value]) => {
        child.setAttribute(key, String(value));
      });
      parent.append(child);
      return child;
    }

    let id;
    do {
      id = 'travel-mist-mask-' + (++maskCount);
    } while (document.getElementById(id));

    const svg = node('svg', {width:0, height:0, 'aria-hidden':'true'},
      document.body || document.documentElement);
    svg.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden;pointer-events:none';
    const filter = node('filter', {
      id, x:'-10%', y:'-10%', width:'120%', height:'120%',
      'color-interpolation-filters':'sRGB'
    }, svg);
    node('feTurbulence', {
      type:'fractalNoise', baseFrequency:frequency, numOctaves:3,
      seed:Number.isFinite(seed) ? Math.floor(seed) : Math.floor(Math.random() * 1000),
      result:'noise'
    }, filter);
    node('feColorMatrix', {
      in:'noise', type:'matrix',
      values:'0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 1.43 0 0 0 -0.21'
    }, filter);
    const transfer = node('feComponentTransfer', {result:'mask'}, filter);
    const curve = node('feFuncA', {type:'table'}, transfer);
    node('feComposite', {in:'SourceGraphic', in2:'mask', operator:'in'}, filter);

    const state = {progress:0};
    let drawn = -1;
    let removed = false;

    function render() {
      if (removed) return;
      const progress = clamp01(Number(state.progress) || 0);
      if (progress === drawn) return;
      drawn = progress;
      if (progress >= 1) {
        target.style.removeProperty('filter');
        target.style.setProperty('visibility', 'inherit');
        return;
      }
      const front = progress * (1 + 2 * EDGE) - EDGE;
      curve.setAttribute('tableValues', LEVELS.map(level =>
        (opacityFloor + (1 - opacityFloor) *
          (1 - smoothstep(front - EDGE, front + EDGE, level))).toFixed(3)
      ).join(' '));
      target.style.setProperty('filter',
        'url(#' + id + ') blur(' + (blurFrom * (1 - progress)).toFixed(2) + 'px)');
      target.style.setProperty('visibility', progress <= 0 && opacityFloor <= 0 ? 'hidden' : 'inherit');
    }

    function remove() {
      if (removed) return;
      removed = true;
      svg.remove();
      original.forEach(({property, value, priority}) => {
        if (value) target.style.setProperty(property, value, priority);
        else target.style.removeProperty(property);
      });
    }

    render();
    return {state, render, remove};
  }

  window.TravelMist = {create};
})();
