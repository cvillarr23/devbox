import {useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {NeedsList, PmNeeds} from '../widgets/needs/needs.js';
import {rows, closed} from '../widgets/needs/needs-model.js';
import {HOSTILE} from './data.js';

const NOW = 1_800_000_000;
const ago = (s) => NOW - s;
const agent = {session: 'ui-369', pane: '0'};
const item = (session, id, extra = {}) => ({
  session,
  id,
  v: 1,
  kind: 'do',
  state: 'open',
  added_by: agent,
  created_at: ago(600),
  ...extra,
});

const MINE = [
  item('ui-369', 'n1', {
    kind: 'check',
    text: 'Check the Needs-me tab at phone width',
    link: 'https://example.com/preview',
    created_at: ago(240),
  }),
  item('ui-369', 'n2', {
    text: 'Restart the gateway to load the new widget',
    command: 'devbox upgrade --restart',
    created_at: ago(1320),
  }),
  item('ui-369', 'n3', {
    kind: 'decide',
    text: 'Should merged items keep the oldest text?',
    added_by: {session: 'user'},
    state: 'done',
    done_at: ago(3600),
  }),
];
// Two sessions asking for one thing share a key and show as one row.
const KEYED = [
  item('api-214', 'n1', {
    key: 'bao:stripe',
    text: 'Add the Stripe key to OpenBao at payments/stripe',
    created_at: ago(1500),
  }),
  item('ui-22', 'n4', {
    key: 'bao:stripe',
    text: 'Add the Stripe key to OpenBao at payments/stripe',
    created_at: ago(900),
  }),
  item('ui-369', 'n5', {text: 'Review the empty state copy', note: 'only the first line'}),
];
const TREE = [
  item('api-214', 'p1', {
    kind: 'decide',
    text: 'Activity edits: append an edit record, or rewrite the entry?',
    created_at: ago(480),
  }),
  item('api-214', 'p2', {
    key: 'bao:stripe',
    text: 'Add the Stripe key to OpenBao at payments/stripe',
    created_at: ago(1500),
  }),
  item('ui-22', 'p3', {
    key: 'bao:stripe',
    text: 'Add the Stripe key to OpenBao at payments/stripe',
    created_at: ago(900),
  }),
  item('ui-369', 'p4', {
    kind: 'check',
    text: 'Check the Needs-me tab at phone width',
    link: 'https://example.com/preview',
    created_at: ago(240),
  }),
  item('ui-371', 'p5', {
    text: 'Approve the staging deploy for acme/web',
    handed_from: {session: 'ui-371'},
    created_at: ago(86400),
  }),
  item('ui-369', 'p6', {kind: 'decide', text: 'Done decision', state: 'done', done_at: ago(7200)}),
];
const HOSTILE_ITEMS = [
  item('<b>x</b>', 'h1', {text: HOSTILE, link: 'javascript:alert(1)', command: HOSTILE, note: HOSTILE, key: HOSTILE}),
];

// The widget's own state over fixed data, so the catalog's tick, edit and done fold work.
function WidgetDemo({
  items = MINE,
  editing: edit = false,
  draft: initial = null,
  doneOpen: open = false,
  status,
  error,
  loading,
}) {
  const [editing, setEditing] = useState(edit);
  const [draft, setDraft] = useState(initial);
  const [doneOpen, setDoneOpen] = useState(open);
  const open_ = loading ? null : rows(items);
  return html`
    <div class="dx-section">
      <${NeedsList}
        rows=${open_}
        closed=${closed(items)}
        now=${NOW}
        status=${status}
        error=${error}
        editing=${editing}
        onEditing=${setEditing}
        draft=${draft}
        onDraft=${setDraft}
        doneOpen=${doneOpen}
        onDoneOpen=${setDoneOpen}
        onAdd=${async () => true}
        onSave=${() => setDraft(null)}
      />
    </div>
  `;
}

function PanelDemo({items = TREE, prompts = 2, showDone = false, merging: pick = null, loading, error, note}) {
  const [show, setShow] = useState(showDone);
  const [merging, setMerging] = useState(pick);
  return html`
    <div class="dx-section">
      <${PmNeeds}
        rows=${loading ? null : rows(items)}
        closed=${show ? closed(items) : []}
        now=${NOW}
        prompts=${prompts}
        error=${error}
        note=${note}
        showDone=${show}
        onShowDone=${setShow}
        merging=${merging}
        onMerge=${(row, here) => setMerging(row && !here ? row.id : null)}
      />
    </div>
  `;
}

export const needs = {
  name: 'Needs me',
  note: 'The sidebar widget (one session) and the PM panel (a subtree, grouped Decide then Do / check); keyed items show as one ×N row',
  states: {
    'widget: open items': () => html`
      <${WidgetDemo} />
    `,
    'widget: keyed ×N, note': () => html`
      <${WidgetDemo} items=${KEYED} />
    `,
    'widget: done fold open': () => html`
      <${WidgetDemo} doneOpen />
    `,
    'widget: editing': () => html`
      <${WidgetDemo} editing />
    `,
    'widget: editing with a draft': () => html`
      <${WidgetDemo}
        editing
        draft=${{id: 'n2', v: 1, fields: {text: 'Restart the gateway, then reload', kind: 'do', link: '', command: 'devbox upgrade --restart'}}}
      />
    `,
    'widget: saved': () => html`
      <${WidgetDemo} status="Done. The agent that asked was told." />
    `,
    'widget: empty': () => html`
      <${WidgetDemo} items=${[]} />
    `,
    'widget: loading': () => html`
      <${WidgetDemo} loading />
    `,
    'widget: error': () => html`
      <${WidgetDemo} loading error="Could not load: 502" />
    `,
    'widget: hostile text': () => html`
      <${WidgetDemo} items=${HOSTILE_ITEMS} />
    `,
    'PM panel': () => html`
      <${PanelDemo} />
    `,
    'PM panel: done shown': () => html`
      <${PanelDemo} showDone />
    `,
    'PM panel: merging': () => html`
      <${PanelDemo} merging="api-214/p1" />
    `,
    'PM panel: empty': () => html`
      <${PanelDemo} items=${[]} prompts=${0} />
    `,
    'PM panel: only prompts': () => html`
      <${PanelDemo} items=${[]} prompts=${2} />
    `,
    'PM panel: loading': () => html`
      <${PanelDemo} loading />
    `,
    'PM panel: error and note': () => html`
      <${PanelDemo} loading error="Could not load the Needs-me items (HTTP 502). Retrying…" note="Not saved: 409" />
    `,
    'PM panel: hostile text': () => html`
      <${PanelDemo} items=${HOSTILE_ITEMS} />
    `,
  },
};
