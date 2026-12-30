import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const M = await ui('session/home-model.js');

const NOW = Date.parse('2026-01-01T12:00:00Z');
const entry = (extra = {}) => ({
  name: 'ui-1',
  title: 'Fix the filter',
  status: 'working',
  last_activity_at: NOW / 1000 - 300,
  needs_open: 0,
  pr_list: [],
  todo: {done: 0, total: 0},
  blockers: 0,
  ...extra,
});

test('a session becomes the card props: title, work item, todo, age and PRs', () => {
  const c = M.cardSession(
    entry({
      todo: {done: 2, total: 5},
      blockers: 1,
      work_item_shown: {provider: 'github', key: 'acme/web#12', url: 'https://github.com/acme/web/issues/12'},
      pr_list: [
        {ref: 'acme/web#40', lifecycle: 'checks_failed', checks: 'FAILURE', url: 'https://github.com/acme/web/pull/40'},
      ],
    }),
    [],
    NOW,
  );
  assert.deepEqual(c.todo, [2, 5]);
  assert.equal(c.blocked, 1);
  assert.equal(c.age, '5m');
  assert.deepEqual(c.wi, {kind: 'github', ref: '#12', url: 'https://github.com/acme/web/issues/12'});
  assert.deepEqual(c.prs, [
    {repo: 'acme/web', n: 40, state: 'open', checks: 'fail', url: 'https://github.com/acme/web/pull/40'},
  ]);
});

test('PR state comes from the lifecycle and checks from the rollup, independently', () => {
  const pr = (lifecycle, checks, extra) => M.cardPr({ref: 'acme/api#7', lifecycle, checks, ...extra});
  assert.equal(pr('draft', 'FAILURE').state, 'draft');
  assert.equal(pr('draft', 'FAILURE').checks, 'fail');
  assert.equal(pr('approved', 'PENDING').checks, 'pending');
  assert.equal(pr('changes_requested', 'SUCCESS').checks, 'pass');
  assert.equal(pr('merged', 'SUCCESS').state, 'merged');
  assert.equal(pr('closed', null).state, 'closed');
  assert.equal(pr('ready', null).checks, undefined);
  assert.equal(pr('ready', 'SUCCESS', {url: 'javascript:alert(1)'}).url, undefined);
  assert.equal(M.cardPr({ref: 'not a ref', lifecycle: 'ready'}), null);
});

test('a PR card keeps its review state and failing checks', () => {
  const pr = (lifecycle, extra) => M.cardPr({ref: 'acme/api#7', lifecycle, ...extra});
  assert.equal(pr('ready').review, 'in_review');
  assert.equal(pr('changes_requested').review, 'changes_requested');
  assert.equal(pr('approved').review, 'approved');
  assert.equal(pr('merge_ready').review, 'merge_ready');
  assert.equal(pr('draft').review, undefined);
  assert.equal(pr('merged').review, undefined);
  assert.equal(pr('checks_failed').checks, 'fail');
  assert.deepEqual(pr('checks_failed', {failed: ['lint', 'test']}).failed, ['lint', 'test']);
  assert.equal(pr('ready', {failed: []}).failed, undefined);
});

test('the blocker count is kept', () => {
  assert.equal(M.cardSession(entry({blockers: 3}), [], NOW).blocked, 3);
  assert.equal(M.cardSession(entry({blockers: 0}), [], NOW).blocked, undefined);
});

test('a Jira item keeps its key; no key means no work item', () => {
  assert.equal(M.cardWorkItem({provider: 'jira', key: 'JIRA-214'}).kind, 'jira');
  assert.equal(M.cardWorkItem({provider: 'jira', key: 'JIRA-214'}).ref, 'JIRA-214');
  assert.equal(M.cardWorkItem(null), undefined);
});

