// Generic example data shared by the fixtures (acme/web, JIRA-214): never a real setup.
export const SESSIONS = {
  waiting: {
    name: 'ui-369',
    title: 'Needs-me widget and card badge',
    state: 'waiting',
    wi: {kind: 'github', ref: 'acme/web#369', url: 'https://github.com/acme/web/issues/369'},
    todo: [3, 7],
    needs: 2,
    age: '4m',
    prs: [{repo: 'acme/web', n: 412, state: 'draft', checks: 'pending', title: 'Needs-me widget'}],
  },
  blocked: {
    name: 'api-214',
    title: 'Widget store with item-level patches',
    state: 'working',
    wi: {kind: 'jira', ref: 'JIRA-214'},
    todo: [2, 9],
    blocked: true,
    needs: 1,
    age: '12m',
    prs: [
      {repo: 'acme/api', n: 415, state: 'open', checks: 'fail', title: 'Store ops and PATCH'},
      {repo: 'acme/web', n: 417, state: 'draft', checks: 'pending', title: 'Client for item patches'},
    ],
  },
  working: {
    name: 'ui-368',
    title: 'Render notes as Markdown',
    state: 'working',
    wi: {kind: 'github', ref: 'acme/web#368'},
    todo: [5, 6],
    age: '1m',
    prs: [{repo: 'acme/web', n: 410, state: 'open', checks: 'pass', title: 'Rendered notes'}],
  },
  idle: {
    name: 'ui-22',
    title: 'Activity feed from the event log',
    state: 'idle',
    wi: {kind: 'github', ref: 'acme/web#22'},
    todo: [0, 4],
    age: '2h',
    prs: [],
  },
  done: {
    name: 'api-216',
    title: 'Relay item patches to remote sessions',
    state: 'done',
    wi: {kind: 'jira', ref: 'JIRA-216'},
    todo: [5, 5],
    age: '3h',
    prs: [{repo: 'acme/api', n: 416, state: 'merged', checks: 'pass', title: 'Relay ops'}],
  },
  longName: {
    name: 'docs-231-a-very-long-session-name-that-must-truncate',
    title: 'Document the widget CLI, every flag, every exit code and every example a person might need on a phone',
    state: 'working',
    wi: {kind: 'jira', ref: 'JIRA-231'},
    age: '6m',
    prs: [
      {
        repo: 'acme/docs',
        n: 61,
        state: 'open',
        checks: 'pass',
        title: 'Widget CLI reference with a title long enough to need an ellipsis',
      },
    ],
  },
  bare: {name: 'scratch', state: 'idle'},
};

export const PRS = [
  {
    repo: 'acme/web',
    n: 410,
    state: 'open',
    checks: 'pass',
    title: 'Rendered notes',
    url: 'https://github.com/acme/web/pull/410',
  },
  {repo: 'acme/web', n: 412, state: 'draft', checks: 'pending', title: 'Needs-me widget'},
  {repo: 'acme/api', n: 415, state: 'open', checks: 'fail', title: 'Store ops and PATCH'},
  {repo: 'acme/api', n: 416, state: 'merged', title: 'Relay ops'},
  {repo: 'acme/docs', n: 58, state: 'closed', title: 'First draft, superseded'},
];

export const MENU = [
  {id: 'open', icon: 'right', label: 'Open'},
  {id: 'term', icon: 'terminal', label: 'Open terminal'},
  {id: 'handoff', icon: 'handoff', label: 'Hand off'},
  {id: 'restart', icon: 'refresh', label: 'Restart', hint: 'keeps records'},
  '-',
  {id: 'kill', icon: 'trash', label: 'Kill session…', danger: true},
];

export const MODEL_ROWS = [
  {value: 'qwen/qwen3-coder', detail: '262k · $0.22/$0.95'},
  {value: 'deepseek/deepseek-chat', detail: '164k · $0.30/$0.85'},
  {value: 'moonshotai/kimi-k2-with-a-very-long-model-id-that-must-ellipsize', detail: '131k · $0.55/$2.20'},
  {value: 'mistralai/codestral', detail: '256k'},
];
export const MODELS = [
  'qwen/qwen3-coder',
  'deepseek/deepseek-chat',
  'mistralai/codestral',
  'meta-llama/llama-3.3-70b-instruct',
  'google/gemini-2.5-pro',
  'openai/gpt-4.1',
  'moonshotai/kimi-k2',
];

