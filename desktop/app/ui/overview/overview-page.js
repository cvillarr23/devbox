// The Overview: every project on every gateway, then the other top-level sessions. The data is the
// session snapshots the core already sends; the page asks no gateway for anything.
import {html, useEffect, useMemo, useRef, useState, Button, Empty, Loading, RollupBadge, registry} from 'devbox/ui';
import {clock} from '../gateways/gateways-model.js';
import {overviewOf} from './overview-model.js';

const TICK = 30000;
const NESTED = 'a[href], button, input, select, textarea, [role="button"], [tabindex]';

function useNow() {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), TICK);
    return () => clearInterval(timer);
  }, []);
  return now;
}

function offlineText(card) {
  return card.lastSeen == null ? 'Offline · not connected yet' : `Offline · last seen ${clock(card.lastSeen)}`;
}

/**
 * Whether a click came from a control inside a card, such as a step's tooltip trigger, rather than the card
 * itself. The tile is focusable too, so matching the tile does not count as nested.
 */
export function fromNestedControl(event) {
  const nested = event.target.closest?.(NESTED);
  return !!nested && nested !== event.currentTarget;
}

/** A card opens its session by click or key; a nested control of a card would keep its own click. */
function activateOnKey(event, open) {
  if (event.target !== event.currentTarget) return;
  if (event.key !== 'Enter' && event.key !== ' ') return;
  event.preventDefault();
  open();
}

function Tile({card, onOpen}) {
  const Card = registry.get('session-card');
  const open = () => onOpen({gateway: card.gateway, uid: card.node.uid});
  const click = (event) => {
    if (fromNestedControl(event)) return;
    open();
  };
  return html`
    <div
      class=${`overview-tile${card.stale ? ' offline' : ''}`}
      role="link"
      tabindex="0"
      data-key=${card.key}
      onClick=${click}
      onKeyDown=${(event) => activateOnKey(event, open)}
    >
      <div class="overview-tile-hd">
        <span class="overview-gateway">${card.gatewayLabel}</span>
        ${
          card.rollup &&
          html`
            <${RollupBadge} rollup=${card.rollup} />
          `
        }
      </div>
      ${
        card.stale &&
        html`
          <p class="overview-offline">${offlineText(card)}</p>
        `
      }
      <${Card} session=${card.session} />
    </div>
  `;
}

function Section({id, title, cards, onOpen}) {
  if (!cards.length) return null;
  return html`
    <section class="overview-section" aria-labelledby=${id}>
      <h2 id=${id}>${title}</h2>
      <div class=${`overview-grid ${id}`}>
        ${cards.map(
          (card) => html`
            <${Tile} key=${card.key} card=${card} onOpen=${onOpen} />
          `,
        )}
      </div>
    </section>
  `;
}

function NoGateways({onAdd}) {
  return html`
    <${Empty}
      big
      title="Add your first gateway"
      hint="A gateway is the devbox server whose dashboard you open in the browser."
      action=${html`
        <${Button} variant="primary" onClick=${onAdd}>Add gateway<//>
      `}
    />
  `;
}

function NoSessions() {
  return html`
    <${Empty} big title="No sessions yet" hint="Sessions on your gateways show here." />
  `;
}

/** GATEWAYS is the core's latest session snapshot, or null before the first. MEMORY, when given, is the
 * window's ref so card places survive the page being unmounted while a session or Settings is open. */
export function OverviewPage({gateways, onOpen, onAdd, memory}) {
  const now = useNow();
  const own = useRef(new Map());
  const placed = memory || own;
  const view = useMemo(() => {
    if (!gateways) return {projects: [], others: []};
    const next = overviewOf(gateways, placed.current, now);
    placed.current = next.memory;
    return next;
  }, [gateways, now, placed]);
  if (!gateways)
    return html`
      <div class="overview-page"><${Loading} /></div>
    `;
  if (!gateways.length)
    return html`
      <div class="overview-page"><${NoGateways} onAdd=${onAdd} /></div>
    `;
  if (!view.projects.length && !view.others.length)
    return html`
      <div class="overview-page"><${NoSessions} /></div>
    `;
  return html`
    <div class="overview-page">
      <h1>Overview</h1>
      <${Section} id="projects" title="Projects" cards=${view.projects} onOpen=${onOpen} />
      <${Section} id="others" title="Other sessions" cards=${view.others} onOpen=${onOpen} />
    </div>
  `;
}
