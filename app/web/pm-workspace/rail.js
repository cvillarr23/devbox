// The rail: Board, Needs me, Messages, Graph, this session, the child tree, shells, the rail's actions,
// the browser and what ended, drawn with the rail components into ctx.rail.
import * as N from '../ui/widgets/needs/needs-panel.js';
import * as B from '../ui/widgets/board/board-panel.js';
import {
  html,
  render,
  useState,
  useEffect,
  registry,
  Badge,
  CiWaitBadge,
  ContextBadge,
  Dot,
  Icon,
  Select,
  Button,
  Empty,
  RailRow,
  RailGroup,
  RailActions,
  RailFold,
  StateDot,
  LevelDot,
  LifecycleStrip,
  RollupBadge,
  Tip,
} from 'devbox/ui';
import {describe as describeUsage} from '../ui/session/usage-model.js';
import * as membership from '../ui/session/membership.js';
import {cardPr} from '../ui/session/home-model.js';
import {rollupView} from '../ui/session/attention-model.js';
import {M, ws} from './state.js';
import {PrPills, WorkItemPill, SessionMenu} from './pills.js';
import {post} from './dom.js';
import {confirmModal} from './confirm.js';
import {select, setUrl, showQueue, showBoard, showMessages, showGraph, render as renderWorkspace} from './index.js';
import {openShell} from './child.js';
import {boardDecisions} from './board.js';
import {syncFrames} from './frames.js';

const expanded = new Set();
let railError = ''; // the last failed rail action (a ⋯ menu item, Adopt, + Shell), until the next one

export function renderRail() {
  render(
    html`
      <${Rail} now=${Date.now() / 1000} />
    `,
    ws.rail,
  );
}

// A rail action failed: say so at the top of the rail instead of an alert.
export function showRailError(message) {
  railError = message;
  renderRail();
}

// What several rows share: "2 decisions", an icon as the lead, and a count that shows from 1.
const counted = (n, noun) => `${n} ${noun}${n === 1 ? '' : 's'}`;
const iconLead = (name) => html`
  <${Icon} n=${name} />
`;
const countBadge = (n, tone) =>
  n > 0 &&
  html`
    <${Badge} tone=${tone}>${n}<//>
  `;

// Below the widest layout, or folded, the rail is a column of dots (railView): the rows' leads and
// counts, with the actions and what ended left for the full rail. The phone's rail is a full-screen list.
function Rail({now}) {
  const {dots, foldable} = railView();
  const {nodes, root} = ws.state;
  const child = (row) => html`
    <${ChildRow} key=${row.name} row=${row} now=${now} dots=${dots} />
  `;
  const shell = (sh) => html`
    <${ShellRow} key=${sh.name} sh=${sh} dots=${dots} />
  `;
  return html`
    ${
      foldable &&
      html`
        <${RailFold} folded=${dots} onToggle=${() => ws.ctx.panes.toggleRail()} />
      `
    }
    ${
      railError &&
      html`
        <${RailError} dots=${dots} />
      `
    }
    ${
      B.hasBoard(nodes, root) &&
      html`
        <${BoardRow} dots=${dots} />
      `
    }
    <${NeedsRow} dots=${dots} />
    <${MessagesRow} dots=${dots} />
    <${GraphRow} dots=${dots} />
    <${RootRow} dots=${dots} />
    <${RailGroup} dots=${dots} label="Children" count=${M.descendants(nodes, root).length}>
      ${M.railRows(ws.state, expanded).map(child)}
    <//>
    <${RailGroup} dots=${dots} label="Shells">${M.shells(ws.state).map(shell)}<//>
    <${dots ? BrowserRow : FullRailEnd} dots=${dots} />
  `;
}

// The last failed action. As a dot it opens the full rail, which has the text and Dismiss.
function RailError({dots}) {
  if (dots) {
    const lead = html`
      <span class="k-blocker"><${Icon} n="alert" /></span>
    `;
    return html`
      <${RailRow} dots lead=${lead} title=${railError} onClick=${() => ws.ctx.panes.toggleRail()} />
    `;
  }
  const dismiss = html`
    <${Button} size="sm" variant="ghost" onClick=${() => showRailError('')}>Dismiss<//>
  `;
  return html`
    <div role="alert"><${Empty} err title=${railError} action=${dismiss} /></div>
  `;
}

// This session's own row.
function RootRow({dots}) {
  const root = ws.state.nodes[ws.state.root];
  const lead = html`
    <${StateDot} state=${root.state} />
  `;
  const rollup =
    !dots &&
    html`
      <${Rollup} rollup=${root.rollup} />
    `;
  return html`
    <${RailRow}
      dots=${dots}
      lead=${lead}
      title=${(root.title || ws.state.root) + ' (this session)'}
      current=${ws.mode === 'pm'}
      onClick=${() => select(null)}
      count=${rollup}
    />
  `;
}

