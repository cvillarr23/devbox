// A row's menu, and what it opens.
import {html, Button, KillDialog, SessionActions} from 'devbox/ui';
import {attentionError} from '/static/ui/session/session-actions.js';
import {callsFor, endNote, HIDDEN, isUnseen, markSeen} from './action-model.js';
import {core} from './core.js';

function seenItem(calls, onError) {
  const run = (node) => calls.attention(node, markSeen(node)).catch((error) => onError(attentionError(error)));
  return {id: 'seen', icon: 'check', label: 'Mark as seen', run};
}

/** One per port that NODE listens on, also when it does on several addresses. ONPORT(port) opens it. */
export function portItems(node, gateway, onPort) {
  if (!gateway.ports || !node.ports) return [];
  const ports = [...new Set(node.ports.map(({port}) => port))];
  return ports.map((port) => ({
    id: `port-${port}`,
    icon: 'globe',
    label: `Open port ${port}`,
    run: () => onPort(port),
  }));
}

/** OPEN is {newTab(), withChildren(), port(port)}; a session with children gets the second too. */
function openItems(node, open) {
  const inTab = {id: 'new-tab', icon: 'panelOpen', label: 'Open in new tab', run: open.newTab};
  if (!node.children?.length) return [inTab];
  const tree = {id: 'tree', icon: 'splitRight', label: 'Open PM with its children', run: open.withChildren};
  return [inTab, tree];
}

/** A child starts an agent, so a scratch shell has no child of its own. */
function childItem(gateway, node, onStart) {
  return {id: 'child', icon: 'plus', label: 'New child session…', run: () => onStart(gateway, node)};
}

/** The items the app adds to NODE's menu: a child for every session that is not a scratch shell. */
export function rowExtra({node, gateway, calls, onStart, onError}) {
  return [
    ...(node.kind !== 'shell' && onStart ? [childItem(gateway, node, onStart)] : []),
    ...(isUnseen(node) ? [seenItem(calls, onError)] : []),
  ];
}

/** The ⋯ of NODE's row. ONEND asks to end it; ONSTART asks for a child; ONERROR gets what went wrong. */
export function RowMenu({node, gateway, open, onEnd, onError, onStart}) {
  const calls = callsFor(core, gateway.gateway);
  const extra = rowExtra({node, gateway: gateway.gateway, calls, onStart, onError});
  return html`
    <${SessionActions}
      session=${node}
      sessions=${gateway.nodes}
      calls=${calls}
      hide=${HIDDEN}
      extra=${[...openItems(node, open), ...portItems(node, gateway, open.port), ...extra]}
      onKill=${onEnd}
      onError=${onError}
    />
  `;
}

/** The dialog for ENDING, a {gateway, uid}. It goes when the session does. */
export function EndDialog({gateways, ending, onClose}) {
  const gateway = gateways.find((g) => g.gateway === ending?.gateway);
  const node = gateway?.nodes.find((n) => n.uid === ending.uid);
  if (!node) return null;
  return html`
    <${KillDialog}
      session=${node}
      sessions=${gateway.nodes}
      note=${endNote(node, gateway)}
      calls=${callsFor(core, gateway.gateway)}
      onClose=${onClose}
      onKilled=${onClose}
    />
  `;
}

export function ActionError({text, onDismiss}) {
  if (!text) return null;
  return html`
    <div class="sidebar-error" role="alert">
      <span>${text}</span>
      <${Button} size="sm" variant="ghost" onClick=${onDismiss}>Dismiss<//>
    </div>
  `;
}
