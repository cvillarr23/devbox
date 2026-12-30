// The confirmation dialog: a Modal on the scrim in place of confirm(). While its host (.dx-confirm) is
// in the page, Esc belongs to the dialog.
import {html} from '../base/html.js';
import {Button} from '../base/button.js';
import {openOverlay, Overlay, Modal} from './overlay.js';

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
    }, 'dx-confirm');
  });
}
