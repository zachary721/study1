const menu = document.querySelector('.flowing-menu');
const buttons = [...menu.querySelectorAll('button[data-image]')];
const speed = 60;
const stretch = .6;
const magnet = .25;
const followCursor = .37;

const band = document.createElement('div');
band.className = 'flowing-menu__band';
band.setAttribute('aria-hidden', 'true');

const rows = buttons.map(button => {
  const row = document.createElement('div');
  row.className = 'flowing-menu__row';
  const track = document.createElement('div');
  track.className = 'flowing-menu__track';
  const group = document.createElement('div');
  group.className = 'flowing-menu__group';
  const repeat = group.cloneNode();

  const part = document.createElement('span');
  part.className = 'flowing-menu__part';
  const image = document.createElement('img');
  image.src = button.dataset.image;
  image.alt = '';
  image.decoding = 'async';
  part.append(button.textContent.trim(), image);
  group.append(part);
  track.append(group, repeat);
  row.append(track);
  band.append(row);
  button.setAttribute('aria-pressed', 'false');
  return {row, track, group, repeat, part};
});
menu.append(band);

const resize = new ResizeObserver(() => {
  for (const {track, group, repeat, part} of rows) {
    const partWidth = part.getBoundingClientRect().width;
    if (!partWidth || !menu.clientWidth) continue;
    const copies = Math.ceil(menu.clientWidth / partWidth) + 1;
    if (group.childElementCount !== copies) {
      while (group.childElementCount > copies) group.lastElementChild.remove();
      while (group.childElementCount < copies) group.append(part.cloneNode(true));
      repeat.replaceChildren(...[...group.children].map(item => item.cloneNode(true)));
    }
    track.style.setProperty('--marquee-duration', `${copies * partWidth / speed}s`);
  }
});
resize.observe(menu);
rows.forEach(({part}) => resize.observe(part));

let pointerIndex = -1;
let focusIndex = -1;
let selectedIndex = -1;
let activeIndex = -1;
const rowHeight = 100 / buttons.length;

function moveBand(index, offset = 0) {
  const following = index >= 0 && index === activeIndex;
  band.classList.toggle('flowing-menu__band-following', following);
  if (index < 0) {
    if (activeIndex < 0) return;
    const edge = (activeIndex + (offset > 0 ? 1 : 0)) * rowHeight;
    band.style.clipPath = `inset(${edge}% 0 ${100 - edge}% 0)`;
  } else {
    const shift = offset * rowHeight * magnet * followCursor;
    const extension = Math.abs(offset) * rowHeight * stretch * .1;
    const top = Math.max(0, index * rowHeight + shift - extension);
    const bottom = Math.max(0, 100 - (index + 1) * rowHeight - shift - extension);
    band.style.clipPath = `inset(${top}% 0 ${bottom}% 0)`;
  }
  if (index === activeIndex) return;
  rows[activeIndex]?.row.classList.remove('is-current');
  rows[index]?.row.classList.add('is-current');
  activeIndex = index;
}

function updateBand() {
  moveBand([pointerIndex, focusIndex, selectedIndex].find(index => index >= 0) ?? -1);
}

buttons.forEach((button, index) => {
  button.addEventListener('pointerenter', event => {
    if (event.pointerType === 'touch') return;
    const rect = button.getBoundingClientRect();
    const offset = (event.clientY - rect.top) / rect.height - .5;
    pointerIndex = index;
    if (activeIndex < 0) {
      const edge = (index + (offset > 0 ? 1 : 0)) * rowHeight;
      band.style.transitionProperty = 'none';
      band.style.clipPath = `inset(${edge}% 0 ${100 - edge}% 0)`;
      band.getBoundingClientRect();
      band.style.removeProperty('transition-property');
    }
    moveBand(index, offset);
  });
  button.addEventListener('pointermove', event => {
    if (pointerIndex !== index || event.pointerType === 'touch') return;
    const rect = button.getBoundingClientRect();
    moveBand(index, (event.clientY - rect.top) / rect.height - .5);
  });
  button.addEventListener('focus', () => {
    if (!button.matches(':focus-visible')) return;
    focusIndex = index;
    updateBand();
  });
  button.addEventListener('blur', () => {
    if (focusIndex !== index) return;
    focusIndex = -1;
    updateBand();
  });
  button.addEventListener('click', () => {
    buttons[selectedIndex]?.setAttribute('aria-pressed', 'false');
    selectedIndex = selectedIndex === index ? -1 : index;
    buttons[selectedIndex]?.setAttribute('aria-pressed', 'true');
    updateBand();
  });
});

menu.addEventListener('pointerleave', event => {
  if (event.pointerType === 'touch') return;
  pointerIndex = -1;
  if (focusIndex >= 0 || selectedIndex >= 0) {
    updateBand();
  } else {
    const row = buttons[activeIndex]?.getBoundingClientRect();
    moveBand(-1, row && event.clientY >= (row.top + row.bottom) / 2 ? 1 : -1);
  }
});

menu.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  buttons[selectedIndex]?.setAttribute('aria-pressed', 'false');
  pointerIndex = focusIndex = selectedIndex = -1;
  updateBand();
});
