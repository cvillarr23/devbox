// The graph view's components: GraphCanvas (pan, zoom, fit), GraphNode, GraphEdge, GraphLegend,
// GraphFilters (layer chips) and GraphDetail (the selection panel). They draw what graph-model.js
// lays out and are built from the shared pieces (Dot, Badge, Progress, PR, WorkItem). A session's halo
// is its attention level (docs/design/attention.md): needs you, check soon, on track or idle.
import {useState, useEffect, useRef} from 'preact/hooks';
import {html, cx} from '../base/html.js';
import {Icon} from '../base/icons.js';
import {Badge, Dot, PR, PRBadge, WorkItem} from '../base/badge.js';
import {Progress} from '../base/progress.js';
import {FilterBar, Chip} from '../base/chip.js';
import {Seg} from '../base/fields.js';
import {IconButton, Button} from '../base/button.js';
import {Card} from '../containers/card.js';
import {Empty} from '../base/states.js';
import {Section} from '../containers/section.js';
import {sessionId, level, reasonText, endedText, progress, rollupText} from './graph-model.js';
import {List, Row} from '../containers/list.js';
import {get} from '../widgets/registry.js';
import {safeUrl} from '../base/safe-url.js';

const STATE_DOT = {waiting: 'waiting', working: 'accent', done: 'done'};
const STATE_TEXT = {waiting: 'needs you', working: 'working', idle: 'idle', done: 'done', ended: 'ended'};
const LEVEL_DOT = {needs: 'waiting', check: 'soon', ontrack: 'accent', idle: ''};
const LEVEL_TEXT = {needs: 'needs you', check: 'check soon', ontrack: 'on track', idle: 'idle'};
// The node's halo class for each level; on track has none.
const LEVEL_CLASS = {needs: 'waiting', check: 'soon', idle: 'quiet'};

// A session's dot: its level's tone once the gateway sends attention, else its state's.
const dotTone = (s) => (s.attention ? LEVEL_DOT[level(s)] : STATE_DOT[s.state]);
const stateText = (s) => (s.attention ? LEVEL_TEXT[level(s)] : STATE_TEXT[s.state] || s.state);
const PR_ICON = {open: 'pr', draft: 'prdraft', merged: 'merged', closed: 'prclosed'};
const CHECK_ICON = {pass: 'check', fail: 'x', pending: 'circle'};
// The buttons zoom between min and max; Fit may go below min, down to fitMin, so a wide graph fits a phone.
const ZOOM = {min: 0.4, max: 1.6, step: 0.1, fitMin: 0.1};

const box = (n) => ({left: n.x + 'px', top: n.y + 'px', width: n.w + 'px', height: n.h + 'px'});

function sessionLabel(n, pm) {
  const s = n.session,
    bar = progress(s);
  const parts = [
    `Session ${s.name}`,
    s.title,
    pm && 'PM',
    stateText(s),
    reasonText(s),
    rollupText(s.rollup) || (s.needs && `${s.needs} need you`),
    n.folded && `${n.folded} sessions folded`,
    bar && `${s.todo ? 'todo' : 'steps'} ${bar[0]} of ${bar[1]}`,
  ];
  return parts.filter(Boolean).join(', ');
}

// What the meta line says: when an ended session ended, why a live one needs you or should be checked,
// else its name.
const metaText = (s) =>
  s.ended ? `${s.name} · ${endedText(s)}` : (['needs', 'check'].includes(level(s)) && reasonText(s)) || s.name;
// A PM counts its descendants at the needs level; anyone else counts its open needs.
const needsCount = (s) => (s.rollup ? s.rollup.needs : s.needs) || 0;

function SessionNode({n, common}) {
  const s = n.session,
    pm = n.children > 0 || !!n.folded,
    bar = progress(s);
  return html`
    <button
      type="button"
      ...${common}
      class=${cx(common.class, LEVEL_CLASS[level(s)], pm && 'pm')}
      aria-label=${sessionLabel(n, pm)}
    >
      <span class="t">
        ${
          pm &&
          html`
            <${Badge} tone="accent">PM<//>
          `
        }
        <span class="tt">${s.title || s.name}</span>
        ${
          n.folded
            ? html`
                <${Badge}>+${n.folded}<//>
              `
            : null
        }
      </span>
      <span class="m">
        <${Dot} tone=${dotTone(s)} pulse=${level(s) === 'needs'} />
        <span class="nm">${metaText(s)}</span>
        ${
          needsCount(s)
            ? html`
                <${Badge} tone="waiting" icon="flag" title=${rollupText(s.rollup) || undefined}>${needsCount(s)}<//>
              `
            : null
        }
      </span>
      ${
        bar &&
        html`
          <${Progress} done=${bar[0]} total=${bar[1]} blocked=${s.blocked} thin label=${false} />
        `
      }
    </button>
  `;
}

