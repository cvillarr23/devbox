import * as N from '../ui/needs-panel.js';
import {M, ws} from './state.js';
import {el, reconcile} from './dom.js';
import {select} from './index.js';
import {renderCard, lockedFor} from './prompt-cards.js';

// Needs me: the subtree's pending prompts, oldest first, then its open Needs-me items.
export function renderQueue() {
  const all = [];
  for (const n of M.descendants(ws.state.nodes, ws.state.root)) for (const p of n.prompts || []) all.push([n, p]);
  all.sort((a, b) => (a[1].created_at || 0) - (b[1].created_at || 0));
  renderQueueCards(all);
  renderNeeds(all.length);
  loadNeeds();
}

function renderQueueCards(all) {
  const head = 'Prompts · ' + all.length + ' · oldest first';
  reconcile(ws.promptBox, [...(all.length ? [{key: '#head', sig: head, build: () => { const g = el('div', undefined, 'dx-group'); g.append(el('div', head, 'gh')); return g; }}] : []),
    ...all.map(([n, p]) => ({key: n.name + '/' + p.id, sig: JSON.stringify([n.title, p, lockedFor(n)]), build: () => queueItem(n, p)}))]);
}

function queueItem(n, p) {
  const wrap = el('div', undefined, 'ws-queue-item');
  const open = el('button', 'Open ' + (n.title || n.name), 'btn');
  open.type = 'button';
  open.onclick = () => select(n.name);
  wrap.append(open, renderCard(p, n));
  return wrap;
}

// --- Needs-me items: the subtree's, read again whenever a session's needs rev moves ---------
let needsItems = null, needsRevs = '', needsLoading = false, needsAgain = false, needsRetry = null;
let needsBusy = false, needsShowDone = false, merging = null, needsNote = '', needsError = '';

// One read at a time; a rev that moves during it, or a write, asks for one more read after it.
async function loadNeeds() {
  const revs = N.treeRevs(ws.state.nodes, ws.state.root);
  if (revs === needsRevs && !needsAgain) return;
  if (needsLoading) { needsAgain = true; return; }
  needsLoading = true;
  needsAgain = false;
  clearTimeout(needsRetry);
  try {
    const r = await fetch('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/widgets/needs?scope=subtree');
    if (!r.ok) throw new Error('HTTP ' + r.status);
    needsItems = inTree((await r.json()).items);
    needsRevs = revs;
    needsError = '';
  } catch (e) {
    needsError = 'Could not load the Needs-me items (' + (e && e.message || e) + '). Retrying…';
    needsRetry = setTimeout(() => { needsAgain = true; loadNeeds(); }, 5000);
  } finally { needsLoading = false; }
  renderNeeds(M.promptCount(ws.state.nodes, ws.state.root));
  if (needsAgain) loadNeeds();
}

// The read goes ten levels down, the tree stream only as deep as this workspace shows: keep the
// items of the sessions the stream covers, so the list, its counts and its refreshes agree.
function inTree(items) {
  const shown = new Set(N.treeSessions(ws.state.nodes, ws.state.root));
  return items.filter((i) => shown.has(i.session));
}

// The panel's props: the open rows, the done ones when asked for, and what each control does.
function renderNeeds(prompts) {
  // The row picked with Merge… was closed or removed meanwhile: drop the pick so the normal controls return.
  if (merging && !N.rows(needsItems || []).some((r) => r.id === merging)) merging = null;
  N.renderPanel(ws.needsBox, {
    rows: needsItems && N.rows(needsItems), closed: needsShowDone ? N.closed(needsItems || []) : [], prompts, error: needsError, busy: needsBusy, note: needsNote,
    showDone: needsShowDone, merging, onRetry: () => { if (ws.mode === 'prompts') { needsAgain = true; loadNeeds(); } },
    onShowDone: (on) => { needsShowDone = on; renderNeeds(M.promptCount(ws.state.nodes, ws.state.root)); },
    onTick: tickNeeds, onDismiss: (row) => writeNeeds(N.stateOps(row.items, 'dismissed'), 'Dismissed.'), onMerge: mergeNeeds});
}

// Merge… picks a row, then the row to share its key with; null cancels.
function mergeNeeds(row, here) {
  if (needsBusy) return;  // keeps the picked row: a write is pending
  const first = here && N.rows(needsItems || []).find((r) => r.id === merging);
  merging = row && !here ? row.id : null;
  if (first) writeNeeds(N.mergeOps(first, row).ops, 'Merged.', 'One of them changed meanwhile, so nothing more was merged; the list was reloaded. Try again.');
  else renderNeeds(M.promptCount(ws.state.nodes, ws.state.root));
}

function tickNeeds(row, checked) {
  const n = row.items.length;
  writeNeeds(N.stateOps(row.items, checked ? 'done' : 'open'),
    checked ? (n > 1 ? 'Done: all ' + n + ' closed. ' : 'Done. ') + 'The agents that asked were told.' : 'Reopened.');
}

// Write OPS (by owning session) as the user, then read the list again whatever happened, so a
// failed or partly applied write shows its real outcome and the checkbox comes back.
async function writeNeeds(ops, done, conflict) {
  if (needsBusy) return;
  needsBusy = true;
  renderNeeds(M.promptCount(ws.state.nodes, ws.state.root));
  const failed = await N.apply(ops);
  needsBusy = false;
  needsNote = !failed ? done : failed.status === 409 && conflict ? conflict : 'Not saved: ' + ((failed.data && failed.data.error) || failed.status);
  needsAgain = true;
  await loadNeeds();
  renderNeeds(M.promptCount(ws.state.nodes, ws.state.root));
}
