import {useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {ActivityFeed} from '../widgets/activity/activity.js';
import {activityRows, chipTypes, merge} from '../widgets/activity/activity-model.js';
import {HOSTILE} from './data.js';

// Local-time timestamps, so the snapshot reads the same in every time zone.
const at = (d, h, m) => new Date(2026, 11, d, h, m).getTime() / 1000;
const NOW = at(21, 11, 30);
const agent = {session: 'ui-369', pane: '0'};
const ENTRIES = [
  {
    id: 'j1',
    type: 'pr',
    at: at(20, 16, 12),
    text: 'Rendered notes',
    pr: 'acme/web#410',
    state: 'merged',
    link: 'https://github.com/acme/web/pull/410',
    added_by: {session: 'auto'},
  },
  {id: 'j2', type: 'handoff', at: at(21, 9, 40), text: 'Widget and CLI done; next is the card badge', added_by: agent},
  {
    id: 'j3',
    type: 'decision',
    at: at(21, 10, 12),
    text: 'Done items fold under “3 done” so the open list fits a phone',
    why: 'Phones show about six rows above the fold.',
    added_by: {session: 'user'},
  },
  {
    id: 'j4',
    type: 'command',
    at: at(21, 10, 30),
    command: 'node --test app/tests/ui',
    output: '# pass 41\n# fail 0',
    added_by: agent,
  },
  {
    id: 'j5',
    type: 'pr',
    at: at(21, 10, 48),
    text: 'Needs-me widget',
    pr: 'acme/web#412',
    state: 'checks_failed',
    link: 'https://github.com/acme/web/pull/412',
    added_by: {session: 'auto'},
  },
  {
    id: 'j6',
    type: 'fix',
    at: at(21, 11, 2),
    problem: "Ticks raced the agent's add",
    text: 'Item-level PATCH, so a tick sends only the new state',
    tags: 'store, JIRA-214',
    added_by: agent,
  },
  {
    id: 'j7',
    type: 'link',
    at: at(21, 11, 5),
    text: 'Design spike',
    link: 'https://example.com/design',
    added_by: {session: 'user'},
  },
];
const EVENTS = [
  {
    at: at(21, 10, 47),
    type: 'pr',
    child: 'ui-369',
    ref: 'acme/web#412',
    from: null,
    to: 'draft',
    url: 'https://github.com/acme/web/pull/412',
  },
  {at: at(21, 11, 1), type: 'prompt', child: 'ui-369', action: 'opened', prompt_type: 'permission'},
  {at: at(21, 11, 3), type: 'user_action', actor: 'user', action: 'answer', target: 'ui-369', result: 'allowed'},
  {at: at(21, 11, 4), type: 'child_done', child: 'ui-370'},
  {
    at: at(21, 11, 7),
    type: 'digest',
    woke: true,
    reasons: [{type: 'child_done', at: at(21, 11, 4)}],
    needs: 0,
    finished: 1,
    quiet: 2,
    held_min: 3,
  },
];

// The widget's filter state over fixed data, so the catalog's chips, author and search all work.
function Demo({
  entries = ENTRIES,
  events = EVENTS,
  system: sys = false,
  view: v = 'curated',
  expanded,
  status,
  scope: sc,
  add,
}) {
  const [view, setView] = useState(v);
  const [scope, setScope] = useState(sc);
  const [system, setSystem] = useState(sys);
  const [author, setAuthor] = useState('all');
  const [query, setQuery] = useState('');
  const rows = activityRows({entries, events, view, system, author, query});
  return html`
    <div class="dx-section">
      <${ActivityFeed}
        rows=${rows}
        total=${entries.length}
        chips=${chipTypes(entries, view)}
        now=${NOW}
        view=${view}
        onView=${setView}
        system=${system}
        onSystem=${setSystem}
        author=${author}
        onAuthor=${setAuthor}
        query=${query}
        onQuery=${setQuery}
        expanded=${expanded}
        status=${status}
        scope=${scope}
        onScope=${sc && setScope}
        onAdd=${add}
      />
    </div>
  `;
}

const STATUS = {
  id: 'status',
  goal: 'Needs-me widget and the card badge',
  state: 'Widget merged; **badge** in review',
  next: '- Phone layout check\n- Skill text\n\n```\ndevbox journal add --type release --text "v0.8.0" --link https://github.com/acme/web/releases/tag/v0.8.0 --tags release,web\n```',
  updated_at: at(21, 9, 30),
};
// A PM's view of its subtree: its own entries untagged, its children's tagged with their session.
const TREE = merge(ENTRIES.slice(0, 3), [
  {
    id: 'c1',
    type: 'fix',
    at: at(21, 10, 55),
    text: 'Relay retries on 502',
    session: 'api-216',
    depth: 1,
    added_by: {session: 'api-216', pane: '0'},
  },
  {
    id: 'c2',
    type: 'blocker',
    at: at(21, 11, 20),
    text: 'Needs the vault token for the remote relay',
    session: 'api-214',
    depth: 1,
    added_by: {session: 'api-214', pane: '0'},
  },
]);
// The catalog's add form saves nothing; an empty-looking entry shows the error line.
const add = async (type, text) => (text.trim().length < 3 ? 'Could not add: text is too short' : null);

const HOSTILE_ENTRIES = [
  {
    id: 'h1',
    type: 'note',
    at: at(21, 11, 0),
    text: HOSTILE,
    why: HOSTILE,
    link: 'javascript:alert(1)',
    tags: HOSTILE,
    added_by: {session: '<b>x</b>', pane: '0'},
  },
  {
    id: 'h2',
    type: 'command',
    at: at(21, 11, 1),
    command: 'echo "<script>alert(1)</script>" && ' + 'x'.repeat(160),
    added_by: agent,
  },
];

export const activity = {
  name: 'Activity',
  note: 'Curated journal entries by default, grouped by day; the System chip adds the raw event log; a row with more text expands. The hand-off status block sits on top, the add form at the foot, and a session with children switches scope',
  states: {
    curated: () => html`
      <${Demo} />
    `,
    system: () => html`
      <${Demo} system />
    `,
    'all, one expanded': () => html`
      <${Demo} view="all" expanded=${['j:j6', 'j:j4']} />
    `,
    'status and add form': () => html`
      <${Demo} status=${STATUS} add=${add} />
    `,
    'subtree, curated': () => html`
      <${Demo} entries=${TREE} scope="curated" status=${STATUS} />
    `,
    empty: () => html`
      <${Demo} entries=${[]} events=${[]} />
    `,
    'nothing matches': () => html`
      <${Demo} view="release" />
    `,
    loading: () => html`
      <div class="dx-section"><${ActivityFeed} rows=${null} /></div>
    `,
    error: () => html`
      <div class="dx-section"><${ActivityFeed} rows=${null} error="502: Could not load the journal" /></div>
    `,
    'hostile text': () => html`
      <${Demo} entries=${HOSTILE_ENTRIES} view="all" expanded=${['j:h1']} />
    `,
  },
};
