// The pages that agents opened in a gateway's browser that no pane shows. A toast never takes the focus.
import {html, Button, IconButton} from 'devbox/ui';

/** One per gateway: TOASTS are {gateway, label, name}. ONSHOW and ONDISMISS get the gateway's id. */
export function BrowserToasts({toasts, onShow, onDismiss}) {
  return html`
    <div class="link-toasts" role="status">
      ${toasts.map(
        ({gateway, label, name}) => html`
          <div class="link-toast" key=${gateway}>
            <div class="link-toast-head">
              <span>
                <b>${name}</b>
                ${` opened a page in the browser of ${label}`}
              </span>
              <${IconButton} icon="x" label="Dismiss" onClick=${() => onDismiss(gateway)} />
            </div>
            <div class="dx-actions">
              <${Button} size="sm" onClick=${() => onShow(gateway)}>Show<//>
            </div>
          </div>
        `,
      )}
    </div>
  `;
}
