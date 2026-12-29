// The work-manager board's pure parts. The gateway builds the board (the `board` operation,
// app/devbox/widgets/board.py); this turns it into what the components show, says when the
// PM workspace's tree stream moved enough to read it again, and builds the reorder write.
import {safeUrl} from '../../base/safe-url.js';
import {prStage} from '../activity/activity-model.js';

const PR_STATE = {draft: 'draft', merged: 'merged', closed: 'closed'};
const CHECKS = {SUCCESS: 'pass', FAILURE: 'fail', ERROR: 'fail', PENDING: 'pending', EXPECTED: 'pending'};

// A board PR ({ref: 'acme/web#412', lifecycle, url, checks}) as the PR component's props, or null.
export function prProps(pr) {
  const m = /^(.*)#(\d+)$/.exec(String((pr && pr.ref) || ''));
  if (!m) return null;
  const out = {repo: m[1], n: Number(m[2]), state: PR_STATE[pr.lifecycle] || 'open', url: safeUrl(pr.url) || undefined};
  if (pr.lifecycle === 'checks_failed') out.checks = 'fail';
  else if (CHECKS[pr.checks]) out.checks = CHECKS[pr.checks];
  const stage = prStage({type: 'pr', state: pr.lifecycle}); // the review stage the badge can't show
  if (stage) out.stage = stage;
  return out;
}

// The tree node states the status badge knows; a stream's 'unavailable' shows as idle.
const STATES = ['waiting', 'working', 'idle', 'done', 'ended'];
export const shownState = (state) => (STATES.includes(state) ? state : 'idle');

// Whether the session ROOT of the tree stream gets a board: it has a child that has children of
// its own (a work manager over PMs), or its board was ever written.
export function hasBoard(nodes, root) {
  const node = nodes && nodes[root];
  if (!node) return false;
  if (((node.widget_revs || {}).board || 0) > 0) return true;
  return (node.children || []).some(
    (c) =>
      nodes[c] &&
      nodes[c].kind !== 'shell' &&
      (nodes[c].children || []).some((g) => nodes[g] && nodes[g].kind !== 'shell'),
  );
}

// What the board shows of the tree stream, as one string: when it changes, read the board again.
// Usage, typing and activity times move every few seconds and are left out.
export function signature(nodes, root) {
  const out = [];
  const walk = (name, depth) => {
    const n = nodes[name];
    if (!n || depth > 3) return;
    const revs = n.widget_revs || {};
    out.push([
      name,
      n.uid,
      n.title,
      n.kind,
      n.state,
      n.connection,
      n.todo,
      n.needs_open,
      n.blockers,
      (n.prompts || []).map((p) => p.id),
      (n.prs || []).map((p) => [p.ref, p.lifecycle, p.checks]),
      revs.needs,
      revs.status,
      revs.board,
      n.children,
    ]);
    for (const c of n.children || []) walk(c, depth + 1);
  };
  walk(root, 0);
  return JSON.stringify(out);
}

// Whether DATA is a board the components can draw (a truncated or odd response is not).
export const isBoard = (data) =>
  !!data && Array.isArray(data.efforts) && Array.isArray(data.decisions) && Array.isArray(data.items);

// What an effort waits on the user for: its subtree's open Needs-me items plus pending prompts.
export const effortNeeds = (effort) => effort.needs_open + effort.prompts;

// The phone's one line for a PM's workers: "4 workers · 1 waiting · 1 blocker".
export function workerSummary(effort) {
  const ws = effort.workers || [];
  if (!ws.length) return 'No workers';
  const waiting = ws.filter((w) => w.state === 'waiting').length;
  const blocked = ws.reduce((sum, w) => sum + (w.blockers || 0), 0);
  return [
    ws.length + (ws.length === 1 ? ' worker' : ' workers'),
    waiting && waiting + ' waiting',
    blocked && blocked + (blocked === 1 ? ' blocker' : ' blockers'),
  ]
    .filter(Boolean)
    .join(' · ');
}

// The status block's line for a card: its state, else its goal, in one line.
export function statusLine(status) {
  const text = (status && (status.state || status.goal)) || '';
  return text.replace(/\s+/g, ' ').trim();
}

// An effort's heading: its PM's title, else the session name.
export const effortTitle = (effort) => effort.title || effort.session;

// The decision list's rows in the Needs-me model's row shape, so NeedRow renders and ticks them.
export function decisionRows(group) {
  return (group.rows || []).map((r) => {
    const items = r.items;
    return {
      id: items[0].session + '/' + items[0].id,
      key: r.key || '',
      kind: 'decide',
      items,
      sessions: [...new Set(items.map((i) => i.session))],
    };
  });
}

export const decisionCount = (board) =>
  board ? board.decisions.reduce((n, g) => n + g.rows.length + g.prompts.length, 0) : 0;

// The decision group's heading: the effort's title and priority, or "Across efforts".
export function groupLabel(group, board) {
  if (!group.session) return 'Across efforts';
  const effort = board.efforts.find((e) => e.session === group.session);
  return effort ? effortTitle(effort) + ' · P' + effort.priority : group.title || group.session;
}

// The efforts' names after moving the one at AT by DIR (-1 up, +1 down); null at an end.
export function moved(board, at, dir) {
  const names = board.efforts.map((e) => e.session);
  const to = at + dir;
  if (at < 0 || at >= names.length || to < 0 || to >= names.length) return null;
  [names[at], names[to]] = [names[to], names[at]];
  return names;
}

// The board widget's items for the order NAMES: every effort in that order (keeping an existing
// entry's id), then the entries of live PMs that are briefly not on the board (detached), then the
// dependencies. Entries for ended PMs drop out, as `devbox board order` drops them. The write sends
// the board's rev as base_rev.
export function orderItems(board, names) {
  const byName = new Map(board.efforts.map((e) => [e.session, e]));
  const stale = new Set(board.stale.map((i) => i.id));
  const entry = (e) => {
    const found = board.items.find((i) => i.kind === 'effort' && i.uid === e.uid);
    return {...(found || {}), kind: 'effort', effort: e.session, uid: e.uid};
  };
  const efforts = names
    .map((n) => byName.get(n))
    .filter(Boolean)
    .map(entry);
  const shown = new Set(efforts.map((e) => e.uid));
  const away = board.items.filter((i) => i.kind === 'effort' && !stale.has(i.id) && !shown.has(i.uid));
  const deps = board.items.filter((i) => i.kind === 'dep' && !stale.has(i.id));
  return [...efforts, ...away, ...deps];
}

// The efforts the board cannot name in a write: no uid, because the PM is ending or its record
// could not be read.
export function unnamed(board) {
  return board.efforts.filter((e) => !e.uid).map((e) => e.session);
}

// The note for a decision tick that failed at FAILED after the sessions in WRITTEN were saved.
// Status 0 is a lost response: the write may have committed, so the note doesn't claim it didn't.
export function partialNote(written, failed, error, status = null) {
  const head =
    status === 0
      ? 'No reply from devbox for ' +
        failed +
        ' (' +
        error +
        '): it may or may not be saved. The board was reloaded: check it.'
      : 'Not saved for ' + failed + ': ' + error + '.';
  return written.length ? head + ' Already closed (and their agents told): ' + written.join(', ') + '.' : head;
}

// Whether a board read at SIG still describes the tree now (CURRENT): a decision row ticked on an
// older one may name items that moved to another row.
export const boardIsCurrent = (sig, current) => !!sig && sig === current;
