const {test} = require('node:test');
const assert = require('node:assert/strict');
const C = require('../../../app/web/pages/settings/settings-categories.js');

// GET /api/settings sections as describe() returns them today, names and keys only.
const REGISTRY = [
  ['General', ['general.default_environment', 'general.workspace', 'general.open_target', 'general.login_days']],
  [
    'Agents',
    [
      'agents.claude_remote_control',
      'agents.claude_in_chrome',
      'spawn.limit',
      'spawn.pr_flow',
      'pm.approve_child_plans',
    ],
  ],
  [
    'Sessions',
    [
      'sessions.context_warn_tokens',
      'sessions.context_high_tokens',
      'sessions.context_window',
      'sessions.autocompact',
      'sessions.autocompact_pm',
    ],
  ],
  ['Attention', ['attention.stall_minutes', 'attention.levels', 'attention.ack_on_view']],
  [
    'Messages',
    [
      'messages.nudge',
      'messages.nudge_after',
      'messages.batch_window',
      'messages.waiting_after',
      'messages.wake_filter',
      'messages.rollup_after',
      'messages.rollup_max',
      'messages.cold_hold',
      'hooks.session_state',
      'hooks.needs_notice',
      'hooks.context_notice',
      'hooks.journal_reminder',
      'hooks.journal_after',
    ],
  ],
  ['Work items', ['jira.base_url']],
  ['Appearance', ['appearance.theme', 'appearance.mode', 'appearance.density']],
  ['Updates', ['updates.mode', 'updates.channel', 'updates.check_every', 'updates.window', 'updates.notify_pms']],
  ['Dotfiles', ['dotfiles.path', 'dotfiles.installer', 'dotfiles.installer_args']],
  ['Telemetry', ['telemetry.push_every']],
  [
    'Secrets',
    [
      'secrets.provider',
      'secrets.addr',
      'secrets.namespace',
      'secrets.oidc_role',
      'secrets.oidc_mount',
      'secrets.k8s_role',
      'secrets.provider_path',
    ],
  ],
];
const sections = (rows) =>
  rows.map(([name, keys]) => ({name, settings: keys.map((key) => ({key, value: '', label: '', description: ''}))}));
const keysOn = (categories, cardId) =>
  categories
    .flatMap((c) => c.cards)
    .find((card) => card.id === cardId)
    .settings.map((s) => s.key);
const placed = (categories) => categories.flatMap((c) => c.cards.flatMap((card) => card.settings.map((s) => s.key)));

test('every registry setting lands on exactly one card', () => {
  const all = REGISTRY.flatMap(([, keys]) => keys);
  assert.deepEqual(placed(C.layout(sections(REGISTRY))).sort(), [...all].sort());
});

test('the categories come in nav order, with General first', () => {
  assert.deepEqual(
    C.layout(sections(REGISTRY)).map((c) => c.id),
    ['general', 'agents', 'attention', 'messages', 'appearance', 'widgets', 'integrations', 'privacy', 'system'],
  );
});

test('Claude gets its own settings and General keeps child sessions', () => {
  const cats = C.layout(sections(REGISTRY));
  assert.deepEqual(keysOn(cats, 'claude'), [
    'agents.claude_remote_control',
    'agents.claude_in_chrome',
    'sessions.autocompact',
    'sessions.autocompact_pm',
  ]);
  assert.deepEqual(keysOn(cats, 'child-sessions'), ['spawn.limit', 'spawn.pr_flow', 'pm.approve_child_plans']);
  assert.deepEqual(keysOn(cats, 'sessions'), [
    'sessions.context_warn_tokens',
    'sessions.context_high_tokens',
    'sessions.context_window',
  ]);
  assert.deepEqual(keysOn(cats, 'codex'), []);
});

test('Messages splits into nudges, PM wake-ups and agent notices', () => {
  const cats = C.layout(sections(REGISTRY));
  assert.deepEqual(keysOn(cats, 'nudges'), ['messages.nudge', 'messages.nudge_after', 'messages.batch_window']);
  assert.deepEqual(keysOn(cats, 'pm-wakeups'), [
    'messages.waiting_after',
    'messages.wake_filter',
    'messages.rollup_after',
    'messages.rollup_max',
    'messages.cold_hold',
  ]);
  assert.deepEqual(keysOn(cats, 'agent-notices'), [
    'hooks.session_state',
    'hooks.needs_notice',
    'hooks.context_notice',
    'hooks.journal_reminder',
    'hooks.journal_after',
  ]);
});

