// The gateways in the sidebar, each with its own state.
import {html, Button, Dot, Empty, Loading, Menu, RailActions, RailRow} from 'devbox/ui';
import {noticesOf, problemText, statusOf} from './gateways-model.js';

export const menuItems = (gateway) => [
  ...(gateway.status.kind === 'connected' ? [{id: 'new-session', icon: 'plus', label: 'New session…'}] : []),
  ...(gateway.auth === 'token' ? [{id: 'sign-in', label: 'Enter a new token…'}, '-'] : []),
  {id: 'remove', icon: 'trash', label: 'Remove…', danger: true},
];

function GatewayRow({gateway, onOpen, onStart}) {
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
        <${Menu}
          label=${`Actions for ${gateway.label}`}
          items=${menuItems(gateway)}
          onPick=${(action) => (action === 'new-session' ? onStart(gateway.id) : onOpen(action, gateway))}
        />
      `}
    />
  `;
}

/**
 * OVERVIEW is what the core sent last, or null before the first. ONOPEN(dialog, gateway) opens a dialog;
 * ONSTART(gateway id) starts a session on a connected gateway.
 */
export function GatewayList({overview, onOpen, onStart = () => {}}) {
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
        <${GatewayRow} key=${gateway.id} gateway=${gateway} onOpen=${onOpen} onStart=${onStart} />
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
