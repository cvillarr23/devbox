// A row's menu, and what it opens.
import {html, Button, KillDialog, SessionActions} from 'devbox/ui';
import {attentionError} from '/static/ui/session/session-actions.js';
import {callsFor, endNote, HIDDEN, isUnseen, markSeen} from './action-model.js';
import {core} from './core.js';

function seenItem(calls, onError) {
  const run = (node) => calls.attention(node, markSeen(node)).catch((error) => onError(attentionError(error)));
  return {id: 'seen', icon: 'check', label: 'Mark as seen', run};
}

/** The ⋯ of NODE's row. ONEND asks to end it; ONERROR gets what went wrong, in words. */
export function RowMenu({node, gateway, onEnd, onError}) {
  const calls = callsFor(core, gateway.gateway);
  return html`
    <${SessionActions}
      session=${node}
      sessions=${gateway.nodes}
      calls=${calls}
      hide=${HIDDEN}
      extra=${isUnseen(node) ? [seenItem(calls, onError)] : []}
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
