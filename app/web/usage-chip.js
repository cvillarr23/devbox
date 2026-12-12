// Context size and prompt-cache warmth of a Claude session, from its usage summary
// ({context, ttl, last_at, ...}). describe() is pure; chip() builds the rail element.
(function (root) {
  const tokens = (n) => (n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e3 ? Math.round(n / 1e3) + 'k' : String(n));
  const span = (s) => (s < 60 ? Math.round(s) + 's' : s < 3600 ? Math.floor(s / 60) + 'm' : Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm');

  // warm: under half the cache lifetime; cooling: under all of it; cold: past it. Without a recorded lifetime only the age shows.
  function warmth(usage, nowMs) {
    const at = Date.parse(usage && usage.last_at);
    if (Number.isNaN(at)) return null;
    const age = Math.max(0, (nowMs - at) / 1000);
    const ttl = usage.ttl > 0 ? usage.ttl : null;
    return {age, ttl, state: ttl === null ? 'unknown' : age < ttl / 2 ? 'warm' : age < ttl ? 'cooling' : 'cold'};
  }

  function describe(usage, nowMs) {
    if (!usage || typeof usage.context !== 'number') return null;
    const w = warmth(usage, nowMs);
    const ctx = tokens(usage.context);
    if (!w) return {text: ctx, tone: 'unknown', title: 'Context ' + usage.context + ' tokens'};
    const tone = {warm: 'good', cooling: 'warn', cold: 'bad', unknown: 'muted'}[w.state];
    const title = 'Context ' + usage.context + ' tokens; last turn ' + span(w.age) + ' ago; cache ' + w.state +
      (w.ttl ? ' (lifetime ' + span(w.ttl) + ')' : ' (lifetime not recorded)');
    return {text: ctx + (w.state === 'unknown' ? ' · ' + span(w.age) : ' · ' + w.state), tone, title};
  }

  function chip(usage, nowMs) {
    const d = describe(usage, nowMs === undefined ? Date.now() : nowMs);
    if (!d) return null;
    const e = document.createElement('span');
    e.className = 'ws-usage-chip';
    e.dataset.tone = d.tone;
    e.title = d.title;
    e.textContent = d.text;
    return e;
  }

  const api = {describe, chip, warmth, tokens, span};
  if (typeof module !== 'undefined') module.exports = api;
  root.devboxUsage = api;
})(typeof window !== 'undefined' ? window : globalThis);
