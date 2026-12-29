// The attention UI's pure model: a node's `attention` block (docs/design/attention.md) turned into what
// the dashboard draws. The level groups (home), the reason on the name line, the step track and the
// labelled lifecycle strip, the one action that fits the reason, the ⋯ menu items, the PM roll-up and
// the needs-you count. No DOM, so node tests cover it.

export const LEVELS = ['needs', 'check', 'ontrack', 'idle'];
export const LEVEL_LABEL = {needs: 'Needs you', check: 'Check soon', ontrack: 'On track', idle: 'Idle'};
const LEVEL_TONE = {needs: 'waiting', check: 'soon', ontrack: 'accent', idle: ''};

export const levelTone = (level) => LEVEL_TONE[level] || '';

// Before a session's first status tick (or from an older gateway) there is no block: judge by the agent state.
const STATE_LEVEL = {waiting: 'needs', working: 'ontrack', done: 'check'};
const STATE_REASON = {waiting: 'prompt', working: 'working', done: 'done'};

// The node's attention block, or one guessed from its agent state when it has none.
export function attentionOf(s) {
  if (s && s.attention && LEVELS.includes(s.attention.level)) return s.attention;
  const state = (s && (s.status || s.state)) || 'idle';
  return {level: STATE_LEVEL[state] || 'idle', reason: STATE_REASON[state] || 'idle', steps: [], workflow: 'none'};
}

// "12m", "3h", "2d" since unix seconds SINCE.
export function shortAge(since, nowMs = Date.now()) {
  if (typeof since !== 'number' || !since) return '';
  const s = Math.max(0, Math.floor(nowMs / 1000 - since));
  if (s < 60) return 'now';
  if (s < 3600) return Math.floor(s / 60) + 'm';
  if (s < 86400) return Math.floor(s / 3600) + 'h';
  return Math.floor(s / 86400) + 'd';
}

// "acme/web#231" -> {repo: 'acme/web', n: 231, short: '#231'}; null for a prompt id or nothing.
export function parseRef(ref) {
  const m = /^(.+)#(\d+)$/.exec(String(ref || ''));
  return m ? {repo: m[1], n: Number(m[2]), short: '#' + m[2]} : null;
}

// [icon, words after the ref]; a function gets the todo pair for "3/7 · stalled".
const REASONS = {
  prompt: ['flag', 'prompt waiting'],
  question: ['message', 'question'],
  plan: ['list', 'plan to approve'],
  stuck: ['alert', 'stuck'],
  ci_red: ['x', 'failed'],
  pr_ready: ['pr', 'ready'],
  blocked: ['alert', 'blocked'],
  needs_item: ['flag', 'needs you'],
  step: ['message', 'comments to read'],
  stalled: ['clock', (todo) => (todo && todo[1] ? `${todo[0]}/${todo[1]} · stalled` : 'stalled')],
  unreaped: ['check', 'done · unreaped'],
  done: ['check', 'done'],
  changes_requested: ['pr', 'changes requested'],
  ci_wait: ['clock', 'waiting on CI'],
  waiting_on: ['clock', ''],
  working: ['pulse', 'working'],
  idle: ['clock', 'idle'],
};
// Tones that differ from the level's: a red CI and a green done.
const REASON_TONE = {ci_red: 'bad', unreaped: 'done', done: 'done'};

// Reasons whose words come before the target: "Waiting on #231", "Waiting on kid-2".
const LEAD = {waiting_on: 'Waiting on'};

// The accessible name of a lead reason: "Waiting on PR #231" for a PR, "Waiting on session kid-2" for a child.
function leadLabel(att, pr) {
  return `${LEAD[att.reason]} ${pr ? 'PR ' + pr.short : 'session ' + att.ref}`;
}

