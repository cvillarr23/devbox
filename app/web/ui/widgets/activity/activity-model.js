// The Activity widget's model: the session's journal (decisions, fixes, PRs, hand-offs …, from the
// `journal` log widget) and, behind the System chip, its raw event log (events.jsonl), merged into
// one newest-first list of rows grouped by day. Pure functions over plain data, so node tests can
// cover every case without a DOM.
import {safeUrl} from '../../base/safe-url.js';

export const TYPES = [
  'note',
  'command',
  'link',
  'pr',
  'fix',
  'decision',
  'release',
  'handoff',
  'plan',
  'progress',
  'blocker',
  'question',
];
// What an ancestor sees of its subtree by default (widgets.CURATED_TYPES), and Activity's default view.
export const CURATED = ['decision', 'pr', 'release', 'fix', 'blocker', 'handoff'];
export const AUTHORS = ['all', 'agent', 'user', 'auto'];
export const AUTHOR_LABELS = {all: 'All', agent: 'Agent', user: 'You', auto: 'devbox'};
export const TYPE_LABELS = {
  note: 'Notes',
  command: 'Commands',
  link: 'Links',
  pr: 'PRs',
  fix: 'Fixes',
  decision: 'Decisions',
  release: 'Releases',
  handoff: 'Hand-offs',
  plan: 'Plans',
  progress: 'Progress',
  blocker: 'Blockers',
  question: 'Questions',
};
const TYPE_ICONS = {
  note: 'message',
  command: 'terminal',
  link: 'ext',
  pr: 'pr',
  fix: 'wrench',
  decision: 'split',
  release: 'send',
  handoff: 'handoff',
  plan: 'list',
  progress: 'bot',
  blocker: 'alert',
  question: 'help',
};

// --- journal entries --------------------------------------------------------

export function authorKind(entry) {
  const session = (entry.added_by || {}).session;
  return session === 'user' ? 'user' : session === 'auto' ? 'auto' : 'agent';
}

// "you", "devbox", or SESSION:PANE for an agent.
export function authorLabel(entry) {
  const kind = authorKind(entry);
  if (kind !== 'agent') return kind === 'user' ? 'you' : 'devbox';
  const by = entry.added_by || {};
  return by.pane ? by.session + ':' + by.pane : by.session || 'agent';
}

const SEARCHED = ['text', 'command', 'output', 'pr', 'link', 'problem', 'why', 'tags', 'session', 'type'];

// Every word of QUERY appears somewhere in HAY (case-insensitive); an empty query matches all.
function matchesWords(hay, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return true;
  const text = String(hay).toLowerCase();
  return q.split(/\s+/).every((word) => text.includes(word));
}

export function matchesQuery(entry, query) {
  return matchesWords(
    SEARCHED.map((k) => entry[k] || '')
      .concat(authorLabel(entry))
      .join('\n'),
    query,
  );
}

// The types VIEW shows: curated, all, or one type.
function viewTypes(view) {
  if (view === 'all') return null;
  return new Set(TYPES.includes(view) ? [view] : CURATED);
}

// ENTRIES (oldest first, as the store returns them) filtered and newest first.
// opts: {view: curated|all|<type>, author: all|agent|user|auto, query}
export function filter(entries, opts = {}) {
  const types = viewTypes(opts.view || 'curated');
  const author = opts.author || 'all';
  return (entries || [])
    .filter((e) => e && typeof e === 'object')
    .filter((e) => !types || types.has(e.type))
    .filter((e) => author === 'all' || authorKind(e) === author)
    .filter((e) => matchesQuery(e, opts.query))
    .sort((a, b) => (b.at || 0) - (a.at || 0));
}

// The type chips worth offering: the types present, in TYPES order, plus the one selected.
export function chipTypes(entries, selected) {
  const present = new Set((entries || []).map((e) => e && e.type).concat(selected || []));
  return TYPES.filter((t) => present.has(t));
}

// "#412" for owner/repo#412.
export function prNumber(ref) {
  const m = /#(\d+)$/.exec(String(ref || ''));
  return m ? '#' + m[1] : String(ref || '');
}

// A line of Markdown as plain text: emphasis and code marks dropped, a link as its text.
export function plain(line) {
  return String(line)
    .replace(/\[([^\]]+)\]\([^)\s]+\)/g, '$1')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/\*([^*\s][^*]*)\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^\s*#{1,6}\s+/, '');
}

