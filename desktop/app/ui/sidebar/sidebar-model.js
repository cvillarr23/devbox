// The sidebar's tree: what sits under what, and in which order. The levels come from each node as the
// gateway judged it; nothing here works one out. No DOM, so node tests cover it.
import {attentionOf, LEVELS} from '/static/ui/session/attention-model.js';

/** A name can pass to another session, so a session is known by its gateway and uid. */
export const keyOf = ({gateway, uid}) => `${gateway}/${uid}`;

/** The children of NODE that have an agent, for the threads of its messages. */
const talkingChildren = (node, nodes) =>
  nodes
    .filter((other) => (node.children || []).includes(other.name) && other.kind !== 'shell' && !other.parent_gone)
    .map(({uid, name, title, unread}) => ({uid, title: title || name, unread: unread || 0}));

/** The session with KEY's gateway and uid, as the terminal pane wants it, or null. */
export function findSession(gateways, {gateway, uid}) {
  const own = gateways.find((g) => g.gateway === gateway);
  const node = own?.nodes.find((n) => n.uid === uid);
  if (!node) return null;
  const needs = !own.stale && attentionOf(node).level === 'needs';
  return {
    gateway,
    gatewayLabel: own.label,
    uid,
    name: node.name,
    title: node.title,
    needs,
    kind: node.kind,
    state: node.state,
    unread: node.unread || 0,
    children: talkingChildren(node, own.nodes),
    prompts: node.prompts || [],
    typingBy: node.typing_by || [],
    stale: !!own.stale,
    canAct: own.canAct !== false,
  };
}

/** The live node behind KEY, with its gateway's label and stale flag, or null. */
export function findNode(gateways, {gateway, uid}) {
  const own = gateways.find((g) => g.gateway === gateway);
  const node = own?.nodes.find((n) => n.uid === uid);
  return node ? {gateway, gatewayLabel: own.label, node, stale: !!own.stale} : null;
}

/** The nodes by name, with the names of those that sit under no other one. */
function forestOf(nodes) {
  const byName = new Map(nodes.map((node) => [node.name, node]));
  const childrenOf = (node) =>
    (node.children || []).map((name) => byName.get(name)).filter((child) => child && !child.parent_gone);
  const claimed = new Set(nodes.flatMap(childrenOf));
  return {byName, childrenOf, roots: nodes.filter((node) => !claimed.has(node))};
}

/** [{node, children}] from the top, each session once: those that only claim each other start at the first. */
function treeOf(nodes) {
  const {childrenOf, roots} = forestOf(nodes);
  const seen = new Set();
  const grow = (node) => {
    if (seen.has(node)) return null;
    seen.add(node);
    return {node, children: childrenOf(node).map(grow).filter(Boolean)};
  };
  const tree = roots.map(grow).filter(Boolean);
  return tree.concat(nodes.map(grow).filter(Boolean));
}

/** The top-level sessions of NODES, each once: no live parent, or the first of a cycle. */
export function topLevelOf(nodes) {
  return treeOf(nodes).map((branch) => branch.node);
}

const rank = (level) => LEVELS.indexOf(level);
const moreUrgent = (level, other) => (rank(other) < rank(level) ? other : level);

/** The most urgent level among a session and all below it, shells aside, as in the PM rail. */
function worstLevel({node, children}) {
  const below = children.filter((child) => child.node.kind !== 'shell').map(worstLevel);
  return below.reduce(moreUrgent, attentionOf(node).level);
}

/** Each branch of TREE and of everything below it. */
const branches = (tree) => tree.flatMap((branch) => [branch, ...branches(branch.children)]);

/** KEPT while the level is the one it was; else a new place, with when the session's attention began. */
const placeOf = (kept, level, node) =>
  kept?.level === level ? kept : {level, since: attentionOf(node).since || Infinity};

