import {createRoot} from 'react-dom/client';
import {flushSync} from 'react-dom';
import AnimatedList from './components/AnimatedList.jsx';

export {AnimatedList};
export {createElement} from 'react';

export function mountAnimatedList(host,props={}) {
  if(!host || host.nodeType!==1)throw new TypeError('AnimatedList requires an element container.');
  const root=createRoot(host);
  let current={...props},disposed=false;
  flushSync(()=>root.render(<AnimatedList {...current}/>));
  return {
    update(next){if(disposed)return;current={...current,...next};flushSync(()=>root.render(<AnimatedList {...current}/>));},
    unmount(){if(disposed)return;disposed=true;root.unmount();}
  };
}
