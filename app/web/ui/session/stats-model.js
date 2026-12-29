// The /stats page's numbers from GET /api/stats (docs/guide/usage.md): headline tiles, bar rows and
// per-day columns, formatted like `devbox stats`. Pure, so node tests cover it.

export const RANGES = ['7d', '30d', '90d'];

/** The days a range covers, for ?since=. */
export const sinceOf = (range) => parseInt(RANGES.includes(range) ? range : RANGES[0], 10);

// The reliability counts in the order `devbox stats` prints them, with what each one means.
export const RELIABILITY = [
  ['stop_failure', 'Stop failures', 'An agent turn stopped on an error'],
  ['stuck', 'Stuck', 'A child was marked stuck'],
  ['stalled', 'Stalled', 'A child was marked stalled'],
  ['ci_gave_up', 'CI given up', 'A CI wait gave up'],
  ['user_action_failed', 'Failed user actions', 'A dashboard action failed or was refused'],
  ['tool_failures', 'Tool failures', 'A tool call failed'],
  ['tool_refusals', 'Refused tool calls', 'Auto mode refused a tool call'],
  ['compactions', 'Compactions', 'An agent compacted its context'],
  ['context_high', 'Past context_high', 'A child went past its context_high threshold'],
];

const DASH = '–';

export function usd(value) {
  if (value == null) return DASH;
  if (value > 0 && value < 0.01) return '<$0.01';
  return (
    '$' +
    value.toLocaleString('en-US', {
      minimumFractionDigits: value < 1000 ? 2 : 0,
      maximumFractionDigits: value < 1000 ? 2 : 0,
    })
  );
}

export function tokens(count) {
  for (const [scale, unit] of [
    [1e9, 'G'],
    [1e6, 'M'],
    [1e3, 'k'],
  ])
    if (count >= scale) return (count / scale).toFixed(1) + unit;
  return String(Math.floor(count || 0));
}

export function duration(seconds) {
  if (seconds == null) return DASH;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return minutes ? minutes + 'm' : Math.floor(seconds) + 's';
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours < 48) return rest ? `${hours}h${String(rest).padStart(2, '0')}m` : hours + 'h';
  return `${Math.floor(hours / 24)}d${hours % 24}h`;
}

export const ms = (seconds) => (seconds == null ? DASH : Math.round(seconds * 1000) + ' ms');

const rate = (value) => (value == null ? DASH : value.toFixed(1));

/** True when nothing happened in the range: no session ended and nothing was spent. */
export function isEmpty(summary) {
  if (!summary) return true;
  return !summary.sessions.total && !summary.cost.usd && !Object.keys(summary.cost.unpriced || {}).length;
}

/** The tiles across the top: sessions, cost, merged PRs, cost per merged PR and lifetimes. */
export function headline(summary) {
  const {sessions, cost} = summary;
  return [
    {label: 'Sessions ended', value: sessions.total.toLocaleString('en-US'), hint: split(sessions.by_role, String)},
    {label: 'Estimated cost', value: usd(cost.usd), hint: split(cost.by_role, usd)},
    {label: 'PRs merged', value: sessions.prs_merged.toLocaleString('en-US')},
    {label: 'Cost per merged PR', value: usd(cost.per_merged_pr)},
    {
      label: 'Lifetime',
      value: duration(sessions.lifetime_seconds.p50),
      hint: `median · p90 ${duration(sessions.lifetime_seconds.p90)}`,
    },
  ];
}

/** "pm 1 · worker 3", largest first, or '' when BY is empty. */
function split(by, format) {
  return byValue(by)
    .map(([k, v]) => `${k} ${format(v)}`)
    .join(' · ');
}

const byValue = (by) => Object.entries(by || {}).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));

/** BY as bar rows, largest first, each value shown with FORMAT. */
export function breakdown(by, format = (v) => v.toLocaleString('en-US')) {
  return byValue(by).map(([label, value]) => ({label, value, display: format(value)}));
}

/** Cost per Claude family or model id as bar rows, each with its token counts as a hint. A model without a
 * cost is listed too: `unknown` while its price isn't known, a dash where none is billed per token. */
export function families(cost) {
  const unpriced = cost.unpriced || {};
  const named = Object.fromEntries(Object.keys(unpriced).map((label) => [label, 0]));
  return breakdown({...named, ...cost.by_family}, usd)
    .map((row) => withoutCost(row, unpriced[row.label], row.label in (cost.by_family || {})))
    .sort((a, b) => b.value - a.value || a.label.localeCompare(b.label))
    .map((row) => ({...row, hint: tokenLine((cost.tokens || {})[row.label])}));
}

/** A part sum would read as the model's whole cost, so an unknown price shows no amount at all. */
function withoutCost(row, why, priced) {
  if (why === 'unknown') return {...row, value: 0, display: 'unknown'};
  return why && !priced ? {...row, display: DASH} : row;
}

function tokenLine(counts) {
  if (!counts) return '';
  return `${tokens(counts.input)} in · ${tokens(counts.output)} out · ${tokens(counts.read)} cache read · ${tokens(counts.write)} cache write`;
}

