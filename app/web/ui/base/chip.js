import {html} from './html.js';
import {Icon} from './icons.js';

export function Chip({pressed, onClick, count, icon, children}) {
  return html`
    <button type="button" class="dx-chip" aria-pressed=${String(!!pressed)} onClick=${onClick}>
      ${
        icon &&
        html`
          <${Icon} n=${icon} size="14px" />
        `
      }${children}${
        count != null &&
        html`
          <span class="c">${count}</span>
        `
      }
    </button>
  `;
}

// Single-select chips: options [{value, label, count?}], plus an optional trailing control.
// With `multi`, each option carries its own `pressed` (and optional `icon`) and onChange gets the clicked value.
export function FilterBar({options, value, onChange, trailing, label, multi}) {
  return html`
    <div class="dx-filter" role="group" aria-label=${label || 'Filter'}>
      ${options.map(
        (o) => html`
          <${Chip}
            key=${o.value}
            pressed=${multi ? o.pressed : value === o.value}
            icon=${o.icon}
            count=${o.count}
            onClick=${() => onChange && onChange(o.value)}
          >
            ${o.label}
          <//>
        `,
      )}
      ${
        trailing &&
        html`
          <span class="grow"></span>
          ${trailing}
        `
      }
    </div>
  `;
}
