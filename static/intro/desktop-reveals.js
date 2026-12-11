// Desktop reading order is based on the rendered rows, not the mobile DOM stack.
(() => {
  'use strict';
  const words = element => [...element.querySelectorAll('reveal-word')];

  function append(timeline, blocks, position, {duration=1.45, gap=.38, blur=16, lift=30}={}) {
    let at=position;
    let end=position;
    blocks.forEach(element=>{
      const targets=words(element);
      if(!targets.length)return;
      const spread=Math.min(.95,Math.max(.22,targets.length*.035));
      timeline.fromTo(targets,{opacity:0,filter:`blur(${blur}px)`,y:lift},
        {opacity:1,filter:'blur(0px)',y:0,duration,ease:'power2.out',
          stagger:{amount:spread,from:'start'},immediateRender:false},at);
      end=Math.max(end,at+duration+(targets.length>1?spread:0));
      at+=gap;
    });
    return end;
  }

  function mount(elements, {gsap}) {
    const pending=new Map();
    const records=new Map();
    const entryLine=anchor=>anchor.closest('.footer') ? .98 : .82;
    let frame=0;
    let disposed=false;
    function flush(){
      frame=0;
      const entered=[...pending.entries()].sort((a,b)=>{
        const ra=a[1].getBoundingClientRect(),rb=b[1].getBoundingClientRect();
        return ra.top-rb.top||ra.left-rb.left;
      });
      pending.clear();
      let order=0;
      entered.forEach(([timeline,anchor])=>{
        const rect=anchor.getBoundingClientRect();
        if(rect.bottom<=0){timeline.progress(1).pause();return;}
        if(rect.top>innerHeight*entryLine(anchor)+1)return;
        if(timeline.progress()>0){timeline.play();return;}
        timeline.delay(order++*.18).restart(true);
      });
    }
    function enqueue(anchor,timeline){
      if(disposed)return;
      if(anchor.getBoundingClientRect().bottom<=0){timeline.progress(1).pause();return;}
      pending.set(timeline,anchor);
      if(!frame)frame=requestAnimationFrame(flush);
    }
    const onEntry=entries=>{
      if(disposed)return;
      entries.forEach(entry=>{
        const timeline=records.get(entry.target);
        if(!timeline)return;
        if(entry.isIntersecting)enqueue(entry.target,timeline);
        else if(entry.boundingClientRect.bottom<=0){
          pending.delete(timeline);
          timeline.progress(1).pause();
        }
      });
    };
    const observerOptions=line=>({rootMargin:`0px 0px -${Math.round(innerHeight*(1-line))}px 0px`,threshold:0});
    const regularObserver=new IntersectionObserver(onEntry,observerOptions(.82));
    const bottomObserver=new IntersectionObserver(onEntry,observerOptions(.98));
    const resetObserver=new IntersectionObserver(entries=>{
      if(disposed)return;
      entries.forEach(entry=>{
        const timeline=records.get(entry.target);
        if(timeline&&!entry.isIntersecting&&entry.boundingClientRect.top>=innerHeight){
          pending.delete(timeline);
          timeline.pause(0);
        }
      });
    });
    elements.forEach(element=>gsap.set(words(element),{opacity:0,filter:'blur(16px)',y:30}));

    const units=elements.map(anchor=>({blocks:[anchor],anchor}));
    const rows=[];
    units.filter(unit=>unit.anchor.getClientRects().length).sort((a,b)=>{
      const ra=a.anchor.getBoundingClientRect(),rb=b.anchor.getBoundingClientRect();
      return ra.top-rb.top||ra.left-rb.left;
    }).forEach(unit=>{
      const rect=unit.anchor.getBoundingClientRect();
      const row=rows[rows.length-1];
      if(row&&Math.abs(row.top-rect.top)<=12)row.units.push(unit);
      else rows.push({top:rect.top,units:[unit]});
    });

    function bind(anchor,timeline) {
      const observer=entryLine(anchor)===.98?bottomObserver:regularObserver;
      records.set(anchor,timeline);
      observer.observe(anchor);
      resetObserver.observe(anchor);
    }

    rows.forEach(row=>{
      row.units.sort((a,b)=>a.anchor.getBoundingClientRect().left-b.anchor.getBoundingClientRect().left);
      const timeline=gsap.timeline({paused:true});
      row.units.forEach((unit,index)=>{
        const heroPhases=[['.hero-topline>*',0],['.hero h1',.35],['.hero-copy h2',.75]];
        const phase=heroPhases.find(([selector])=>unit.anchor.matches(selector))?.[1]||0;
        append(timeline,unit.blocks,index*.3+phase);
      });
      const anchor=row.units.reduce((first,unit)=>
        unit.anchor.getBoundingClientRect().top<first.getBoundingClientRect().top?unit.anchor:first,
        row.units[0].anchor);
      bind(anchor,timeline);
    });

    return ()=>{
      disposed=true;
      cancelAnimationFrame(frame);
      pending.clear();
      regularObserver.disconnect();
      bottomObserver.disconnect();
      resetObserver.disconnect();
      records.clear();
    };
  }

  window.TravelDesktopText={append,mount};
})();
