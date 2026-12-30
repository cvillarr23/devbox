// The Overview's data: projects and the top-level sessions that are not projects, over every gateway.
// No DOM and no gateway calls, so node tests cover it.
import {attentionOf, LEVELS} from '/static/ui/session/attention-model.js';
import {cardSession} from '/static/ui/session/home-model.js';
import {keyOf, remember, topLevelOf} from '../sidebar/sidebar-model.js';

const rank = (level) => LEVELS.indexOf(level);
const older = (a, b) => (a === b ? 0 : a - b);
const byName = (a, b) => a.name.localeCompare(b.name, undefined, {numeric: true});

/** A card has no address yet: the app opens no links. */
const noUrl = (item) => (item ? {...item, url: undefined} : item);

/** The event node as the /api/sessions entry that home-model's cardSession expects. */
function sourceOf(node) {
  return {
    name: node.name,
    title: node.title,
    status: node.state,
    needs_open: node.needs_open,
    work_item_shown: noUrl(node.work_item),
    last_activity_at: node.last_activity_at,
    pr_list: (node.prs || []).map(noUrl),
    todo: node.todo,
    blockers: node.blockers,
    usage: node.usage,
    model: node.model,
    attention: node.attention,
  };
}

/** The props of the overridable session-card, with the clock its reason ages against. */
function cardOf(node, now) {
  return {...cardSession(sourceOf(node), [], now), now};
}

/** Whether NODE has a listed, live child that is not a shell. */
function hasProjectChild(node, byName) {
  return (node.children || []).some((name) => {
    const child = byName.get(name);
    return child && !child.parent_gone && child.kind !== 'shell';
  });
}

/** The cards of one gateway, before they are ordered. */
function cardsOf(gateway, placed, now) {
  const nodes = gateway.nodes || [];
  const byName = new Map(nodes.map((node) => [node.name, node]));
  const out = [];
  for (const node of topLevelOf(nodes)) {
    if (node.kind === 'shell') continue;
    const key = keyOf({gateway: gateway.gateway, uid: node.uid});
    const place = placed.get(key);
    if (!place) continue;
    const project = hasProjectChild(node, byName);
    out.push({
      key,
      gateway: gateway.gateway,
      gatewayLabel: gateway.label,
      stale: !!gateway.stale,
      lastSeen: gateway.lastSeen ?? null,
      node,
      session: cardOf(node, now),
      rollup: project ? node.rollup : null,
      level: project ? place.tree.level : place.own.level,
      since: project ? place.tree.since : place.own.since,
      project,
    });
  }
  return out;
}

/** The order within a group: level, then oldest attention, then name, then gateway id. */
function inOrder(a, b) {
  return (
    rank(a.level) - rank(b.level) ||
    older(a.since, b.since) ||
    byName(a.node, b.node) ||
    String(a.gateway).localeCompare(String(b.gateway))
  );
}

/**
 * {projects, others, memory} from the gateway snapshots. MEMORY is the previous call's memory, so a
 * card keeps its place until its level changes.
 */
export function overviewOf(gateways, memory = new Map(), now = Date.now()) {
  const placed = remember(memory, gateways);
  const cards = gateways.flatMap((gateway) => cardsOf(gateway, placed, now));
  const projects = cards.filter((card) => card.project).sort(inOrder);
  const others = cards.filter((card) => !card.project).sort(inOrder);
  return {projects, others, memory: placed};
}
