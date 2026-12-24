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
  ['compactions', 'Compactions', 'An agent compacted its context'],
  ['context_high', 'Past context_high', 'A child went past its context_high threshold'],
];

const DASH = '–';

export function usd(value) {
  if (value == null) return DASH;
  if (value > 0 && value < 0.01) return '<$0.01';
  return '$' + value.toLocaleString('en-US', {minimumFractionDigits: value < 1000 ? 2 : 0, maximumFractionDigits: value < 1000 ? 2 : 0});
}

export function tokens(count) {
  for (const [scale, unit] of [[1e9, 'G'], [1e6, 'M'], [1e3, 'k']]) if (count >= scale) return (count / scale).toFixed(1) + unit;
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
  return !summary || (!summary.sessions.total && !summary.cost.usd);
}

/** The tiles across the top: sessions, cost, merged PRs, cost per merged PR and lifetimes. */
export function headline(summary) {
  const {sessions, cost} = summary;
  return [
    {label: 'Sessions ended', value: sessions.total.toLocaleString('en-US'), hint: split(sessions.by_role, String)},
    {label: 'Estimated cost', value: usd(cost.usd), hint: split(cost.by_role, usd)},
    {label: 'PRs merged', value: sessions.prs_merged.toLocaleString('en-US')},
    {label: 'Cost per merged PR', value: usd(cost.per_merged_pr)},
    {label: 'Lifetime', value: duration(sessions.lifetime_seconds.p50), hint: `median · p90 ${duration(sessions.lifetime_seconds.p90)}`},
  ];
}

/** "pm 1 · worker 3", largest first, or '' when BY is empty. */
function split(by, format) {
  return byValue(by).map(([k, v]) => `${k} ${format(v)}`).join(' · ');
}

const byValue = (by) => Object.entries(by || {}).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));

/** BY as bar rows, largest first, each value shown with FORMAT. */
export function breakdown(by, format = (v) => v.toLocaleString('en-US')) {
  return byValue(by).map(([label, value]) => ({label, value, display: format(value)}));
}

/** Cost per model family as bar rows, each with its token counts as a hint. */
export function families(cost) {
  return breakdown(cost.by_family, usd).map((row) => ({...row, hint: tokenLine((cost.tokens || {})[row.label])}));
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

/** PER_DAY as day columns of KEY, oldest first, each value shown with FORMAT. */
export function days(perDay, key, format = (v) => v.toLocaleString('en-US')) {
  return (perDay || []).map((d) => ({day: d.day, label: dayLabel(d.day), value: d[key] || 0, display: format(d[key] || 0)}));
}