test('a new Messages key goes to PM wake-ups and a new hook to agent notices', () => {
  const cats = C.layout(sections([['Messages', ['messages.something_new', 'hooks.something_new']]]));
  assert.deepEqual(keysOn(cats, 'pm-wakeups'), ['messages.something_new']);
  assert.deepEqual(keysOn(cats, 'agent-notices'), ['hooks.something_new']);
});

test('an unknown section gets a card of its own in General, even when its name clashes with a card id', () => {
  const cats = C.layout(
    sections([
      ['Peer sync', ['peers.every']],
      ['General', ['general.workspace']],
      ['Sessions!', ['x.y']],
    ]),
  );
  const general = cats.find((c) => c.id === 'general');
  assert.deepEqual(
    general.cards.map((card) => [card.id, card.title]),
    [
      ['general', 'General'],
      ['session-layouts', 'Session layouts'],
      ['peer-sync', 'Peer sync'],
      ['section-sessions', 'Sessions!'],
    ],
  );
});

test('an empty fields card is left out; service and custom cards stay', () => {
  const cats = C.layout(sections([]));
  assert.deepEqual(
    cats.find((c) => c.id === 'general').cards.map((card) => card.id),
    ['session-layouts'],
  );
  assert.deepEqual(
    cats.find((c) => c.id === 'integrations').cards.map((card) => card.id),
    ['github', 'jira', 'vault', 'environments', 'providers', 'peers'],
  );
  assert.deepEqual(
    cats.find((c) => c.id === 'system').cards.map((card) => card.id),
    ['updates', 'dotfiles', 'about', 'restart'],
  );
});

test('the hash round-trips, and a bad one falls back', () => {
  assert.deepEqual(C.parseHash(C.hashFor('integrations', 'github')), {category: 'integrations', card: 'github'});
  assert.deepEqual(C.parseHash('#messages'), {category: 'messages', card: ''});
  assert.equal(C.hashFor('system', ''), '#system');
  assert.deepEqual(C.parseHash(''), {category: null, card: ''});
  assert.deepEqual(C.parseHash('#'), {category: null, card: ''});
  assert.deepEqual(C.parseHash('#nope/github'), {category: 'general', card: ''});
  assert.deepEqual(C.parseHash('#%E0%A4%A'), {category: null, card: ''});
});

test('the filter matches label, key and description, and custom cards by their words', () => {
  const rows = sections(REGISTRY);
  rows[0].settings[1].label = 'Workspace directory';
  rows[4].settings[3].description = 'Seconds a child may wait on a prompt';
  const cats = C.layout(rows);
  const keys = (q) => C.search(cats, q).flatMap((hit) => hit.settings.map((s) => s.setting.key));
  assert.deepEqual(keys('WORKSPACE DIR'), ['general.workspace']);
  assert.deepEqual(keys('rollup_max'), ['messages.rollup_max']);
  assert.deepEqual(keys('child may wait'), ['messages.waiting_after']);
  const theme = C.search(cats, 'dark');
  assert.deepEqual(
    theme.map((hit) => [hit.category.id, hit.cards.map((card) => card.id), C.hitCount(hit)]),
    [['appearance', ['appearance'], 1]],
  );
  assert.deepEqual(C.search(cats, '   '), []);
});

test('a label shows when there is one, else the key', () => {
  assert.equal(C.labelOf({key: 'a.b', label: 'Thing'}), 'Thing');
  assert.equal(C.labelOf({key: 'a.b', label: ''}), 'a.b');
});

test('a registry-backed service reads Configured once its setting has a value', () => {
  const card = {needs: 'jira.base_url', settings: [{key: 'jira.base_url', value: ''}]};
  assert.equal(C.fieldsStatus(card).text, 'Not set');
  card.settings[0].value = 'https://acme.atlassian.net';
  assert.equal(C.fieldsStatus(card).text, 'Configured');
});

test('the dotfiles settings are on their card under System', () => {
  const system = C.layout(sections(REGISTRY)).find((c) => c.id === 'system');
  assert.ok(system.cards.some((card) => card.id === 'dotfiles' && card.kind === 'dotfiles'));
  assert.deepEqual(keysOn([system], 'dotfiles'), ['dotfiles.path', 'dotfiles.installer', 'dotfiles.installer_args']);
});
