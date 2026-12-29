import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui, vendor} from '../_load.mjs';

const A = await ui('session/attention-model.js');
const {ATTENTION, NOW} = await ui('fixtures/data.js');
const {h} = await vendor('preact/preact.module.js');
const {render} = await vendor('preact/render-to-string.module.js');
const {Tip} = await ui('base/tip.js');
const {AttentionReason, StepTrack, LifecycleStrip, LevelHeader} = await ui('base/attention.js');

const node = (name, level, since, extra = {}) => ({
  name,
  attention: {level, reason: 'working', since, steps: []},
  ...extra,
});

test('group puts sessions under their level in level order, oldest attention first, and drops empty levels', () => {
  const groups = A.group([
    node('b', 'needs', 300),
    node('a', 'needs', 100),
    node('c', 'idle'),
    node('d', 'ontrack', 50),
    node('e', 'needs', 100),
  ]);
  assert.deepEqual(
    groups.map(([l, items]) => [l, items.map((s) => s.name)]),
    [
      ['needs', ['a', 'e', 'b']],
      ['ontrack', ['d']],
      ['idle', ['c']],
    ],
  );
});

test('a session without an attention block is judged by its agent state', () => {
  assert.deepEqual(
    A.group([{name: 'w', status: 'waiting'}, {name: 'd', status: 'done'}, {name: 'x'}]).map(([l]) => l),
    ['needs', 'check', 'idle'],
  );
  assert.equal(A.attentionOf({status: 'working'}).reason, 'working');
});

test('needsCount counts every session at needs', () => {
  assert.equal(
    A.needsCount([node('a', 'needs'), node('b', 'check'), node('c', 'needs'), {name: 'd', status: 'waiting'}]),
    3,
  );
  assert.equal(A.needsCount(null), 0);
});

test('trackModel gives one segment per step, fills the step in work from its count or the todo, and labels counts', () => {
  const several = A.trackModel(ATTENTION.severalPrs);
  assert.deepEqual(
    several.map((s) => [s.label, s.state, s.fill]),
    [
      ['plan', 'done', null],
      ['PRs 2', 'done', null],
      ['CI 2/2', 'done', null],
      ['review', 'you', null],
      ['merged 1/2', 'now', 0.5],
    ],
  );
  assert.equal(several[3].tip, 'review · needs you');
  assert.equal(A.trackModel(ATTENTION.stalled, [3, 7])[0].fill, 3 / 7);
  assert.equal(A.trackModel(ATTENTION.stalled)[0].fill, 0);
  assert.deepEqual(
    A.trackModel(ATTENTION.pm).map((s) => s.label),
    ['children 6', 'PRs 3/6 merged', 'epic closed'],
  );
  assert.deepEqual(A.trackModel(ATTENTION.idle), []);
});

test('stripModel labels the steps and is null without a workflow', () => {
  assert.deepEqual(
    A.stripModel(ATTENTION.spike).steps.map((s) => s.label),
    ['questions', 'artifact', 'comments', 'specs', 'report'],
  );
  assert.equal(A.stripModel(ATTENTION.idle), null);
});

test("reasonView names the PR it is about, links it from the card's PRs, and dates it", () => {
  const prs = [{repo: 'acme/web', n: 231, url: 'https://github.com/acme/web/pull/231'}];
  assert.deepEqual(A.reasonView(ATTENTION.prReady, {prs, nowMs: NOW}), {
    reason: 'pr_ready',
    icon: 'pr',
    tone: 'waiting',
    text: 'ready',
    pr: {repo: 'acme/web', n: 231, short: '#231', url: prs[0].url},
    age: '12m',
  });
  assert.equal(A.reasonView(ATTENTION.ciRed, {nowMs: NOW}).tone, 'bad');
  assert.equal(A.reasonView(ATTENTION.question, {nowMs: NOW}).pr, null, 'a prompt id is not a PR');
  assert.equal(A.reasonView(ATTENTION.stalled, {todo: [3, 7], nowMs: NOW}).text, '3/7 · stalled');
  assert.equal(A.reasonView(ATTENTION.unreaped, {nowMs: NOW}).tone, 'done');
  assert.equal(A.reasonView({level: 'needs', reason: 'nonsense'}).icon, 'clock');
});

