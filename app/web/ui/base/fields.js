import {cloneElement, toChildArray} from 'preact';
import {html, cx} from './html.js';

// The control element inside a field child: the child itself, or the first descendant with ID.
// A Combobox wraps its input, so its own props never reach the element; it gets the id passed down.
const described = (child, msg, error) =>
  child && child.props && child.props.id
    ? cloneElement(child, {'aria-describedby': msg, 'aria-invalid': error ? 'true' : undefined})
    : child;

// A labelled field: the control is the child, with the same id. An error replaces the hint, and
// either is announced with the control through aria-describedby (aria-invalid on an error).
export function Field({label, hint, error, id, children}) {
  const msg = error || hint ? id + '-msg' : undefined;
  return html`
    <div class=${cx('dx-field', error && 'invalid')}>
      <label for=${id}>${label}</label>
      ${toChildArray(children).map((c) => described(c, msg, error))}${
        error
          ? html`
              <span class="err" id=${msg}>${error}</span>
            `
          : hint &&
            html`
              <span class="hint" id=${msg}>${hint}</span>
            `
      }
    </div>
  `;
}

export function Input({id, value, onInput, placeholder, disabled, label, type = 'text', ...aria}) {
  return html`
    <input
      id=${id}
      class="dx-input"
      type=${type}
      value=${value}
      placeholder=${placeholder}
      disabled=${disabled}
      aria-label=${label}
      ...${aria}
      onInput=${(e) => onInput && onInput(e.target.value)}
    />
  `;
}

export function Textarea({id, value, onInput, rows = 6, label, placeholder, ...aria}) {
  return html`
    <textarea
      id=${id}
      class="dx-textarea"
      rows=${rows}
      value=${value}
      placeholder=${placeholder}
      aria-label=${label}
      ...${aria}
      onInput=${(e) => onInput && onInput(e.target.value)}
    ></textarea>
  `;
}

// For a fixed list longer than four options. options: strings or {value, label}.
export function Select({id, value, options, onChange, disabled, label, ...aria}) {
  return html`
    <select
      id=${id}
      class="dx-select"
      value=${value}
      disabled=${disabled}
      aria-label=${label}
      ...${aria}
      onChange=${(e) => onChange && onChange(e.target.value)}
    >
      ${options
        .map((o) => (typeof o === 'string' ? {value: o, label: o} : o))
        .map(
          (o) => html`
            <option key=${o.value} value=${o.value}>${o.label}</option>
          `,
        )}
    </select>
  `;
}

export function Switch({id, checked, onChange, label, disabled, ...aria}) {
  return html`
    <input
      id=${id}
      type="checkbox"
      role="switch"
      class="dx-switch"
      aria-label=${label}
      checked=${!!checked}
      disabled=${disabled}
      ...${aria}
      onChange=${(e) => onChange && onChange(e.target.checked)}
    />
  `;
}

// A segmented control, for up to four fixed options.
export function Seg({options, value, onChange, label, size, disabled, id, ...aria}) {
  return html`
    <div id=${id} class=${cx('dx-seg', size)} role="group" aria-label=${label} ...${aria}>
      ${options.map(
        (o, i) => html`
          <button
            type="button"
            key=${i}
            aria-pressed=${String(value === o)}
            disabled=${disabled}
            onClick=${() => onChange && onChange(o)}
          >
            ${o}
          </button>
        `,
      )}
    </div>
  `;
}