// The one-line summary a collapsed entry shows, as plain text. A fix reads "problem → fix".
export function headline(entry) {
  const first = (s) =>
    plain(
      String(s || '')
        .split('\n')
        .find((l) => l.trim()) || '',
    );
  if (entry.type === 'fix' && entry.problem) return first(entry.problem) + ' → ' + first(entry.text);
  return first(entry.text) || first(entry.command) || (entry.pr ? prNumber(entry.pr) : '') || first(entry.link);
}

const PR_STATE = {draft: 'draft', merged: 'merged', closed: 'closed'};
const PR_CHECKS = {checks_failed: 'fail', merge_ready: 'pass'};

// PRBadge props for an entry's PR ref (owner/repo#N) and the lifecycle devbox keeps live
// (pr_watcher.LIFECYCLES): draft, merged and closed show as such, every other stage as open, and
// failing or passing checks as a check mark. null when the ref is not owner/repo#N.
export function prBadge(entry) {
  const m = /^([^\s#]+\/[^\s#]+)#(\d+)$/.exec(String(entry.pr || '').trim());
  if (!m) return null;
  const pr = {repo: m[1], n: Number(m[2]), state: PR_STATE[entry.state] || 'open'};
  if (PR_CHECKS[entry.state]) pr.checks = PR_CHECKS[entry.state];
  if (entry.type === 'pr' && safeUrl(entry.link)) pr.url = entry.link;
  return pr;
}

const PR_STAGES = {
  checks_failed: ['checks failed', 'bad'],
  changes_requested: ['changes requested', 'bad'],
  approved: ['approved', 'done'],
  merge_ready: ['ready to merge', 'done'],
};

// The review stage a PR badge can't show (it knows only open, draft, merged and closed), as
// {text, tone} for a Badge beside it, or null.
export function prStage(entry) {
  const stage = entry.type === 'pr' && PR_STAGES[entry.state];
  return stage ? {text: stage[0], tone: stage[1]} : null;
}

// Whether expanding ENTRY shows more than its row: text beyond the headline (a link counts, since
// the plain-text headline drops its URL), or another field.
export function hasDetail(entry) {
  const text = String(entry.text || '').trim();
  const more = text && (plain(text) !== headline(entry) || /\]\(https?:\/\//i.test(text));
  return !!(entry.problem || entry.why || entry.output || entry.tags || more);
}

function prIcon(entry) {
  return {merged: 'merged', closed: 'prclosed', draft: 'prdraft'}[entry.state] || 'pr';
}

// A journal entry as an Activity row.
export function journalRow(entry) {
  const pr = prBadge(entry);
  return {
    key: 'j:' + (entry.session ? entry.session + ':' : '') + entry.id,
    at: entry.at,
    source: 'journal',
    kind: entry.type,
    icon: entry.type === 'pr' ? prIcon(entry) : TYPE_ICONS[entry.type] || 'circle',
    title: headline(entry),
    who: authorLabel(entry),
    session: entry.session || null,
    pr,
    stage: prStage(entry),
    command: entry.command || '',
    // A PR badge that knows its URL opens it; otherwise the link gets its own button.
    link: pr && pr.url ? '' : safeUrl(entry.link),
    entry,
  };
}

// --- system events (events.jsonl) -------------------------------------------

export const TIMELINE_TYPES = [
  'user_action',
  'membership',
  'child_started',
  'child_ended',
  'child_done',
  'child_finished',
  'pr',
  'prompt',
  'pr_merge',
  'pr_ok',
  'digest',
];
const EVENT_ICONS = {
  user_action: 'user',
  membership: 'plus',
  child_started: 'pulse',
  child_ended: 'check',
  child_done: 'check',
  child_finished: 'check',
  pr: 'pr',
  prompt: 'help',
  pr_merge: 'merged',
  pr_ok: 'check',
  digest: 'send',
};

// A PM's wake (a `digest` record): how many of its lines needed the PM, were finished children or quiet news.
function wakeSummary(e) {
  const parts = [
    [e.needs, 'need you'],
    [e.finished, 'finished'],
    [e.quiet, 'quiet'],
  ]
    .filter(([n]) => n > 0)
    .map(([n, what]) => n + ' ' + what);
  return (
    'woke the PM: ' + (parts.join(' · ') || 'nothing listed') + (e.held_min > 0 ? ' (held ' + e.held_min + ' min)' : '')
  );
}

export function eventSummary(e) {
  const who = e.child ? e.child + ': ' : '';
  switch (e.type) {
    case 'user_action':
      return [e.actor || 'user', e.action, e.target && '→ ' + e.target, e.result && '(' + e.result + ')']
        .filter(Boolean)
        .join(' ');
    case 'membership':
      return [e.actor, e.action, e.child].filter(Boolean).join(' ');
    case 'child_ended':
      return e.child + ' ended' + (e.state ? ' (' + e.state + ')' : '') + (e.pr ? ' · ' + (e.pr.ref || e.pr) : '');
    case 'pr':
      return who + (e.ref || 'PR') + ' ' + (e.from ? e.from + ' → ' : '') + e.to;
    case 'prompt':
      return who + 'prompt ' + (e.action || '') + (e.prompt_type ? ' (' + e.prompt_type + ')' : '');
    case 'pr_merge':
      return who + (e.ref || 'PR') + ' merge ' + (e.result || '');
    case 'pr_ok':
      return (
        who + (e.ref || 'PR') + ' OK ' + (e.action || '') + ' by ' + e.by + (e.sha ? ' at ' + e.sha.slice(0, 7) : '')
      );
    case 'child_done':
      return e.child + ' reported done';
    case 'child_started':
      return e.child + ' started';
    case 'child_finished':
      return e.child + ' finished' + (e.ref ? ' · ' + e.ref + ' ready, checks green' : '');
    case 'digest':
      return wakeSummary(e);
    default:
      return e.type;
  }
}

// The `type:at` keys of the records a PM's wakes (`digest` records) name as what woke it.
function wakeKeys(records) {
  return new Set(
    records
      .filter((e) => e.type === 'digest' && Array.isArray(e.reasons))
      .flatMap((e) => e.reasons.filter((r) => r && typeof r === 'object').map((r) => r.type + ':' + r.at)),
  );
}

// Event-log records as timeline rows, newest first. `type` limits to one record type; unknown
// types still show (as their type name) so a newer server's records are never hidden. `woke` marks
// the records a later wake of the PM names as its reason; any other record did not wake it.
export function timelineRows(events, type) {
  const records = (Array.isArray(events) ? events : []).filter(
    (e) => e && typeof e === 'object' && typeof e.type === 'string',
  );
  const woke = wakeKeys(records);
  return records
    .filter((e) => !type || e.type === type)
    .map((e) => ({
      at: e.at,
      type: e.type,
      text: eventSummary(e),
      url: safeUrl(e.url),
      woke: woke.has(e.type + ':' + e.at),
    }))
    .reverse();
}

// A timeline row as an Activity row. The index keeps keys apart for records in the same second.
export function systemRow(r, i) {
  return {
    key: 's:' + r.at + ':' + i,
    at: r.at,
    source: 'system',
    kind: 'system',
    label: r.type.replace(/_/g, ' '),
    icon: EVENT_ICONS[r.type] || 'pulse',
    title: r.text,
    who: 'system',
    link: r.url,
    stage: r.woke ? {text: 'woke PM', tone: 'waiting'} : null,
  };
}

// --- the merged list ----------------------------------------------------------

// Activity's rows, newest first: the journal ENTRIES the view, author and query keep, plus every
// event-log record matching the query while SYSTEM is on. The author filter is the journal's, so
// it leaves system rows alone.
export function activityRows({entries, events, view, system, author, query} = {}) {
  const rows = filter(entries, {view, author, query}).map(journalRow);
  if (system)
    rows.push(
      ...timelineRows(events)
        .filter((r) => matchesWords(r.text + '\n' + r.type, query))
        .map(systemRow),
    );
  return rows.sort((a, b) => (b.at || 0) - (a.at || 0));
}

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

// The day header for AT (unix seconds), in local time: Today, Yesterday, "Mon 14 Dec", or with
// the year when it is not this year's.
export function dayLabel(at, now = Date.now() / 1000) {
  const d = new Date(at * 1000),
    today = new Date(now * 1000);
  const days = Math.round((dayStart(today) - dayStart(d)) / 86400000);
  if (days === 0) return 'Today';
  if (days === 1) return 'Yesterday';
  const label = DAYS[d.getDay()] + ' ' + d.getDate() + ' ' + MONTHS[d.getMonth()];
  return d.getFullYear() === today.getFullYear() ? label : label + ' ' + d.getFullYear();
}

// ROWS (newest first) as [{label, rows}], one group per local day.
export function dayGroups(rows, now = Date.now() / 1000) {
  const groups = [];
  for (const row of rows || []) {
    const label = typeof row.at === 'number' ? dayLabel(row.at, now) : 'Undated';
    const last = groups.at(-1);
    if (last && last.label === label) last.rows.push(row);
    else groups.push({label, rows: [row]});
  }
  return groups;
}

// HH:MM in local time; the day header carries the date.
export function when(at) {
  if (typeof at !== 'number') return '';
  const d = new Date(at * 1000);
  const pad = (n) => String(n).padStart(2, '0');
  return pad(d.getHours()) + ':' + pad(d.getMinutes());
}

// --- scope, status and the add form -----------------------------------------

// mine: this session's journal. curated: plus its subtree's curated outcomes. subtree: plus every
// entry below it. Only a session with children offers the last two.
export const SCOPES = ['mine', 'curated', 'subtree'];
export const SCOPE_LABELS = {mine: 'This session', curated: 'Curated tree', subtree: 'Whole tree'};
// The types the add form offers the user; pr entries come from devbox, the agent log from agents.
export const USER_TYPES = ['note', 'decision', 'fix', 'link', 'command', 'release'];

// The journal read for SCOPE: every retained entry (each log is capped at 1 MB), not the newest N,
// as the journal CLI reads it. The filters run in the browser, so a run of progress entries must
// not push older decisions and PRs out of view. A subtree read (curated asks only for CURATED
// types) comes on top of the session's own, merged by merge().
export function scopePath(scope) {
  if (scope === 'curated') return '/widgets/journal?scope=subtree&limit=0&type=' + CURATED.join(',');
  if (scope === 'subtree') return '/widgets/journal?scope=subtree&limit=0';
  return '/widgets/journal?limit=0';
}

// Own entries (untagged) and a subtree read (tagged, depth 0 = own) as one list, oldest first,
// each own entry once; descendants keep their session tag, which their rows show. An own entry
// only the subtree read returned (past the own read's limit) is kept, untagged.
export function merge(own, tree) {
  const mine = (own || []).map((e) => ({...e, session: null}));
  const ids = new Set(mine.map((e) => e.id));
  const theirs = (tree || [])
    .filter((e) => e.depth !== 0 || !ids.has(e.id))
    .map((e) => (e.depth === 0 ? {...e, session: null} : e));
  return mine.concat(theirs).sort((a, b) => (a.at || 0) - (b.at || 0));
}

// Whether ROOT has children in a /tree snapshot's NODES.
export function hasChildren(nodes, root) {
  return ((nodes || {})[root] || {}).children?.length > 0;
}

// A signature of the journal revs of the tree under ROOT: when it moves, a subtree view reloads.
export function treeRevs(nodes, root) {
  const out = [],
    seen = new Set();
  const walk = (name) => {
    const n = (nodes || {})[name];
    if (seen.has(name) || !n || (name !== root && n.kind === 'shell')) return;
    seen.add(name);
    out.push(name + ':' + ((n.widget_revs || {}).journal || 0));
    for (const c of n.children || []) walk(c);
  };
  walk(root);
  return out.join(',');
}

// The fields the add form's TYPE and TEXT become: a link's URL goes in link, a command in command.
// null for empty text.
export function addFields(type, text) {
  const t = String(text || '').trim();
  if (!t) return null;
  if (type === 'link' && safeUrl(t)) return {type, link: t};
  if (type === 'command') return {type, command: t};
  return {type, text: t};
}

// The hand-off status block (the `status` widget's one item) as [[label, markdown]], or [] when
// it has nothing to show.
export function statusParts(status) {
  if (!status) return [];
  return [
    ['Goal', status.goal],
    ['State', status.state],
    ['Next', status.next],
  ].filter(([, v]) => String(v || '').trim());
}
