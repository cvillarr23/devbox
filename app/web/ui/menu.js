import {useEffect, useRef, useState} from 'preact/hooks';
import {html, cx} from './html.js';
import {IconButton} from './button.js';
import {Icon} from './icons.js';

// Closes on a click outside ROOT while open. It listens in the capture phase, so a click on
// another menu's trigger (which stops its own event) still closes this one.
function useOutsideClick(open, root, close) {
  useEffect(() => {
    if (!open) return undefined;
    const onClick = (e) => { if (root.current && !root.current.contains(e.target)) close(false); };
    document.addEventListener('click', onClick, true);
    return () => document.removeEventListener('click', onClick, true);
  }, [open]);
}

const items = (root) => [...root.querySelectorAll('[role=menuitem]')];

// Arrow keys, Home and End move between items; Escape and Tab close. Escape is consumed, so a
// dialog around the menu stays open.
function onMenuKey(e, root, close) {
  const list = items(root);
  const at = list.indexOf(document.activeElement);
  const move = {ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: list.length - 1}[e.key];
  if (move !== undefined) {
    e.preventDefault();
    list[(move + list.length) % list.length].focus();
  } else if (e.key === 'Escape') {
    e.preventDefault();
    e.stopPropagation();
    close(true);
  } else if (e.key === 'Tab') {
    close(false);
  }
}

function MenuItem({it, pick}) {
  if (it === '-') return html`<hr/>`;
  return html`<button type="button" role="menuitem" tabIndex="-1" class=${cx(it.danger && 'danger')} onClick=${(e) => { e.stopPropagation(); pick(it.id); }}>
    ${it.icon && html`<${Icon} n=${it.icon}/>`}${it.label}${it.hint && html`<span class="hint">${it.hint}</span>`}</button>`;
}

// An overflow (⋯) menu for actions that shouldn't be one click away.
// items: [{id, label, icon?, hint?, danger?} | '-']; put destructive items last, after a '-'.
// Opening focuses the first item; closing with Escape or a pick returns focus to the trigger.
export function Menu({items: list, label = 'More actions', onPick, defaultOpen = false}) {
  const [open, setOpen] = useState(defaultOpen);
  const root = useRef(null);
  const trigger = () => root.current && root.current.querySelector('.dx-ibtn');
  const close = (refocus) => {
    setOpen(false);
    if (refocus && trigger()) trigger().focus();
  };
  useOutsideClick(open, root, close);
  useEffect(() => {
    if (open && !defaultOpen && root.current) { const first = items(root.current)[0]; if (first) first.focus(); }
  }, [open]);
  const pick = (id) => { close(true); if (onPick) onPick(id); };
  return html`<span class="dx-menuwrap" ref=${root} onKeyDown=${(e) => open && onMenuKey(e, root.current, close)}>
    <${IconButton} icon="dots" label=${label} aria-haspopup="menu" aria-expanded=${String(open)} onClick=${(e) => { e.stopPropagation(); setOpen(!open); }}/>
    ${open && html`<div class="dx-menu" role="menu" aria-label=${label}>${list.map((it, i) => html`<${MenuItem} key=${it.id || i} it=${it} pick=${pick}/>`)}</div>`}</span>`;
}
