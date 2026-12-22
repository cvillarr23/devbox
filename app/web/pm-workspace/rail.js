// The rail: Board, Needs me, Messages, this session, the child tree, shells, the rail's actions,
// the browser and what ended, drawn with the rail components into ctx.rail.
import * as N from '../ui/needs-panel.js';
import * as B from '../ui/board-panel.js';
import {html, render, registry, useState, useEffect, Badge, Dot, Icon, WorkItem, Select, Button, Empty, SessionActions, RailRow, RailGroup, RailActions, StateDot} from 'devbox/ui';
import {M, ws, isPhone} from './state.js';
import {post} from './dom.js';
import {confirmModal} from './confirm.js';
import {select, setUrl, showQueue, showBoard, showMessages, render as renderWorkspace} from './index.js';
import {openShell} from './child.js';
import {boardDecisions} from './board.js';
import {syncFrames} from './frames.js';

const expanded = new Set();
let railError = '';  // the last failed rail action (a ⋯ menu item, Adopt, + Shell), until the next one

export function renderRail() {
  render(html`<${Rail} now=${Date.now() / 1000}/>`, ws.rail);
}

// A rail action failed: say so at the top of the rail instead of an alert.
export function showRailError(message) {
  railError = message;
  renderRail();
}

function Rail({now}) {
  const root = ws.state.nodes[ws.state.root];
  const rows = M.railRows(ws.state, expanded);
  return html`${railError && html`<div role="alert"><${Empty} err title=${railError} action=${html`<${Button} size="sm" variant="ghost" onClick=${() => showRailError('')}>Dismiss<//>`}/></div>`}
    ${B.hasBoard(ws.state.nodes, ws.state.root) && html`<${BoardRow}/>`}
    <${NeedsRow}/><${MessagesRow}/>
    <${RailRow} lead=${html`<${StateDot} state=${root.state}/>`} title=${(root.title || ws.state.root) + ' (this session)'} current=${ws.mode === 'pm'} onClick=${() => select(null)}/>
    <${RailGroup} label="Children" count=${M.descendants(ws.state.nodes, ws.state.root).length}>${rows.map((row) => html`<${ChildRow} key=${row.name} row=${row} now=${now}/>`)}<//>
    <${RailGroup} label="Shells">${M.shells(ws.state).map((sh) => html`<${ShellRow} key=${sh.name} sh=${sh}/>`)}<//>
    <${RailActions}>
      <${Button} size="sm" icon="plus" onClick=${addShell}>Shell<//>
      <${Button} size="sm" onClick=${adopt}>Adopt…<//>
      <${Button} size="sm" icon="plus" onClick=${showNewChild}>New child…<//>
      <${MergePolicy}/><//>
    <${BrowserRow}/>
    ${ws.state.ended.length > 0 && html`<${RailGroup} label="Ended" count=${ws.state.ended.length} folded>${ws.state.ended.map((n) => html`<${EndedRow} key=${n.name} n=${n}/>`)}<//>`}`;
}

// A work manager's first rail row: its board of efforts, with the decisions waiting once it has loaded.
function BoardRow() {
  const n = boardDecisions();  // a stale count shows nothing
  return html`<${RailRow} lead=${html`<${Icon} n="board"/>`} title="Board" current=${ws.mode === 'board'} onClick=${showBoard}
    count=${n > 0 && html`<${Badge} tone="waiting">${n}<//>`} hint=${n ? n + ' decision' + (n === 1 ? '' : 's') + ' waiting on you' : undefined}/>`;
}

// The subtree's prompts plus its open Needs-me items.
function NeedsRow() {
  const prompts = M.promptCount(ws.state.nodes, ws.state.root);
  const items = N.treeCount(ws.state.nodes, ws.state.root);
  return html`<${RailRow} lead=${html`<span class="k-decide"><${Icon} n="flag"/></span>`} title="Needs me" current=${ws.mode === 'prompts'} onClick=${showQueue}
    count=${prompts + items > 0 && html`<${Badge} tone="waiting">${prompts + items}<//>`} meta=${prompts + items > 0 && N.countText(prompts, items)}/>`;
}

function MessagesRow() {
  const unread = M.messageThreads(ws.state).reduce((sum, t) => sum + t.unread, 0);
  return html`<${RailRow} lead=${html`<${Icon} n="message"/>`} title="Messages" current=${ws.mode === 'messages'} onClick=${() => showMessages(null)}
    count=${unread > 0 && html`<${Badge} tone="accent">${unread}<//>`}/>`;
}