test('needs counts the session and everything below it', () => {
  const all = [entry({name: 'pm', needs_open: 1}), entry({name: 'kid', parent: 'pm', needs_open: 2})];
  assert.equal(M.cardSession(all[0], all, NOW).needs, 3);
  assert.equal(M.cardSession(entry({name: 'solo'}), [], NOW).needs, undefined);
});

test('hostile text stays text: the model passes it through unparsed', () => {
  const evil = '<img src=x onerror=alert(1)>';
  assert.equal(M.cardSession(entry({title: evil}), [], NOW).title, evil);
});

test('the filter matches title, name, work item and repository', () => {
  const s = entry({work_item_shown: {key: 'JIRA-214'}, repositories: [{name: 'acme/web'}]});
  for (const q of ['filter', 'ui-1', 'jira-214', 'acme/web', '']) assert.ok(M.matches(s, q), q);
  assert.ok(!M.matches(s, 'nothing'));
});

test('age is short and never negative', () => {
  assert.equal(M.age(NOW / 1000 + 60, NOW), 'now');
  assert.equal(M.age(NOW / 1000 - 7200, NOW), '2h');
  assert.equal(M.age(NOW / 1000 - 86400 * 3, NOW), '3d');
  assert.equal(M.age(null, NOW), undefined);
});

test('a costly context reaches the card, a cheap one does not', () => {
  const costly = M.cardSession(entry({usage: {context: 130000, level: 'warn', pct: 65, turn_cost: 0.04}}), [], NOW);
  assert.deepEqual(costly.context, {level: 'warn', pct: 65, turnCost: 0.04});
  assert.equal(M.cardSession(entry({usage: {context: 1000, level: null, pct: 0}}), [], NOW).context, undefined);
  assert.equal(M.cardSession(entry({}), [], NOW).context, undefined);
});

test('a stuck session carries what it waits on to its card', () => {
  const stuck = {since: 1, pid: 9, state: 'U', command: 'ls /mnt/share'};
  assert.deepEqual(M.cardSession(entry({stuck}), [], NOW).stuck, {state: 'U', command: 'ls /mnt/share'});
  assert.equal(M.cardSession(entry(), [], NOW).stuck, undefined);
});

test('a pending CI wait reaches the card props, and no wait leaves them out', () => {
  const wait = {ref: 'acme/web#412', since: NOW / 1000 - 600, sha: ''};
  assert.deepEqual(M.cardSession(entry({ci_wait: wait}), [], NOW).ciWait, wait);
  assert.equal('ciWait' in M.cardSession(entry({ci_wait: null}), [], NOW), false);
});

test('cardSession carries the attention block and the live PM', () => {
  const pm = entry({name: 'pm-web'});
  const child = entry({name: 'ui-1', parent: 'pm-web:0', attention: {level: 'check', reason: 'unreaped', steps: []}});
  const c = M.cardSession(child, [pm, child], NOW);
  assert.deepEqual(c.attention, child.attention);
  assert.equal(c.pm, 'pm-web');
  assert.equal(M.cardSession({...child, parent_gone: true}, [pm, child], NOW).pm, undefined);
  assert.equal(M.cardSession(child, [child], NOW).pm, undefined, 'a parent that is not running is no PM to tell');
  assert.equal(M.cardSession(entry(), [], NOW).attention, undefined);
});

test('a provider session gets a badge with its usage; a plan session none', () => {
  const provider = {id: 'ogo', label: 'OpenCode Go', model: 'glm-5.3', billing: 'subscription'};
  const c = M.cardSession(
    entry({provider, usage: {context: 92000, window: 1000000, billing: 'subscription', cost: null}}),
    [],
    NOW,
  );
  assert.deepEqual(c.provider, {label: 'OpenCode Go', model: 'glm-5.3', usage: '92k / 1.0M'});
  const paid = M.cardSession(
    entry({
      provider: {...provider, billing: 'per_token'},
      usage: {context: 92000, window: 1000000, billing: 'per_token', cost: 0.41},
    }),
    [],
    NOW,
  );
  assert.equal(paid.provider.usage, '92k / 1.0M · $0.41');
  assert.equal(M.cardSession(entry({provider: {id: 'gone', model: 'm'}}), [], NOW).provider.label, 'gone');
  assert.equal(M.cardSession(entry({usage: {context: 5}}), [], NOW).provider, undefined);
});

