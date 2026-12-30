// The home page's data: an /api/sessions entry as the props of the overridable session-card
// (contract 1), and the filter. The groups are attention-model.js's. Pure, so node tests cover it.
import {safeUrl} from '../base/safe-url.js';
import {summary, parentOf} from './cards-model.js';
import {amount} from './usage-model.js';

const STATE = {draft: 'draft', merged: 'merged', closed: 'closed'};
// The PR's check rollup (GitHub's statusCheckRollup state), independent of its review state.
const CHECKS = {SUCCESS: 'pass', FAILURE: 'fail', ERROR: 'fail', PENDING: 'pending', EXPECTED: 'pending'};
// The PR watcher's lifecycle as the pill's review state.
const REVIEW = {
  ready: 'in_review',
  changes_requested: 'changes_requested',
  approved: 'approved',
  merge_ready: 'merge_ready',
};

// "acme/web#412" as {repo, n}; null when it is not one.
function parseRef(ref) {
  const m = /^(.*)#(\d+)$/.exec(String(ref || ''));
  return m ? {repo: m[1], n: Number(m[2])} : null;
}

function cardPr(pr) {
  const id = pr && parseRef(pr.ref);
  if (!id) return null;
  const out = {...id, state: STATE[pr.lifecycle] || 'open', url: safeUrl(pr.url) || undefined};
  if (CHECKS[pr.checks]) out.checks = CHECKS[pr.checks];
  if (REVIEW[pr.lifecycle]) out.review = REVIEW[pr.lifecycle];
  if (pr.lifecycle === 'checks_failed') out.checks = 'fail';
  if (Array.isArray(pr.failed) && pr.failed.length) out.failed = pr.failed.map(String);
  return out;
}

// GitHub keys ("acme/web#12") show as "#12"; Jira keys as they are.
function cardWorkItem(wi) {
  if (!wi || !wi.key) return undefined;
  const jira = wi.provider === 'jira';
  return {
    kind: jira ? 'jira' : 'github',
    ref: jira ? String(wi.key) : String(wi.key).replace(/^.*(?=#)/, ''),
    url: safeUrl(wi.url) || undefined,
  };
}

function age(stamp, nowMs) {
  if (!stamp) return undefined;
  const m = Math.max(0, Math.floor((nowMs - stamp * 1000) / 60000));
  return m < 1 ? 'now' : m < 60 ? m + 'm' : m < 1440 ? Math.floor(m / 60) + 'h' : Math.floor(m / 1440) + 'd';
}

// The PM above S while it runs: a live parent session, else undefined.
function livePm(s, sessions) {
  const parent = parentOf(s);
  return parent && !s.parent_gone && (sessions || []).some((o) => o.name === parent) ? parent : undefined;
}

function cardSession(s, sessions, nowMs) {
  const below = summary(sessions, s.name).needs;
  const out = {
    name: s.name,
    title: s.title || undefined,
    state: s.status || 'idle',
    needs: (s.needs_open || 0) + below || undefined,
    wi: cardWorkItem(s.work_item_shown),
    age: age(s.last_activity_at, nowMs === undefined ? Date.now() : nowMs),
    prs: (s.pr_list || []).map(cardPr).filter(Boolean),
  };
  if (s.ci_wait) out.ciWait = s.ci_wait;
  if (s.todo && s.todo.total) out.todo = [s.todo.done, s.todo.total];
  if (s.blockers) out.blocked = s.blockers;
  if (s.stuck) out.stuck = {state: s.stuck.state, command: s.stuck.command};
  if (s.usage && s.usage.level) out.context = {level: s.usage.level, pct: s.usage.pct, turnCost: s.usage.turn_cost};
  const model = cardModel(s.model);
  if (model) out.model = model;
  if (s.provider) out.provider = cardProvider(s);
  else if (s.usage && s.usage.agent && s.usage.agent !== 'claude') out.usage = amount(s.usage);
  if (s.attention) out.attention = s.attention;
  const pm = livePm(s, sessions);
  if (pm) out.pm = pm;
  return out;
}

// The node's {id, via} with the short name its badge shows; undefined when the model is unknown.
function cardModel(model) {
  return model && model.id ? {id: model.id, short: shortModel(model.id), via: model.via} : undefined;
}

const FAMILY = '(opus|sonnet|haiku|fable)';
const VERSION = '(\\d)(?:[-.](\\d{1,2})(?!\\d))?';
const CLAUDE_IDS = [
  // claude-opus-5-5, anthropic/claude-sonnet-4.5
  {pattern: new RegExp(`claude-${FAMILY}-${VERSION}`), parts: (m) => [m[1], m[2], m[3]]},
  // claude-3-5-haiku-20241022
  {pattern: new RegExp(`claude-${VERSION}-${FAMILY}`), parts: (m) => [m[3], m[1], m[2]]},
  // the launch aliases
  {pattern: new RegExp(`^${FAMILY}(?:\\[1m\\])?$`), parts: (m) => [m[1]]},
];

/** "Opus 5.5" for a Claude id, else the last path segment of a provider's ("z-ai/glm-5.3" is "glm-5.3"). */
function shortModel(id) {
  for (const {pattern, parts} of CLAUDE_IDS) {
    const m = pattern.exec(id);
    if (m) return claudeName(...parts(m));
  }
  return id.split('/').pop() || id;
}

function claudeName(family, major, minor) {
  const name = family[0].toUpperCase() + family.slice(1);
  return major ? `${name} ${[major, minor].filter(Boolean).join('.')}` : name;
}

// A provider session's label, model and usage: "92k / 1M", with " · $0.41" on a provider that bills per
// token. The card shows the model in its own badge.
function cardProvider(s) {
  return {label: s.provider.label || s.provider.id, model: s.provider.model || '', usage: amount(s.usage) || undefined};
}

// Filter text matches the title, name, work item and repositories.
function matches(s, text) {
  const q = String(text || '')
    .trim()
    .toLowerCase();
  if (!q) return true;
  const wi = s.work_item_shown && s.work_item_shown.key;
  return [s.title, s.name, wi, ...(s.repositories || []).map((r) => r.name)].some((v) =>
    String(v || '')
      .toLowerCase()
      .includes(q),
  );
}

export {cardSession, cardPr, cardWorkItem, cardModel, matches, age, livePm, shortModel};