// What the name line shows: {reason, icon, tone, text, lead?, label?, target?, pr?: {repo, n, short, url?}, age}. PRS are the
// card's PRs ({repo, n, url}), so the ref links to the PR it names.
export function reasonView(att, {todo, prs = [], nowMs} = {}) {
  const [icon, words] = REASONS[att.reason] || REASONS.idle;
  const ref = parseRef(att.ref);
  const pr = ref && {...ref, url: (prs.find((p) => p.repo === ref.repo && p.n === ref.n) || {}).url};
  return {
    reason: att.reason,
    icon,
    tone: REASON_TONE[att.reason] || levelTone(att.level),
    text: typeof words === 'function' ? words(todo) : words,
    pr: pr || null,
    age: shortAge(att.since, nowMs),
    ...(LEAD[att.reason] && {
      lead: LEAD[att.reason],
      label: leadLabel(att, pr),
      target: pr ? '' : String(att.ref || ''),
    }),
  };
}

// The level badge, only where it adds to the group header: CI red, stuck and stalled.
const BADGES = {ci_red: ['bad', 'CI red'], stuck: ['bad', 'stuck'], stalled: ['soon', 'stalled']};
export function badgeFor(att) {
  const b = BADGES[att.reason];
  return b ? {tone: b[0], text: b[1]} : null;
}

// --- the step track and the lifecycle strip -------------------------------------------------------------

const STEP_LABEL = {
  plan: 'plan',
  pr: 'PR',
  ci: 'CI',
  review: 'review',
  merged: 'merged',
  questions: 'questions',
  artifact: 'artifact',
  comments: 'comments',
  specs: 'specs',
  report: 'report',
  children: 'children',
  epic: 'epic closed',
};
const STEP_STATE = {done: 'done', you: 'needs you', now: 'in work', todo: 'to do'};

const counted = (step) => typeof step.of === 'number';

// "PRs 2", "CI 1/2", "merged 1/2", "children 6", "PRs 3/6 merged".
function stepLabel(step, workflow) {
  const base = STEP_LABEL[step.id] || step.id;
  if (!counted(step)) return base;
  if (workflow === 'pm' && step.id === 'merged') return `PRs ${step.n}/${step.of} merged`;
  if (step.id === 'pr') return `PRs ${step.of}`;
  if (step.id === 'children') return `children ${step.n}`;
  return `${base} ${step.n}/${step.of}`;
}

// How full the step in work is, 0..1: its own count, else the todo progress; null for other steps.
function stepFill(step, todo) {
  if (step.state !== 'now') return null;
  if (counted(step) && step.of > 0) return step.n / step.of;
  if (todo && todo[1] > 0) return todo[0] / todo[1];
  return 0;
}

// One segment per workflow step: {id, label, state: done|you|now|todo, fill, tip}. TODO is [done, total].
export function trackModel(att, todo) {
  return (att.steps || []).map((step) => {
    const label = stepLabel(step, att.workflow);
    return {
      id: step.id,
      label,
      state: step.state,
      fill: stepFill(step, todo),
      tip: `${label} · ${STEP_STATE[step.state] || step.state}`,
    };
  });
}

// The labelled strip: {workflow, steps: [{id, label, state}]}, or null for a session with no workflow.
export function stripModel(att) {
  if (!att.steps || !att.steps.length) return null;
  return {
    workflow: att.workflow,
    steps: att.steps.map((step) => ({id: step.id, label: stepLabel(step, att.workflow), state: step.state})),
  };
}

// --- grouping and counts ----------------------------------------------------------------------------------

const sinceOf = (s) => {
  const since = attentionOf(s).since;
  return typeof since === 'number' && since ? since : Infinity;
};

// [[level, sessions]] in level order, empty levels dropped; inside a level the oldest attention first.
export function group(sessions) {
  const by = Object.fromEntries(LEVELS.map((l) => [l, []]));
  for (const s of sessions) by[attentionOf(s).level].push(s);
  const order = (a, b) =>
    sinceOf(a) - sinceOf(b) || String(a.name).localeCompare(String(b.name), undefined, {numeric: true});
  return LEVELS.filter((l) => by[l].length).map((l) => [l, by[l].sort(order)]);
}

