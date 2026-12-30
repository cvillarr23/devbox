import {useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {PromptCard} from '../containers/prompt-card.js';
import {Thread, Compose} from '../containers/thread.js';
import {HOSTILE} from './data.js';

const draft = (extra = {}) => ({picks: {}, text: {}, active: 0, review: false, free: {}, scrolled: false, ...extra});
const noop = () => {};
const PLAN =
  '## Store layout\n\nKeep one file per widget under `widgets/`.\n\n- [x] Read the current store\n- [ ] Split the writes\n\n' +
  Array.from({length: 20}, (_, i) => `Step ${i + 1} of the plan.`).join('\n\n');

const permission = {
  id: 'p1',
  type: 'permission',
  agent: 'claude',
  title: 'Permission · Bash',
  summary: 'Run the test suite',
  command: 'npm test -- --watch=false',
  choices: [
    {digit: 1, id: 'yes', label: 'Yes'},
    {digit: 2, id: 'always', label: 'Yes, and don’t ask again for npm test'},
    {digit: 3, id: 'no_note', label: 'No, and tell it why', text: true, needsText: true},
  ],
};
const plan = {
  id: 'p2',
  type: 'plan',
  agent: 'claude',
  title: 'Plan approval',
  plan: PLAN,
  choices: [
    {digit: 1, id: 'yes', label: 'Approve', needsScrollEnd: true},
    {digit: 2, id: 'feedback', label: 'Keep planning', text: true, needsText: true},
  ],
};
const questions = {
  id: 'p3',
  type: 'question',
  agent: 'claude',
  title: 'Question',
  questions: [
    {
      header: 'Colour',
      question: 'Which accent?',
      multi: false,
      options: [
        {digit: 1, label: 'Blue', description: 'the default'},
        {digit: 2, label: 'Green', description: ''},
      ],
    },
    {
      header: 'Sizes',
      question: 'Which sizes ship?',
      multi: true,
      options: [
        {digit: 1, label: 'Compact', description: ''},
        {digit: 2, label: 'Comfortable', description: ''},
      ],
    },
  ],
};

// A card with its own draft, so the catalog's picks, steps and text boxes work.
function Demo({m, d = draft(), ...props}) {
  const [box] = useState(d);
  return html`
    <div style=${{maxWidth: '560px'}}>
      <${PromptCard}
        m=${m}
        meta="ui-369 · claude · 4m"
        draft=${box}
        onChoose=${noop}
        onAnswers=${noop}
        onFull=${noop}
        ...${props}
      />
    </div>
  `;
}

export const promptCard = {
  name: 'Prompt card',
  note: 'A pending prompt answered from the PM workspace: permission, plan, questions; locked while someone types',
  states: {
    permission: () => html`
      <${Demo} m=${permission} />
    `,
    plan: () => html`
      <${Demo} m=${plan} />
    `,
    'plan read': () => html`
      <${Demo} m=${plan} d=${draft({scrolled: true})} />
    `,
    questions: () => html`
      <${Demo} m=${questions} />
    `,
    'questions review': () => html`
      <${Demo} m=${questions} d=${draft({review: true, picks: {0: 'Blue', 1: ['Compact']}})} />
    `,
    'lone question': () => html`
      <${Demo} m=${{...questions, questions: questions.questions.slice(0, 1)}} />
    `,
    'locked by typing': () => html`
      <${Demo} m=${permission} locked="Someone is typing in this child's terminal" />
    `,
    'read only': () => html`
      <${Demo} m=${permission} readOnly="This gateway takes answers only from people who sign in." />
    `,
    sending: () => html`
      <${Demo} m=${permission} status=${{sending: true}} />
    `,
    sent: () => html`
      <${Demo} m=${permission} status=${{sent: true}} />
    `,
    error: () => html`
      <${Demo} m=${permission} status=${{error: 'The prompt changed: it now asks something else.'}} />
    `,
    'in the queue': () => html`
      <${Demo} m=${permission} open=${{label: 'Open Needs-me widget', run: noop}} />
    `,
    'with context': () => html`
      <${Demo} m=${{...permission, context: 'It wants to check the widget store before splitting it.'}} />
    `,
    hostile: () => html`
      <${Demo}
        m=${{...permission, title: HOSTILE, summary: HOSTILE, command: HOSTILE, context: HOSTILE, choices: [{digit: 1, id: 'yes', label: HOSTILE}]}}
      />
    `,
  },
};

const ROWS = [
  {key: 1, label: 'ui-369', kind: 'question', at: '10:19', read: 'read', body: 'Should the rail show the todo bar?'},
  {
    key: 2,
    label: 'You',
    kind: 'update',
    at: '10:21',
    read: 'unread',
    body: 'Yes, thin, under the meta line.',
    mine: true,
  },
];

function ComposeDemo({value: initial, ...props}) {
  const [value, setValue] = useState(initial || {to: 'ui-369', kind: 'update', urgency: '', text: ''});
  return html`
    <div class="dx-section" style=${{maxWidth: '560px'}}>
      <${Compose}
        value=${value}
        onChange=${(p) => setValue({...value, ...p})}
        onSend=${noop}
        recipients=${[
          {value: 'ui-369', label: 'ui-369'},
          {value: 'children', label: 'Send to all children'},
        ]}
        kinds=${['update', 'question', 'blocker'].map((k) => ({value: k, label: k}))}
        urgencies=${[
          {value: '', label: 'default urgency'},
          {value: 'urgent', label: 'urgent'},
        ]}
        ...${props}
      />
    </div>
  `;
}

export const thread = {
  name: 'Message thread',
  note: 'A PM thread with a child and its compose box',
  states: {
    thread: () => html`
      <div class="dx-section" style=${{maxWidth: '560px'}}><${Thread} rows=${ROWS} /></div>
    `,
    empty: () => html`
      <div class="dx-section"><${Thread} rows=${[]} /></div>
    `,
    compose: () => html`
      <${ComposeDemo} />
    `,
    sending: () => html`
      <${ComposeDemo} value=${{to: 'ui-369', kind: 'update', urgency: '', text: 'On it'}} busy />
    `,
    'send failed': () => html`
      <${ComposeDemo} error="Not sent: network error" />
    `,
    hostile: () => html`
      <div class="dx-section">
        <${Thread} rows=${[{key: 1, label: HOSTILE, kind: HOSTILE, at: '10:19', body: HOSTILE}]} />
      </div>
    `,
  },
};
