// The gateways in the sidebar, each with its own state.
import {html, Button, Dot, Empty, Loading, Menu, RailActions, RailRow} from 'devbox/ui';
import {noticesOf, problemText, statusOf} from './gateways-model.js';

const isConnected = (gateway) => gateway.status.kind === 'connected';

export const menuItems = (gateway, hasBrowser) => [
  ...(isConnected(gateway) ? [{id: 'new-session', icon: 'plus', label: 'New session…'}] : []),
  ...(isConnected(gateway) && hasBrowser ? [{id: 'browser', icon: 'globe', label: 'Open the browser'}] : []),
  ...(gateway.auth === 'token' ? [{id: 'sign-in', label: 'Enter a new token…'}, '-'] : []),
  {id: 'remove', icon: 'trash', label: 'Remove…', danger: true},
];

function GatewayRow({gateway, hasBrowser, onOpen, onStart, onBrowser}) {
  const pick = (action) => {
    if (action === 'new-session') onStart(gateway.id);
    else if (action === 'browser') onBrowser(gateway.id);
    else onOpen(action, gateway);
  };
  const status = statusOf(gateway);
  const detail = html`
    ${
      status.detail &&
      html`
        <p class="dx-note">${status.detail}</p>
      `
    }
    ${
      status.canSignIn &&
      html`
        <${Button} size="sm" variant="primary" onClick=${() => onOpen('sign-in', gateway)}>Sign in again<//>
      `
    }
    ${noticesOf(gateway).map(
      (notice) => html`
        <p class="dx-note" key=${notice}>${notice}</p>
      `,
    )}
  `;
  return html`
    <${RailRow}
      lead=${html`
        <${Dot} tone=${status.tone} />
      `}
      title=${gateway.label}
      hint=${gateway.address}
      meta=${html`
        <span role="status">${status.text}</span>
      `}
      detail=${detail}
      menu=${html`
        <${Menu} label=${`Actions for ${gateway.label}`} items=${menuItems(gateway, hasBrowser)} onPick=${pick} />
      `}
    />
  `;
}

/**
 * OVERVIEW is what the core sent last, or null before the first. ONOPEN(dialog, gateway) opens a dialog;
 * ONSTART(gateway id) starts a session on a connected gateway, and ONBROWSER(gateway id) shows its browser,
 * which those in BROWSERS have.
 */
export function GatewayList({overview, browsers = [], onOpen, onStart = () => {}, onBrowser = () => {}}) {
  if (!overview)
    return html`
      <${Loading} />
    `;
  const {gateways, problem} = overview;
  return html`
    ${
      problem &&
      html`
        <${Empty} err title=${problemText(problem)} />
      `
    }
    ${gateways.map(
      (gateway) => html`
        <${GatewayRow}
          key=${gateway.id}
          gateway=${gateway}
          hasBrowser=${browsers.includes(gateway.id)}
          onOpen=${onOpen}
          onStart=${onStart}
          onBrowser=${onBrowser}
        />
      `,
    )}
    ${
      !problem &&
      html`
        <${RailActions}><${Button} size="sm" icon="plus" onClick=${() => onOpen('add')}>Add gateway<//><//>
      `
    }
  `;
}