// How the panes draw the rail; a page without them (or the phone) gets the full rail with no fold.
function railView() {
  const p = ws.ctx.panes;
  if (!p || p.layout === 'phone') return {dots: false, foldable: false};
  return {dots: p.railView().dots, foldable: true};
}

// The full rail's actions, browser row and what ended.
function FullRailEnd() {
  return html`
    <${RailActions}>
      <${Button} size="sm" icon="plus" onClick=${addShell}>Shell<//>
      <${Button} size="sm" onClick=${adopt}>Adopt…<//>
      <${Button} size="sm" icon="plus" onClick=${showNewChild}>New child…<//>
      <${MergePolicy} />
    <//>
    <${BrowserRow} />
    ${
      ws.state.ended.length > 0 &&
      html`
        <${RailGroup} label="Ended" count=${ws.state.ended.length} folded>
          ${ws.state.ended.map(
            (n) => html`
              <${EndedRow} key=${n.name} n=${n} />
            `,
          )}
        <//>
      `
    }
  `;
}

// A work manager's first rail row: its board of efforts, with the decisions waiting once it has loaded.
function BoardRow({dots}) {
  const n = boardDecisions(); // a stale count shows nothing
  return html`
    <${RailRow}
      dots=${dots}
      lead=${iconLead('board')}
      title="Board"
      current=${ws.mode === 'board'}
      onClick=${showBoard}
      count=${countBadge(n, 'waiting')}
      hint=${n ? counted(n, 'decision') + ' waiting on you' : undefined}
    />
  `;
}

// The subtree's prompts plus its open Needs-me items.
function NeedsRow({dots}) {
  const prompts = M.promptCount(ws.state.nodes, ws.state.root);
  const items = N.treeCount(ws.state.nodes, ws.state.root);
  const total = prompts + items;
  const lead = html`
    <span class="k-decide"><${Icon} n="flag" /></span>
  `;
  return html`
    <${RailRow}
      dots=${dots}
      lead=${lead}
      title="Needs me"
      current=${ws.mode === 'prompts'}
      onClick=${showQueue}
      count=${countBadge(total, 'waiting')}
      meta=${total > 0 && N.countText(prompts, items)}
    />
  `;
}

function MessagesRow({dots}) {
  const unread = M.messageThreads(ws.state).reduce((sum, t) => sum + t.unread, 0);
  return html`
    <${RailRow}
      dots=${dots}
      lead=${iconLead('message')}
      title="Messages"
      current=${ws.mode === 'messages'}
      onClick=${() => showMessages(null)}
      count=${countBadge(unread, 'accent')}
    />
  `;
}

// A PM's roll-up ("3 need you · 1 unreaped"), named in a Tip; nothing without children.
function Rollup({rollup}) {
  const v = rollupView(rollup);
  if (!v) return null;
  const {needs, check, unreaped} = rollup;
  const text =
    `Below this session: ${needs || 0} need you, ${check || 0} to check soon, ` +
    `of them ${unreaped || 0} done and not killed yet`;
  return html`
    <${Tip} text=${text} label=${v.text} align="end" side="bottom"><${RollupBadge} rollup=${rollup} /><//>
  `;
}

// This PM's subtree on the graph: who needs you, who is blocked on what, how its epic stands.
function GraphRow({dots}) {
  return html`
    <${RailRow}
      dots=${dots}
      lead=${iconLead('graph')}
      title="Graph"
      current=${ws.mode === 'graph'}
      onClick=${showGraph}
    />
  `;
}

// A child's dot: its attention level, or its state without an attention block. A folded child shows the most
// urgent of what is below it too.
function ChildDot({row}) {
  const own = row.open || !row.descendants;
  if (row.node.attention)
    return html`
      <${LevelDot} level=${own ? row.level : row.groupLevel} />
    `;
  return html`
    <${StateDot} state=${own ? row.node.state : row.aggregateState} />
  `;
}

const cardPrs = (n) => M.prList(n).map(cardPr).filter(Boolean);

// A child: its dot, title, age, then the reason and what else it has for you. The current row also shows its
// lifecycle strip. As a dot, its prompts and open Needs-me items are the count over the dot.
function ChildRow({row, now, dots}) {
  const n = row.node;
  const waiting = (n.prompts || []).length + (n.needs_open || 0);
  const current = ws.mode === 'child' && ws.selected === row.name;
  const twisty = {open: row.open, count: row.descendants, onToggle: () => toggle(row.name)};
  const lead = html`
    <${ChildDot} row=${row} />
  `;
  const meta = html`
    <${ChildMeta} row=${row} now=${now} />
  `;
  const strip =
    current &&
    !dots &&
    n.attention &&
    html`
      <${LifecycleStrip} att=${n.attention} prs=${cardPrs(n)} />
    `;
  const menu = html`
    <${SessionMenu} n=${n} />
  `;
  return html`
    <${RailRow}
      dots=${dots}
      count=${dots && countBadge(waiting, 'waiting')}
      depth=${row.depth}
      lead=${lead}
      title=${n.title || row.name}
      time=${M.ago(n.last_activity_at, now)}
      current=${current}
      onClick=${() => select(row.name)}
      twisty=${row.descendants ? twisty : undefined}
      meta=${meta}
      todo=${!n.attention && todoOf(n)}
      blocked=${n.blockers || undefined}
      detail=${strip}
      menu=${menu}
    />
  `;
}

