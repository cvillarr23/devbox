import dagre from 'dagre';
import {html} from '../base/html.js';
import {GraphCanvas, GraphNode, GraphEdge, GraphLegend, GraphFilters, GraphDetail, GraphTree} from '../session/graph.js';
import {build, layout, tree, needsMe, issueLinks, KINDS} from '../session/graph-model.js';
import {Empty, Loading} from '../base/states.js';
import {Button} from '../base/button.js';
import {HOSTILE} from './data.js';

// A work manager, one PM and its workers (one with a child of its own), with work items in acme/web
// and acme/api, a Jira key whose PRs span both repos, and a link between two Jira keys.
const S = (name, extra) => ({name, state: 'working', prs: [], ...extra});
const gh = (repo, n) => ({key: `${repo}#${n}`, wi: {kind: 'github', ref: '#' + n, url: `https://github.com/${repo}/issues/${n}`}});
const jira = (key, extra) => ({key, wi: {kind: 'jira', ref: key}, ...extra});
export const GRAPH_SESSIONS = [
  S('wm', {title: 'All efforts', todo: [2, 5]}),
  S('pm-ui', {parent: 'wm', title: 'Widget epic', needs: 3}),
  S('ui-369', {parent: 'pm-ui', title: 'Needs-me widget and card badge', state: 'waiting', needs: 2, needsOwn: 2, todo: [3, 7], ...gh('acme/web', 369),
    prs: [{repo: 'acme/web', n: 412, state: 'draft', checks: 'pending', title: 'Needs-me widget'}]}),
  S('api-214', {parent: 'pm-ui', title: 'Widget store with item-level patches', todo: [2, 9], blocked: true, ...jira('JIRA-214', {links: [{type: 'blocks', key: 'JIRA-216'}]}),
    prs: [{repo: 'acme/api', n: 415, state: 'open', checks: 'fail', title: 'Store ops and PATCH'}, {repo: 'acme/web', n: 417, state: 'draft', checks: 'pending', title: 'Client for item patches'}]}),
  S('api-216', {parent: 'api-214', title: 'Relay item patches to remote sessions', state: 'done', todo: [5, 5], ...jira('JIRA-216'),
    prs: [{repo: 'acme/api', n: 416, state: 'merged', checks: 'pass', title: 'Relay ops'}]}),
  S('ui-368', {parent: 'pm-ui', title: 'Render notes as Markdown', todo: [5, 6], ...gh('acme/web', 368),
    prs: [{repo: 'acme/web', n: 410, state: 'open', checks: 'pass', title: 'Rendered notes', url: 'https://github.com/acme/web/pull/410'}]}),
  S('ui-22', {parent: 'pm-ui', title: 'Activity feed from the event log', state: 'idle', ...gh('acme/web', 22)}),
];

const GRAPH = build(GRAPH_SESSIONS);
const LAYOUT = layout(GRAPH, dagre);
const node = (id) => LAYOUT.nodes.find((n) => n.id === id);
const lit = new Set(GRAPH.nodes.filter(needsMe).map((n) => n.id));
const counts = Object.fromEntries(Object.keys(KINDS).map((k) => [k, GRAPH.nodes.filter((n) => n.kind === k).length]));

const canvas = (props) => html`<div style=${{height: '520px', display: 'grid'}}><${GraphCanvas} ...${props}/></div>`;
const at0 = (n) => ({...n, x: 0, y: 0});
const cell = (n, selected) => html`<div style=${{position: 'relative', height: n.h + 'px', width: n.w + 'px'}}><${GraphNode} n=${at0(n)} selected=${selected}/></div>`;
const edgeOf = (kind, label) => ({id: kind, kind, label, from: 'a', to: 'b', d: 'M4 10 C70 10, 80 10, 150 10'});
const filtered = (kinds) => layout(build(GRAPH_SESSIONS, {kinds: {...KINDS, ...kinds}}), dagre);

export const graph = {name: 'Graph view', note: 'Session tree, work items, PRs by repo and links between issues, laid out by dagre; a tree of rows on a phone', states: {
  nodes: () => html`<div class="cat-col">${cell(node('s:pm-ui'))}${cell(node('s:ui-369'))}${cell(node('s:api-214'), true)}${cell(node('w:jira:jira-214'))}${cell(node('w:github:acme/web#369'))}
    ${cell(node('p:acme/api#415'))}${cell(node('p:acme/api#416'))}${cell(node('p:acme/web#412'))}${cell({...node('r:acme/api@wm'), h: 56, w: 176})}</div>`,
  'edges and legend': () => html`<div class="cat-col">${['parent', 'link', 'relates'].map((k) => html`<svg class="dx-gedges" style=${{position: 'static'}} width="160" height="20" aria-hidden="true"><${GraphEdge} e=${edgeOf(k)}/></svg>`)}
    <div style=${{position: 'relative', height: '44px'}}><${GraphLegend} links/></div></div>`,
  'three-level tree, two repos and a Jira key': () => canvas({layout: LAYOUT, selected: 'w:jira:jira-214'}),
  'needs me only': () => canvas({layout: LAYOUT, dim: (id) => !lit.has(id)}),
  'work items hidden': () => canvas({layout: filtered({wi: false})}),
  'filters': () => html`<${GraphFilters} kinds=${{...KINDS, repo: false}} counts=${counts} needsOnly onKinds=${() => {}} onNeedsOnly=${() => {}}/>`,
  'selected: a Jira key spanning repos': () => html`<${GraphDetail} graph=${GRAPH} id="w:jira:jira-214"/>`,
  'selected: a session': () => html`<${GraphDetail} graph=${GRAPH} id="s:ui-369" actions=${() => html`<${Button} size="sm" variant="ghost" icon="terminal">Terminal<//><${Button} size="sm">Open<//>`}/>`,
  'selected: a PR': () => html`<${GraphDetail} graph=${GRAPH} id="p:acme/web#410"/>`,
  'selected: nothing': () => html`<${GraphDetail} graph=${GRAPH} id=${null}/>`,
  'phone: tree of rows': () => html`<div data-density="comfortable" class="cat-col"><${GraphTree} rows=${tree(GRAPH_SESSIONS)} links=${issueLinks(GRAPH)} onOpen=${() => {}}/></div>`,
  'phone: no sessions': () => html`<${GraphTree} rows=${[]}/>`,
  'no nodes match': () => html`<div class="dx-section"><${Empty} title="No nodes match these filters." action=${html`<${Button} size="sm">Clear filters<//>`}/></div>`,
  loading: () => html`<div class="dx-section"><${Loading} rows=${2}/></div>`,
  'too large': () => html`<div class="dx-section"><${Empty} title="Showing 200 of 1,240 nodes." action=${html`<${Button} size="sm" icon="flag">Needs me only<//>`}/></div>`,
  'hostile title': () => html`<div class="cat-col">${cell(layout(build([S('x', {title: HOSTILE, ...jira('JIRA-1')})]), dagre).nodes.find((n) => n.kind === 'session'))}</div>`,
}};