// A child: its state (or, folded, the worst state below it), title, age, then what it has for you.
function ChildRow({row, now}) {
  const n = row.node;
  return html`<${RailRow} depth=${row.depth} lead=${html`<${StateDot} state=${row.open || !row.descendants ? n.state : row.aggregateState}/>`}
    title=${n.title || row.name} time=${M.ago(n.last_activity_at, now)} current=${ws.mode === 'child' && ws.selected === row.name} onClick=${() => select(row.name)}
    twisty=${row.descendants ? {open: row.open, count: row.descendants, onToggle: () => toggle(row.name)} : undefined}
    meta=${html`<${ChildMeta} row=${row} now=${now}/>`} todo=${todoOf(n)} blocked=${n.blockers || undefined} menu=${html`<${RowMenu} n=${n}/>`}/>`;
}

const todoOf = (n) => (n.todo && n.todo.total ? [n.todo.done, n.todo.total] : undefined);

function toggle(name) {
  if (expanded.has(name)) expanded.delete(name); else expanded.add(name);
  renderWorkspace();
}

// The meta line: name, then prompts, unread, needs, a shared-browser open, PRs, work item, usage, what is below and the connection.
function ChildMeta({row, now}) {
  const n = row.node;
  const prompts = (n.prompts || []).length;
  return html`<span class="mono">${row.name}</span>
    ${prompts > 0 && html`<${Badge} tone="waiting" title=${prompts + ' pending prompt' + (prompts === 1 ? '' : 's')}>⚑ ${prompts}<//>`}
    ${n.unread > 0 && html`<${Badge} tone="accent" title=${n.unread + ' unread message' + (n.unread === 1 ? '' : 's')}>✉ ${n.unread}<//>`}
    ${n.needs_open > 0 && html`<${Badge} tone="waiting" icon="flag" title=${n.needs_open + ' open Needs-me item' + (n.needs_open === 1 ? '' : 's')}>needs ${n.needs_open}<//>`}
    ${n.last_remote_open > 0 && html`<span title="Opened a page in the shared browser"><${Icon} n="globe"/><span class="dx-sr">opened a page in the shared browser</span></span>`}
    ${M.prList(n).map((pr, i) => html`<${PrPill} key=${i} pr=${pr}/>`)}
    <${RailWorkItem} item=${n.work_item}/><${Usage} usage=${n.usage} now=${now}/>
    ${row.descendants > 0 && !row.open && html`<span>${row.descendants} below: ${row.aggregate}</span>`}
    ${n.connection && n.connection !== 'connected' && html`<span>${n.connection}</span>`}`;
}

// A PR as the overridable pr-badge pill, linked when it has a URL; a PR without a ref shows nothing.
function PrPill({pr}) {
  const props = window.devboxHome.cardPr(pr);
  if (!props) return null;
  const Pill = registry.get('pr-badge');
  return props.url ? html`<a href=${props.url} target="_blank" rel="noopener noreferrer"><${Pill} pr=${props}/></a>` : html`<${Pill} pr=${props}/>`;
}

// The work item with its title, as the header shows it; the full label is its tooltip.
function RailWorkItem({item}) {
  const label = M.workItemLabel(item);
  if (!label) return null;
  return html`<span title=${label.title}><${WorkItem} wi=${{kind: item.provider === 'jira' ? 'jira' : 'github', ref: label.text, url: label.url || undefined}}/></span>`;
}

const USAGE_TONE = {good: 'done', bad: 'bad'};  // amber means "you", so a cooling cache stays neutral

function Usage({usage, now}) {
  const d = window.devboxUsage && window.devboxUsage.describe(usage, now * 1000);
  return d ? html`<${Badge} tone=${USAGE_TONE[d.tone]} title=${d.title}>${d.text}<//>` : null;
}

function ShellRow({sh}) {
  return html`<${RailRow} lead=${html`<${Icon} n="terminal"/>`} title=${sh.name} current=${ws.mode === 'child' && ws.selected === sh.name} onClick=${() => select(sh.name)}
    menu=${html`<${RowMenu} n=${{...sh, kind: 'shell'}}/>`}/>`;
}