test('badgeFor shows a badge only where it adds to the group header', () => {
  assert.deepEqual(A.badgeFor(ATTENTION.ciRed), {tone: 'bad', text: 'CI red'});
  assert.deepEqual(A.badgeFor(ATTENTION.stalled), {tone: 'soon', text: 'stalled'});
  assert.equal(A.badgeFor(ATTENTION.prReady), null);
});

test('primaryAction fits the reason', () => {
  const prs = [
    {repo: 'acme/web', n: 231, url: 'https://github.com/acme/web/pull/231'},
    {repo: 'acme/web', n: 229, url: 'https://github.com/acme/web/pull/229'},
  ];
  assert.deepEqual(A.primaryAction(ATTENTION.question), {id: 'answer', label: 'Answer', primary: true});
  assert.deepEqual(A.primaryAction(ATTENTION.prReady, {prs}), {id: 'review', label: 'Review PR', href: prs[0].url});
  assert.deepEqual(A.primaryAction(ATTENTION.ciRed, {prs}), {
    id: 'checks',
    label: 'Open checks',
    href: prs[1].url + '/checks',
  });
  assert.equal(A.primaryAction(ATTENTION.ciRed).id, 'open', 'no PR url: open the session');
  assert.equal(A.primaryAction(ATTENTION.stalled).id, 'nudge');
  assert.equal(A.primaryAction(ATTENTION.unreaped, {pm: 'pm-web'}).id, 'tellPm');
  assert.equal(A.primaryAction(ATTENTION.unreaped), null);
  assert.equal(A.primaryAction(ATTENTION.working), null);
});

test('menuItems show only what applies, in the menu order', () => {
  const ids = (att, opts) => A.menuItems(att, opts).map((i) => i.id);
  assert.deepEqual(ids(ATTENTION.prReady), [
    'snooze-1h',
    'snooze-tomorrow',
    'snooze-next',
    'dismiss',
    'workflow',
    'copy',
  ]);
  assert.deepEqual(ids(ATTENTION.unreaped, {pm: 'pm-web'}), [
    'snooze-1h',
    'snooze-tomorrow',
    'snooze-next',
    'dismiss',
    'unseen',
    'tellPm',
    'workflow',
    'copy',
  ]);
  assert.deepEqual(ids(ATTENTION.stalled, {pm: 'pm-web'}), [
    'snooze-1h',
    'snooze-tomorrow',
    'snooze-next',
    'dismiss',
    'nudge',
    'workflow',
    'copy',
  ]);
  assert.deepEqual(ids(ATTENTION.working), ['nudge', 'workflow', 'copy'], 'nothing to hide on track');
  assert.deepEqual(ids(ATTENTION.idle, {shell: true}), ['copy']);
  assert.deepEqual(ids({...ATTENTION.prReady, snoozed_until: 1}), ['dismiss', 'workflow', 'copy'], 'already snoozed');
});

test("actionBody sends base_rev, and tomorrow 9:00 in the browser's zone", () => {
  assert.deepEqual(A.actionBody('snooze-1h', ATTENTION.prReady), {action: 'snooze', for: '1h', base_rev: 3});
  assert.deepEqual(A.actionBody('snooze-next', ATTENTION.prReady), {action: 'snooze', next_event: true, base_rev: 3});
  assert.deepEqual(A.actionBody('dismiss', {level: 'needs'}), {action: 'dismiss'});
  assert.equal(A.actionBody('copy', ATTENTION.prReady), null);
  const at = new Date(A.actionBody('snooze-tomorrow', ATTENTION.prReady, NOW).for * 1000);
  const today = new Date(NOW);
  assert.equal(at.getHours(), 9);
  assert.equal(at.getMinutes(), 0);
  assert.equal(Math.round((new Date(at).setHours(0) - new Date(today).setHours(0, 0, 0, 0)) / 86400000), 1);
});

test("rollupView reads a PM's roll-up as one line", () => {
  assert.deepEqual(A.rollupView({needs: 3, check: 1, unreaped: 1}), {text: '3 need you · 1 unreaped', tone: 'waiting'});
  assert.deepEqual(A.rollupView({needs: 1, check: 2, unreaped: 0}), {
    text: '1 needs you · 2 to check',
    tone: 'waiting',
  });
  assert.deepEqual(A.rollupView({needs: 0, check: 0, unreaped: 0}), {text: 'all on track', tone: ''});
  assert.equal(A.rollupView(null), null);
});

