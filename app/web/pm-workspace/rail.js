import * as N from '../ui/needs-panel.js';
import * as B from '../ui/board-panel.js';
import {M, ws} from './state.js';
import {el, action, post} from './dom.js';
import {dot, prSlot, workItemSlot} from './badges.js';
import {keepFocus, pruneMenus, sessionMenu} from './menus.js';
import {render, select, setUrl, showQueue, showBoard, showMessages} from './index.js';
import {openShell} from './child.js';
import {boardDecisions} from './board.js';
import {syncFrames} from './frames.js';

const expanded = new Set();

function railButton(label, active, onclick) {
  const b = el('button', undefined, 'ws-row');
  b.type = 'button';
  b.classList.toggle('active', active);
  b.onclick = onclick;
  if (label) b.append(label);
  return b;
}

export function renderRail() {
  const now = Date.now() / 1000;
  const out = document.createDocumentFragment();
  if (B.hasBoard(ws.state.nodes, ws.state.root)) out.append(boardRailRow());
  out.append(needsRailRow());
  const unread = M.messageThreads(ws.state).reduce((sum, t) => sum + t.unread, 0);
  const mb = railButton(null, ws.mode === 'messages', () => showMessages(null));
  mb.append(el('span', '✉', 'ws-dot'), el('span', 'Messages', 'ws-name'), el('span', unread ? String(unread) : '', 'ws-count'));
  out.append(mb);

  const rootNode = ws.state.nodes[ws.state.root];
  const pm = railButton(null, ws.mode === 'pm', () => select(null));
  pm.append(dot(rootNode.state), el('span', (rootNode.title || ws.state.root) + ' (this session)', 'ws-name'));
  out.append(pm);

  for (const row of M.railRows(ws.state, expanded)) {
    const n = row.node;
    const wrap = el('div', undefined, 'ws-item');
    wrap.style.paddingLeft = row.depth * 14 + 'px';
    if (row.descendants) {
      const t = el('button', row.open ? '▾' : '▸', 'ws-twist');
      t.type = 'button';
      t.title = row.open ? 'Collapse' : 'Expand ' + row.descendants + ' below';
      t.onclick = () => { if (expanded.has(row.name)) expanded.delete(row.name); else expanded.add(row.name); render(); };
      wrap.append(t);
    }
    const b = railButton(null, ws.mode === 'child' && ws.selected === row.name, () => select(row.name));
    b.dataset.child = row.name;
    b.append(dot(row.open || !row.descendants ? n.state : row.aggregateState));
    const main = el('span', undefined, 'ws-main');
    const top = el('span', undefined, 'ws-top');
    top.append(el('span', n.title || row.name, 'ws-name'));
    if ((n.prompts || []).length) top.append(el('span', '⚑ ' + n.prompts.length, 'ws-count'));
    if (n.unread) top.append(el('span', '✉ ' + n.unread, 'ws-count'));
    if (n.needs_open) {
      const needs = el('span', 'needs ' + n.needs_open, 'ws-count');
      needs.title = n.needs_open + ' open Needs-me item' + (n.needs_open === 1 ? '' : 's');
      top.append(needs);
    }
    if (n.last_remote_open) {
      const globe = el('span', '🌐');
      globe.title = 'Opened a page in the shared browser';
      top.append(globe);
    }
    main.append(top);
    const sub = el('span', undefined, 'ws-sub');
    sub.append(prSlot(n, 'rail'));
    const wi = workItemSlot(n);
    if (wi) sub.append(wi);
    const uc = window.devboxUsage && window.devboxUsage.chip(n.usage);
    if (uc) sub.append(uc);
    const when = M.ago(n.last_activity_at, now);
    if (when) sub.append(el('span', when));
    if (row.descendants && !row.open) sub.append(el('span', row.descendants + ' below: ' + row.aggregate));
    if (n.connection && n.connection !== 'connected') sub.append(el('span', n.connection));
    main.append(sub);
    b.append(main);
    wrap.append(b, sessionMenu(n, 'rail'));
    out.append(wrap);
  }
  out.append(el('div', 'Shells', 'ws-section'));
  for (const sh of M.shells(ws.state)) {
    const b = railButton(null, ws.mode === 'child' && ws.selected === sh.name, () => select(sh.name));
    b.dataset.child = sh.name;
    b.append(el('span', '>_', 'ws-dot'), el('span', sh.name, 'ws-name'));
    const item = el('div', undefined, 'ws-item');
    item.append(b, sessionMenu({...sh, kind: 'shell'}, 'rail'));
    out.append(item);
  }
  const actions = el('div', undefined, 'ws-rail-actions');
  actions.append(action('+ Shell', openShell), action('Adopt…', () => window.devboxMembership && devboxMembership.adopt(ws.ctx.pm)), action('+ New child…', () => { ws.selected = null; ws.mode = 'new'; setUrl(null); ws.ctx.onMode && ws.ctx.onMode(ws.mode); render(); syncFrames(); }));
  out.append(actions, mergePolicy());
  const open = M.lastRemoteOpen(ws.state);
  const br = railButton(null, !!ws.ctx.panel && !ws.ctx.panel.hidden, () => (ws.ctx.panel.hidden ? ws.ctx.showBrowser() : ws.ctx.hideBrowser()));
  br.dataset.tab = 'browser';
  br.append(el('span', '🌐', 'ws-dot'), el('span', 'Browser', 'ws-name'));
  if (open > ws.seenOpen && ws.ctx.panel.hidden) {
    const dot_ = el('span', '●', 'ws-count');
    dot_.title = 'A child opened a page here';
    br.append(dot_);
  }
  out.append(br);
  if (ws.state.ended.length) {
    const d = el('details', undefined, 'ws-ended');
    d.append(el('summary', 'Ended (' + ws.state.ended.length + ')'));
    for (const n of ws.state.ended) d.append(el('div', n.title || n.name, 'ws-sub'));
    out.append(d);
  }
  keepFocus(() => ws.rail.replaceChildren(out));
  pruneMenus();
}