// The session's ⋯ menu (Open, Terminal, Hand off, Restart, Kill).
function RowMenu({n}) {
  return html`<${SessionActions} session=${n} urls=${{terminal: M.terminalHref(n.name, ws.ctx.pm, isPhone())}}
    beforeInput=${(s) => ws.leases.event(s.name, 'blur')} onError=${showRailError}/>`;
}

function BrowserRow() {
  const open = !!ws.ctx.panel && !ws.ctx.panel.hidden;
  const fresh = M.lastRemoteOpen(ws.state) > ws.seenOpen && !open;
  return html`<${RailRow} lead=${html`<${Icon} n="globe"/>`} title="Browser" current=${open} onClick=${() => (open ? ws.ctx.hideBrowser() : ws.ctx.showBrowser())}
    count=${fresh && html`<span title="A child opened a page here"><${Dot} tone="accent"/><span class="dx-sr">A child opened a page here</span></span>`}/>`;
}

function EndedRow({n}) {
  return html`<${RailRow} ended lead=${html`<${Dot}/>`} title=${n.title || n.name} meta=${n.title && html`<span class="mono">${n.name}</span>`}/>`;
}

// Adopt… reads the sessions before its picker opens; a failed read shows on the rail.
async function adopt() {
  if (!window.devboxMembership) return;
  try { await devboxMembership.adopt(ws.ctx.pm); } catch (e) { showRailError('Could not adopt a session: ' + ((e && e.message) || 'network error')); }
}

async function addShell() {
  const error = await openShell();
  if (error) showRailError(error);
}

function showNewChild() {
  ws.selected = null;
  ws.mode = 'new';
  setUrl(null);
  ws.ctx.onMode && ws.ctx.onMode(ws.mode);
  renderWorkspace();
  syncFrames();
}

// The PM's merge policy: what devbox may do with its children's PRs.
const POLICIES = [{value: 'off', label: 'Merge: off'}, {value: 'auto-merge', label: 'Merge: GitHub auto-merge'}, {value: 'merge-when-ready', label: 'Merge: when ready'}];
const EFFECT = {'auto-merge': 'turn on GitHub auto-merge for', 'merge-when-ready': 'merge, with the repository\'s default method,'};

// The picker is off until the policy has loaded and while a change is being confirmed or saved, so
// changes never overlap and a cancelled or refused one goes back to what the server holds. A failed
// read is not taken for "off": the picker stays off and offers Retry until the policy is known.
function MergePolicy() {
  const [current, setCurrent] = useState(null);  // null until loaded
  const [pending, setPending] = useState(null);
  const [loadError, setLoadError] = useState('');
  const [again, setAgain] = useState(0);
  useEffect(() => {
    setLoadError('');
    loadPolicy().then(setCurrent, (e) => setLoadError('Could not read the merge policy (' + ((e && e.message) || 'network error') + ').'));
  }, [again]);
  const pick = async (want) => {
    setPending(want);
    const saved = await savePolicy(want);
    if (saved) setCurrent(saved);
    setPending(null);
  };
  return html`<${Select} value=${pending || current || 'off'} options=${POLICIES} onChange=${pick} label="Merge policy" disabled=${current === null || pending !== null}
    title="What devbox does with this PM's children's PRs once they are ready. Branch protection still applies."/>
    ${loadError && html`<div role="alert"><${Empty} err title=${loadError} action=${html`<${Button} size="sm" onClick=${() => setAgain(again + 1)}>Retry<//>`}/></div>`}`;
}

// The policy the server holds; rejects when it can't be read.
async function loadPolicy() {
  const r = await fetch('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/meta');
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return (await r.json()).merge_policy || 'off';
}

// Confirms a policy that merges, then saves it; resolves to the saved policy, or null when it was cancelled or refused.
async function savePolicy(want) {
  if (EFFECT[want] && !(await confirmModal('Let devbox ' + EFFECT[want] + ' every ready PR of ' + ws.ctx.pm + "'s children, as you?"))) return null;
  let r;
  try { r = await post('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/merge-policy', {policy: want}); } catch (e) { r = {ok: false, data: {error: (e && e.message) || 'network error'}}; }
  if (r.ok) return r.data.merge_policy;
  showRailError('Could not change the merge policy: ' + ((r.data && r.data.error) || 'failed'));
  return null;
}
