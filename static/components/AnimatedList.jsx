'use client';

import {cloneElement, isValidElement, useLayoutEffect, useRef, useState} from 'react';
import {domAnimation, LazyMotion, m, useReducedMotion} from 'motion/react';
import './AnimatedList.css';

const focusable='button,a[href],[role="button"],[tabindex]';

function itemKeys(items) {
  const counts=new Map();
  return items.map(item=>{
    const base=String(item?.key??item?.id??JSON.stringify([item?.title,item?.description,item?.meta].map(value=>value==null?'':String(value))));
    const occurrence=counts.get(base)??0;
    counts.set(base,occurrence+1);
    return `${base}:${occurrence}`;
  });
}

/**
 * A single selection list. renderItem may return custom content or one native
 * button/link; its handlers and attributes are retained, and selection is added.
 * Stable item.id/item.key values preserve entrance state across content updates.
 */
export default function AnimatedList({
  items=[],onItemSelect,animation='fade',theme='dark',width=370,stagger=.04,
  frame=false,displayScrollbar=false,renderItem,selectedIndex,className='',
  ariaLabel='选项列表',maxHeight=360
}) {
  const reduce=useReducedMotion();
  const viewport=useRef(null);
  const rows=useRef(new Map());
  const seen=useRef(new Set());
  const keys=itemKeys(items);
  const rendered=items.map((item,index)=>renderItem?.(item,index));
  const disabledItems=items.map((item,index)=>{
    const props=isValidElement(rendered[index])?rendered[index].props:{};
    return Boolean(item?.disabled||props.disabled||props['aria-disabled']===true||props['aria-disabled']==='true');
  });
  const signature=JSON.stringify(keys);
  const [innerKey,setInnerKey]=useState(null);
  const [focusedKey,setFocusedKey]=useState(null);
  const selected=selectedIndex===undefined?keys.indexOf(innerKey):selectedIndex;
  const validSelected=Number.isInteger(selected)&&selected>=0&&selected<items.length?selected:-1;
  const firstEnabled=disabledItems.findIndex(value=>!value);
  const focused=keys.indexOf(focusedKey);
  const active=focused>=0&&!disabledItems[focused]?focused:validSelected>=0&&!disabledItems[validSelected]?validSelected:firstEnabled;

  useLayoutEffect(()=>{keys.forEach(key=>seen.current.add(key));},[signature]);

  const choose=(index,event)=>{
    if(disabled(index))return;
    if(selectedIndex===undefined)setInnerKey(keys[index]);
    setFocusedKey(keys[index]);
    onItemSelect?.(items[index],index);
  };
  const nodeAt=index=>rows.current.get(keys[index])?.querySelector(focusable);
  const disabled=index=>disabledItems[index] || nodeAt(index)?.matches(':disabled,[aria-disabled="true"]');
  const focus=index=>{
    const node=nodeAt(index);
    if(!node || disabled(index))return;
    setFocusedKey(keys[index]);
    node.focus({preventScroll:true});
    node.scrollIntoView({block:'nearest',inline:'nearest',behavior:'auto'});
  };
  const onKeyDown=event=>{
    if(event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.isComposing || event.nativeEvent?.isComposing)return;
    const enabled=items.map((_,index)=>index).filter(index=>!disabled(index));
    if(!enabled.length)return;
    const row=event.target.closest('[data-animated-index]');
    const current=row?Number(row.dataset.animatedIndex):null;
    const position=enabled.indexOf(current);
    let next;
    if(event.key==='ArrowDown')next=enabled[position<0?0:Math.min(position+1,enabled.length-1)];
    if(event.key==='ArrowUp')next=enabled[position<0?enabled.length-1:Math.max(position-1,0)];
    if(event.key==='Home')next=enabled[0];
    if(event.key==='End')next=enabled.at(-1);
    if(next!==undefined){event.preventDefault();focus(next);return;}
    // Native buttons retain Enter/Space click semantics, avoiding duplicate calls.
    if(event.key==='Enter' && event.target===viewport.current){
      event.preventDefault();const index=active>=0?active:enabled[0];focus(index);choose(index,event);
    }
  };

  return (
    <div className={`animated-list animated-list--${theme==='light'?'light':'dark'}${frame?' animated-list--framed':''}${className?' '+className:''}`}
      style={{'--al-width':typeof width==='number'?`${Math.max(0,width)}px`:width,'--al-height':typeof maxHeight==='number'?`${Math.max(0,maxHeight)}px`:maxHeight}}>
      <LazyMotion features={domAnimation} strict><div ref={viewport} className={`animated-list__viewport${displayScrollbar?'':' animated-list__viewport--hidden-scrollbar'}`}
        role="region" aria-label={ariaLabel} tabIndex={0} onKeyDown={onKeyDown}>
        <ul className="animated-list__items">
          {items.map((item,index)=>{
            const key=keys[index],isSelected=index===validSelected;
            const custom=rendered[index];
            const interactive=isValidElement(custom) && (typeof custom.type==='function' || typeof custom.type==='object' || ['button','a'].includes(custom.type) || custom.props.role==='button');
            const customProps=interactive?custom.props:{};
            const isDisabled=disabledItems[index];
            const anchor=interactive&&custom.type==='a';
            const shared={
              className:`animated-list__option${customProps.className?' '+customProps.className:''}`,
              tabIndex:!isDisabled&&index===active?0:-1,
              'data-animated-option':'',
              ...(anchor?{'aria-current':isSelected?'true':undefined,'aria-disabled':isDisabled?true:undefined}:{'aria-pressed':isSelected,disabled:isDisabled}),
              onFocus:event=>{setFocusedKey(key);customProps.onFocus?.(event);},
              onClick:event=>{
                if(isDisabled){event.preventDefault();return;}
                customProps.onClick?.(event);
                if(!event.defaultPrevented)choose(index,event);
              }
            };
            const content=custom??<><span className="animated-list__head"><span className="animated-list__title">{item?.title}</span>{item?.meta!=null&&<span className="animated-list__meta">{item.meta}</span>}</span>{item?.description!=null&&<span className="animated-list__description">{item.description}</span>}</>;
            const fresh=animation==='fade'&&!reduce&&!seen.current.has(key);
            return <m.li key={key} ref={node=>{if(node)rows.current.set(key,node);else rows.current.delete(key);}}
              className="animated-list__item" data-animated-index={index} data-selected={isSelected?'':undefined}
              initial={fresh?{opacity:0}:false} animate={{opacity:1}}
              transition={{duration:reduce?0:.18,delay:fresh?Math.max(0,Number(stagger)||0)*index:0,ease:'easeOut'}}>
              {interactive?cloneElement(custom,{...shared,...(custom.type==='button'?{type:customProps.type??'button'}:{})}):<button type="button" {...shared}>{content}</button>}
            </m.li>;
          })}
        </ul>
      </div></LazyMotion>
    </div>
  );
}