/**
 * Where each session sorts, by key: {tree, own}, each {level, since}, for its subtree in the tree and for itself
 * in Needs you. MEMORY is what the call before returned. A place is kept until its level changes, so activity or
 * a new reason never moves a row.
 */
export function remember(memory, gateways) {
  const next = new Map();
  for (const {gateway, nodes} of gateways) {
    for (const branch of branches(treeOf(nodes))) {
      const {node} = branch;
      const key = keyOf({gateway, uid: node.uid});
      const kept = memory.get(key);
      next.set(key, {
        tree: placeOf(kept?.tree, worstLevel(branch), node),
        own: placeOf(kept?.own, attentionOf(node).level, node),
      });
    }
  }
  return next;
}

/** Two sessions without a time are equal, though Infinity - Infinity is not 0. */
const older = (a, b) => (a === b ? 0 : a - b);

const byName = (a, b) => a.name.localeCompare(b.name, undefined, {numeric: true});

const waitingOn = ({gateway, label, nodes}) =>
  nodes
    .filter((node) => attentionOf(node).level === 'needs')
    .map((node) => ({key: keyOf({gateway, uid: node.uid}), gateway, label, node}));

/**
 * The sessions that need the user, over all gateways, the longest waiting first: [{key, gateway, label, node}].
 * A gateway whose sessions are old news has none.
 */
export function needsYou(gateways, memory) {
  const waiting = gateways.filter((gateway) => !gateway.stale).flatMap(waitingOn);
  const since = (entry) => memory.get(entry.key).own.since;
  return waiting.sort((a, b) => older(since(a), since(b)) || byName(a.node, b.node));
}

/** The entry of WAITING after the one with OPENKEY, around to the first; null when nobody waits. */
export function nextWaiting(waiting, openKey) {
  if (!waiting.length) return null;
  const at = waiting.findIndex((entry) => entry.key === openKey);
  return waiting[(at + 1) % waiting.length];
}

/** The entry that waited least, which is last because needsYou sorts the longest waiting first. */
export const newestWaiting = (waiting) => (waiting.length ? waiting[waiting.length - 1] : null);

/**
 * Opens the next waiting entry, or the newest one, and focuses its terminal when it is already the open session.
 * The sidebar's opener did this for the row itself.
 */
export function followWaiting(waiting, {openKey, newest = false, onOpen, onFocus}) {
  const entry = newest ? newestWaiting(waiting) : nextWaiting(waiting, openKey);
  if (!entry) return false;
  onOpen({gateway: entry.gateway, uid: entry.node.uid});
  if (entry.key === openKey) onFocus();
  return true;
}

/** As the PM rail orders: level, then the oldest attention, then the name. */
function inOrder(tree, gateway, memory) {
  const place = ({node}) => memory.get(keyOf({gateway, uid: node.uid})).tree;
  const compare = (a, b) =>
    rank(place(a).level) - rank(place(b).level) || older(place(a).since, place(b).since) || byName(a.node, b.node);
  return [...tree].sort(compare);
}

/** Its parent is gone: the gateway says so, or doesn't list it. */
const isOrphan = (node, names) => !!node.parent_gone || (!!node.parent && !names.has(node.parent));

/**
 * The rows of one gateway, top to bottom. FOLDED holds the keys of the PMs that hide what is below them; such a
 * row has the level of its whole subtree.
 */
export function rowsOf({gateway, nodes}, memory, folded) {
  const names = new Set(nodes.map((node) => node.name));
  const rows = [];
  const add = (branch, depth) => {
    const {node, children} = branch;
    const key = keyOf({gateway, uid: node.uid});
    const open = !folded.has(key);
    rows.push({
      key,
      node,
      depth,
      open,
      childCount: children.length,
      level: open ? attentionOf(node).level : worstLevel(branch),
      orphan: isOrphan(node, names),
    });
    if (open) for (const child of inOrder(children, gateway, memory)) add(child, depth + 1);
  };
  for (const root of inOrder(treeOf(nodes), gateway, memory)) add(root, 0);
  return rows;
}