// How many sessions need you, at every depth: the count in every page's title and favicon.
export const needsCount = (nodes) => (nodes || []).filter((s) => attentionOf(s).level === 'needs').length;

// A PM's roll-up as one line and a tone: "3 need you · 1 unreaped", or "all on track".
export function rollupView(rollup) {
  if (!rollup) return null;
  const needs = rollup.needs || 0,
    unreaped = rollup.unreaped || 0,
    check = Math.max(0, (rollup.check || 0) - unreaped);
  const parts = [
    needs && `${needs} need${needs === 1 ? 's' : ''} you`,
    unreaped && `${unreaped} unreaped`,
    check && `${check} to check`,
  ].filter(Boolean);
  return {
    text: parts.length ? parts.join(' · ') : 'all on track',
    tone: needs ? 'waiting' : unreaped || check ? 'soon' : '',
  };
}

// --- actions --------------------------------------------------------------------------------------------

const ANSWER = new Set(['prompt', 'question', 'plan']);
const OPEN = new Set(['needs_item', 'step', 'blocked', 'stuck']);

// The one action that fits the reason, for the card's footer:
// {id: answer|review|checks|nudge|tellPm|open, label, primary?, href?}, or null.
export function primaryAction(att, {prs = [], pm} = {}) {
  const r = att.reason;
  if (ANSWER.has(r)) return {id: 'answer', label: 'Answer', primary: true};
  if (r === 'pr_ready' || r === 'ci_red') {
    const {pr} = reasonView(att, {prs});
    if (!pr || !pr.url) return {id: 'open', label: 'Open'};
    return r === 'pr_ready'
      ? {id: 'review', label: 'Review PR', href: pr.url}
      : {id: 'checks', label: 'Open checks', href: pr.url + '/checks'};
  }
  if (r === 'stalled') return {id: 'nudge', label: 'Nudge'};
  if ((r === 'unreaped' || r === 'done') && pm) return {id: 'tellPm', label: 'Tell PM'};
  if (OPEN.has(r)) return {id: 'open', label: 'Open'};
  return null;
}

const HIDEABLE = new Set(['needs', 'check']);
const NUDGE = new Set(['stalled', 'working']);

// The ⋯ menu's attention items, in order, each only when it applies: snooze (1 hour, tomorrow 9:00,
// next event), dismiss, mark unseen, nudge or tell PM, workflow and settings, copy name. PM is the
// session's live PM, if any; SHELL drops what a shell has no use for.
export function menuItems(att, {pm, shell} = {}) {
  const items = [];
  if (HIDEABLE.has(att.level) && !att.snoozed_until && !att.snooze_next_event) {
    items.push(
      {id: 'snooze-1h', label: 'Snooze 1 hour', icon: 'clock'},
      {id: 'snooze-tomorrow', label: 'Snooze until tomorrow 9:00', icon: 'clock'},
      {id: 'snooze-next', label: 'Snooze until next event', icon: 'clock'},
    );
  }
  if (HIDEABLE.has(att.level)) items.push({id: 'dismiss', label: 'Dismiss', icon: 'check'});
  if (att.seen_at) items.push({id: 'unseen', label: 'Mark unseen', icon: 'flag'});
  if (!shell && NUDGE.has(att.reason)) items.push({id: 'nudge', label: 'Nudge', icon: 'send'});
  else if (pm && (att.reason === 'unreaped' || att.reason === 'done'))
    items.push({id: 'tellPm', label: 'Tell PM', icon: 'send'});
  if (!shell) items.push({id: 'workflow', label: 'Workflow and settings…', icon: 'sliders'});
  items.push({id: 'copy', label: 'Copy name', icon: 'copy'});
  return items;
}

