// The sidebar's tree: what sits under what, and in which order. The levels come from each node as the
// gateway judged it; nothing here works one out. No DOM, so node tests cover it.
import {attentionOf, LEVELS} from '/static/ui/session/attention-model.js';

/** A name can pass to another session, so a session is known by its gateway and uid. */
export const keyOf = ({gateway, uid}) => `${gateway}/${uid}`;

/** The session with KEY's gateway and uid, as the terminal pane wants it, or null. */
export function findSession(gateways, {gateway, uid}) {
  const own = gateways.find((g) => g.gateway === gateway);
  const node = own?.nodes.find((n) => n.uid === uid);
  if (!node) return null;
  return {gateway, gatewayLabel: own.label, uid, name: node.name, title: node.title};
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

const rank = (level) => LEVELS.indexOf(level);
const moreUrgent = (level, other) => (rank(other) < rank(level) ? other : level);

/** The most urgent level among a session and all below it, shells aside, as in the PM rail. */
function worstLevel({node, children}) {
  const below = children.filter((child) => child.node.kind !== 'shell').map(worstLevel);
  return below.reduce(moreUrgent, attentionOf(node).level);
}

/** Each branch of TREE and of everything below it. */
const branches = (tree) => tree.flatMap((branch) => [branch, ...branches(branch.children)]);

/**
 * Where each session sorts: {level, since} by key. MEMORY is what the call before returned. A session keeps its
 * entry until the level of its subtree changes, so activity or a new reason never moves a row.
 */
export function remember(memory, gateways) {
  const next = new Map();
  for (const {gateway, nodes} of gateways) {
    for (const branch of branches(treeOf(nodes))) {
      const key = keyOf({gateway, uid: branch.node.uid});
      const level = worstLevel(branch);
      const kept = memory.get(key);
      const since = attentionOf(branch.node).since || Infinity;
      next.set(key, kept?.level === level ? kept : {level, since});
    }
  }
  return next;
}

/** As the PM rail orders: level, then the oldest attention, then the name. */
function inOrder(tree, gateway, memory) {
  const place = ({node}) => memory.get(keyOf({gateway, uid: node.uid}));
  const compare = (a, b) =>
    rank(place(a).level) - rank(place(b).level) ||
    // Two sessions without a time are equal, though Infinity - Infinity is not 0.
    (place(a).since === place(b).since ? 0 : place(a).since - place(b).since) ||
    a.node.name.localeCompare(b.node.name, undefined, {numeric: true});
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
