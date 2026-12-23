// The graph view's components: GraphCanvas (pan, zoom, fit), GraphNode, GraphEdge, GraphLegend,
// GraphFilters (node-type chips) and GraphDetail (the selection panel). They draw what
// graph-model.js lays out and are built from the shared pieces (Dot, Badge, Progress, PR, WorkItem).
import {useState, useEffect, useRef} from 'preact/hooks';
import {html, cx} from '../base/html.js';
import {Icon} from '../base/icons.js';
import {Badge, Dot, PR, PRBadge, WorkItem} from '../base/badge.js';
import {Progress} from '../base/progress.js';
import {FilterBar} from '../base/chip.js';
import {IconButton, Button} from '../base/button.js';
import {Card} from '../containers/card.js';
import {Empty} from '../base/states.js';
import {Section} from '../containers/section.js';
import {sessionId} from './graph-model.js';
import {List, Row} from '../containers/list.js';
import {get} from '../widgets/registry.js';
import {safeUrl} from '../base/safe-url.js';

const STATE_DOT = {waiting: 'waiting', working: 'accent', done: 'done'};
const STATE_TEXT = {waiting: 'needs you', working: 'working', idle: 'idle', done: 'done', ended: 'ended'};
const PR_ICON = {open: 'pr', draft: 'prdraft', merged: 'merged', closed: 'prclosed'};
const CHECK_ICON = {pass: 'check', fail: 'x', pending: 'circle'};
// The buttons zoom between min and max; Fit may go below min, down to fitMin, so a wide graph fits a phone.
const ZOOM = {min: 0.4, max: 1.6, step: 0.1, fitMin: 0.1};

const box = (n) => ({left: n.x + 'px', top: n.y + 'px', width: n.w + 'px', height: n.h + 'px'});

function sessionLabel(s, pm) {
  const parts = [`Session ${s.name}`, s.title, pm && 'PM', STATE_TEXT[s.state] || s.state, s.needs && `${s.needs} need you`, s.todo && `todo ${s.todo[0]} of ${s.todo[1]}`];
  return parts.filter(Boolean).join(', ');
}