test('shortAge', () => {
  assert.equal(A.shortAge(NOW / 1000 - 30, NOW), 'now');
  assert.equal(A.shortAge(NOW / 1000 - 3 * 3600, NOW), '3h');
  assert.equal(A.shortAge(NOW / 1000 - 2 * 86400, NOW), '2d');
  assert.equal(A.shortAge(null, NOW), '');
});

test('Tip describes its trigger and never uses the native title', () => {
  const own = render(h(Tip, {text: 'review · needs you'}, h('span', {class: 'bar'})));
  assert.match(own, /tabindex="0" role="img" aria-label="review · needs you"/);
  assert.match(own, /role="tooltip" id="([^"]+)"/);
  assert.doesNotMatch(own, /title=/);
  const labelled = render(h(Tip, {text: 'longer words', label: 'short'}, 'x'));
  const id = /role="tooltip" id="([^"]+)"/.exec(labelled)[1];
  assert.match(labelled, new RegExp(`aria-describedby="${id}"`));
  const control = render(h(Tip, {text: 'hint', control: true}, h('button', {type: 'button'}, 'pm-web')));
  assert.match(control, /<button type="button" aria-describedby="[^"]+">pm-web<\/button>/);
  assert.doesNotMatch(control, /tabindex/);
});

test('the attention components render nothing without data, and name what colour shows', () => {
  assert.equal(render(h(StepTrack, {att: ATTENTION.idle})), '');
  assert.equal(render(h(LifecycleStrip, {att: ATTENTION.idle})), '');
  assert.equal(render(h(AttentionReason, {})), '');
  assert.match(
    render(h(AttentionReason, {att: ATTENTION.stalled, todo: [3, 7], now: NOW})),
    /<span class="dx-sr">Check soon: <\/span>/,
  );
  assert.match(render(h(LifecycleStrip, {att: ATTENTION.prReady})), /review<span class="dx-sr">, needs you<\/span>/);
  assert.match(render(h(StepTrack, {att: ATTENTION.severalPrs})), /style="--p:50%;?"/);
  assert.match(
    render(h(LevelHeader, {level: 'idle', count: 2, folded: true, onToggle() {}})),
    /<h2 class="dx-lvl idle"><button type="button" class="tw" aria-expanded="false"/,
  );
});

test('attention.levels round-trips, dropping defaults and pairs that do not parse', () => {
  assert.deepEqual(A.parseLevels('stalled=needs, done=idle, prompt=needs, bogus=needs, ci_red=nowhere'), {
    stalled: 'needs',
    done: 'idle',
  });
  assert.equal(A.formatLevels({done: 'idle', stalled: 'needs', working: 'ontrack'}), 'stalled=needs, done=idle');
  assert.equal(A.withLevel('stalled=needs', 'done', 'idle'), 'stalled=needs, done=idle');
  assert.equal(
    A.withLevel('stalled=needs, done=idle', 'stalled', 'check'),
    'done=idle',
    'back to the default drops it',
  );
  assert.equal(A.withLevel('', 'working', 'ontrack'), '');
});

test('a waiting_on reason reads "Waiting on #N" and names itself for a PR or a session', () => {
  const att = {level: 'ontrack', reason: 'waiting_on', ref: 'acme/web#671', since: NOW - 60};
  const prView = A.reasonView(att, {nowMs: NOW * 1000});
  assert.equal(prView.lead, 'Waiting on');
  assert.equal(prView.label, 'Waiting on PR #671');
  const html = render(h(AttentionReason, {att, now: NOW * 1000}));
  assert.match(
    html,
    /<span class="dx-sr">Waiting on PR #671<\/span><span class="why" aria-hidden="true">Waiting on<\/span><span class="ref">#671<\/span>/,
  );
  const child = A.reasonView({...att, ref: 'kid-2'});
  assert.equal(child.label, 'Waiting on session kid-2');
  assert.equal(child.target, 'kid-2');
});
