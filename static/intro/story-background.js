const trackPointer = matchMedia('(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)');

function trackLight(scene, light) {
  function resetLight() {
    light.style.removeProperty('--light-x');
    light.style.removeProperty('--light-y');
  }

  scene.addEventListener('pointermove', event => {
    if (!trackPointer.matches || event.pointerType !== 'mouse') return;
    const bounds = scene.getBoundingClientRect();
    const horizontal = (event.clientX - bounds.left) / bounds.width - .5;
    const vertical = (event.clientY - bounds.top) / bounds.height - .5;
    light.style.setProperty('--light-x', `${horizontal * 72}px`);
    light.style.setProperty('--light-y', `${vertical * 40}px`);
  }, {passive:true});

  scene.addEventListener('pointerleave', resetLight);
  trackPointer.addEventListener('change', resetLight);
}

trackLight(document.querySelector('.hero'), document.querySelector('.hero-backdrop__beams'));
trackLight(document.querySelector('.footer'), document.querySelector('.footer-backdrop__burst'));
