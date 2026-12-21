import {useState} from 'preact/hooks';
import {html, cx} from './html.js';
import {Icon} from './icons.js';

// The collapsible section, and the default widget-shell (registry contract 1). Its header uses
// the row lead column, so the title lines up with row text; a folded section is one row tall.
// Uncontrolled with defaultOpen, or controlled with open + onToggle(open) so a host can store it.
export function Section({title, badge, defaultOpen = true, open, onToggle, children}) {
  const [own, setOwn] = useState(defaultOpen);
  const isOpen = open === undefined ? own : open;
  const toggle = () => {
    if (open === undefined) setOwn(!isOpen);
    if (onToggle) onToggle(!isOpen);
  };
  return html`<section class=${cx('dx-section', !isOpen && 'closed')}>
    <div class="hd"><button type="button" class="tg" aria-expanded=${String(isOpen)} onClick=${toggle}><span class="tw"><${Icon} n="chev"/></span><span>${title}</span></button><span class="badge">${badge}</span></div>
    ${children && html`<div class="bd">${children}</div>`}</section>`;
}

// A vertical stack of sections or cards with the standard gap.
export function Stack({children}) {
  return html`<div class="dx-stack">${children}</div>`;
}