function EpicNode({n, common}) {
  const r = n.rollup || {};
  const sums = [r.needs && `${r.needs} need you`, r.total && `${r.merged} of ${r.total} PRs merged`]
    .filter(Boolean)
    .join(', ');
  return html`
    <button
      type="button"
      ...${common}
      aria-label=${`Epic ${n.key}${n.epic.title ? ', ' + n.epic.title : ''}${sums ? ', ' + sums : ''}`}
      title=${n.epic.title || undefined}
    >
      <${Icon} n="board" />
      <span class="tt">${n.label}</span>
      <span class="sums">
        ${
          r.needs
            ? html`
                <${Badge} tone="waiting" icon="flag">${r.needs}<//>
              `
            : null
        }${
          r.total
            ? html`
                <span class="mono">${r.merged}/${r.total}</span>
              `
            : null
        }
      </span>
    </button>
  `;
}

const isSession = (n) => n.kind === 'session';

/** What a click on node N does: select it, or open it when it is already selected. */
export const nodeClick = (n, selected, onSelect, onOpen) => () => {
  if (selected && onOpen) onOpen(n);
  else if (onSelect) onSelect(n.id);
};

function SubagentNode({n, common}) {
  return html`
    <button type="button" ...${common} aria-label=${`Subagent ${n.label}`}>
      <${Icon} n="bot" />
      <span class="tt">${n.label}</span>
    </button>
  `;
}

function WorkItemNode({n, common}) {
  const jira = n.wi.kind === 'jira';
  return html`
    <button type="button" ...${common} aria-label=${`${jira ? 'Jira issue' : 'GitHub issue'} ${n.key}`}>
      <${Icon} n=${jira ? 'jira' : 'issue'} />
      <span class="tt">${n.label}</span>
    </button>
  `;
}

