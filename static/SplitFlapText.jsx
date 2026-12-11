import {useLayoutEffect, useRef, useState} from 'react';
import './SplitFlapText.css';

const flipDuration = 220;
const cascadeFlipDuration = 120;
const cascadeDelay = 28;
const intermediateFlips = 3;

export default function SplitFlapText({
  text = '', padTo = 8, reduced = false,
  slideKey, cascadeGlyphs = '',
  className = '', tileColor = '#edf3fc', textColor = '#315d9c',
}) {
  const characters = Array.from(text);
  const width = Math.max(padTo, characters.length);
  const previous = useRef({text, slideKey});
  const nextTurn = useRef(0);
  const [turn, setTurn] = useState(null);

  useLayoutEffect(() => {
    const last = previous.current;
    previous.current = {text, slideKey};
    if (reduced || last.text === text) {
      setTurn(null);
      return;
    }

    const id = ++nextTurn.current;
    const oldGlyphs = Array.from(last.text);
    const newGlyphs = Array.from(text);
    const tiles = Array.from({length:width}, (_, index) => ({
      from:oldGlyphs[index] || ' ',
      to:newGlyphs[index] || ' ',
    }));
    if (last.slideKey === slideKey) {
      setTurn({id, duration:flipDuration, tiles});
      const timer = setTimeout(() => setTurn(null), flipDuration + 32);
      return () => clearTimeout(timer);
    }

    // Only changes between slides use intermediate glyphs. Live time always flips directly.
    const glyphs = Array.from(cascadeGlyphs);
    const plans = tiles.map(({from,to}, index) => {
      const sequence = [from];
      if (from !== to) {
        for (let i=0; i<intermediateFlips; i++) {
          const choices = glyphs.filter(glyph => glyph !== sequence.at(-1) && glyph !== to);
          if (choices.length) sequence.push(choices[Math.floor(Math.random()*choices.length)]);
        }
        sequence.push(to);
      }
      return {sequence, delay:index * cascadeDelay};
    });
    const start = performance.now();
    let frame;
    let lastSteps;
    function animate(now) {
      let running = false;
      const steps = plans.map(({sequence,delay}) => {
        const step = Math.floor((now - start - delay) / cascadeFlipDuration);
        if (sequence.length > 1 && step < sequence.length-1) running = true;
        return Math.max(-1, Math.min(step,sequence.length-1));
      });
      if (!running) {
        setTurn(null);
        return;
      }
      if (!lastSteps || steps.some((step,index) => step !== lastSteps[index])) {
        lastSteps = steps;
        setTurn({id, duration:cascadeFlipDuration, tiles:plans.map(({sequence},index) => {
          const step = steps[index];
          return {from:sequence[Math.max(0,step)], to:sequence[Math.min(sequence.length-1,step+1)], step};
        })});
      }
      frame = requestAnimationFrame(animate);
    }
    animate(start);
    return () => cancelAnimationFrame(frame);
  }, [text, width, slideKey, cascadeGlyphs, reduced]);

  return <span className={'split-flap-text ' + className}
    style={{'--flap-duration':(turn?.duration ?? flipDuration)+'ms','--flap-tile':tileColor,'--flap-color':textColor}}
    aria-hidden="true">
    {Array.from({length:width}, (_, index) => {
      const tile = turn?.tiles[index];
      const next = tile?.to ?? (characters[index] || ' ');
      const from = tile?.from ?? next;
      const flipping = !reduced && from !== next;
      const flapKey = flipping ? turn.id+'-'+(tile.step ?? 0) : '';
      return <span className="split-flap-tile" key={index}>
        <span className="split-flap-half split-flap-top">
          <span className="split-flap-char" data-glyph={next}/>
        </span>
        <span className="split-flap-half split-flap-bottom">
          <span className="split-flap-char" data-glyph={from}/>
        </span>
        {flipping && <>
          <span className="split-flap-half split-flap-front" key={'front-'+flapKey}>
            <span className="split-flap-char" data-glyph={from}/>
          </span>
          <span className="split-flap-half split-flap-back" key={'back-'+flapKey}>
            <span className="split-flap-char" data-glyph={next}/>
          </span>
        </>}
      </span>;
    })}
  </span>;
}
