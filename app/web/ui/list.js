import {html, cx} from './html.js';

export function List({children}) {
  return html`<div class="dx-list">${children}</div>`;
}

// Enter or Space on a clickable row itself (not on a control inside it) activates it.
function activate(onClick) {
  return (e) => {
    if (e.target !== e.currentTarget || (e.key !== 'Enter' && e.key !== ' ')) return;
    e.preventDefault();
    onClick(e);
  };
}

// One row anatomy everywhere: a fixed lead column (checkbox, icon or dot), the title over a
// meta line that starts with the kind, and a trail where times and actions always go.
// A clickable row is a focusable button for the keyboard; controls inside it keep their own focus.
export function Row({lead, title, meta, trail, done, onClick}) {
  const keys = onClick ? {role: 'button', tabIndex: 0, onKeyDown: activate(onClick)} : {};
  return html`<div class=${cx('dx-row', done && 'done', onClick && 'clickable')} onClick=${onClick} ...${keys}>
    <span class="lead">${lead}</span>
    <div class="main"><div class="tt">${title}</div>${meta && html`<div class="ln">${meta}</div>`}</div>
    <span class="trail">${trail}</span></div>`;
}

export function Check({checked, onChange, label, disabled}) {
  return html`<input type="checkbox" class="dx-check" checked=${!!checked} disabled=${disabled} aria-label=${label || 'Done'} onChange=${(e) => onChange && onChange(e.target.checked)}/>`;
}