function PRNode({n, common}) {
  const pr = n.pr;
  const checks = pr.checks ? ', checks ' + pr.checks : '';
  return html`
    <button
      type="button"
      ...${common}
      title=${pr.title || undefined}
      aria-label=${`PR ${pr.repo}#${pr.n}, ${pr.state}${checks}`}
    >
      <span class=${cx('st', pr.state)}><${Icon} n=${PR_ICON[pr.state] || 'pr'} /></span>
      <span class="tt">${n.label}</span>
      ${
        pr.checks &&
        html`
          <span class=${cx('ck', pr.checks)}><${Icon} n=${CHECK_ICON[pr.checks]} size="13px" /></span>
        `
      }
    </button>
  `;
}

const NODES = {session: SessionNode, epic: EpicNode, subagent: SubagentNode, wi: WorkItemNode, pr: PRNode};

/** One node: a session, a work item, an epic, a PR, a subagent or a repo box. Every node but a repo
 * box is a button, so Tab reaches it; a click or Enter selects it, and another opens it (onOpen). */
export function GraphNode({n, selected, dim, onSelect, onOpen}) {
  if (n.kind === 'repo')
    return html`
      <div class="dx-gnode repo" style=${box(n)}><span class="rl">${n.label}</span></div>
    `;
  const common = {
    class: cx('dx-gnode', n.kind, n.hist && 'hist', selected && 'sel', dim && 'dim'),
    style: box(n),
    'aria-pressed': String(!!selected),
    onClick: nodeClick(n, selected, onSelect, onOpen),
  };
  return html`
    <${NODES[n.kind]} n=${n} common=${common} />
  `;
}

// A blocking link, between issues or between efforts on the board, is red; any other link is muted.
const blocking = (e) => e.kind === 'dep' || (e.kind === 'relates' && e.label === 'blocks');
const ARROWED = new Set(['relates', 'dep']);

// The marker at the end of edge E, or undefined for an edge without an arrow.
function arrowOf(e) {
  if (!ARROWED.has(e.kind)) return undefined;
  return blocking(e) ? 'url(#dx-garrow-bad)' : 'url(#dx-garrow)';
}

/** One edge: parent session (solid), works on or opened (light), part of an epic (dotted), a blocking
 * link (red, dashed, arrowed), any other link between issues (dashed, arrowed) and an earlier PM to the
 * one that took over (dashed). An edge to anything only ended sessions reach is greyed and dashed. */
export function GraphEdge({e, dim}) {
  if (e.kind === 'msg')
    return html`
      <${MessageEdge} e=${e} dim=${dim} />
    `;
  return html`
    <path
      class=${cx('dx-gedge', e.kind, blocking(e) && 'blocks', e.hist && 'hist', dim && 'dim')}
      d=${e.d}
      marker-end=${arrowOf(e)}
    >
      <title>${e.label || ''}</title>
    </path>
  `;
}

/** Two sessions that messaged each other: the count at the middle, an arrow at each end that was sent to and
 * the count per direction in the title. */
function MessageEdge({e, dim}) {
  const arrow = 'url(#dx-garrow-msg)';
  return html`
    <path
      class=${cx('dx-gedge', 'msg', dim && 'dim')}
      d=${e.d}
      marker-end=${e.forth ? arrow : undefined}
      marker-start=${e.back ? arrow : undefined}
    >
      <title>${e.label}</title>
    </path>
    ${
      e.at &&
      html`
        <text class=${cx('dx-gcount', dim && 'dim')} x=${e.at[0]} y=${e.at[1]}>${e.count}</text>
      `
    }
  `;
}

/** What LAYOUT draws, for the legend: which edge styles and halos appear. */
export function legendOf(layout) {
  const sessions = layout.nodes.filter(isSession).map((n) => n.session);
  return {
    blocks: layout.edges.some(blocking),
    relates: layout.edges.some((e) => e.kind === 'relates' && !blocking(e)),
    epic: layout.edges.some((e) => e.kind === 'epic'),
    soon: sessions.some((s) => level(s) === 'check'),
    messages: layout.edges.some((e) => e.kind === 'msg'),
    hist: layout.nodes.some((n) => n.hist),
    preceded: layout.edges.some((e) => e.kind === 'preceded'),
  };
}

// The legend in order: the mark's class, its text, and the flag of legendOf() that shows it (always, without one).
const LEGEND = [
  ['ln parent', 'parent session'],
  ['ln link', 'works on, opened'],
  ['ln epic', 'part of epic', 'epic'],
  ['ln blocks', 'blocks', 'blocks'],
  ['ln relates', 'relates to', 'relates'],
  ['ln msg', 'messages', 'messages'],
  ['ring waiting', 'needs you'],
  ['ring soon', 'check soon', 'soon'],
  ['ln preceded', 'preceded by', 'preceded'],
  ['ring hist', 'ended', 'hist'],
];

/** The legend. has: {blocks, relates, epic, soon, messages, hist, preceded} turns on the entries for what
 * the graph draws. */
export function GraphLegend({has = {}}) {
  const shown = LEGEND.filter(([, , flag]) => !flag || has[flag]);
  return html`
    <div class="dx-glegend" aria-label="Legend">
      ${shown.map(
        ([mark, text]) => html`
          <span key=${mark}>
            <i class=${mark}></i>
            ${text}
          </span>
        `,
      )}
    </div>
  `;
}

const KIND_LABELS = [
  ['session', 'Sessions'],
  ['wi', 'Work items'],
  ['pr', 'PRs'],
  ['repo', 'Repos'],
  ['epic', 'Epics'],
  ['links', 'Blocked-by'],
  ['subagent', 'Subagents'],
  ['messages', 'Messages'],
];

/** The layer chips, Needs me only, and an optional trailing control. counts: {kind: n}. */
export function GraphFilters({kinds, onKinds, counts = {}, needsOnly, onNeedsOnly, trailing}) {
  const options = [
    ...KIND_LABELS.map(([k, label]) => ({value: k, label, pressed: kinds[k], count: counts[k]})),
    {value: 'needs', label: 'Needs me only', icon: 'flag', pressed: needsOnly},
  ];
  const toggle = (v) => (v === 'needs' ? onNeedsOnly(!needsOnly) : onKinds({...kinds, [v]: !kinds[v]}));
  return html`
    <${FilterBar} multi label="Node types" options=${options} onChange=${toggle} trailing=${trailing} />
  `;
}

export const HISTORY_RANGES = ['7d', '30d', 'all'];

/** The History chip: off by default; on, it adds ended sessions, merged PRs and closed issues in RANGE
 * (7d, 30d or all), whose Seg sits beside it. range '' is off; onRange(range) turns it on, changes it or
 * ('') turns it off. */
export function GraphHistory({range, onRange, last = '7d'}) {
  return html`
    <span class="dx-ghistory">
      <${Chip} pressed=${!!range} icon="clock" onClick=${() => onRange(range ? '' : last)}>History<//>
      ${
        range &&
        html`
          <${Seg} size="sm" label="History range" options=${HISTORY_RANGES} value=${range} onChange=${onRange} />
        `
      }
    </span>
  `;
}

const clampZoom = (z) => Math.min(ZOOM.max, Math.max(ZOOM.min, Math.round(z * 100) / 100));

function LaneFold({name, folded, onToggle}) {
  const action = folded ? 'Unfold' : 'Fold';
  return html`
    <button
      type="button"
      class="ln-fold"
      aria-expanded=${String(!folded)}
      aria-label=${`${action} the ${name} lane`}
      onClick=${() => onToggle(name)}
    >
      <${Icon} n=${folded ? 'right' : 'chev'} />
      ${action}
    </button>
  `;
}

/** A lane's band behind its tree, named for its PM, with the PM's roll-up. A lane big enough to start
 * folded has a button that folds it to its PM or unfolds it again (fold: {big, collapsed, onToggle}).
 * The unnamed lane (nodes no session reaches) has no band. */
function GraphLane({lane, width, pm, fold}) {
  if (!lane.root) return null;
  const sums = pm && rollupText(pm.session.rollup);
  const foldable = fold && fold.big && fold.big.has(lane.root);
  return html`
    <div class="dx-glane" style=${{top: lane.y + 'px', height: lane.h + 'px', width: width + 'px'}}>
      <span class="ln-name">
        ${lane.root}
        ${
          sums &&
          html`
            <${Badge} tone=${pm.session.rollup.needs ? 'waiting' : 'soon'}>${sums}<//>
          `
        }
        ${
          foldable &&
          html`
            <${LaneFold} name=${lane.root} folded=${fold.collapsed.has(lane.root)} onToggle=${fold.onToggle} />
          `
        }
      </span>
    </div>
  `;
}

/** The scale that fits a W x H layout in the element: never above 1, and below the buttons' minimum when
 * that is what it takes to show every node. */
export function fitScale(el, layout) {
  if (!el || !layout.width) return 1;
  const fit = Math.min(1, (el.clientWidth - 24) / layout.width, (el.clientHeight - 24) / layout.height);
  return Math.max(ZOOM.fitMin, Math.floor(fit * 100) / 100);
}

function useFit(ref, layout) {
  const [fit, setFit] = useState(1);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const update = () => setFit(fitScale(el, layout));
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [layout.width, layout.height]);
  return fit;
}

/** Start a pan of EL for pointerdown E: a drag on the background scrolls EL (scrolling pans too); a drag
 * that starts on a node doesn't. The drag ends on pointerup, and also on pointercancel or a lost capture,
 * which is what the browser sends when it takes over a touch gesture. */
export function startPan(el, e) {
  if (!el || e.button !== 0 || e.target.closest('.dx-gnode:not(.repo)')) return;
  const start = {x: e.clientX, y: e.clientY, left: el.scrollLeft, top: el.scrollTop};
  const ends = ['pointerup', 'pointercancel', 'lostpointercapture'];
  const move = (m) => {
    el.scrollLeft = start.left - (m.clientX - start.x);
    el.scrollTop = start.top - (m.clientY - start.y);
  };
  const up = () => {
    el.removeEventListener('pointermove', move);
    ends.forEach((t) => el.removeEventListener(t, up));
    el.classList.remove('panning');
  };
  if (el.setPointerCapture) el.setPointerCapture(e.pointerId);
  el.classList.add('panning');
  el.addEventListener('pointermove', move);
  ends.forEach((t) => el.addEventListener(t, up));
}

function ArrowMarker({id, tone}) {
  return html`
    <marker
      id=${id}
      class=${tone}
      viewBox="0 0 10 10"
      refX="9"
      refY="5"
      markerWidth="6"
      markerHeight="6"
      orient="auto-start-reverse"
    >
      <path d="M0,0L10,5L0,10z" />
    </marker>
  `;
}

function GraphEdges({layout, dim}) {
  return html`
    <svg class="dx-gedges" width=${layout.width} height=${layout.height} aria-hidden="true">
      <defs>
        <${ArrowMarker} id="dx-garrow" />
        <${ArrowMarker} id="dx-garrow-bad" tone="bad" />
        <${ArrowMarker} id="dx-garrow-msg" tone="msg" />
      </defs>
      ${layout.edges.map(
        (e) => html`
          <${GraphEdge} key=${e.id} e=${e} dim=${dim(e.from) && dim(e.to)} />
        `,
      )}
    </svg>
  `;
}

/** Everything the layout places, drawn at SCALE: the edges, the lanes and the nodes over them. */
function GraphPlane({layout, scale, selected, onSelect, onOpen, fold, dim}) {
  const pms = new Map(layout.nodes.filter(isSession).map((n) => [n.session.name, n]));
  const size = {width: layout.width + 'px', height: layout.height + 'px'};
  const lane = (l) => html`
    <${GraphLane} key=${l.root} lane=${l} width=${layout.width} pm=${pms.get(l.root)} fold=${fold} />
  `;
  const node = (n) => html`
    <${GraphNode}
      key=${n.id}
      n=${n}
      selected=${selected === n.id}
      dim=${n.kind !== 'repo' && dim(n.id)}
      onSelect=${onSelect}
      onOpen=${onOpen}
    />
  `;
  return html`
    <div class="dx-gplane" style=${{...size, transform: `scale(${scale})`}}>
      <${GraphEdges} layout=${layout} dim=${dim} />
      ${(layout.lanes || []).map(lane)}${layout.nodes.map(node)}
    </div>
  `;
}

/** The zoom buttons. onZoom(scale) sets the scale; null goes back to the fitted one. */
function GraphZoom({scale, onZoom}) {
  const step = (d) => onZoom(clampZoom(scale + d));
  return html`
    <div class="dx-gzoom" role="group" aria-label="Zoom">
      <${IconButton} icon="minus" label="Zoom out" onClick=${() => step(-ZOOM.step)} disabled=${scale <= ZOOM.min} />
      <span class="pct" aria-live="polite">${Math.round(scale * 100)}%</span>
      <${IconButton} icon="plus" label="Zoom in" onClick=${() => step(ZOOM.step)} disabled=${scale >= ZOOM.max} />
      <${Button} size="sm" variant="ghost" onClick=${() => onZoom(null)}>Fit<//>
    </div>
  `;
}

/** The laid-out graph in a scrolling, zoomable plane. It starts fitted; zoom buttons and Fit sit in
 * its corner and the legend at its foot. dim(id) fades a node; Escape clears the selection. */
export function GraphCanvas({layout, selected, onSelect, onOpen, fold, dim = () => false, label = 'Session graph'}) {
  const ref = useRef(null);
  const fit = useFit(ref, layout);
  const [zoom, setZoom] = useState(null); // null follows the fitted scale
  const scale = zoom == null ? fit : zoom;
  const onKeyDown = (e) => {
    if (e.key === 'Escape' && onSelect) onSelect(null);
  };
  return html`
    <div class="dx-graph" onKeyDown=${onKeyDown}>
      <div
        class="dx-gcanvas"
        ref=${ref}
        role="group"
        aria-label=${label}
        onPointerDown=${(e) => startPan(ref.current, e)}
      >
        <div class="dx-gsize" style=${{width: layout.width * scale + 'px', height: layout.height * scale + 'px'}}>
          <${GraphPlane}
            layout=${layout}
            scale=${scale}
            selected=${selected}
            onSelect=${onSelect}
            onOpen=${onOpen}
            fold=${fold}
            dim=${dim}
          />
        </div>
      </div>
      <${GraphZoom} scale=${scale} onZoom=${setZoom} />
      <${GraphLegend} has=${legendOf(layout)} />
    </div>
  `;
}

// The session-card contract's props, without the graph's own fields.
const cardProps = (s) => ({
  name: s.name,
  title: s.title,
  state: s.state,
  wi: s.wi,
  todo: s.todo,
  blocked: s.blocked,
  needs: s.needs,
  age: s.age,
  prs: s.prs,
  ciWait: s.ciWait,
  model: s.model,
});

function SessionLine({s}) {
  return html`
    <div class="foot">
      <${Dot} tone=${dotTone(s)} />
      <span class="dx-sr">${stateText(s)}:${' '}</span>
      <span class="mono">${s.name}</span>
      <span>${s.title || ''}</span>
    </div>
  `;
}

// A button-styled link to an issue, epic or PR on GitHub or Jira, or nothing without a safe URL.
function ExternalLink({url, jira}) {
  const href = safeUrl(url);
  if (!href) return null;
  return html`
    <div class="foot">
      <span class="sp"></span>
      <a class="dx-btn sm" href=${href} target="_blank" rel="noopener noreferrer">
        <${Icon} n="ext" />
        ${jira ? 'Jira' : 'GitHub'}
      </a>
    </div>
  `;
}

const nodeOf = (graph, id) => graph.nodes.find((n) => n.id === id);

// The nodes whose KIND edges (any kind, without one) lead to node ID.
const sourcesOf = (graph, id, kind) =>
  graph.edges
    .filter((e) => e.to === id && (!kind || e.kind === kind))
    .map((e) => nodeOf(graph, e.from))
    .filter(Boolean);

// The PRs node ID links to.
const prsOf = (graph, id) =>
  graph.edges
    .filter((e) => e.from === id && e.kind === 'link')
    .map((e) => nodeOf(graph, e.to))
    .filter((n) => n && n.kind === 'pr');

// How link E between issues reads from issue ID's side.
function linkText(e, id) {
  if (e.label !== 'blocks') return 'Relates to';
  return e.from === id ? 'Blocks' : 'Blocked by';
}

function linkLine(graph, e, id) {
  const other = nodeOf(graph, e.from === id ? e.to : e.from);
  if (!other) return null;
  return html`
    <div class="foot" key=${e.id}>
      <${Icon} n=${e.label === 'blocks' ? 'alert' : 'split'} />
      ${linkText(e, id)}${' '}
      <${WorkItem} wi=${other.wi} />
    </div>
  `;
}

// The session nodes NODES under TITLE, or nothing without any.
function SessionLines({title, nodes}) {
  if (!nodes.length) return null;
  return html`
    <div class="st">${title}</div>
    ${nodes.map(
      (n) => html`
        <${SessionLine} key=${n.id} s=${n.session} />
      `,
    )}
  `;
}

// What a work item or an epic is, and its title when it has one.
function ItemIds({what, title}) {
  return html`
    <div class="ids">
      <span>${what}</span>
      ${
        title &&
        html`
          <span>${title}</span>
        `
      }
    </div>
  `;
}

function PRList({prs}) {
  if (!prs.length) return null;
  return html`
    <div class="prs">
      ${prs.map(
        (n) => html`
          <${PR} key=${n.id} pr=${n.pr} />
        `,
      )}
    </div>
  `;
}

function WorkItemDetail({graph, n}) {
  const jira = n.wi.kind === 'jira';
  const links = graph.edges.filter((e) => e.kind === 'relates' && (e.from === n.id || e.to === n.id));
  const title = html`
    <${WorkItem} wi=${n.wi} />
  `;
  return html`
    <${Card} title=${title}>
      <${ItemIds} what=${jira ? 'Jira issue, can span repos' : 'GitHub issue'} title=${n.wi.title} />
      <${SessionLines} title="Sessions" nodes=${sourcesOf(graph, n.id, 'link').filter(isSession)} />
      ${links.map((e) => linkLine(graph, e, n.id))}
      <${PRList} prs=${prsOf(graph, n.id)} />
      <${ExternalLink} url=${n.wi.url} jira=${jira} />
    <//>
  `;
}

function EpicRollup({rollup}) {
  const needs = html`
    <${Badge} tone="waiting" icon="flag">${rollup.needs} need you<//>
  `;
  const quiet = html`
    <${Badge}>nothing needs you<//>
  `;
  const merged = html`
    <${Badge} tone="merged" icon="merged">${rollup.merged}/${rollup.total} merged<//>
  `;
  return html`
    <div class="foot">${rollup.needs ? needs : quiet}${rollup.total ? merged : null}</div>
  `;
}

function EpicItems({items}) {
  if (!items.length) return null;
  return html`
    <div class="st">Items</div>
    <div class="foot">
      ${items.map(
        (n) => html`
          <${WorkItem} key=${n.id} wi=${n.wi} />
        `,
      )}
    </div>
  `;
}

function EpicDetail({graph, n}) {
  const title = html`
    <${WorkItem} wi=${n.epic} />
  `;
  return html`
    <${Card} title=${title}>
      <${ItemIds} what="Epic" title=${n.epic.title} />
      <${EpicRollup} rollup=${n.rollup || {}} />
      <${SessionLines} title="PM" nodes=${sourcesOf(graph, n.id, 'link').filter(isSession)} />
      <${EpicItems} items=${sourcesOf(graph, n.id, 'epic')} />
      <${ExternalLink} url=${n.epic.url} jira=${n.epic.kind === 'jira'} />
    <//>
  `;
}

// What a PR was opened for: its work item, or the session without one.
function OpenedFor({n}) {
  if (n.kind === 'wi')
    return html`
      <${WorkItem} wi=${n.wi} />
    `;
  return html`
    <span class="mono">${n.session.name}</span>
  `;
}

function PRDetail({graph, n}) {
  const from = sourcesOf(graph, n.id);
  const title = html`
    <${PR} pr=${n.pr} />
  `;
  const reasons = from.map(
    (x, i) => html`
      ${i ? ', ' : ''}
      <${OpenedFor} n=${x} />
    `,
  );
  return html`
    <${Card} title=${title}>
      <div class="ids">
        <span>${n.pr.repo}</span>
        <span>${n.pr.state}</span>
        ${
          n.pr.checks &&
          html`
            <span>checks ${n.pr.checks}</span>
          `
        }
      </div>
      ${
        from.length > 0 &&
        html`
          <div class="foot">For${' '}${reasons}</div>
        `
      }
      <${ExternalLink} url=${n.pr.url} />
    <//>
  `;
}

const DETAILS = {wi: WorkItemDetail, epic: EpicDetail, pr: PRDetail};

/** The selection panel: a session's card (through the session-card registry, with actions(session)),
 * a work item with its sessions, links and PRs, an epic with its roll-up and items, or a PR with what
 * it was opened for. */
export function GraphDetail({graph, id, actions}) {
  const n = id && nodeOf(graph, id);
  if (!n)
    return html`
      <${Empty} big title="Select a node" hint="Its card opens here." />
    `;
  if (n.kind === 'session') {
    const SessionCard = get('session-card');
    return html`
      <${SessionCard} session=${cardProps(n.session)} actions=${actions ? actions(n.session) : undefined} />
    `;
  }
  const Detail = DETAILS[n.kind];
  if (!Detail) return null;
  return html`
    <${Detail} graph=${graph} n=${n} />
  `;
}

// A click on a link inside a row (work item, PR) follows the link and does not also open the session.
// Only a real link counts: a work item without a URL renders an <a> with no href, and tapping it opens the row.
export const unlessLink = (fn) => (e) => {
  if (!e.target.closest('a[href]')) fn();
};

const blockedCount = (s) => (s.blocked === true ? 1 : Number(s.blocked) || 0);

// A PR pill that links to the PR when it has a URL, so a tap opens the PR, not the session.
function PRLink({pr, Pill}) {
  const url = safeUrl(pr.url);
  const pill = html`
    <${Pill} pr=${pr} />
  `;
  if (!url) return pill;
  return html`
    <a class="dx-gtree-pr" href=${url} target="_blank" rel="noopener noreferrer">${pill}</a>
  `;
}

// The reason badge on a phone row: shown for the levels that ask for you.
const REASON_TONE = {needs: 'waiting', check: 'soon'};

// Why the row asks for you, when it does.
function ReasonBadge({s}) {
  const tone = REASON_TONE[level(s)];
  const why = tone && reasonText(s);
  if (!why) return null;
  return html`
    <${Badge} tone=${tone}>${why}<//>
  `;
}

function BlockedByBadge({names}) {
  if (!names || !names.length) return null;
  const list = names.join(', ');
  return html`
    <${Badge} tone="bad" icon="alert" title=${'Blocked by ' + list}>⟵ ${list}<//>
  `;
}

function NeedsBadge({s}) {
  const count = needsCount(s);
  if (!count) return null;
  return html`
    <${Badge} tone="waiting" icon="flag">${count}<//>
  `;
}

// The agent's todo progress and how many of its items are blocked.
function TodoMeta({s}) {
  const progress =
    s.todo &&
    html`
      <span class="mono" title="Agent todo">${s.todo[0]}/${s.todo[1]}</span>
    `;
  const blocked = html`
    <${Badge} tone="bad" icon="alert">${blockedCount(s)} blocked<//>
  `;
  return html`
    ${progress}${s.blocked ? blocked : null}
  `;
}

function TreeRowMeta({s, blockedBy}) {
  const PRPill = get('pr-badge');
  const workItem =
    s.wi &&
    html`
      <${WorkItem} wi=${s.wi} />
    `;
  const ended = html`
    <${Badge}>${endedText(s)}<//>
  `;
  return html`
    <span class="mono">${s.name}</span>
    ${workItem}${s.ended ? ended : null}
    <${ReasonBadge} s=${s} />
    <${BlockedByBadge} names=${blockedBy} />
    <${NeedsBadge} s=${s} />
    <${TodoMeta} s=${s} />
    ${(s.prs || []).map(
      (pr) => html`
        <${PRLink} key=${pr.repo + pr.n} pr=${pr} Pill=${PRPill} />
      `,
    )}
  `;
}

function TreeRow({row, onOpen, blockedBy}) {
  const s = row.session;
  const lead = html`
    <${Dot} tone=${dotTone(s)} pulse=${level(s) === 'needs'} />
    <span class="dx-sr">${stateText(s)}</span>
  `;
  const title = html`
    <b>${s.title || s.name}</b>
  `;
  const meta = html`
    <${TreeRowMeta} s=${s} blockedBy=${blockedBy} />
  `;
  const trail =
    onOpen &&
    html`
      <${Icon} n="right" />
    `;
  return html`
    <div class=${cx('dx-gtree', s.ended && 'hist')} style=${{'--depth': row.depth}}>
      <${Row}
        onClick=${onOpen && unlessLink(() => onOpen(s))}
        lead=${lead}
        title=${title}
        meta=${meta}
        trail=${trail}
      />
    </div>
  `;
}

/** Rows of a root and its subtree, or of the standalone sessions, under one section. */
function TreeGroup({rows, title, badge, onOpen, blockers}) {
  return html`
    <${Section} title=${title} badge=${badge} heading=${2}>
      <${List}>
        ${rows.map(
          (r) => html`
            <${TreeRow}
              key=${sessionId(r.session)}
              row=${r}
              onOpen=${onOpen}
              blockedBy=${blockers.get(sessionId(r.session))}
            />
          `,
        )}
      <//>
    <//>
  `;
}

/** Tree rows as runs that each start at a root: the runs with children, and the roots standing alone. */
function groups(rows) {
  const runs = [];
  for (const r of rows) {
    if (r.depth === 0 || !runs.length) runs.push([r]);
    else runs[runs.length - 1].push(r);
  }
  const isAlone = (run) => run.length === 1;
  return {kept: runs.filter((run) => !isAlone(run)), alone: runs.filter(isAlone).flat()};
}

// A PM's badge, with its roll-up. A section head has little room, so the roll-up is a count there and the full line
// is its title.
function PMBadge({s}) {
  const sums = rollupText(s.rollup);
  const rollup =
    sums &&
    html`
      ${' '}
      <${Badge} tone=${s.rollup.needs ? 'waiting' : 'soon'} icon="flag" title=${sums}>
        ${s.rollup.needs || s.rollup.check || s.rollup.unreaped}
        <span class="dx-sr">${' '}${sums}</span>
      <//>
    `;
  return html`
    <${Badge} tone="accent">PM<//>
    ${rollup}
  `;
}

function IssueLinks({links}) {
  if (!links.length) return null;
  const item = (l) => {
    const lead = html`
      <${Icon} n=${l.label === 'blocks' ? 'alert' : 'split'} />
    `;
    const title = html`
      <${WorkItem} wi=${l.from.wi} />
      ${' '}${l.label}${' '}
      <${WorkItem} wi=${l.to.wi} />
    `;
    return html`
      <${Row} key=${l.from.id + l.to.id} lead=${lead} title=${title} />
    `;
  };
  return html`
    <${Section} title="Links between issues" heading=${2}>
      <${List}>${links.map(item)}<//>
    <//>
  `;
}

/** The phone's graph: an indented tree of rows, one section per root with children, then the links
 * between issues. rows come from graph-model tree(); links are the graph's relates edges with their
 * nodes; blockers is graph-model blockersOf(), what blocks each session. */
export function GraphTree({rows, links = [], blockers = new Map(), onOpen}) {
  if (!rows.length)
    return html`
      <${Empty} big title="No sessions to show." hint="Sessions you start show up here." />
    `;
  const {kept, alone} = groups(rows);
  const tree = (run) => {
    const pm = run[0].session;
    const badge = html`
      <${PMBadge} s=${pm} />
    `;
    return html`
      <${TreeGroup}
        key=${sessionId(pm)}
        rows=${run}
        onOpen=${onOpen}
        blockers=${blockers}
        title=${pm.title || pm.name}
        badge=${badge}
      />
    `;
  };
  return html`
    ${kept.map(tree)}
    ${
      alone.length > 0 &&
      html`
        <${TreeGroup}
          rows=${alone}
          title=${kept.length ? 'Other sessions' : 'Sessions'}
          onOpen=${onOpen}
          blockers=${blockers}
        />
      `
    }
    <${IssueLinks} links=${links} />
  `;
}