function SessionNode({n, common}) {
  const s = n.session, pm = n.children > 0;
  return html`<button type="button" ...${common} class=${cx(common.class, s.state === 'waiting' && 'waiting', pm && 'pm')} aria-label=${sessionLabel(s, pm)}>
    <span class="t">${pm && html`<${Badge} tone="accent">PM<//>`}<span class="tt">${s.title || s.name}</span></span>
    <span class="m"><${Dot} tone=${STATE_DOT[s.state]} pulse=${s.state === 'waiting'}/><span class="nm">${s.name}</span>${s.needs ? html`<${Badge} tone="waiting" icon="flag">${s.needs}<//>` : null}</span>
    ${s.todo && html`<${Progress} done=${s.todo[0]} total=${s.todo[1]} blocked=${s.blocked} thin label=${false}/>`}</button>`;
}

/** One node: a session, a work item, a PR or a repo box. Every node but a repo box is a button, so Tab
 * reaches it and Enter selects it. */
export function GraphNode({n, selected, dim, onSelect}) {
  if (n.kind === 'repo') return html`<div class="dx-gnode repo" style=${box(n)}><span class="rl">${n.label}</span></div>`;
  const common = {class: cx('dx-gnode', n.kind, selected && 'sel', dim && 'dim'), style: box(n), 'aria-pressed': String(!!selected), onClick: () => onSelect && onSelect(n.id)};
  if (n.kind === 'session') return html`<${SessionNode} n=${n} common=${common}/>`;
  if (n.kind === 'wi') {
    const jira = n.wi.kind === 'jira';
    return html`<button type="button" ...${common} aria-label=${`${jira ? 'Jira issue' : 'GitHub issue'} ${n.key}`}><${Icon} n=${jira ? 'jira' : 'issue'}/><span class="tt">${n.label}</span></button>`;
  }
  const pr = n.pr;
  return html`<button type="button" ...${common} title=${pr.title || undefined} aria-label=${`PR ${pr.repo}#${pr.n}, ${pr.state}${pr.checks ? ', checks ' + pr.checks : ''}`}>
    <span class=${cx('st', pr.state)}><${Icon} n=${PR_ICON[pr.state] || 'pr'}/></span><span class="tt">${n.label}</span>
    ${pr.checks && html`<span class=${cx('ck', pr.checks)}><${Icon} n=${CHECK_ICON[pr.checks]} size="13px"/></span>`}</button>`;
}

/** One edge: parent session (solid), works on or opened (light) and a link between issues (dashed, arrowed). */
export function GraphEdge({e, dim}) {
  return html`<path class=${cx('dx-gedge', e.kind, dim && 'dim')} d=${e.d} marker-end=${e.kind === 'relates' ? 'url(#dx-garrow)' : undefined}><title>${e.label || ''}</title></path>`;
}

export function GraphLegend({links}) {
  return html`<div class="dx-glegend" aria-label="Legend"><span><i class="ln parent"></i>parent session</span><span><i class="ln link"></i>works on, opened</span>
    ${links && html`<span><i class="ln relates"></i>blocks, relates to</span>`}<span><${Dot} tone="waiting"/>needs you</span></div>`;
}

const KIND_LABELS = [['session', 'Sessions'], ['wi', 'Work items'], ['pr', 'PRs'], ['repo', 'Repos']];

/** The node-type chips, Needs me only, and an optional trailing control. counts: {kind: n}. */
export function GraphFilters({kinds, onKinds, counts = {}, needsOnly, onNeedsOnly, trailing}) {
  const options = [...KIND_LABELS.map(([k, label]) => ({value: k, label, pressed: kinds[k], count: counts[k]})),
    {value: 'needs', label: 'Needs me only', icon: 'flag', pressed: needsOnly}];
  const toggle = (v) => (v === 'needs' ? onNeedsOnly(!needsOnly) : onKinds({...kinds, [v]: !kinds[v]}));
  return html`<${FilterBar} multi label="Node types" options=${options} onChange=${toggle} trailing=${trailing}/>`;
}

const clampZoom = (z) => Math.min(ZOOM.max, Math.max(ZOOM.min, Math.round(z * 100) / 100));

/** A lane's band behind its tree, named for its PM. The unnamed lane (nodes no session reaches) has no band. */
function GraphLane({lane, width}) {
  if (!lane.root) return null;
  return html`<div class="dx-glane" style=${{top: lane.y + 'px', height: lane.h + 'px', width: width + 'px'}}><span class="ln-name">${lane.root}</span></div>`;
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
  const move = (m) => { el.scrollLeft = start.left - (m.clientX - start.x); el.scrollTop = start.top - (m.clientY - start.y); };
  const up = () => { el.removeEventListener('pointermove', move); ends.forEach((t) => el.removeEventListener(t, up)); el.classList.remove('panning'); };
  if (el.setPointerCapture) el.setPointerCapture(e.pointerId);
  el.classList.add('panning');
  el.addEventListener('pointermove', move);
  ends.forEach((t) => el.addEventListener(t, up));
}

/** The laid-out graph in a scrolling, zoomable plane. It starts fitted; zoom buttons and Fit sit in
 * its corner and the legend at its foot. dim(id) fades a node; Escape clears the selection. */
export function GraphCanvas({layout, selected, onSelect, dim = () => false, label = 'Session graph'}) {
  const ref = useRef(null);
  const fit = useFit(ref, layout);
  const [zoom, setZoom] = useState(null);   // null follows the fitted scale
  const scale = zoom == null ? fit : zoom;
  const step = (d) => setZoom(clampZoom(scale + d));
  const onKeyDown = (e) => { if (e.key === 'Escape' && onSelect) onSelect(null); };
  const links = layout.edges.some((e) => e.kind === 'relates');
  return html`<div class="dx-graph" onKeyDown=${onKeyDown}>
    <div class="dx-gcanvas" ref=${ref} role="group" aria-label=${label} onPointerDown=${(e) => startPan(ref.current, e)}>
      <div class="dx-gsize" style=${{width: layout.width * scale + 'px', height: layout.height * scale + 'px'}}>
        <div class="dx-gplane" style=${{width: layout.width + 'px', height: layout.height + 'px', transform: `scale(${scale})`}}>
          <svg class="dx-gedges" width=${layout.width} height=${layout.height} aria-hidden="true">
            <defs><marker id="dx-garrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0,0L10,5L0,10z"/></marker></defs>
            ${layout.edges.map((e) => html`<${GraphEdge} key=${e.id} e=${e} dim=${dim(e.from) && dim(e.to)}/>`)}</svg>
          ${(layout.lanes || []).map((l) => html`<${GraphLane} key=${l.root} lane=${l} width=${layout.width}/>`)}
          ${layout.nodes.map((n) => html`<${GraphNode} key=${n.id} n=${n} selected=${selected === n.id} dim=${n.kind !== 'repo' && dim(n.id)} onSelect=${onSelect}/>`)}</div></div></div>
    <div class="dx-gzoom" role="group" aria-label="Zoom">
      <${IconButton} icon="minus" label="Zoom out" onClick=${() => step(-ZOOM.step)} disabled=${scale <= ZOOM.min}/>
      <span class="pct" aria-live="polite">${Math.round(scale * 100)}%</span>
      <${IconButton} icon="plus" label="Zoom in" onClick=${() => step(ZOOM.step)} disabled=${scale >= ZOOM.max}/>
      <${Button} size="sm" variant="ghost" onClick=${() => setZoom(null)}>Fit<//></div>
    <${GraphLegend} links=${links}/></div>`;
}

// The session-card contract's props, without the graph's own fields.
const cardProps = (s) => ({name: s.name, title: s.title, state: s.state, wi: s.wi, todo: s.todo, blocked: s.blocked, needs: s.needs, age: s.age, prs: s.prs, ciWait: s.ciWait});

function SessionLine({s}) {
  return html`<div class="foot"><${Dot} tone=${STATE_DOT[s.state]}/><span class="dx-sr">${STATE_TEXT[s.state] || s.state}: </span><span class="mono">${s.name}</span><span>${s.title || ''}</span></div>`;
}

function linkLine(graph, e, id) {
  const other = graph.nodes.find((n) => n.id === (e.from === id ? e.to : e.from));
  if (!other) return null;
  const blocks = e.label === 'blocks';
  const text = e.from === id ? (blocks ? 'Blocks' : 'Relates to') : (blocks ? 'Blocked by' : 'Relates to');
  return html`<div class="foot" key=${e.id}><${Icon} n=${blocks ? 'alert' : 'split'}/>${text} <${WorkItem} wi=${other.wi}/></div>`;
}

function WorkItemDetail({graph, n}) {
  const into = graph.edges.filter((e) => e.to === n.id && e.kind === 'link').map((e) => graph.nodes.find((x) => x.id === e.from)).filter((x) => x && x.kind === 'session');
  const prs = graph.edges.filter((e) => e.from === n.id && e.kind === 'link').map((e) => graph.nodes.find((x) => x.id === e.to)).filter((x) => x && x.kind === 'pr');
  const links = graph.edges.filter((e) => e.kind === 'relates' && (e.from === n.id || e.to === n.id));
  return html`<${Card} title=${html`<${WorkItem} wi=${n.wi}/>`}>
    <div class="ids"><span>${n.wi.kind === 'jira' ? 'Jira issue, can span repos' : 'GitHub issue'}</span>${n.wi.title && html`<span>${n.wi.title}</span>`}</div>
    ${into.length > 0 && html`<div class="st">Sessions</div>${into.map((x) => html`<${SessionLine} key=${x.id} s=${x.session}/>`)}`}
    ${links.map((e) => linkLine(graph, e, n.id))}
    ${prs.length > 0 && html`<div class="prs">${prs.map((p) => html`<${PR} key=${p.id} pr=${p.pr}/>`)}</div>`}<//>`;
}