const todoOf = (n) => (n.todo && n.todo.total ? [n.todo.done, n.todo.total] : undefined);

function toggle(name) {
  if (expanded.has(name)) expanded.delete(name);
  else expanded.add(name);
  renderWorkspace();
}

// The meta line: name, the reason (or, without an attention block, prompts, CI wait and needs), unread, a
// shared-browser open, PRs, work item, usage, what is below (a PM's roll-up) and the connection.
function ChildMeta({row, now}) {
  const n = row.node;
  const Lead = n.attention ? ReasonMeta : PromptMeta;
  return html`
    <span class="mono">${row.name}</span>
    <${Lead} n=${n} now=${now} />
    ${
      n.last_remote_open > 0 &&
      html`
        <span title="Opened a page in the shared browser">
          <${Icon} n="globe" />
          <span class="dx-sr">opened a page in the shared browser</span>
        </span>
      `
    }
    <${PrPills} node=${n} />
    <${WorkItemPill} item=${n.work_item} />
    <${Usage} usage=${n.usage} now=${now} />
    <${ContextBadge} context=${contextOf(n.usage)} />
    <${Below} row=${row} />
    ${
      n.connection &&
      n.connection !== 'connected' &&
      html`
        <span>${n.connection}</span>
      `
    }
  `;
}

function ReasonMeta({n, now}) {
  const Reason = registry.get('attention-reason');
  return html`
    <${Reason} att=${n.attention} todo=${todoOf(n)} prs=${cardPrs(n)} now=${now * 1000} />
    <${Unread} count=${n.unread} />
  `;
}

function PromptMeta({n, now}) {
  const prompts = (n.prompts || []).length;
  return html`
    ${
      prompts > 0 &&
      html`
        <${Badge} tone="waiting" title=${counted(prompts, 'pending prompt')}>⚑ ${prompts}<//>
      `
    }
    ${
      n.state !== 'waiting' &&
      html`
        <${CiWaitBadge} ciWait=${n.ci_wait} now=${now} />
      `
    }
    <${Unread} count=${n.unread} />
    ${
      n.needs_open > 0 &&
      html`
        <${Badge} tone="waiting" icon="flag" title=${counted(n.needs_open, 'open Needs-me item')}>
          needs ${n.needs_open}
        <//>
      `
    }
  `;
}

function Unread({count}) {
  if (!(count > 0)) return null;
  return html`
    <${Badge} tone="accent" title=${counted(count, 'unread message')}>✉ ${count}<//>
  `;
}

// What is below a child: a PM's roll-up, or a folded child's states.
function Below({row}) {
  const n = row.node;
  if (!(row.descendants > 0)) return null;
  if (n.attention && n.rollup)
    return html`
      <${Rollup} rollup=${n.rollup} />
    `;
  if (row.open) return null;
  return html`
    <span>${row.descendants} below: ${row.aggregate}</span>
  `;
}

const USAGE_TONE = {good: 'done', bad: 'bad'}; // amber means "you", so a cooling cache stays neutral

const contextOf = (u) => (u && u.level ? {level: u.level, pct: u.pct, turnCost: u.turn_cost} : null);

function Usage({usage, now}) {
  const d = describeUsage(usage, now * 1000);
  if (!d) return null;
  return html`
    <${Badge} tone=${USAGE_TONE[d.tone]} title=${d.title}>${d.text}<//>
  `;
}

function ShellRow({sh, dots}) {
  const menu = html`
    <${SessionMenu} n=${{...sh, kind: 'shell'}} />
  `;
  return html`
    <${RailRow}
      dots=${dots}
      lead=${iconLead('terminal')}
      title=${sh.name}
      current=${ws.mode === 'child' && ws.selected === sh.name}
      onClick=${() => select(sh.name)}
      menu=${menu}
    />
  `;
}

function BrowserRow({dots}) {
  const open = !!ws.ctx.panel && !ws.ctx.panel.hidden;
  const fresh = M.lastRemoteOpen(ws.state) > ws.seenOpen && !open;
  const news =
    fresh &&
    html`
      <span title="A child opened a page here">
        <${Dot} tone="accent" />
        <span class="dx-sr">A child opened a page here</span>
      </span>
    `;
  return html`
    <${RailRow}
      dots=${dots}
      lead=${iconLead('globe')}
      title="Browser"
      current=${open}
      onClick=${() => (open ? ws.ctx.hideBrowser() : ws.ctx.showBrowser())}
      count=${news}
    />
  `;
}

