import React, { useRef } from 'react';

export default function WorkspaceTabs({ label, tabs, value, onChange, idPrefix }) {
  const buttons = useRef([]);
  const navigate = (event, index) => {
    let next;
    if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
    else if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = tabs.length - 1;
    else return;
    event.preventDefault();
    onChange(tabs[next].id);
    buttons.current[next]?.focus();
  };
  return <div role="tablist" aria-label={label} style={{display:'flex',gap:6,flexWrap:'wrap',marginBottom:8}}>
    {tabs.map((tab,index) => <button key={tab.id} ref={node => {buttons.current[index]=node;}} type="button" role="tab"
      id={idPrefix ? `${idPrefix}-tab-${tab.id}` : undefined} aria-controls={idPrefix ? `${idPrefix}-panel-${tab.id}` : undefined}
      aria-selected={value===tab.id} tabIndex={value===tab.id?0:-1} onKeyDown={event=>navigate(event,index)}
      onClick={()=>onChange(tab.id)} className="eif-button eif-button--secondary"
      style={value===tab.id?{background:'var(--ui-primary, #007a99)',color: 'var(--ui-on-primary, #fff)'}:undefined}>{tab.label}</button>)}
  </div>;
}
