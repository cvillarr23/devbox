// Generic example data shared by the fixtures (acme/web, JIRA-214): never a real setup.
export const SESSIONS = {
  waiting: {name: 'ui-369', title: 'Needs-me widget and card badge', state: 'waiting', wi: {kind: 'github', ref: 'acme/web#369', url: 'https://github.com/acme/web/issues/369'},
    todo: [3, 7], needs: 2, age: '4m', prs: [{repo: 'acme/web', n: 412, state: 'draft', checks: 'pending', title: 'Needs-me widget'}]},
  blocked: {name: 'api-214', title: 'Widget store with item-level patches', state: 'working', wi: {kind: 'jira', ref: 'JIRA-214'}, todo: [2, 9], blocked: true, needs: 1, age: '12m',
    prs: [{repo: 'acme/api', n: 415, state: 'open', checks: 'fail', title: 'Store ops and PATCH'}, {repo: 'acme/web', n: 417, state: 'draft', checks: 'pending', title: 'Client for item patches'}]},
  working: {name: 'ui-368', title: 'Render notes as Markdown', state: 'working', wi: {kind: 'github', ref: 'acme/web#368'}, todo: [5, 6], age: '1m',
    prs: [{repo: 'acme/web', n: 410, state: 'open', checks: 'pass', title: 'Rendered notes'}]},
  idle: {name: 'ui-22', title: 'Activity feed from the event log', state: 'idle', wi: {kind: 'github', ref: 'acme/web#22'}, todo: [0, 4], age: '2h', prs: []},
  done: {name: 'api-216', title: 'Relay item patches to remote sessions', state: 'done', wi: {kind: 'jira', ref: 'JIRA-216'}, todo: [5, 5], age: '3h',
    prs: [{repo: 'acme/api', n: 416, state: 'merged', checks: 'pass', title: 'Relay ops'}]},
  longName: {name: 'docs-231-a-very-long-session-name-that-must-truncate', title: 'Document the widget CLI, every flag, every exit code and every example a person might need on a phone', state: 'working',
    wi: {kind: 'jira', ref: 'JIRA-231'}, age: '6m', prs: [{repo: 'acme/docs', n: 61, state: 'open', checks: 'pass', title: 'Widget CLI reference with a title long enough to need an ellipsis'}]},
  bare: {name: 'scratch', state: 'idle'},
};

export const PRS = [
  {repo: 'acme/web', n: 410, state: 'open', checks: 'pass', title: 'Rendered notes', url: 'https://github.com/acme/web/pull/410'},
  {repo: 'acme/web', n: 412, state: 'draft', checks: 'pending', title: 'Needs-me widget'},
  {repo: 'acme/api', n: 415, state: 'open', checks: 'fail', title: 'Store ops and PATCH'},
  {repo: 'acme/api', n: 416, state: 'merged', title: 'Relay ops'},
  {repo: 'acme/docs', n: 58, state: 'closed', title: 'First draft, superseded'},
];

export const MENU = [{id: 'open', icon: 'right', label: 'Open'}, {id: 'term', icon: 'terminal', label: 'Open terminal'}, {id: 'handoff', icon: 'handoff', label: 'Hand off'},
  {id: 'restart', icon: 'refresh', label: 'Restart', hint: 'keeps records'}, '-', {id: 'kill', icon: 'trash', label: 'Kill session…', danger: true}];

export const MODELS = ['qwen/qwen3-coder', 'deepseek/deepseek-chat', 'mistralai/codestral', 'meta-llama/llama-3.3-70b-instruct', 'google/gemini-2.5-pro', 'openai/gpt-4.1', 'moonshotai/kimi-k2'];

// Untrusted text as an agent might write it: none of it may become markup or a live link.
export const HOSTILE = '<img src=x onerror="alert(1)"> **bold** [click](javascript:alert(1)) <script>alert(2)</script>';
