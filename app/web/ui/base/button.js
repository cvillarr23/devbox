import {html, cx} from './html.js';
import {Icon} from './icons.js';

// variant: primary | ghost | danger (default is the plain outlined button); size: sm.
// `focus` forces the focus ring, for showing that state in the catalog.
export function Button({
  variant,
  size,
  icon,
  loading,
  disabled,
  focus,
  onClick,
  children,
  title,
  type = 'button',
  ...aria
}) {
  return html`
    <button
      type=${type}
      class=${cx('dx-btn', variant, size, focus && 'force-focus')}
      disabled=${disabled || loading}
      onClick=${onClick}
      title=${title}
      ...${aria}
    >
      ${
        loading
          ? html`
              <span class="spin" aria-hidden="true"></span>
            `
          : icon &&
            html`
              <${Icon} n=${icon} />
            `
      }${children}
    </button>
  `;
}

// An icon-only button; `label` is its accessible name and tooltip. Other aria-* props pass through.
export function IconButton({icon, label, onClick, ok, ...aria}) {
  return html`
    <button
      type="button"
      class=${cx('dx-ibtn', ok && 'ok')}
      aria-label=${label}
      title=${label}
      ...${aria}
      onClick=${onClick}
    >
      <${Icon} n=${icon} />
    </button>
  `;
}
