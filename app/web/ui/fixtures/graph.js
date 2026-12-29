import dagre from 'dagre';
import {html} from '../base/html.js';
import {
  GraphCanvas,
  GraphNode,
  GraphEdge,
  GraphLegend,
  GraphFilters,
  GraphDetail,
  GraphTree,
  GraphHistory,
} from '../session/graph.js';
import {withHistory} from '../session/history-model.js';
import {build, layout, tree, needsMe, issueLinks, blockersOf, KINDS} from '../session/graph-model.js';
import {Empty, Loading} from '../base/states.js';
import {Button} from '../base/button.js';
import {HOSTILE} from './data.js';

// A work manager, one PM and its workers (one with a child of its own), with work items in acme/web
// and acme/api, a Jira key whose PRs span both repos, and a link between two Jira keys. The PM works
// epic acme/web#120, which three of the items belong to. Attention gives each session its halo.
const S = (name, extra) => ({name, state: 'working', prs: [], ...extra});
const gh = (repo, n) => ({
  key: `${repo}#${n}`,
  wi: {kind: 'github', ref: '#' + n, url: `https://github.com/${repo}/issues/${n}`},
});
const jira = (key, extra) => ({key, wi: {kind: 'jira', ref: key}, ...extra});
const EPIC = {
  provider: 'github',
  key: 'acme/web#120',
  title: 'Widgets everywhere',
  url: 'https://github.com/acme/web/issues/120',
};
const NOW = Date.now() / 1000;
const att = (level, reason, ago, steps) => ({
  attention: {level, reason, since: NOW - ago * 60, workflow: steps ? 'ticket' : 'none', steps: steps || []},
});
const STEPS = (...states) =>
  ['plan', 'pr', 'ci', 'review', 'merged'].map((id, i) => ({id, state: states[i] || 'todo'}));
export const GRAPH_SESSIONS = [
  S('wm', {
    uid: 'u-wm',
    title: 'All efforts',
    todo: [2, 5],
    ...att('ontrack', 'working', 30),
    rollup: {needs: 2, check: 2, unreaped: 1},
  }),
  S('pm-ui', {
    uid: 'u-pm',
    parent: 'wm',
    title: 'Widget epic',
    needs: 3,
    ...gh('acme/web', 120),
    ...att('needs', 'question', 4),
    rollup: {needs: 1, check: 2, unreaped: 1},
  }),
  S('ui-369', {
    parent: 'pm-ui',
    title: 'Needs-me widget and card badge',
    state: 'waiting',
    needs: 2,
    needsOwn: 2,
    ...gh('acme/web', 369),
    epic: EPIC,
    ...att('needs', 'pr_ready', 12, STEPS('done', 'done', 'done', 'you')),
    prs: [{repo: 'acme/web', n: 412, state: 'draft', checks: 'pending', title: 'Needs-me widget'}],
  }),
  S('api-214', {
    parent: 'pm-ui',
    title: 'Widget store with item-level patches',
    todo: [2, 9],
    blocked: true,
    ...jira('JIRA-214', {links: [{type: 'blocks', key: 'JIRA-216'}]}),
    ...att('check', 'stalled', 23),
    prs: [
      {repo: 'acme/api', n: 415, state: 'open', checks: 'fail', title: 'Store ops and PATCH'},
      {repo: 'acme/web', n: 417, state: 'draft', checks: 'pending', title: 'Client for item patches'},
    ],
  }),
  S('api-216', {
    parent: 'api-214',
    title: 'Relay item patches to remote sessions',
    state: 'done',
    todo: [5, 5],
    ...jira('JIRA-216'),
    ...att('check', 'unreaped', 25),
    prs: [{repo: 'acme/api', n: 416, state: 'merged', checks: 'pass', title: 'Relay ops'}],
  }),
  S('ui-368', {
    parent: 'pm-ui',
    title: 'Render notes as Markdown',
    ...gh('acme/web', 368),
    epic: EPIC,
    ...att('ontrack', 'ci_wait', 4, STEPS('done', 'done', 'now')),
    prs: [
      {
        repo: 'acme/web',
        n: 410,
        state: 'open',
        checks: 'pass',
        title: 'Rendered notes',
        url: 'https://github.com/acme/web/pull/410',
      },
    ],
  }),
  S('ui-22', {
    parent: 'pm-ui',
    title: 'Activity feed from the event log',
    state: 'idle',
    ...gh('acme/web', 22),
    epic: EPIC,
    ...att('idle', 'idle', 90),
  }),
  S('pm-api', {
    uid: 'u-api',
    title: 'API epic',
    ...att('ontrack', 'working', 2),
    subagents: [{id: 'a1', type: 'Explore'}],
  }),
];
// pm-api waits on pm-ui, from the work manager's board.
const DEPS = [{from: 'u-pm', to: 'u-api'}];

