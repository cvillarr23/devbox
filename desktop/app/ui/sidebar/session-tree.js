// One gateway's sessions in the sidebar, as the tree sidebar-model.js built.
import {html, Badge, Dot, LevelDot, RailGroup, RailRow, RollupBadge, registry} from 'devbox/ui';
import {attentionOf, reasonView} from '/static/ui/session/attention-model.js';
import {cardPr} from '/static/ui/session/home-model.js';
import {clock} from '../gateways/gateways-model.js';
import {RowMenu} from './actions.js';

/** The pill of the first PR. The app opens no links yet, so it gets no address. */
function Prs({prs}) {
  const [first, ...rest] = (prs || []).map(cardPr).filter(Boolean);
  if (!first) return null;
  const Pill = registry.get('pr-badge');
  return html`
    <${Pill} pr=${{...first, url: undefined}} />
    ${
      rest.length > 0 &&
      html`
        <span>+${rest.length}</span>
      `
    }
  `;
}

function Unread({count}) {
  if (!(count > 0)) return null;
  const title = `${count} unread message${count === 1 ? '' : 's'}`;
  return html`
    <${Badge} tone="accent" title=${title}>✉ ${count}<//>
  `;
}

/** A value that may be long: cut to the row's width, whole in its tooltip. */
function Cut({text, title = text, mono}) {
  if (!text) return null;
  return html`
    <span class=${mono ? 'mono sidebar-cut' : 'sidebar-cut'} title=${title}>${text}</span>
  `;
}

function Ports({ports}) {
  if (!ports?.length) return null;
  const listening = ports.map((p) => `:${p.port}`).join(' ');
  const commands = ports.map((p) => `:${p.port} ${p.command || ''}`.trim()).join(', ');
  return html`
    <${Cut} text=${listening} title=${commands} mono />
  `;
}

/** The agent's state, unless the attention reason already says that word. */
function unsaidState({state, attention}) {
  if (attention && reasonView(attention).text?.startsWith(state)) return null;
  return state;
}

function Meta({row, now}) {
  const {node, orphan} = row;
  const Reason = registry.get('attention-reason');
  return html`
    ${
      node.attention &&
      html`
        <${Reason} att=${node.attention} now=${now} />
      `
    }
    <${Cut} text=${unsaidState(node)} />
    <${Cut} text=${node.branch} mono />
    <${Prs} prs=${node.prs} />
    <${Unread} count=${node.unread} />
    <${Cut} text=${node.environment} />
    <${Ports} ports=${node.ports} />
    ${
      node.connection &&
      node.connection !== 'connected' &&
      html`
        <span>${node.connection}</span>
      `
    }
    ${
      orphan &&
      html`
        <${Badge} title="The session that started this one is gone">parent gone<//>
      `
    }
  `;
}

/** Its level's dot, or a quiet one where the level is old news. */
function Lead({level, stale}) {
  if (!stale)
    return html`
      <${LevelDot} level=${level} />
    `;
  return html`
    <${Dot} tone="quiet" />
    <span class="dx-sr">offline</span>
  `;
}

/** ACTIONS takes a session's {gateway, uid}; the row's menu takes none. */
const menuOpen = (actions, key) => ({
  newTab: () => actions.newTab(key),
  withChildren: () => actions.withChildren(key),
  port: (port) => actions.openPort(key, port),
});

function SessionRow({row, gateway, current, now, rowActions, onOpen, onToggle, onEnd, onError, onStart}) {
  const {node, open, childCount} = row;
  const {stale} = gateway;
  const rollup =
    !open &&
    node.rollup &&
    html`
      <${RollupBadge} rollup=${node.rollup} />
    `;
  return html`
    <${RailRow}
      depth=${row.depth}
      lead=${html`
        <${Lead} level=${row.level} stale=${stale} />
      `}
      title=${node.title || node.name}
      hint=${node.title ? `${node.title} (${node.name})` : node.name}
      count=${rollup}
      current=${current}
      ended=${stale}
      ring=${!stale && attentionOf(node).level === 'needs'}
      twisty=${childCount ? {open, count: childCount, onToggle: () => onToggle(row.key)} : undefined}
      menu=${
        !stale &&
        html`
          <${RowMenu}
            node=${node}
            gateway=${gateway}
            open=${menuOpen(rowActions, {gateway: gateway.gateway, uid: node.uid})}
            onEnd=${() => onEnd({gateway: gateway.gateway, uid: node.uid})}
            onError=${onError}
            onStart=${onStart}
          />
        `
      }
      meta=${html`
        <${Meta} row=${row} now=${now} />
      `}
      onPointerDown=${(event) => rowActions.grab(event, {gateway: gateway.gateway, uid: node.uid})}
      onClick=${() => onOpen({gateway: gateway.gateway, uid: node.uid})}
    />
  `;
}

function headOf({label, stale, lastSeen}) {
  if (!stale) return label;
  return lastSeen ? `${label} · offline, last seen ${clock(lastSeen)}` : `${label} · offline`;
}

/** GATEWAY is the core's entry; ROWS is its `rowsOf`; OPENKEY is the `keyOf` the session in the pane. */
export function GatewayTree({gateway, rows, openKey, now, rowActions, onOpen, onToggle, onEnd, onError, onStart}) {
  return html`
    <${RailGroup} label=${headOf(gateway)} count=${gateway.stale ? undefined : gateway.nodes.length}>
      ${rows.map(
        (row) => html`
          <${SessionRow}
            key=${row.key}
            row=${row}
            gateway=${gateway}
            current=${row.key === openKey}
            now=${now}
            rowActions=${rowActions}
            onOpen=${onOpen}
            onToggle=${onToggle}
            onEnd=${onEnd}
            onError=${onError}
            onStart=${onStart}
          />
        `,
      )}
    <//>
  `;
}