/** The reliability counts as bar rows of the rate per 100 ended sessions, with the count beside it. */
export function reliability(rel) {
  return RELIABILITY.map(([key, label, hint]) => {
    const per = rel.per_100_sessions[key];
    return {label, hint, value: per || 0, display: `${rate(per)} (${(rel.counts[key] || 0).toLocaleString('en-US')})`};
  });
}

/** The status-tick tiles: p50, p95 and failed ticks. */
export function tick(rel) {
  const t = rel.tick;
  return [
    {label: 'Tick p50', value: ms(t.p50)},
    {label: 'Tick p95', value: ms(t.p95)},
    {label: 'Failed ticks', value: t.failures.toLocaleString('en-US'), hint: `of ${t.count.toLocaleString('en-US')}`},
  ];
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** "Dec 24" for a YYYY-MM-DD day. */
export function dayLabel(day) {
  const [, m, d] = String(day).split('-').map(Number);
  return m && d ? `${MONTHS[m - 1]} ${d}` : String(day);
}

/** PER_DAY as day columns of KEY, oldest first, each value shown with FORMAT. The day OPEN is marked (see openDay). */
export function days(perDay, key, format = (v) => v.toLocaleString('en-US'), open = null) {
  return (perDay || []).map((d) => ({
    day: d.day,
    label: dayLabel(d.day),
    value: d[key] || 0,
    display: format(d[key] || 0),
    open: d.day === open,
  }));
}

/** The day of the report's rows (data.days) that isn't closed yet, or null: its numbers can still grow. */
export function openDay(rows) {
  const open = (rows || []).filter((r) => r.closed === false);
  return open.length ? open[open.length - 1].day : null;
}

/** Cost per merged PR for each day of PER_DAY; a day with no merged PR is a dash. */
export function costPerPrDays(perDay, open = null) {
  const rows = (perDay || []).map((d) => ({...d, per_pr: d.prs_merged ? d.cost_usd / d.prs_merged : 0}));
  return days(rows, 'per_pr', usd, open).map((d, i) => (rows[i].prs_merged ? d : {...d, display: DASH}));
}

export const THIS = 'this';
export const ALL = 'all';

/** The install selector's options: this install, all of them, then each stored install by name. */
export function installOptions(installs) {
  return [
    {value: THIS, label: 'This install'},
    {value: ALL, label: 'All installs'},
    ...(installs || []).map((n) => ({value: n, label: n})),
  ];
}

/** The summary line under the toolbar, worded for where the numbers come from. */
export function summaryLine(range, install) {
  const lead = `Last ${sinceOf(range)} days (UTC). Costs are estimates at list prices; `;
  if (install === THIS) return lead + 'nothing leaves this machine.';
  if (install === ALL) return lead + 'this install and every install that pushes its daily totals here.';
  return lead + `the daily totals ${install} pushed here.`;
}

/** "Dec 24 is still open; its numbers can grow." or ''. */
export function openNote(day) {
  return day ? `${dayLabel(day)} is still open; its numbers can grow.` : '';
}

const TOP = 10;

/** BY as bar rows, largest first, cut to the top TOP; the "other" row, if any, always comes last. */
export function topRows(by, format) {
  const rows = breakdown(by, format);
  return [...rows.filter((r) => r.label !== 'other').slice(0, TOP), ...rows.filter((r) => r.label === 'other')];
}

/** A {outer: {inner: n}} split as one bar row per pair, "outer · inner", largest first. */
export function pairs(nested, format = (v) => v.toLocaleString('en-US')) {
  const flat = {};
  for (const [outer, inner] of Object.entries(nested || {}))
    for (const [k, v] of Object.entries(inner)) flat[`${outer} · ${k}`] = v;
  return breakdown(flat, format);
}

/** Latency by environment type as bar rows of the p95, with the p50 and the sample count beside it. */
export function latency(byEnv) {
  return Object.entries(byEnv || {})
    .sort((a, b) => (b[1].p95 || 0) - (a[1].p95 || 0) || a[0].localeCompare(b[0]))
    .map(([env, l]) => ({
      label: env,
      value: l.p95 || 0,
      display: `p50 ${ms(l.p50)} · p95 ${ms(l.p95)}`,
      hint: `${l.count.toLocaleString('en-US')} measured`,
    }));
}

/** Reliability events per 100 ended sessions for each devbox version, newest version first. */
export function versions(byVersion) {
  const rows = Object.entries(byVersion || {}).map(([version, v]) => {
    const events = Object.values(v.counts).reduce((a, b) => a + b, 0);
    const per = v.sessions ? (events * 100) / v.sessions : 0;
    const detail = Object.entries(v.counts)
      .filter(([, n]) => n)
      .map(([k, n]) => `${k} ${n}`)
      .join(' · ');
    return {
      label: version,
      value: per,
      display: v.sessions ? `${per.toFixed(1)} (${events})` : DASH,
      hint: `${v.sessions.toLocaleString('en-US')} sessions${detail ? ' · ' + detail : ''}`,
    };
  });
  return rows.sort((a, b) => compareVersions(b.label, a.label));
}

function compareVersions(a, b) {
  const x = String(a)
    .split(/[.-]/)
    .map((n) => parseInt(n, 10) || 0);
  const y = String(b)
    .split(/[.-]/)
    .map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < Math.max(x.length, y.length); i++)
    if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) - (y[i] || 0);
  return 0;
}
