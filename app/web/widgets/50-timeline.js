// Timeline: the session's event log (events.jsonl via GET /events) as a newest-first list of
// user actions, adoptions, PR changes, prompts and merges. Polls while the tab is visible.
devbox.registerWidget({
  id: 'timeline',
  title: 'Timeline',
  order: 50,
  mount(el, ctx) {
    const M = window.devboxWorkspaceModel;
    el.innerHTML = `
      <div class="tl-bar"><select aria-label="Event type"></select></div>
      <div class="tl-rows"></div>
      <div class="muted tl-status">&nbsp;</div>`;
    const select = el.querySelector('select');
    const rows = el.querySelector('.tl-rows');
    const status = el.querySelector('.tl-status');
    let events = null;

    const option = (value, label) => {
      const o = document.createElement('option');
      o.value = value;
      o.textContent = label;
      return o;
    };
    select.append(option('', 'All events'), ...M.TIMELINE_TYPES.map(t => option(t, t.replace('_', ' '))));
    select.value = ctx.prefs.get('timelineType', '');
    select.onchange = () => { ctx.prefs.set('timelineType', select.value); render(); };

    function row(r) {
      const div = document.createElement('div');
      div.className = 'tl-row';
      const when = document.createElement('span');
      when.className = 'muted';
      when.textContent = M.clock(r.at);
      const text = document.createElement(r.url ? 'a' : 'span');
      text.textContent = r.text;
      if (r.url) { text.href = r.url; text.target = '_blank'; text.rel = 'noopener noreferrer'; }
      div.append(when, text);
      return div;
    }

    function render() {
      rows.replaceChildren();
      if (events === null) return;
      const list = M.timelineRows(events, select.value);
      if (!list.length) {
        rows.innerHTML = '<div class="muted">No events yet. User actions, PR changes and prompts in this session show up here.</div>';
        return;
      }
      rows.append(...list.map(row));
    }

    async function load() {
      let r;
      try {
        r = await ctx.api('/events?limit=200');
      } catch (error) {
        status.textContent = 'Could not load events: ' + error.message;
        return;
      }
      if (r.ok && r.data && Array.isArray(r.data.events)) {
        events = r.data.events;
        status.textContent = ' ';
        render();
      } else {
        status.textContent = 'Could not load events: ' + ((r.data && r.data.error) || r.status);
      }
    }

    load();
    setInterval(() => { if (!document.hidden) load(); }, 10000);
  },
});