function PRDetail({graph, n}) {
  const from = graph.edges.filter((e) => e.to === n.id).map((e) => graph.nodes.find((x) => x.id === e.from)).filter(Boolean);
  const url = safeUrl(n.pr.url);
  return html`<${Card} title=${html`<${PR} pr=${n.pr}/>`}>
    <div class="ids"><span>${n.pr.repo}</span><span>${n.pr.state}</span>${n.pr.checks && html`<span>checks ${n.pr.checks}</span>`}</div>
    ${from.length > 0 && html`<div class="foot">For ${from.map((x, i) => html`${i ? ', ' : ''}${x.kind === 'wi' ? html`<${WorkItem} wi=${x.wi}/>` : html`<span class="mono">${x.session.name}</span>`}`)}</div>`}
    ${url && html`<div class="foot"><span class="sp"></span><a class="dx-btn sm" href=${url} target="_blank" rel="noopener noreferrer"><${Icon} n="ext"/>GitHub</a></div>`}<//>`;
}

/** The selection panel: a session's card (through the session-card registry, with actions(session)),
 * a work item with its sessions, links and PRs, or a PR with what it was opened for. */
export function GraphDetail({graph, id, actions}) {
  const n = id && graph.nodes.find((x) => x.id === id);
  if (!n) return html`<${Empty} big title="Select a node" hint="Its card opens here."/>`;
  if (n.kind === 'session') {
    const SessionCard = get('session-card');
    return html`<${SessionCard} session=${cardProps(n.session)} actions=${actions ? actions(n.session) : undefined}/>`;
  }
  if (n.kind === 'wi') return html`<${WorkItemDetail} graph=${graph} n=${n}/>`;
  if (n.kind === 'pr') return html`<${PRDetail} graph=${graph} n=${n}/>`;
  return null;
}