const GRAPH = build(GRAPH_SESSIONS, {deps: DEPS});
// Who messaged whom: the two PMs, and the widget PM with its work manager, which waits on it.
const MESSAGES = [
  {from_uid: 'u-pm', to_uid: 'u-wm', count: 6},
  {from_uid: 'u-wm', to_uid: 'u-pm', count: 2},
  {from_uid: 'u-api', to_uid: 'u-pm', count: 3},
];
const LAYOUT = layout(GRAPH, dagre);
const node = (id) => LAYOUT.nodes.find((n) => n.id === id);
const lit = new Set(GRAPH.nodes.filter(needsMe).map((n) => n.id));
const counts = {
  ...Object.fromEntries(Object.keys(KINDS).map((k) => [k, GRAPH.nodes.filter((n) => n.kind === k).length])),
  links: 2,
  subagent: 1,
};
// Sixty-odd workers under one PM: a lane that starts folded to its PM.
const BIG = [
  S('pm-big', {title: 'Big epic', rollup: {needs: 4, check: 1}, ...att('needs', 'blocked', 6)}),
  ...Array.from({length: 64}, (_, i) => S('w' + i, {parent: 'pm-big', ...att('ontrack', 'working', 1)})),
];
const FOLD = {big: new Set(['pm-big']), collapsed: new Set(['pm-big']), onToggle: () => {}};
// History on: pm-ui took over the epic from pm-ui-1, whose worker ui-nav merged its PR and closed its issue.
const ENDED = NOW - 3 * 86400;
const PAST = {
  epics: [
    {
      epic: EPIC,
      pms: [
        {
          pm: {
            archive: 'pm-ui-1-9',
            uid: 'u-old',
            name: 'pm-ui-1',
            kind: 'pm',
            parent_uid: '',
            started_at: ENDED - 86400,
            ended_at: ENDED,
            work_item: {provider: 'github', key: 'acme/web#120'},
            prs: [],
            epic: EPIC,
            predecessor: null,
          },
          sessions: [
            {
              archive: 'ui-nav-9',
              uid: 'u-nav',
              name: 'ui-nav',
              kind: 'worker',
              parent_uid: 'u-old',
              started_at: ENDED - 20000,
              ended_at: ENDED - 600,
              work_item: {
                provider: 'github',
                key: 'acme/web#210',
                title: 'Rail keyboard nav',
                state: 'CLOSED',
                parent: EPIC,
              },
              prs: [{ref: 'acme/web#224', state: 'merged'}],
              epic: EPIC,
            },
          ],
        },
      ],
    },
  ],
};
const WITH_PAST = withHistory(GRAPH_SESSIONS, PAST);

const canvas = (props) => html`
  <div style=${{height: '520px', display: 'grid'}}><${GraphCanvas} ...${props} /></div>
`;
const at0 = (n) => ({...n, x: 0, y: 0});
const cell = (n, selected) => html`
  <div style=${{position: 'relative', height: n.h + 'px', width: n.w + 'px'}}>
    <${GraphNode} n=${at0(n)} selected=${selected} />
  </div>
`;
const edgeOf = (kind, label) => ({id: kind, kind, label, from: 'a', to: 'b', d: 'M4 10 C70 10, 80 10, 150 10'});
const filtered = (kinds) => layout(build(GRAPH_SESSIONS, {kinds: {...KINDS, ...kinds}, deps: DEPS}), dagre);

