import {M} from './state.js';
import {el} from './dom.js';

let prBadgeHook = null;
export const registerPrBadge = (fn) => { prBadgeHook = fn; };

export function dot(state_) {
  const d = el('span', M.GLYPH[state_] || '?', 'ws-dot');
  d.dataset.state = state_;
  return d;
}

// One badge per PR of the session (the PR block); a node from before `prs` existed has its one `pr`.
export function prSlot(node, where) {
  const slot = el('span', undefined, 'ws-pr');
  slot.dataset.slot = 'pr';
  for (const pr of M.prList(node)) {
    const made = prBadge(pr, node, where);
    if (made) slot.append(typeof made === 'string' ? document.createTextNode(made) : made);
  }
  return slot;
}

function prBadge(pr, node, where) {
  let made = null;
  if (prBadgeHook) {
    try { made = prBadgeHook(pr, node, where); } catch (e) { console.error(e); }
  }
  if (made !== null && made !== undefined) return made;
  const label = M.prLabel(pr);
  if (!label) return null;
  if (label.url) { made = el('a', label.text); made.href = label.url; made.target = '_blank'; made.rel = 'noopener'; }
  else made = el('span', label.text);
  made.className = 'ws-pr-label';
  made.title = label.title;
  return made;
}

export function workItemSlot(node) {
  const label = M.workItemLabel(node.work_item);
  if (!label) return null;
  let made;
  if (label.url) { made = el('a', label.text); made.href = label.url; made.target = '_blank'; made.rel = 'noopener'; }
  else made = el('span', label.text);
  made.className = 'ws-work-item';
  made.title = label.title;
  return made;
}