// A click on a link inside a row (work item, PR) follows the link and does not also open the session.
// Only a real link counts: a work item without a URL renders an <a> with no href, and tapping it opens the row.
export const unlessLink = (fn) => (e) => { if (!e.target.closest('a[href]')) fn(); };

const blockedCount = (s) => (s.blocked === true ? 1 : Number(s.blocked) || 0);

// A PR pill that links to the PR when it has a URL, so a tap opens the PR, not the session.
function PRLink({pr, Pill}) {
  const url = safeUrl(pr.url);
  return url ? html`<a class="dx-gtree-pr" href=${url} target="_blank" rel="noopener noreferrer"><${Pill} pr=${pr}/></a>` : html`<${Pill} pr=${pr}/>`;
}

function TreeRow({row, onOpen}) {
  const s = row.session;
  const PRPill = get('pr-badge');
  return html`<div class="dx-gtree" style=${{'--depth': row.depth}}><${Row} onClick=${onOpen && unlessLink(() => onOpen(s))}
    lead=${html`<${Dot} tone=${STATE_DOT[s.state]} pulse=${s.state === 'waiting'}/><span class="dx-sr">${STATE_TEXT[s.state] || s.state}</span>`} title=${html`<b>${s.title || s.name}</b>`}
    meta=${html`<span class="mono">${s.name}</span>${s.wi && html`<${WorkItem} wi=${s.wi}/>`}${s.needs ? html`<${Badge} tone="waiting" icon="flag">${s.needs}<//>` : null}
      ${s.todo && html`<span class="mono" title="Agent todo">${s.todo[0]}/${s.todo[1]}</span>`}${s.blocked ? html`<${Badge} tone="bad" icon="alert">${blockedCount(s)} blocked<//>` : null}
      ${(s.prs || []).map((pr) => html`<${PRLink} key=${pr.repo + pr.n} pr=${pr} Pill=${PRPill}/>`)}`}
    trail=${onOpen && html`<${Icon} n="right"/>`}/></div>`;
}

/** Rows of a root and its subtree, or of the standalone sessions, under one section. */
function TreeGroup({rows, title, badge, onOpen}) {
  return html`<${Section} title=${title} badge=${badge} heading=${2}><${List}>${rows.map((r) => html`<${TreeRow} key=${sessionId(r.session)} row=${r} onOpen=${onOpen}/>`)}<//><//>`;
}

/** Tree rows as runs that each start at a root: the runs with children, and the roots standing alone. */
function groups(rows) {
  const runs = [];
  for (const r of rows) {
    if (r.depth === 0 || !runs.length) runs.push([r]);
    else runs[runs.length - 1].push(r);
  }
  return {kept: runs.filter((rs) => rs.length > 1), alone: runs.filter((rs) => rs.length === 1).map((rs) => rs[0])};
}

/** The phone's graph: an indented tree of rows, one section per root with children, then the links
 * between issues. rows come from graph-model tree(); links are the graph's relates edges with their nodes. */
export function GraphTree({rows, links = [], onOpen}) {
  if (!rows.length) return html`<${Empty} big title="No sessions to show." hint="Sessions you start show up here."/>`;
  const {kept, alone} = groups(rows);
  return html`${kept.map((rs) => html`<${TreeGroup} key=${sessionId(rs[0].session)} rows=${rs} onOpen=${onOpen}
      title=${rs[0].session.title || rs[0].session.name} badge=${html`<${Badge} tone="accent">PM<//>`}/>`)}
    ${alone.length > 0 && html`<${TreeGroup} rows=${alone} title=${kept.length ? 'Other sessions' : 'Sessions'} onOpen=${onOpen}/>`}
    ${links.length > 0 && html`<${Section} title="Links between issues" heading=${2}><${List}>${links.map((l) => html`<${Row} key=${l.from.id + l.to.id}
      lead=${html`<${Icon} n=${l.label === 'blocks' ? 'alert' : 'split'}/>`} title=${html`<${WorkItem} wi=${l.from.wi}/> ${l.label} <${WorkItem} wi=${l.to.wi}/>`}/>`)}<//><//>`}`;
}
