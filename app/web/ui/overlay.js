import {useEffect} from 'preact/hooks';
import {html, cx} from './html.js';
import {IconButton} from './button.js';

// A centred dialog box: title and sub, a body, and actions in a footer with the primary last.
export function Modal({title, sub, children, footer, onClose}) {
  return html`<div class="dx-modal" role="dialog" aria-modal="true" aria-label=${title}>
    <div class="mh"><div><h4>${title}</h4>${sub && html`<div class="sub">${sub}</div>`}</div>${onClose && html`<${IconButton} icon="x" label="Close" onClick=${onClose}/>`}</div>
    ${children && html`<div class="mb">${children}</div>`}${footer && html`<div class="mf">${footer}</div>`}</div>`;
}

// The phone's bottom sheet: a grab handle, a title, content and full-width stacked actions.
export function Sheet({title, children, actions}) {
  return html`<div class="dx-sheet" role="dialog" aria-modal="true" aria-label=${title}><span class="grab" aria-hidden="true"></span>
    ${title && html`<h4>${title}</h4>`}${children}${actions && html`<div class="acts">${actions}</div>`}</div>`;
}

// Puts a Modal or Sheet on a fixed scrim; Escape or a click on the scrim calls onClose.
export function Overlay({sheet, onClose, children}) {
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape' && onClose) onClose(); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);
  return html`<div class=${cx('dx-scrim', sheet && 'sheet')} onClick=${(e) => { if (e.target === e.currentTarget && onClose) onClose(); }}>${children}</div>`;
}