function EndedRow({n}) {
  const dot = html`
    <${Dot} />
  `;
  const name =
    n.title &&
    html`
      <span class="mono">${n.name}</span>
    `;
  return html`
    <${RailRow} ended lead=${dot} title=${n.title || n.name} meta=${name} />
  `;
}

const reasonOf = (e) => (e && e.message) || 'network error';

// Adopt… reads the sessions before its picker opens; a failed read shows on the rail.
async function adopt() {
  try {
    await membership.adopt(ws.ctx.pm);
  } catch (e) {
    showRailError('Could not adopt a session: ' + reasonOf(e));
  }
}

async function addShell() {
  const error = await openShell();
  if (error) showRailError(error);
}

function showNewChild() {
  ws.selected = null;
  ws.mode = 'new';
  setUrl(null);
  if (ws.ctx.onMode) ws.ctx.onMode(ws.mode);
  renderWorkspace();
  syncFrames();
}

// The PM's merge policy: what devbox may do with its children's PRs.
const POLICIES = [
  {value: 'off', label: 'Merge: off'},
  {value: 'auto-merge', label: 'Merge: GitHub auto-merge'},
  {value: 'merge-when-ready', label: 'Merge: when CI is green'},
  {value: 'merge-on-pm-ok', label: "Merge: after the PM's OK"},
];
// What each policy waits for, shown under the menu.
const WAITS_FOR = {
  off: 'devbox never merges.',
  'auto-merge': "GitHub merges once the repository's requirements pass. No PM OK.",
  'merge-when-ready': 'Merges when CI is green. No review unless the repository requires one.',
  'merge-on-pm-ok': "Merges when CI is green and the PM OK'd the head commit.",
};
const EFFECT = {
  'auto-merge': 'turn on GitHub auto-merge for',
  'merge-when-ready': "merge, with the repository's default method,",
  'merge-on-pm-ok': "merge, with the repository's default method and after the PM's OK,",
};

// The picker is off until the policy has loaded and while a change is being confirmed or saved, so
// changes never overlap and a cancelled or refused one goes back to what the server holds. A failed
// read is not taken for "off": the picker stays off and offers Retry until the policy is known.
function MergePolicy() {
  const [current, setCurrent] = useState(null); // null until loaded
  const [pending, setPending] = useState(null);
  const [loadError, setLoadError] = useState('');
  const [again, setAgain] = useState(0);
  useEffect(() => {
    setLoadError('');
    loadPolicy().then(setCurrent, (e) => setLoadError(`Could not read the merge policy (${reasonOf(e)}).`));
  }, [again]);
  const pick = async (want) => {
    setPending(want);
    const saved = await savePolicy(want);
    if (saved) setCurrent(saved);
    setPending(null);
  };
  const retry = html`
    <${Button} size="sm" onClick=${() => setAgain(again + 1)}>Retry<//>
  `;
  return html`
    <${Select}
      value=${pending || current || 'off'}
      options=${POLICIES}
      onChange=${pick}
      label="Merge policy"
      disabled=${current === null || pending !== null}
      title="What devbox does with this PM's children's PRs once they are ready. Branch protection still applies."
    />
    ${
      current &&
      html`
        <div class="dx-rr-note">${WAITS_FOR[pending || current]}</div>
      `
    }
    ${
      loadError &&
      html`
        <div role="alert"><${Empty} err title=${loadError} action=${retry} /></div>
      `
    }
  `;
}

// The policy the server holds; rejects when it can't be read.
async function loadPolicy() {
  const r = await fetch('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/meta');
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return (await r.json()).merge_policy || 'off';
}

// Whether the user lets devbox do what the policy WANT does; one that merges nothing needs no question.
function allowed(want) {
  if (!EFFECT[want]) return true;
  const caveat = want === 'merge-on-pm-ok' ? ' A PR with GitHub auto-merge already on can still merge without it.' : '';
  return confirmModal(`Let devbox ${EFFECT[want]} every ready PR of ${ws.ctx.pm}'s children, as you?${caveat}`);
}

// Confirms a policy that merges, then saves it; resolves to the saved policy, or null when it was cancelled or refused.
async function savePolicy(want) {
  if (!(await allowed(want))) return null;
  let r;
  try {
    r = await post('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/merge-policy', {policy: want});
  } catch (e) {
    r = {ok: false, data: {error: reasonOf(e)}};
  }
  if (r.ok) return r.data.merge_policy;
  showRailError('Could not change the merge policy: ' + ((r.data && r.data.error) || 'failed'));
  return null;
}
