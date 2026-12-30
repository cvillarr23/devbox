// The Gateways section: the same list and dialogs as the sidebar.
import {html} from 'devbox/ui';
import {GatewayList} from '../gateways/gateway-list.js';

export function GatewaysSection({overview, onOpenGateway}) {
  return html`
    <${GatewayList} overview=${overview} onOpen=${onOpenGateway} />
  `;
}
