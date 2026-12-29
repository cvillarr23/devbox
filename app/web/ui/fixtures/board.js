import {useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {WorkBoard} from '../widgets/board/board.js';
import {moved} from '../widgets/board/board-model.js';
import {HOSTILE} from './data.js';

const NOW = 1_800_000_000;
const pr = (ref, lifecycle, checks) => ({
  ref,
  lifecycle,
  checks,
  url: 'https://github.com/' + ref.replace('#', '/pull/'),
});
const worker = (session, title, extra = {}) => ({
  session,
  title,
  depth: 1,
  state: 'working',
  todo: {done: 0, total: 0},
  blockers: 0,
  needs_open: 0,
  prompts: 0,
  prs: [],
  ...extra,
});
const need = (session, id, text, extra = {}) => ({
  session,
  id,
  v: 1,
  kind: 'decide',
  state: 'open',
  text,
  added_by: {session, pane: '0'},
  created_at: NOW - 900,
  ...extra,
});

const WEB = {
  session: 'pm-web',
  uid: 'u1',
  title: 'Web app',
  priority: 1,
  state: 'working',
  connection: 'connected',
  prompts: 2,
  needs_open: 5,
  todo: {done: 0, total: 0},
  blockers: 0,
  prs: [],
  status: {
    goal: 'Ship the new dashboard',
    state: 'Widget store in progress; Needs-me widget in review. Next: journal once the store lands.',
    next: '',
    updated_at: NOW - 600,
  },
  workers: [
    worker('ui-369', 'Needs-me widget', {
      state: 'waiting',
      todo: {done: 3, total: 7},
      needs_open: 2,
      prompts: 1,
      prs: [pr('acme/web#412', 'draft', 'PENDING')],
    }),
    worker('ui-368', 'Rendered notes', {todo: {done: 5, total: 6}, prs: [pr('acme/web#410', 'ready', 'SUCCESS')]}),
    worker('api-214', 'Widget store', {todo: {done: 2, total: 9}, blockers: 1, needs_open: 1}),
    worker('api-216', 'Relay item patches', {
      depth: 2,
      state: 'done',
      todo: {done: 5, total: 5},
      prs: [pr('acme/api#416', 'merged', 'SUCCESS')],
    }),
    worker('ui-22', '', {state: 'idle', todo: {done: 0, total: 4}}),
  ],
  waits_on: [],
};
const API = {
  session: 'pm-api',
  uid: 'u2',
  title: 'Payments API',
  priority: 2,
  state: 'working',
  connection: 'connected',
  prompts: 0,
  needs_open: 3,
  todo: {done: 0, total: 0},
  blockers: 0,
  prs: [],
  status: {
    goal: '',
    state: 'Refunds endpoint live; the v2 rollout waits for the weekly window.',
    next: '',
    updated_at: NOW - 3600,
  },
  workers: [
    worker('api-467', 'Refunds endpoint', {
      todo: {done: 4, total: 5},
      prs: [pr('acme/api#468', 'merged', 'SUCCESS'), pr('acme/api#469', 'changes_requested', 'SUCCESS')],
    }),
    worker('api-298', 'Webhook retries', {
      todo: {done: 1, total: 3},
      prs: [pr('acme/api#470', 'checks_failed', 'FAILURE')],
    }),
  ],
  waits_on: [
    {id: 'b4', session: 'pm-web', title: 'Web app', note: 'Needs-me keys, so the Stripe key is asked for once'},
  ],
};
const DOCS = {
  session: 'pm-docs',
  uid: 'u3',
  title: 'Docs site',
  priority: 3,
  state: 'idle',
  connection: 'connected',
  prompts: 0,
  needs_open: 0,
  todo: {done: 0, total: 0},
  blockers: 0,
  prs: [],
  status: {goal: '', state: 'Search shipped in v0.4.0. Idle; a candidate to end.', next: '', updated_at: NOW - 86400},
  workers: [],
  waits_on: [],
};

const BOARD = {
  root: 'wm',
  title: 'Work',
  rev: 3,
  items: [],
  stale: [],
  efforts: [WEB, API, DOCS],
  decisions: [
    {
      session: 'pm-web',
      title: 'Web app',
      rows: [
        {
          key: '',
          text: 'Activity edits: append an edit record, or rewrite the entry?',
          items: [need('api-214', 'n3', 'Activity edits: append an edit record, or rewrite the entry?')],
        },
      ],
      prompts: [{session: 'api-214', title: 'Widget store', id: '0-7', type: 'plan'}],
    },
    {
      session: 'pm-api',
      title: 'Payments API',
      rows: [
        {
          key: 'api-v2',
          text: 'Ship the v2 API this week or next?',
          items: [
            need('pm-api', 'n1', 'Ship the v2 API this week or next?', {key: 'api-v2'}),
            need('api-467', 'n2', 'Ship the v2 API this week or next?', {key: 'api-v2'}),
          ],
        },
      ],
      prompts: [],
    },
    {
      session: null,
      title: 'across efforts',
      rows: [
        {
          key: '',
          text: 'End pm-docs now that search shipped?',
          items: [need('wm', 'n1', 'End pm-docs now that search shipped?')],
        },
      ],
      prompts: [],
    },
  ],
};
const QUIET = {...BOARD, efforts: [DOCS], decisions: []};
const HOSTILE_BOARD = {
  ...BOARD,
  efforts: [
    {
      ...API,
      title: HOSTILE,
      status: {state: HOSTILE},
      workers: [worker('<b>x</b>', HOSTILE, {prs: [pr('acme/api#1', 'ready', '')]})],
      waits_on: [{id: 'b9', session: 'pm-web', title: HOSTILE, note: HOSTILE}],
    },
  ],
  decisions: [
    {
      session: 'pm-api',
      title: HOSTILE,
      rows: [{key: '', text: HOSTILE, items: [need('<i>s</i>', 'n1', HOSTILE)]}],
      prompts: [{session: '<b>p</b>', title: HOSTILE, id: '0-1', type: HOSTILE}],
    },
  ],
};

// The board over fixed data, so the catalog's move buttons, ticks and phone switch work.
function Demo({board = BOARD, phone = false, view: start = 'Board', ...rest}) {
  const [shown, setShown] = useState(board);
  const [view, setView] = useState(start);
  const onMove = (at, dir) => {
    const names = moved(shown, at, dir);
    if (names)
      setShown({
        ...shown,
        efforts: names.map((n, i) => ({...shown.efforts.find((e) => e.session === n), priority: i + 1})),
      });
  };
  return html`
    <${WorkBoard}
      board=${shown}
      now=${NOW}
      phone=${phone}
      view=${view}
      onView=${setView}
      onMove=${onMove}
      onTick=${() => {}}
      onOpen=${() => {}}
      onRetry=${() => {}}
      onChildren=${phone ? () => {} : null}
      ...${rest}
    />
  `;
}

const Phone = ({children}) => html`
  <div style=${{maxWidth: '390px'}} data-density="comfortable">${children}</div>
`;

export const board = {
  name: 'Work-manager board',
  note: 'Efforts (PMs) in priority order with status, workers, PRs and deps, beside one decision list; a phone shows one at a time',
  states: {
    desktop: () => html`
      <${Demo} />
    `,
    'saving, with a note': () => html`
      <${Demo} busy note=${{text: 'Order saved.'}} />
    `,
    'a failed save': () => html`
      <${Demo}
        note=${{text: 'Not saved for api-467: HTTP 502. Already closed (and their agents told): pm-api.', error: true}}
      />
    `,
    'nothing to decide': () => html`
      <${Demo} board=${QUIET} />
    `,
    'no efforts': () => html`
      <${Demo} board=${{...BOARD, efforts: [], decisions: []}} />
    `,
    loading: () => html`
      <${WorkBoard} board=${null} />
    `,
    error: () => html`
      <${WorkBoard} board=${null} error="Could not load the board (HTTP 502)." onRetry=${() => {}} />
    `,
    'error over a loaded board': () => html`
      <${Demo} error="The board changed meanwhile, so the order was not saved. It was reloaded." />
    `,
    'phone: board': () => html`
      <${Phone}><${Demo} phone /><//>
    `,
    'phone: decide': () => html`
      <${Phone}><${Demo} phone view="Decide" /><//>
    `,
    'phone: loading': () => html`
      <${Phone}><${WorkBoard} board=${null} phone onChildren=${() => {}} /><//>
    `,
    'hostile text': () => html`
      <${Demo} board=${HOSTILE_BOARD} />
    `,
  },
};