export const graph = {
  name: 'Graph view',
  note: 'Session tree, work items, epics, PRs by repo, blocked-by links and attention halos, laid out by dagre; a tree of rows on a phone',
  states: {
    nodes: () => html`
      <div class="cat-col">
        ${cell(node('s:pm-ui#u-pm'))}${cell(node('s:ui-369'))}${cell(node('s:api-214'), true)}${cell(node('s:ui-368'))}${cell(node('s:ui-22'))}
        ${cell(node('w:github:acme/web#120'))}${cell(node('w:jira:jira-214'))}${cell(node('w:github:acme/web#369'))}
        ${cell(node('p:acme/api#415'))}${cell(node('p:acme/api#416'))}${cell(node('p:acme/web#412'))}${cell({...node('r:acme/api@wm'), h: 56, w: 176})}
      </div>
    `,
    'edges and legend': () => html`
      <div class="cat-col">
        ${[['parent'], ['link'], ['epic'], ['relates', 'blocks'], ['relates', 'relates to'], ['dep', 'blocks']].map(
          ([k, label]) => html`
            <svg class="dx-gedges" style=${{position: 'static'}} width="160" height="20" aria-hidden="true">
              <${GraphEdge} e=${edgeOf(k, label)} />
            </svg>
          `,
        )}
        <div style=${{position: 'relative', height: '44px'}}>
          <${GraphLegend} has=${{blocks: true, relates: true, epic: true, soon: true}} />
        </div>
      </div>
    `,
    'three-level tree, two repos and a Jira key': () => canvas({layout: LAYOUT, selected: 'w:jira:jira-214'}),
    'needs me only': () => canvas({layout: LAYOUT, dim: (id) => !lit.has(id)}),
    'work items hidden': () => canvas({layout: filtered({wi: false})}),
    'subagents shown': () => canvas({layout: filtered({subagent: true})}),
    'messages shown': () =>
      canvas({
        layout: layout(
          build(GRAPH_SESSIONS, {deps: DEPS, messages: MESSAGES, kinds: {...KINDS, messages: true}}),
          dagre,
        ),
      }),
    'history on: an earlier PM and its ended worker': () =>
      canvas({layout: layout(build(WITH_PAST, {deps: DEPS}), dagre)}),
    'history chip': () => html`
      <div class="cat-col">
        <${GraphHistory} range="" onRange=${() => {}} />
        <${GraphHistory} range="30d" onRange=${() => {}} />
      </div>
    `,
    'phone: history rows': () => html`
      <div data-density="comfortable" class="cat-col">
        <${GraphTree} rows=${tree(WITH_PAST, {root: 'pm-ui'})} onOpen=${() => {}} />
      </div>
    `,
    'a big lane folded to its PM': () =>
      canvas({layout: layout(build(BIG, {collapsed: FOLD.collapsed}), dagre), fold: FOLD}),
    filters: () => html`
      <${GraphFilters}
        kinds=${{...KINDS, repo: false}}
        counts=${counts}
        needsOnly
        onKinds=${() => {}}
        onNeedsOnly=${() => {}}
      />
    `,
    'selected: a Jira key spanning repos': () => html`
      <${GraphDetail} graph=${GRAPH} id="w:jira:jira-214" />
    `,
    'selected: a session': () => html`
      <${GraphDetail}
        graph=${GRAPH}
        id="s:ui-369"
        actions=${() => html`
          <${Button} size="sm" variant="ghost" icon="terminal">Terminal<//>
          <${Button} size="sm">Open<//>
        `}
      />
    `,
    'selected: a PR': () => html`
      <${GraphDetail} graph=${GRAPH} id="p:acme/web#410" />
    `,
    'selected: an epic': () => html`
      <${GraphDetail} graph=${GRAPH} id="w:github:acme/web#120" />
    `,
    'selected: nothing': () => html`
      <${GraphDetail} graph=${GRAPH} id=${null} />
    `,
    'phone: tree of rows': () => html`
      <div data-density="comfortable" class="cat-col">
        <${GraphTree}
          rows=${tree(GRAPH_SESSIONS)}
          links=${issueLinks(GRAPH)}
          blockers=${blockersOf(GRAPH)}
          onOpen=${() => {}}
        />
      </div>
    `,
    'phone: no sessions': () => html`
      <${GraphTree} rows=${[]} />
    `,
    'no nodes match': () => html`
      <div class="dx-section">
        <${Empty}
          title="No nodes match these filters."
          action=${html`
            <${Button} size="sm">Clear filters<//>
          `}
        />
      </div>
    `,
    loading: () => html`
      <div class="dx-section"><${Loading} rows=${2} /></div>
    `,
    'too large': () => html`
      <div class="dx-section">
        <${Empty}
          title="Showing 200 of 1,240 nodes."
          action=${html`
            <${Button} size="sm" icon="flag">Needs me only<//>
          `}
        />
      </div>
    `,
    'hostile title': () => html`
      <div class="cat-col">
        ${cell(layout(build([S('x', {title: HOSTILE, ...jira('JIRA-1')})]), dagre).nodes.find((n) => n.kind === 'session'))}
      </div>
    `,
  },
};
