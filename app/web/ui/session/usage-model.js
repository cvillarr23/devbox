// Context size, prompt-cache warmth and token totals of a Claude, Codex or Pi session, from its usage summary
// ({context, ttl, last_at, ...}). Pure: the PM rail and the Usage widget render it.
const tokens = (n) => (n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e3 ? Math.round(n / 1e3) + 'k' : String(n));
const span = (s) =>
  s < 60
    ? Math.round(s) + 's'
    : s < 3600
      ? Math.floor(s / 60) + 'm'
      : Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm';

// warm: under half the cache lifetime; cooling: under all of it; cold: past it. Without a recorded lifetime only the age shows.
function warmth(usage, nowMs) {
  const at = Date.parse(usage && usage.last_at);
  if (Number.isNaN(at)) return null;
  const age = Math.max(0, (nowMs - at) / 1000);
  const ttl = usage.ttl > 0 ? usage.ttl : null;
  return {age, ttl, state: ttl === null ? 'unknown' : age < ttl / 2 ? 'warm' : age < ttl ? 'cooling' : 'cold'};
}

// The context against the model's window when it is known ("92k / 1M"), and on a provider that bills
// per token the cost so far (" · $0.41"). A subscription or an unpriced provider shows tokens only.
function amount(usage) {
  if (!usage || typeof usage.context !== 'number') return '';
  const ctx = tokens(usage.context) + (usage.window > 0 ? ' / ' + tokens(usage.window) : '');
  return ctx + (usage.billing === 'per_token' && typeof usage.cost === 'number' ? ' · $' + usage.cost.toFixed(2) : '');
}

function describe(usage, nowMs) {
  if (!usage || typeof usage.context !== 'number') return null;
  const w = warmth(usage, nowMs);
  const ctx = amount(usage);
  if (!w)
    return {
      text: ctx,
      tone: 'unknown',
      title: 'Context ' + usage.context + ' tokens' + (usage.window > 0 ? ' of ' + usage.window : ''),
    };
  const tone = {warm: 'good', cooling: 'warn', cold: 'bad', unknown: 'muted'}[w.state];
  const title =
    'Context ' +
    usage.context +
    ' tokens' +
    (usage.window > 0 ? ' of ' + usage.window : '') +
    '; last turn ' +
    span(w.age) +
    ' ago; cache ' +
    w.state +
    (w.ttl ? ' (lifetime ' + span(w.ttl) + ')' : ' (lifetime not recorded)');
  return {text: ctx + (w.state === 'unknown' ? ' · ' + span(w.age) : ' · ' + w.state), tone, title};
}

// [label, value] rows of the session's token totals and cost. Codex records no cache writes on its own
// plan, and has a cost only on a provider that bills per token. Pi records its own per-turn cost.
function totalRows(usage) {
  const t = usage.totals;
  const codex = usage.agent === 'codex';
  const rows = [
    ['Input', tokens(t.input)],
    ['Output', tokens(t.output)],
    ['Cache read', tokens(t.read)],
  ];
  if (!codex) rows.push(['Cache write', tokens(t.write_5m + t.write_1h)]);
  if (!codex || usage.billing === 'per_token')
    rows.push([
      usage.agent === 'pi' ? 'Cost' : 'Cost (estimate)',
      typeof usage.cost === 'number' ? '$' + usage.cost.toFixed(2) : 'unknown model',
    ]);
  return rows;
}

export {describe, amount, warmth, tokens, span, totalRows};
