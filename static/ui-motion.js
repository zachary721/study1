// Local GSAP integration for planner feedback.
// Each page mount owns its listeners and animations so hash navigation can dispose them.
const reduced = matchMedia('(prefers-reduced-motion: reduce)');

function pressFeedback(root, selector) {
  const controller = new AbortController();
  const gsap = window.gsap;
  const context = gsap?.context(() => {}, root);
  function animate(event, scale) {
    const target = event.target.closest(selector);
    if (!target || target.disabled || reduced.matches || !gsap) return;
    context.add(() => gsap.to(target, {
      scale, duration:scale === 1 ? .35 : .12, ease:'power2.out',
      overwrite:true, clearProps:scale === 1 ? 'transform' : undefined
    }));
  }
  root.addEventListener('pointerdown', event => animate(event, .96), {signal:controller.signal});
  for (const name of ['pointerup','pointercancel','pointerout']) {
    root.addEventListener(name, event => animate(event, 1), {signal:controller.signal});
  }
  reduced.addEventListener('change', () => context?.revert(), {signal:controller.signal});
  return () => { controller.abort(); context?.revert(); };
}

export function mountFormMotion(form) {
  const controller = new AbortController();
  const disposePress = pressFeedback(form, 'button');
  const gsap = window.gsap;
  const context = gsap?.context(() => {}, form);
  form.addEventListener('focusin', event => {
    const field = event.target.closest('.input-wrap');
    if (!field || reduced.matches || !gsap) return;
    context.add(() => gsap.fromTo(field.querySelector('svg'), {y:3, scale:.85}, {
      y:0, scale:1, duration:.4, ease:'back.out(1.5)', overwrite:true, clearProps:'transform'
    }));
  }, {signal:controller.signal});
  form.addEventListener('click', event => {
    const chip = event.target.closest('[data-pref]');
    if (!chip || reduced.matches || !gsap) return;
    context.add(() => gsap.fromTo(chip, {scale:.9}, {
      scale:1, duration:.35, ease:'back.out(2)', overwrite:true, clearProps:'transform'
    }));
  }, {signal:controller.signal});
  reduced.addEventListener('change', () => context?.revert(), {signal:controller.signal});
  return () => { controller.abort(); disposePress(); context?.revert(); };
}

