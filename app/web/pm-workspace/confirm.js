// The workspace's confirmation dialog: a Modal on the scrim in place of confirm(). While its host
// (.ws-dialog) is in the page, Esc closes the dialog and leaves a maximized terminal alone.
import {html, openOverlay, Overlay, Modal, Button} from 'devbox/ui';

// Resolves true on Confirm, false on Cancel, Escape or a click on the scrim.
export function confirmModal(text, {confirm = 'Confirm', danger = false} = {}) {
  return new Promise((resolve) => {
    openOverlay((close) => {
      const done = (value) => {
        resolve(value);
        close();
      };
      return html`
        <${Overlay} onClose=${() => done(false)}>
          <${Modal}
            title=${text}
            onClose=${() => done(false)}
            footer=${html`
              <${Button} variant="ghost" onClick=${() => done(false)}>Cancel<//>
              <${Button} variant=${danger ? 'danger' : 'primary'} onClick=${() => done(true)}>${confirm}<//>
            `}
          />
        <//>
      `;
    }, 'ws-dialog');
  });
}
