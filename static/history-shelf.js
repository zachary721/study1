const snapDistance = .013;

function wrap(value, length) {
  return ((value % length) + length) % length;
}

function smoothStep(value) {
  return value * value * (3 - 2 * value);
}

export function mountHistoryShelf(root, { initialIndex = 0, onSelect, onOpen } = {}) {
  const viewport = root.querySelector('.history-viewport');
  const stage = viewport.querySelector('.history-stage');
  const tapes = Array.from(stage.querySelectorAll('[data-history-tape]'), button => ({
    button,
    spine: button.querySelector('.history-tape-spine'),
    cover: button.querySelector('.history-tape-cover'),
  }));
  const count = tapes.length;
  if (!count) return () => {};

  const previousButton = root.querySelector('[data-history-prev]');
  const nextButton = root.querySelector('[data-history-next]');
  const openButtons = root.querySelectorAll('[data-history-open]');
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const finePointer = matchMedia('(hover: hover) and (pointer: fine)');
  const controller = new AbortController();
  const { signal } = controller;
  const pointer = document.createElement('span');
  pointer.className = 'history-pointer';
  pointer.setAttribute('aria-hidden', 'true');
  const pointerLabel = document.createElement('span');
  pointerLabel.className = 'history-pointer-label';
  pointerLabel.textContent = '打开行程';
  pointer.append(pointerLabel);
  viewport.append(pointer);

  let active = -1;
  let position = Math.min(count - 1, Math.max(0, initialIndex));
  let target = position;
  let pitch = 1;
  let height = 0;
  let depth = 0;
  let gap = 0;
  let width = 0;
  const cyclic = count >= 5;
  let frame = 0;
  let previousTime = 0;
  let wheelTimer = 0;
  let drag = null;
  let suppressClickUntil = 0;
  let moveFocus = false;
  let hovered = null;
  let tiltX = 0;
  let tiltY = 0;
  let targetTiltX = 0;
  let targetTiltY = 0;

  function relativeIndex(index) {
    const relative = index - position;
    if (!cyclic) return relative;
    return wrap(relative + count / 2, count) - count / 2;
  }

  function markSelection(direction) {
    const selected = wrap(Math.round(position), count);
    if (selected === active) return;
    tapes.forEach(({ button }, index) => {
      button.tabIndex = index === selected ? 0 : -1;
      button.setAttribute('aria-pressed', String(index === selected));
    });
    active = selected;
    if (moveFocus) {
      tapes[active].button.focus({ preventScroll: true });
      moveFocus = false;
    }
    onSelect?.(active, direction);
  }

  function paint(direction = 0) {
    const sliding = Math.abs(target - position) > .12 || !!drag?.moved;
    root.toggleAttribute('data-sliding', sliding);
    const step = cyclic ? wrap(Math.round(target), count) : Math.round(target);
    if (previousButton) previousButton.disabled = !cyclic && step <= 0;
    if (nextButton) nextButton.disabled = !cyclic && step >= count - 1;
    markSelection(direction);

    tapes.forEach(({ button, spine, cover }, index) => {
      const relative = relativeIndex(index);
      const distance = Math.abs(relative);
      const open = smoothStep(Math.max(0, 1 - distance));
      const spread = distance < 1
        ? (relative + Math.sin(Math.PI * relative) / Math.PI) / 2
        : Math.sign(relative) / 2;
      const x = relative * pitch + (depth - (pitch - gap) + 1.6 * gap) * spread;
      const visible = Math.abs(x) < width / 2 + depth;
      button.style.visibility = visible ? '' : 'hidden';
      if (!visible) return;
      const lifted = !motion.matches && hovered === button && distance > .55;
      const y = -height * (open * .028 + (lifted ? .038 : 0));
      button.style.transform =
        `translate3d(${x}px, ${y}px, ${height * open * .19}px) rotateZ(${-4.5 * open}deg) rotateX(${tiltX * open}deg) rotateY(${(-90 + tiltY) * open}deg)`;
      button.style.zIndex = String(Math.round(1000 - distance * 4));
      spine.style.setProperty('--tape-shade', String(open * .38));
      cover.style.setProperty('--tape-shade', String((1 - open) * .28));
    });
  }

  function tick(time) {
    frame = 0;
    const dt = previousTime ? Math.min((time - previousTime) / 1000, .05) : 1 / 60;
    const direction = Math.sign(target - position);
    const speed = drag?.moved ? 21 : 10;
    position += (target - position) * (1 - Math.exp(-speed * dt));
    tiltX += (targetTiltX - tiltX) * (1 - Math.exp(-12 * dt));
    tiltY += (targetTiltY - tiltY) * (1 - Math.exp(-12 * dt));
    if (Math.abs(target - position) < snapDistance) position = target;
    paint(direction);

    if (position !== target || Math.abs(targetTiltX - tiltX) + Math.abs(targetTiltY - tiltY) > .08) {
      previousTime = time;
      frame = requestAnimationFrame(tick);
    } else {
      previousTime = 0;
      if (cyclic && (target >= count || target < 0)) {
        position = target = wrap(target, count);
      }
    }
  }

  function refresh() {
    if (motion.matches) {
      const direction = Math.sign(target - position);
      position = target;
      tiltX = tiltY = 0;
      paint(direction);
    } else if (!frame) {
      frame = requestAnimationFrame(tick);
    }
  }

  function readGeometry() {
    const spineWidth = tapes[0].button.offsetWidth;
    height = stage.clientHeight;
    depth = tapes[0].cover.offsetWidth;
    gap = height * .031;
    pitch = Math.max(1, spineWidth + gap);
    if (cyclic) {
      const visualWidth = count * pitch + depth - spineWidth - pitch * .6;
      viewport.style.setProperty('--shelf-visual-width', `${visualWidth}px`);
      viewport.dataset.loop = '';
    }
    width = viewport.clientWidth;
    paint();
  }

  function seek(value) {
    const destination = cyclic ? value : Math.max(0, Math.min(count - 1, value));
    if (destination === target) return false;
    target = destination;
    refresh();
    return true;
  }

  function stepBy(amount) {
    clearTimeout(wheelTimer);
    return seek(Math.round(target) + amount);
  }

  function openSelected() {
    if (active < 0) return;
    const selected = tapes[active];
    seek(position + relativeIndex(active));
    position = target;
    paint();
    onOpen?.(active, selected.cover);
  }

  function hidePointer() {
    delete viewport.dataset.pointer;
    hovered = null;
    targetTiltX = targetTiltY = 0;
    refresh();
  }

  function updatePointer(event) {
    if (!finePointer.matches || motion.matches || event.pointerType !== 'mouse' || drag?.moved) return;
    const tape = event.target.closest('[data-history-tape]');
    if (!tape) {
      if (viewport.dataset.pointer) hidePointer();
      return;
    }
    const rect = viewport.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;
    const isCover = tape === tapes[active]?.button && Math.abs(target - position) < .15;
    viewport.dataset.pointer = isCover ? 'open' : 'spine';
    pointer.style.transform = `translate3d(${x}px, ${y}px, 0)`;
    hovered = tape;
    targetTiltX = isCover ? Math.max(-1, Math.min(1, (rect.height / 2 - y) / (height / 2))) * 5 : 0;
    targetTiltY = isCover ? Math.max(-1, Math.min(1, (x - rect.width / 2) / (depth / 2))) * 7 : 0;
    refresh();
  }

  function endDrag(event) {
    if (drag?.id !== event.pointerId) return;
    const moved = drag.moved;
    drag = null;
    if (!moved) return;
    suppressClickUntil = performance.now() + 180;
    seek(Math.round(target));
    refresh();
  }

  viewport.addEventListener('click', event => {
    if (event.detail && performance.now() < suppressClickUntil) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, { signal, capture: true });

  tapes.forEach(({ button }, index) => button.addEventListener('click', () => {
    if (index === active) openSelected();
    else seek(position + relativeIndex(index));
  }, { signal }));
  previousButton?.addEventListener('click', () => stepBy(-1), { signal });
  nextButton?.addEventListener('click', () => stepBy(1), { signal });
  openButtons.forEach(button => button.addEventListener('click', openSelected, { signal }));

  root.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    const tapeHasFocus = !!event.target.closest('[data-history-tape]');
    if (!tapeHasFocus && !event.target.matches('[data-history-prev], [data-history-next]')) return;
    event.preventDefault();
    if (event.key === 'Home') moveFocus = seek(position + relativeIndex(0)) && tapeHasFocus && !motion.matches;
    else if (event.key === 'End') moveFocus = seek(position + relativeIndex(count - 1)) && tapeHasFocus && !motion.matches;
    else moveFocus = stepBy(event.key === 'ArrowLeft' ? -1 : 1) && tapeHasFocus && !motion.matches;
    if (tapeHasFocus && motion.matches) tapes[active].button.focus({ preventScroll: true });
  }, { signal });

  viewport.addEventListener('wheel', event => {
    if (count < 2 || event.ctrlKey) return;
    const horizontal = Math.abs(event.deltaX) > Math.abs(event.deltaY);
    const pageScrolls = document.documentElement.scrollHeight > innerHeight + 1;
    if (!horizontal && pageScrolls) return;
    const pixels = (horizontal ? event.deltaX : event.deltaY) * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? width : 1);
    if (!seek(target + pixels / (pitch * 2))) return;
    event.preventDefault();
    clearTimeout(wheelTimer);
    wheelTimer = setTimeout(() => seek(Math.round(target)), 140);
  }, { passive: false, signal });

  viewport.addEventListener('pointerdown', event => {
    suppressClickUntil = 0;
    if (!event.isPrimary || event.button !== 0 || count < 2 || event.target.closest('.history-play')) return;
    clearTimeout(wheelTimer);
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, target, moved: false };
  }, { signal });
  viewport.addEventListener('pointermove', event => {
    if (drag?.id === event.pointerId) {
      const dx = event.clientX - drag.x;
      if (!drag.moved && Math.abs(dx) > Math.max(6, Math.abs(event.clientY - drag.y))) {
        drag.moved = true;
        viewport.setPointerCapture(event.pointerId);
        hidePointer();
      }
      if (drag.moved) {
        seek(drag.target - dx / pitch);
        return;
      }
    }
    updatePointer(event);
  }, { signal });
  viewport.addEventListener('pointerleave', hidePointer, { signal });
  window.addEventListener('pointerup', endDrag, { signal });
  window.addEventListener('pointercancel', endDrag, { signal });
  motion.addEventListener('change', () => {
    if (motion.matches) {
      cancelAnimationFrame(frame);
      frame = previousTime = 0;
      hidePointer();
    }
    refresh();
  }, { signal });

  const resizeObserver = new ResizeObserver(readGeometry);
  resizeObserver.observe(viewport);
  readGeometry();
  return () => {
    controller.abort();
    resizeObserver.disconnect();
    clearTimeout(wheelTimer);
    cancelAnimationFrame(frame);
    pointer.remove();
  };
}
