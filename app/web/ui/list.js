import {html, cx} from './html.js';

export function List({children}) {
  return html`<div class="dx-list">${children}</div>`;
}

// One row anatomy everywhere: a fixed lead column (checkbox, icon or dot), the title over a
// meta line that starts with the kind, and a trail where times and actions always go.
export function Row({lead, title, meta, trail, done, onClick}) {
  return html`<div class=${cx('dx-row', done && 'done', onClick && 'clickable')} onClick=${onClick}>
    <span class="lead">${lead}</span>
    <div class="main"><div class="tt">${title}</div>${meta && html`<div class="ln">${meta}</div>`}</div>
    <span class="trail">${trail}</span></div>`;
}

export function Check({checked, onChange, label, disabled}) {
  return html`<input type="checkbox" class="dx-check" checked=${!!checked} disabled=${disabled} aria-label=${label || 'Done'} onChange=${(e) => onChange && onChange(e.target.checked)}/>`;
}