// A work manager's first rail row: its board of efforts, with the decisions waiting once it has loaded.
function boardRailRow() {
  const b = railButton(null, ws.mode === 'board', showBoard);
  const n = boardDecisions();  // a stale count shows nothing
  b.append(el('span', '▦', 'ws-dot'), el('span', 'Board', 'ws-name'), el('span', n ? String(n) : '', 'ws-count'));
  if (n) b.title = n + ' decision' + (n === 1 ? '' : 's') + ' waiting on you';
  return b;
}

// The rail's first row: the subtree's prompts plus its open Needs-me items.
function needsRailRow() {
  const prompts = M.promptCount(ws.state.nodes, ws.state.root);
  const items = N.treeCount(ws.state.nodes, ws.state.root);
  const b = railButton(null, ws.mode === 'prompts', showQueue);
  const main = el('span', undefined, 'ws-main');
  const top = el('span', undefined, 'ws-top');
  top.append(el('span', 'Needs me', 'ws-name'), el('span', prompts + items ? String(prompts + items) : '', 'ws-count'));
  main.append(top);
  if (prompts + items) main.append(el('span', N.countText(prompts, items), 'ws-sub'));
  b.append(el('span', '⚑', 'ws-dot'), main);
  return b;
}

// The PM's merge policy: what devbox may do with its children's PRs. Built once, since the rail re-renders.
const POLICIES = {'off': 'Merge: off', 'auto-merge': 'Merge: GitHub auto-merge', 'merge-when-ready': 'Merge: when ready'};
let policyBox = null;
function mergePolicy() {
  if (policyBox) return policyBox;
  policyBox = el('label', undefined, 'ws-rail-actions');
  const pick = document.createElement('select');
  pick.title = "What devbox does with this PM's children's PRs once they are ready. Branch protection still applies.";
  for (const [value, label] of Object.entries(POLICIES)) pick.append(new Option(label, value));
  let current = 'off';
  pick.value = current;
  fetch('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/meta').then((r) => r.json())
    .then((m) => { current = m.merge_policy || 'off'; pick.value = current; }).catch(() => {});
  pick.onchange = async () => {
    const want = pick.value;
    const effect = {'auto-merge': 'turn on GitHub auto-merge for', 'merge-when-ready': 'merge, with the repository\'s default method,'}[want];
    if (effect && !confirm('Let devbox ' + effect + ' every ready PR of ' + ws.ctx.pm + "'s children, as you?")) { pick.value = current; return; }
    const r = await post('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/merge-policy', {policy: want});
    if (!r.ok) { alert('Could not change the merge policy: ' + ((r.data && r.data.error) || 'failed')); pick.value = current; return; }
    current = r.data.merge_policy;
    pick.value = current;
  };
  policyBox.append(pick);
  return policyBox;
}
