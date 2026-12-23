// The home page's data: an /api/sessions entry as the props of the overridable session-card
// (contract 1), and the groups the cards sit in. Pure, so node tests cover it.
(function (root) {
  const cards = () => root.devboxCards || require('./session-cards.js');
  const safeUrl = (u) => (typeof u === 'string' && /^https?:\/\//i.test(u) ? u : '');
  const STATE = {draft: 'draft', merged: 'merged', closed: 'closed'};
  // The PR's check rollup (GitHub's statusCheckRollup state), independent of its review state.
  const CHECKS = {SUCCESS: 'pass', FAILURE: 'fail', ERROR: 'fail', PENDING: 'pending', EXPECTED: 'pending'};
  // The PR watcher's lifecycle as the pill's review state.
  const REVIEW = {ready: 'in_review', changes_requested: 'changes_requested', approved: 'approved', merge_ready: 'merge_ready'};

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
    return {kind: jira ? 'jira' : 'github', ref: jira ? String(wi.key) : String(wi.key).replace(/^.*(?=#)/, ''), url: safeUrl(wi.url) || undefined};
  }

  function age(stamp, nowMs) {
    if (!stamp) return undefined;
    const m = Math.max(0, Math.floor((nowMs - stamp * 1000) / 60000));
    return m < 1 ? 'now' : m < 60 ? m + 'm' : m < 1440 ? Math.floor(m / 60) + 'h' : Math.floor(m / 1440) + 'd';
  }

  function cardSession(s, sessions, nowMs) {
    const below = cards().summary(sessions, s.name).needs;
    const out = {name: s.name, title: s.title || undefined, state: s.status || 'idle', needs: (s.needs_open || 0) + below || undefined,
      wi: cardWorkItem(s.work_item_shown), age: age(s.last_activity_at, nowMs === undefined ? Date.now() : nowMs),
      prs: (s.pr_list || []).map(cardPr).filter(Boolean)};
    if (s.todo && s.todo.total) out.todo = [s.todo.done, s.todo.total];
    if (s.blockers) out.blocked = s.blockers;
    if (s.usage && s.usage.level) out.context = {level: s.usage.level, pct: s.usage.pct, turnCost: s.usage.turn_cost};
    return out;
  }

  const BUCKETS = [['Needs you', (s) => s.status === 'waiting' || (s.needs_open || 0) > 0], ['Working', (s) => s.status === 'working'], ['Idle and done', () => true]];

  // The design's default grouping: what needs the user first, then what runs, then the rest.
  function buckets(sessions) {
    const out = BUCKETS.map(([title]) => [title, []]);
    for (const s of sessions) out[BUCKETS.findIndex(([, test]) => test(s))][1].push(s);
    return out.filter(([, items]) => items.length);
  }

  // Filter text matches the title, name, work item and repositories.
  function matches(s, text) {
    const q = String(text || '').trim().toLowerCase();
    if (!q) return true;
    const wi = s.work_item_shown && s.work_item_shown.key;
    return [s.title, s.name, wi, ...(s.repositories || []).map((r) => r.name)].some((v) => String(v || '').toLowerCase().includes(q));
  }

  const api = {cardSession, cardPr, cardWorkItem, buckets, matches, age};
  if (typeof module !== 'undefined') module.exports = api;
  root.devboxHome = api;
})(typeof window === 'undefined' ? globalThis : window);
