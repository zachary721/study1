import {e} from './ui.js';

const sheetEase = 'cubic-bezier(.76,0,.18,1)';
const printEase = 'cubic-bezier(.22,.79,.24,1)';
const fullSheet = 'inset(0px 0px 0px 0px round 0px)';
const grainEdge = [1, .83, 1.1, .96, .79, 1.12, .9, .85, 1.12, 1.02, .82, 1.05, .86, 1.08, .94, .81, 1.13, .9, .83, 1.04];
let activeDetail;

function coverFrame(source, dialog) {
  if (!source?.isConnected) return null;
  const rect = source.getBoundingClientRect();
  const width = dialog.clientWidth;
  const height = dialog.clientHeight;
  const left = Math.max(rect.left, 0);
  const top = Math.max(rect.top, 0);
  const right = Math.min(rect.right, width);
  const bottom = Math.min(rect.bottom, height);
  if (right - left < 2 || bottom - top < 2) return null;
  return {
    clipPath: `inset(${top}px ${width-right}px ${height-bottom}px ${left}px round 2px)`,
    origin: `${(left + right) / 2}px ${(top + bottom) / 2}px`
  };
}

function inkEdge(radius) {
  const points = grainEdge.map((variation, index) => {
    const angle = 2 * Math.PI * index / grainEdge.length;
    return `${(44 + Math.cos(angle) * variation * radius).toFixed(2)}% ${(42 + Math.sin(angle) * variation * radius).toFixed(2)}%`;
  });
  return `polygon(${points.join(', ')})`;
}

function tripMetadata(trip) {
  const parts = [];
  if (trip.start_date) parts.push(`<time datetime="${e(trip.start_date)}">${e(trip.start_date)}</time>`);
  if (trip.days > 0) parts.push(`${e(trip.days)} 天`);
  if (trip.version_count > 0) parts.push(`${e(trip.version_count)} 个版本`);
  if (trip.favorite) parts.push('已收藏');
  return parts.join(' <span aria-hidden="true">·</span> ');
}

export function openHistoryDetail({trip, image, source, openTrip}) {
  activeDetail?.();
  const dialog = document.createElement('dialog');
  dialog.className = 'history-detail';
  dialog.setAttribute('aria-labelledby', 'history-detail-title');
  dialog.innerHTML = `
    <header class="history-detail-header">
      <button type="button" class="history-detail-back" data-close-history-detail autofocus><span aria-hidden="true">←</span> 我的旅行</button>
      <span class="history-detail-brand">TravelAI</span>
    </header>
    <div class="history-detail-layout">
      <div class="history-detail-copy">
        <div class="history-detail-mask"><h2 id="history-detail-title" data-print-line>${e(trip.destination)}</h2></div>
        <div class="history-detail-mask"><p class="history-detail-meta" data-print-line>${tripMetadata(trip)}</p></div>
        <div class="history-detail-rule" data-print-line aria-hidden="true"></div>
        <div class="history-detail-mask"><div class="history-detail-action" data-print-line>
          <button type="button" class="history-detail-open" data-open-history-trip>打开行程 <span aria-hidden="true">↗</span></button>
        </div></div>
        <p class="history-detail-error" role="alert"></p>
      </div>
      <figure class="history-detail-cover" aria-hidden="true"><img alt="" decoding="async" draggable="false"></figure>
    </div>`;

  const previousFocus = document.activeElement;
  const returnFocus = source?.closest('button, [tabindex]') ?? previousFocus;
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const controller = new AbortController();
  const poster = dialog.querySelector('.history-detail-cover img');
  poster.src = image;
  const open = dialog.querySelector('[data-open-history-trip]');
  const close = dialog.querySelector('[data-close-history-detail]');
  const error = dialog.querySelector('.history-detail-error');
  let sheetMotion;
  let closing = false;
  let disposed = false;

  function finish(restoreFocus) {
    if (disposed) return;
    disposed = true;
    controller.abort();
    dialog.getAnimations({subtree:true}).forEach(animation => animation.cancel());
    dialog.close();
    dialog.remove();
    if (activeDetail === dispose) activeDetail = undefined;
    if (restoreFocus && returnFocus?.isConnected) returnFocus.focus({preventScroll:true});
  }

  const dispose = () => finish(false);
  activeDetail = dispose;

  function dismiss() {
    if (closing || disposed) return;
    closing = true;
    controller.abort();
    const frame = coverFrame(source, dialog);
    if (reducedMotion.matches || !frame || typeof dialog.animate !== 'function') {
      finish(true);
      return;
    }

    const current = getComputedStyle(dialog);
    const from = {clipPath: current.clipPath === 'none' ? fullSheet : current.clipPath, transform: current.transform};
    sheetMotion?.cancel();
    dialog.style.transformOrigin = frame.origin;
    sheetMotion = dialog.animate([from, {clipPath:frame.clipPath, transform:'rotate(-4deg)'}], {
      duration: 620,
      easing: sheetEase,
      fill: 'forwards'
    });
    sheetMotion.finished.then(() => finish(true), () => {});
  }

  close.addEventListener('click', dismiss);
  dialog.addEventListener('cancel', event => {
    event.preventDefault();
    dismiss();
  });
  dialog.addEventListener('close', () => finish(true));
  open.addEventListener('click', async () => {
    if (disposed || closing || open.disabled) return;
    open.disabled = true;
    error.textContent = '';
    open.textContent = '正在打开…';
    try {
      await openTrip(controller.signal);
      if (!closing) finish(false);
    } catch (reason) {
      if (disposed || closing) return;
      error.textContent = reason?.message || '打开行程失败，请再试一次。';
      open.disabled = false;
      open.innerHTML = '打开行程 <span aria-hidden="true">↗</span>';
      open.focus({preventScroll:true});
    }
  });

  document.body.append(dialog);
  dialog.showModal();

  if (!reducedMotion.matches && typeof dialog.animate === 'function') {
    const frame = coverFrame(source, dialog);
    if (frame) {
      dialog.style.transformOrigin = frame.origin;
      sheetMotion = dialog.animate(
        [{clipPath:frame.clipPath, transform:'rotate(-4deg)'}, {clipPath:fullSheet, transform:'rotate(0deg)'}],
        {duration:820, easing:sheetEase, fill:'both'}
      );
    }
    const revealDelay = frame ? 290 : 0;
    dialog.querySelectorAll('[data-print-line]').forEach((line, index) => {
      const rule = line.classList.contains('history-detail-rule');
      line.animate(rule
        ? [{transform:'scaleX(0)'}, {transform:'scaleX(1)'}]
        : [{transform:'translateY(110%)'}, {transform:'translateY(0)'}],
      {duration:580, delay:revealDelay + index * 65, easing:printEase, fill:'both'});
    });
    poster.animate(
      [{clipPath:inkEdge(0)}, {clipPath:inkEdge(36), offset:.46}, {clipPath:inkEdge(110)}],
      {duration:940, delay:revealDelay, easing:printEase, fill:'both'}
    );
  }
  return dispose;
}
