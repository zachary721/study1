import React, {useEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import Dither from './Dither.jsx';
import SplitFlapText from './SplitFlapText.jsx';
import './home-effects.css';

const cities = [
  ['东京', 'Asia/Tokyo'],
  ['北京', 'Asia/Shanghai'],
  ['纽约', 'America/New_York'],
  ['黄金海岸', 'Australia/Brisbane'],
  ['意大利', 'Europe/Rome'],
].map(([name, timeZone]) => ({
  name,
  formatter: new Intl.DateTimeFormat('en-GB', {
    timeZone, hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23',
  }),
}));

const slideDuration = 7000;
const titleGlyphs = '下一站去哪里旅行东京北京纽约黄金海岸意大利，？';

function HomeClock({reduced}) {
  const [{city, time}, setSlide] = useState({city:null, time:''});
  useEffect(() => {
    let activeCity = null;
    let lastCity;
    let nextSlide = performance.now() + slideDuration - 250;
    let timer;

    function tick() {
      clearTimeout(timer);
      if (document.hidden) return;
      const now = Date.now();
      const elapsed = performance.now();
      if (elapsed >= nextSlide) {
        if (activeCity) activeCity = null;
        else {
          const choices = cities.filter(city => city !== lastCity);
          activeCity = choices[Math.floor(Math.random() * choices.length)];
          lastCity = activeCity;
        }
        nextSlide = elapsed + slideDuration - 250;
      }
      const city = activeCity;
      const time = city?.formatter.format(now) || '';
      setSlide(previous => previous.city === city && previous.time === time
        ? previous : {city, time});
      // The next update and any slide change land together just after a second boundary.
      timer = setTimeout(tick, 1000 - now % 1000 + 12);
    }

    tick();
    document.addEventListener('visibilitychange', tick);
    return () => {
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', tick);
    };
  }, []);
  return <div className="home-clock" data-city={city?.name || ''}>
    <h1 className="clock-accessible">{city ? city.name + '当地时间 ' + time : '下一站，去哪里旅行？'}</h1>
    <div className="clock-city"><SplitFlapText text={city?.name || '下一站，'} padTo={4}
      slideKey={city} cascadeGlyphs={titleGlyphs} textColor="#182d49" reduced={reduced}/></div>
    <div className="clock-time"><SplitFlapText text={city ? time : '去哪里旅行？'}
      slideKey={city} cascadeGlyphs={city ? '0123456789' : titleGlyphs}
      className={city ? 'flap-numeric' : ''} reduced={reduced}/></div>
  </div>;
}

function Background() {
  const [reduced, setReduced] = useState(() => matchMedia('(prefers-reduced-motion: reduce)').matches);
  useEffect(() => {
    const media = matchMedia('(prefers-reduced-motion: reduce)');
    const change = () => setReduced(media.matches);
    media.addEventListener('change', change);
    return () => media.removeEventListener('change', change);
  }, []);
  return <Dither key={String(reduced)} waveColor="#709fdf" backgroundColor="#fbfcff"
    pixelSize={2} colorNum={8} waveSpeed={.07} waveAmplitude={.32} waveFrequency={2.5}
    contrast={1.4} brightness={-.08} mouseEffect="ripple" mouseRadius={.25}
    mouseStrength={.5} trail={.3} dpr={1} intro={false}
    disableAnimation={reduced} enableMouseInteraction={!reduced} clickRipple={!reduced}/>;
}

export function mountHomeEffects(background, heading) {
  const backgroundRoot = createRoot(background);
  const headingRoot = createRoot(heading);
  backgroundRoot.render(<Background/>);
  function Heading() {
    const [reduced, setReduced] = useState(() => matchMedia('(prefers-reduced-motion: reduce)').matches);
    useEffect(() => {
      const media = matchMedia('(prefers-reduced-motion: reduce)');
      const change = () => setReduced(media.matches);
      media.addEventListener('change', change);
      return () => media.removeEventListener('change', change);
    }, []);
    return <HomeClock reduced={reduced}/>;
  }
  headingRoot.render(<Heading/>);
  return () => { backgroundRoot.unmount(); headingRoot.unmount(); };
}
