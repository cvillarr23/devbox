import {useEffect, useRef, useState} from 'preact/hooks';
import {html, cx} from './html.js';
import {IconButton} from './button.js';
import {Icon} from './icons.js';

// Closes on Escape or a click outside ROOT while open.
function useDismiss(open, root, close) {
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => { if (e.key === 'Escape') close(); };
    const onClick = (e) => { if (root.current && !root.current.contains(e.target)) close(); };
    document.addEventListener('keydown', onKey);
    document.addEventListener('click', onClick);
    return () => { document.removeEventListener('keydown', onKey); document.removeEventListener('click', onClick); };
  }, [open]);
}

function MenuItem({it, pick}) {
  if (it === '-') return html`<hr/>`;
  return html`<button type="button" role="menuitem" class=${cx(it.danger && 'danger')} onClick=${() => pick(it.id)}>
    ${it.icon && html`<${Icon} n=${it.icon}/>`}${it.label}${it.hint && html`<span class="hint">${it.hint}</span>`}</button>`;
}

// An overflow (⋯) menu for actions that shouldn't be one click away.
// items: [{id, label, icon?, hint?, danger?} | '-']; put destructive items last, after a '-'.
export function Menu({items, label = 'More actions', onPick, defaultOpen = false}) {
  const [open, setOpen] = useState(defaultOpen);
  const root = useRef(null);
  useDismiss(open, root, () => setOpen(false));
  const pick = (id) => { setOpen(false); if (onPick) onPick(id); };
  return html`<span class="dx-menuwrap" ref=${root}><${IconButton} icon="dots" label=${label} onClick=${(e) => { e.stopPropagation(); setOpen(!open); }}/>
    ${open && html`<div class="dx-menu" role="menu" aria-label=${label}>${items.map((it, i) => html`<${MenuItem} key=${it.id || i} it=${it} pick=${pick}/>`)}</div>`}</span>`;
}
