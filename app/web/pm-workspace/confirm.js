// The workspace's confirmation dialog: a Modal on the scrim in place of confirm(). While its host
// (.ws-dialog) is in the page, Esc closes the dialog and leaves a maximized terminal alone.
import {html, render, Overlay, Modal, Button} from 'devbox/ui';

// Resolves true on Confirm, false on Cancel, Escape or a click on the scrim.
export function confirmModal(text, {confirm = 'Confirm', danger = false} = {}) {
  return new Promise((resolve) => {
    const host = document.createElement('div');
    host.className = 'ws-dialog';
    document.body.append(host);
    // The host goes after the event that closed it, so the page's own Esc handler still sees it.
    const done = (value) => { resolve(value); setTimeout(() => { render(null, host); host.remove(); }); };
    render(html`<${Overlay} onClose=${() => done(false)}><${Modal} title=${text} onClose=${() => done(false)}
      footer=${html`<${Button} variant="ghost" onClick=${() => done(false)}>Cancel<//><${Button} variant=${danger ? 'danger' : 'primary'} onClick=${() => done(true)}>${confirm}<//>`}/><//>`, host);
  });
}
