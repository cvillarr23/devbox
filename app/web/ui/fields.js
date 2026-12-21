import {html, cx} from './html.js';

// A labelled field: the control is the child, with the same id. An error replaces the hint.
export function Field({label, hint, error, id, children}) {
  return html`<div class=${cx('dx-field', error && 'invalid')}><label for=${id}>${label}</label>${children}${error ? html`<span class="err">${error}</span>` : hint && html`<span class="hint">${hint}</span>`}</div>`;
}

export function Input({id, value, onInput, placeholder, disabled, label, type = 'text'}) {
  return html`<input id=${id} class="dx-input" type=${type} value=${value} placeholder=${placeholder} disabled=${disabled} aria-label=${label} onInput=${(e) => onInput && onInput(e.target.value)}/>`;
}

export function Textarea({id, value, onInput, rows = 6, label, placeholder}) {
  return html`<textarea id=${id} class="dx-textarea" rows=${rows} value=${value} placeholder=${placeholder} aria-label=${label} onInput=${(e) => onInput && onInput(e.target.value)}></textarea>`;
}

// For a fixed list longer than four options. options: strings or {value, label}.
export function Select({id, value, options, onChange, disabled, label}) {
  return html`<select id=${id} class="dx-select" value=${value} disabled=${disabled} aria-label=${label} onChange=${(e) => onChange && onChange(e.target.value)}>
    ${options.map((o) => (typeof o === 'string' ? {value: o, label: o} : o)).map((o) => html`<option key=${o.value} value=${o.value}>${o.label}</option>`)}</select>`;
}

export function Switch({checked, onChange, label, disabled}) {
  return html`<input type="checkbox" role="switch" class="dx-switch" aria-label=${label} checked=${!!checked} disabled=${disabled} onChange=${(e) => onChange && onChange(e.target.checked)}/>`;
}

// A segmented control, for up to four fixed options.
export function Seg({options, value, onChange, label, size}) {
  return html`<div class=${cx('dx-seg', size)} role="group" aria-label=${label}>${options.map((o) => html`<button type="button" key=${o} aria-pressed=${String(value === o)} onClick=${() => onChange && onChange(o)}>${o}</button>`)}</div>`;
}
