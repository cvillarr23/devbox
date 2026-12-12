// Usage: context size, prompt-cache warmth and token totals of the session's Claude agent,
// read from its transcript. The cost is an API-list-price estimate, not a bill.
devbox.registerWidget({
  id: 'usage',
  title: 'Usage',
  order: 40,
  mount(el, ctx) {
    const U = window.devboxUsage;
    let usage = null;
    el.innerHTML = '<div class="rows"></div>';
    const rows = el.querySelector('.rows');
    const line = (label, value, tone) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;justify-content:space-between;gap:1rem';
      const l = document.createElement('span'); l.className = 'muted'; l.textContent = label;
      const v = document.createElement('span'); v.textContent = value;
      if (tone) v.dataset.tone = tone;
      row.append(l, v);
      rows.append(row);
    };

    function render() {
      rows.innerHTML = '';
      if (!usage) {
        rows.innerHTML = '<div class="muted">No Claude usage yet. It shows once a Claude agent in this session has replied.</div>';
        return;
      }
      const d = U.describe(usage, Date.now());
      const w = U.warmth(usage, Date.now());
      line('Context', U.tokens(usage.context) + ' tokens');
      line('Cache', w ? w.state + ' · last turn ' + U.span(w.age) + ' ago' + (w.ttl ? ' of ' + U.span(w.ttl) : '') : 'unknown', d && d.tone);
      const t = usage.totals;
      line('Input', U.tokens(t.input));
      line('Output', U.tokens(t.output));
      line('Cache read', U.tokens(t.read));
      line('Cache write', U.tokens(t.write_5m + t.write_1h));
      line('Cost (estimate)', usage.cost === null ? 'unknown model' : '$' + usage.cost.toFixed(2));
    }

    const take = (st) => { usage = (st && st.usage) || null; render(); };
    take(ctx.status);
    ctx.onStatusChange(take);
    setInterval(() => { if (!document.hidden) render(); }, 15000); // warmth moves with the clock
  },
});