// Untrusted text as an agent might write it: none of it may become markup or a live link.
export const HOSTILE = '<img src=x onerror="alert(1)"> **bold** [click](javascript:alert(1)) <script>alert(2)</script>';

// Attention blocks as nodes carry them (docs/design/attention.md), dated from NOW so ages stay fixed.
export const NOW = Date.UTC(2026, 0, 5, 12, 0, 0);
const ago = (min) => NOW / 1000 - min * 60;
const TICKET = (plan, pr, ci, review, merged) => [
  {id: 'plan', state: plan},
  {id: 'pr', state: pr},
  {id: 'ci', state: ci},
  {id: 'review', state: review},
  {id: 'merged', state: merged},
];
export const ATTENTION = {
  prReady: {
    level: 'needs',
    reason: 'pr_ready',
    ref: 'acme/web#231',
    since: ago(12),
    rev: 3,
    workflow: 'ticket',
    steps: TICKET('done', 'done', 'done', 'you', 'now'),
  },
  severalPrs: {
    level: 'needs',
    reason: 'pr_ready',
    ref: 'acme/web#233',
    since: ago(8),
    rev: 5,
    workflow: 'ticket',
    prs_total: 2,
    steps: [
      {id: 'plan', state: 'done'},
      {id: 'pr', state: 'done', n: 2, of: 2},
      {id: 'ci', state: 'done', n: 2, of: 2},
      {id: 'review', state: 'you'},
      {id: 'merged', state: 'now', n: 1, of: 2},
    ],
  },
  ciRed: {
    level: 'needs',
    reason: 'ci_red',
    ref: 'acme/web#229',
    since: ago(3),
    rev: 1,
    workflow: 'ticket',
    steps: TICKET('done', 'done', 'you', 'now', 'todo'),
  },
  question: {
    level: 'needs',
    reason: 'question',
    ref: '0-3',
    since: ago(4),
    rev: 2,
    workflow: 'pm',
    steps: [
      {id: 'children', state: 'done', n: 2, of: 2},
      {id: 'merged', state: 'now', n: 1, of: 4},
      {id: 'epic', state: 'todo'},
    ],
  },
  plan: {
    level: 'needs',
    reason: 'plan',
    ref: '0-1',
    since: ago(1),
    rev: 1,
    workflow: 'ticket',
    steps: TICKET('you', 'now', 'todo', 'todo', 'todo'),
  },
  stalled: {
    level: 'check',
    reason: 'stalled',
    since: ago(23),
    rev: 4,
    workflow: 'ticket',
    steps: TICKET('now', 'todo', 'todo', 'todo', 'todo'),
  },
  unreaped: {
    level: 'check',
    reason: 'unreaped',
    since: ago(25),
    rev: 6,
    seen_at: ago(2),
    workflow: 'ticket',
    steps: TICKET('done', 'done', 'done', 'done', 'done'),
  },
  ciWait: {
    level: 'ontrack',
    reason: 'ci_wait',
    ref: 'acme/web#235',
    since: ago(4),
    rev: 1,
    workflow: 'ticket',
    steps: TICKET('done', 'done', 'now', 'todo', 'todo'),
  },
  working: {
    level: 'ontrack',
    reason: 'working',
    since: ago(30),
    rev: 0,
    workflow: 'ticket',
    steps: TICKET('done', 'now', 'todo', 'todo', 'todo'),
  },
  spike: {
    level: 'needs',
    reason: 'step',
    since: ago(40),
    rev: 2,
    workflow: 'spike',
    steps: [
      {id: 'questions', state: 'done'},
      {id: 'artifact', state: 'done'},
      {id: 'comments', state: 'you'},
      {id: 'specs', state: 'now'},
      {id: 'report', state: 'todo'},
    ],
  },
  pm: {
    level: 'ontrack',
    reason: 'working',
    since: ago(90),
    rev: 0,
    workflow: 'pm',
    steps: [
      {id: 'children', state: 'done', n: 6, of: 6},
      {id: 'merged', state: 'now', n: 3, of: 6},
      {id: 'epic', state: 'todo'},
    ],
  },
  idle: {level: 'idle', reason: 'idle', rev: 0, workflow: 'none', steps: []},
};