test('a Codex session on its own plan gets a usage line; a Claude one none, and a provider keeps its own', () => {
  const usage = {agent: 'codex', context: 92000, window: 258400, cost: null};
  assert.equal(M.cardSession(entry({usage}), [], NOW).usage, '92k / 258k');
  assert.equal(M.cardSession(entry({usage: {context: 92000}}), [], NOW).usage, undefined);
  const paid = M.cardSession(
    entry({usage: {...usage, billing: 'per_token', cost: 0.41}, provider: {id: 'or', label: 'OpenRouter', model: 'm'}}),
    [],
    NOW,
  );
  assert.equal(paid.usage, undefined);
  assert.equal(paid.provider.usage, '92k / 258k · $0.41');
});

const onModel = (id, via, extra = {}) => M.cardSession(entry({model: {id, via}, ...extra}), [], NOW);

test('a card names the model it runs on, short, with what serves it', () => {
  assert.deepEqual(onModel('claude-opus-5-5[1m]', 'Claude plan').model, {
    id: 'claude-opus-5-5[1m]',
    short: 'Opus 5.5',
    via: 'Claude plan',
  });
  assert.deepEqual(onModel('gpt-5.5', 'Codex plan').model, {id: 'gpt-5.5', short: 'gpt-5.5', via: 'Codex plan'});
  const provider = {id: 'acme', label: 'Acme', model: 'z-ai/glm-5.3'};
  const c = onModel('z-ai/glm-5.3', 'Acme', {provider, usage: {context: 92_000, window: 1_000_000}});
  assert.equal(c.model.short, 'glm-5.3');
  assert.match(c.provider.usage, /92k/);
  assert.equal(onModel('claude-sonnet-5', 'Claude plan').model.short, 'Sonnet 5');
  assert.equal(M.cardSession(entry(), [], NOW).model, undefined);
  assert.equal(M.cardSession(entry({model: null}), [], NOW).model, undefined);
});

test('a model id shortens to a Claude name, else to its last path segment', () => {
  const short = Object.fromEntries(
    [
      'opus',
      'haiku[1m]',
      'claude-sonnet-4-20250514',
      'claude-3-5-haiku-20241022',
      'anthropic/claude-sonnet-4.5',
      'us.anthropic.claude-opus-4-1-20250805-v1:0',
      'meta-llama/llama-3.3-70b:free',
      'qwen3:32b',
      'trailing/',
    ].map((id) => [id, M.shortModel(id)]),
  );
  assert.deepEqual(short, {
    opus: 'Opus',
    'haiku[1m]': 'Haiku',
    'claude-sonnet-4-20250514': 'Sonnet 4',
    'claude-3-5-haiku-20241022': 'Haiku 3.5',
    'anthropic/claude-sonnet-4.5': 'Sonnet 4.5',
    'us.anthropic.claude-opus-4-1-20250805-v1:0': 'Opus 4.1',
    'meta-llama/llama-3.3-70b:free': 'llama-3.3-70b:free',
    'qwen3:32b': 'qwen3:32b',
    'trailing/': 'trailing/',
  });
});

test('a Pi session shows its usage like Codex, and a provider still keeps its own badge', () => {
  const usage = {agent: 'pi', context: 92000, window: null, cost: 0.41, billing: 'per_token'};
  assert.equal(M.cardSession(entry({usage}), [], NOW).usage, '92k · $0.41');
  assert.equal(
    M.cardSession(entry({usage, provider: {id: 'pi', label: 'Pi', model: 'openrouter/x'}}), [], NOW).usage,
    undefined,
  );
});
