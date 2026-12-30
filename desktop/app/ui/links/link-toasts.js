// What happened to the links that agents opened. A toast never takes the focus, and its address is text: only
// the Rust core opens links.
import {html, useEffect, useState, Button, IconButton} from 'devbox/ui';
import {canOpen, headingOf, isBrief, reasonOf, TOAST_MS} from './links-model.js';

/** Takes a brief toast away after a while, but not from under the mouse or the keyboard. */
function useExpiry(toast, onDismiss) {
  const [held, setHeld] = useState(false);
  const expires = isBrief(toast) && !held;
  useEffect(() => {
    if (!expires) return undefined;
    const timer = setTimeout(() => onDismiss(toast), TOAST_MS);
    return () => clearTimeout(timer);
  }, [expires, toast.note]);
  return {
    onMouseEnter: () => setHeld(true),
    onMouseLeave: () => setHeld(false),
    onFocusIn: () => setHeld(true),
    onFocusOut: () => setHeld(false),
  };
}

function Toast({toast, onOpen, onCopy, onDismiss}) {
  const {note, busy, copied, problem} = toast;
  const hold = useExpiry(toast, onDismiss);
  const why = problem || reasonOf(note);
  return html`
    <div class="link-toast" ...${hold}>
      <div class="link-toast-head">
        <span>
          <b>${headingOf(note)}</b>
          ${` for ${note.session}`}
        </span>
        <${IconButton} icon="x" label="Dismiss" onClick=${() => onDismiss(toast)} />
      </div>
      <p class="dx-note link-toast-url" title=${note.url}>${note.url}</p>
      ${
        why &&
        html`
          <p class="dx-note err">${why}</p>
        `
      }
      <div class="dx-actions">
        ${
          canOpen(note) &&
          html`
            <${Button} size="sm" loading=${busy} onClick=${() => onOpen(toast)}>Open<//>
          `
        }
        <${Button} size="sm" onClick=${() => onCopy(toast)}>${copied ? 'Copied' : 'Copy'}<//>
      </div>
    </div>
  `;
}

export function LinkToasts({toasts, onOpen, onCopy, onDismiss}) {
  return html`
    <div class="link-toasts" role="status">
      ${toasts.map(
        (toast) => html`
          <${Toast} key=${toast.key} toast=${toast} onOpen=${onOpen} onCopy=${onCopy} onDismiss=${onDismiss} />
        `,
      )}
    </div>
  `;
}
