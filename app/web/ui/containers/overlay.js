import {render} from 'preact';
import {useLayoutEffect, useRef} from 'preact/hooks';
import {html, cx} from '../base/html.js';
import {IconButton} from '../base/button.js';

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

// A centred dialog box: title and sub, a body, and actions in a footer with the primary last.
export function Modal({title, sub, children, footer, onClose, scroll}) {
  return html`
    <div class=${cx('dx-modal', scroll && 'scroll')} role="dialog" aria-modal="true" aria-label=${title}>
      <div class="mh">
        <div>
          <h4>${title}</h4>
          ${
            sub &&
            html`
              <div class="sub">${sub}</div>
            `
          }
        </div>
        ${
          onClose &&
          html`
            <${IconButton} icon="x" label="Close" onClick=${onClose} />
          `
        }
      </div>
      ${
        children &&
        html`
          <div class="mb">${children}</div>
        `
      }${
        footer &&
        html`
          <div class="mf">${footer}</div>
        `
      }
    </div>
  `;
}

// The phone's bottom sheet: a grab handle, a title, content and full-width stacked actions.
export function Sheet({title, children, actions}) {
  return html`
    <div class="dx-sheet" role="dialog" aria-modal="true" aria-label=${title}>
      <span class="grab" aria-hidden="true"></span>
      ${
        title &&
        html`
          <h4>${title}</h4>
        `
      }${children}${
        actions &&
        html`
          <div class="acts">${actions}</div>
        `
      }
    </div>
  `;
}

// Keeps Tab inside ROOT: from the last focusable element it wraps to the first, and back.
function trapTab(e, root) {
  if (e.key !== 'Tab') return;
  const list = [...root.querySelectorAll(FOCUSABLE)];
  if (!list.length) {
    e.preventDefault();
    return;
  }
  const first = list[0],
    last = list[list.length - 1];
  if (e.shiftKey && document.activeElement === first) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault();
    first.focus();
  }
}

// Puts a Modal or Sheet on a fixed scrim. Focus moves into the dialog and stays there until it
// closes, then returns to where it was. Escape (unless a menu or list inside took it) or a click
// on the scrim calls onClose.
export function Overlay({sheet, onClose, children}) {
  const root = useRef(null);
  useLayoutEffect(() => {
    const before = document.activeElement;
    const first = root.current.querySelector(FOCUSABLE);
    if (first) first.focus();
    return () => {
      if (before && before.focus) before.focus();
    };
  }, []);
  const onKey = (e) => {
    if (e.key === 'Escape' && !e.defaultPrevented && onClose) onClose();
    trapTab(e, root.current);
  };
  return html`
    <div
      class=${cx('dx-scrim', sheet && 'sheet')}
      ref=${root}
      onKeyDown=${onKey}
      onClick=${(e) => {
        if (e.target === e.currentTarget && onClose) onClose();
      }}
    >
      ${children}
    </div>
  `;
}

// Shows VIEW(close) in a host of its own at the end of the page, for a dialog opened from outside a
// component tree. close() unmounts it after the event that closed it, so a page's own Esc handler
// still sees the host. CLASS_NAME names the host, for a page that styles or detects it.
export function openOverlay(view, className = '') {
  const host = document.createElement('div');
  host.className = className;
  document.body.append(host);
  const close = () =>
    setTimeout(() => {
      render(null, host);
      host.remove();
    });
  render(view(close), host);
  return close;
}
