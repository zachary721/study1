window.mountTravelOptionWheel = function (wheel, options, onSelect) {
  const spacing = 1.4;
  const tilt = Math.PI / 30;
  const radius = spacing / tilt;
  const lastIndex = options.length - 1;
  const clampIndex = index => Math.max(0, Math.min(index, lastIndex));
  let selected = 0;
  let drag;
  let suppressClick = false;
  let wheelDistance = 0;
  let lastWheelTime = 0;
  let audio;

  function render(position) {
    options.forEach((option, index) => {
      const distance = index - position;
      const angle = distance * tilt;
      const x = radius * (Math.cos(angle) - 1);
      const y = radius * Math.sin(angle);
      option.style.transform = `translate(${x}em, calc(${y}em - 50%)) rotate(${distance * 6}deg)`;
      option.style.opacity = Math.max(.25, 1 - Math.abs(distance) * .25);
      option.style.filter = `blur(${Math.abs(distance) * 2}px)`;
    });
  }

  function tick() {
    if (!window.AudioContext) return;
    audio ??= new AudioContext();
    if (audio.state === 'suspended') audio.resume().catch(() => {});
    const start = audio.currentTime;
    const tone = audio.createOscillator();
    const gain = audio.createGain();
    tone.frequency.setValueAtTime(720, start);
    tone.frequency.exponentialRampToValueAtTime(330, start + .04);
    gain.gain.setValueAtTime(.035, start);
    gain.gain.exponentialRampToValueAtTime(.001, start + .045);
    tone.connect(gain).connect(audio.destination);
    tone.start(start);
    tone.stop(start + .05);
  }

  function choose(index) {
    const target = clampIndex(index);
    if (target !== selected) {
      onSelect(target);
      tick();
    }
    if (!drag?.moved) render(selected);
  }

  wheel.classList.add('option-wheel');
  render(selected);

  wheel.addEventListener('wheel', event => {
    if (event.ctrlKey || drag || !event.deltaY || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
    const direction = Math.sign(event.deltaY);
    if (clampIndex(selected + direction) === selected) return;
    event.preventDefault();
    if (event.timeStamp - lastWheelTime > 140 || Math.sign(wheelDistance) !== direction) wheelDistance = 0;
    lastWheelTime = event.timeStamp;
    const unit = [1, 16, wheel.clientHeight][event.deltaMode] ?? 1;
    wheelDistance += event.deltaY * unit;
    if (Math.abs(wheelDistance) >= 28) {
      wheelDistance = 0;
      choose(selected + direction);
    }
  }, {passive:false});

  wheel.addEventListener('pointerdown', event => {
    if (event.button !== 0 || !event.isPrimary) return;
    suppressClick = false;
    drag = {
      id:event.pointerId, startY:event.clientY, index:selected, position:selected, moved:false,
      rowHeight:parseFloat(getComputedStyle(wheel).fontSize) * spacing
    };
  });
  wheel.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return;
    const offset = drag.startY - event.clientY;
    if (!drag.moved && Math.abs(offset) < 6) return;
    if (!drag.moved) {
      drag.moved = true;
      wheel.setPointerCapture(event.pointerId);
      wheel.classList.add('is-dragging');
    }
    drag.position = clampIndex(drag.index + offset / drag.rowHeight);
    render(drag.position);
  });

  function finishDrag(event) {
    if (drag?.id !== event.pointerId) return;
    const {moved, position} = drag;
    drag = null;
    wheel.classList.remove('is-dragging');
    if (!moved) return;
    if (event.type === 'pointerup') {
      suppressClick = true;
      choose(Math.round(position));
    } else {
      render(selected);
    }
  }
  wheel.addEventListener('pointerup', finishDrag);
  wheel.addEventListener('pointercancel', finishDrag);
  wheel.addEventListener('lostpointercapture', finishDrag);
  wheel.addEventListener('pointerleave', event => {
    if (!drag?.moved) finishDrag(event);
  });
  wheel.addEventListener('dragstart', event => event.preventDefault());

  wheel.addEventListener('click', event => {
    const index = options.indexOf(event.target.closest('[data-chapter]'));
    if (index < 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (!suppressClick || event.detail === 0) choose(index);
    suppressClick = false;
  });
  wheel.addEventListener('keydown', event => {
    const target = {ArrowUp:selected - 1, ArrowLeft:selected - 1, ArrowDown:selected + 1,
      ArrowRight:selected + 1, Home:0, End:lastIndex}[event.key];
    if (target === undefined) return;
    event.preventDefault();
    choose(target);
    options[selected].focus({preventScroll:true});
  });

  return index => {
    selected = index;
    if (!drag?.moved) render(index);
  };
};