// The attention action body for a menu pick, or null for a pick that isn't one. NOWMS sets "tomorrow".
export function actionBody(id, att, nowMs = Date.now()) {
  const base = typeof att.rev === 'number' ? {base_rev: att.rev} : {};
  if (id === 'snooze-1h') return {action: 'snooze', for: '1h', ...base};
  if (id === 'snooze-tomorrow') return {action: 'snooze', for: tomorrowNine(nowMs), ...base};
  if (id === 'snooze-next') return {action: 'snooze', next_event: true, ...base};
  if (id === 'dismiss' || id === 'unseen') return {action: id, ...base};
  return null;
}

// 09:00 tomorrow in the browser's time zone, as unix seconds (the gateway's `tomorrow` uses its own zone).
export function tomorrowNine(nowMs = Date.now()) {
  const d = new Date(nowMs);
  d.setDate(d.getDate() + 1);
  d.setHours(9, 0, 0, 0);
  return Math.floor(d.getTime() / 1000);
}

// What Nudge and Tell PM send, through POST /api/sessions/<name>/messages as the user.
export const nudgeMessage = () => ({
  to: 'pm',
  kind: 'question',
  body: 'Are you stuck? Nothing has moved for a while: say what you are waiting on, or carry on.',
});
export const tellPmMessage = (child) => ({
  to: 'pm',
  kind: 'update',
  body: `${child} is done and waiting for you to reap it: review its report, then kill it or give it new work.`,
});

// --- Settings → Attention: attention.levels moves reasons to another level ------------------------------

// Each reason's default level and what raises it, as docs/design/attention.md lists them.
export const REASONS_BY_LEVEL = [
  ['prompt', 'needs', 'A permission, trust or input prompt'],
  ['question', 'needs', 'A question prompt'],
  ['plan', 'needs', 'A plan waiting for approval'],
  ['stuck', 'needs', 'An uninterruptible kernel wait'],
  ['ci_red', 'needs', 'Failed checks on an open PR'],
  ['pr_ready', 'needs', 'A PR ready for your review'],
  ['blocked', 'needs', 'A todo in state blocked'],
  ['needs_item', 'needs', 'An open Needs-me item'],
  ['step', 'needs', 'A workflow step that waits on you'],
  ['stalled', 'check', 'Working, with no progress for the stall time'],
  ['unreaped', 'check', 'A done child its PM has not killed'],
  ['done', 'check', 'Done'],
  ['changes_requested', 'ontrack', 'Review asked for changes; the agent is on it'],
  ['ci_wait', 'ontrack', 'Checks running'],
  ['waiting_on', 'ontrack', 'Waiting for another PR to merge, or another session'],
  ['working', 'ontrack', 'Working'],
];
const DEFAULT_LEVEL = Object.fromEntries(REASONS_BY_LEVEL.map(([r, l]) => [r, l]));

// {reason: level} from "stalled=needs, done=idle", leaving out pairs that don't parse (the gateway
// refuses those, so a stored value only has good ones) and pairs that repeat the default.
export function parseLevels(text) {
  const out = {};
  for (const part of String(text || '').split(',')) {
    const [reason, level] = part.split('=').map((x) => x.trim());
    if (reason in DEFAULT_LEVEL && LEVELS.includes(level) && DEFAULT_LEVEL[reason] !== level) out[reason] = level;
  }
  return out;
}

// The setting's text for OVERRIDES, in the reasons' order, with defaults left out ('' for none).
export const formatLevels = (overrides) =>
  REASONS_BY_LEVEL.filter(([r]) => overrides[r] && overrides[r] !== DEFAULT_LEVEL[r])
    .map(([r]) => `${r}=${overrides[r]}`)
    .join(', ');

// TEXT with REASON moved to LEVEL (back to its default drops it).
export const withLevel = (text, reason, level) => formatLevels({...parseLevels(text), [reason]: level});
