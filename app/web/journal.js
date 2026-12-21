// The session journal: the model shared by the sidebar widget (one session's entries, or its
// subtree's curated outcomes) and the PM workspace. Entries come from the `journal` log widget,
// newest last; the views show them newest first. Agent text is rendered through
// devboxWorkspaceModel.parseMarkdown (no raw HTML, http(s) links only) or set with textContent.
(function (root) {
  const TYPES = ['note', 'command', 'link', 'pr', 'fix', 'decision', 'release', 'handoff',
    'plan', 'progress', 'blocker', 'question'];
  // What an ancestor sees of its subtree by default (widgets.CURATED_TYPES).
  const CURATED = ['decision', 'pr', 'release', 'fix', 'blocker', 'handoff'];
  // The agent log (#40): widgets.AGENT_TYPES.
  const AGENT = ['plan', 'progress', 'blocker', 'question', 'handoff'];
  const AUTHORS = ['all', 'agent', 'user', 'auto'];
  const SCOPES = ['mine', 'curated', 'subtree'];
  // The types the add form offers the user; pr entries come from devbox, the agent log from agents.
  const USER_TYPES = ['note', 'command', 'link', 'decision', 'fix', 'release'];
  const PR_TONE = {merged: 'ok', approved: 'ok', merge_ready: 'ok', checks_failed: 'bad', changes_requested: 'bad', closed: 'muted'};
  const safeUrl = (u) => (typeof u === 'string' && /^https?:\/\//i.test(u) ? u : '');

  function authorKind(entry) {
    const session = (entry.added_by || {}).session;
    return session === 'user' ? 'user' : session === 'auto' ? 'auto' : 'agent';
  }

  // "you", "devbox", SESSION:PANE for an agent, or "notes" for an old agent-log line.
  function authorLabel(entry) {
    if (entry.legacy) return 'notes';
    const kind = authorKind(entry);
    if (kind !== 'agent') return kind === 'user' ? 'you' : 'devbox';
    const by = entry.added_by || {};
    return by.pane ? by.session + ':' + by.pane : by.session || 'agent';
  }

  const SEARCHED = ['text', 'command', 'output', 'pr', 'link', 'problem', 'why', 'tags', 'session', 'type'];

  function matchesQuery(entry, query) {
    const q = String(query || '').trim().toLowerCase();
    if (!q) return true;
    const hay = SEARCHED.map((k) => entry[k] || '').concat(authorLabel(entry)).join('\n').toLowerCase();
    return q.split(/\s+/).every((word) => hay.includes(word));
  }

  // ENTRIES (oldest first, as the store returns them) filtered and newest first.
  // opts: {types: [type] (empty: all), author: all|agent|user|auto, query}
  function filter(entries, opts = {}) {
    const types = new Set(opts.types || []);
    const author = opts.author || 'all';
    return (entries || [])
      .filter((e) => !types.size || types.has(e.type))
      .filter((e) => author === 'all' || authorKind(e) === author)
      .filter((e) => matchesQuery(e, opts.query))
      .sort((a, b) => (b.at || 0) - (a.at || 0));
  }

  // The type chips worth offering: the types present, in TYPES order, plus any still selected.
  function chipTypes(entries, selected = []) {
    const present = new Set((entries || []).map((e) => e.type).concat(selected));
    return TYPES.filter((t) => present.has(t));
  }

  // The read for a scope: the session's own entries, or its subtree's (curated: only CURATED types,
  // the session's own entries are read separately and merged by merge()).
  function scopePath(scope) {
    if (scope === 'curated') return '/widgets/journal?scope=subtree&limit=300&type=' + CURATED.join(',');
    if (scope === 'subtree') return '/widgets/journal?scope=subtree&limit=300';
    return '/widgets/journal';
  }

  // Own entries (untagged) and a subtree read (tagged, depth 0 = own) as one list, oldest first,
  // each own entry once; descendants keep their session tag.
  function merge(own, tree) {
    const mine = (own || []).map((e) => ({...e, session: null}));
    const theirs = (tree || []).filter((e) => e.depth !== 0);
    return mine.concat(theirs).sort((a, b) => (a.at || 0) - (b.at || 0));
  }

  // A signature of the journal revs of the tree under ROOT: when it moves, a subtree view reloads.
  function treeRevs(nodes, rootName) {
    const out = [], seen = new Set();
    const walk = (name) => {
      const n = (nodes || {})[name];
      if (seen.has(name) || !n || (name !== rootName && n.kind === 'shell')) return;
      seen.add(name);
      out.push(name + ':' + ((n.widget_revs || {}).journal || 0));
      for (const c of n.children || []) walk(c);
    };
    walk(rootName);
    return out.join(',');
  }

  // Lines of an old `## Agent log` notes section (`- MM-DD HH:MM text`, newest first), as read-only
  // progress entries, so a session started before the journal still shows its agent log.
  // The lines carry no year: the latest one not after NOW (unix seconds) is assumed.
  function legacyAgentLog(notes, now = Date.now() / 1000) {
    const lines = String(notes || '').replace(/\r\n?/g, '\n').split('\n');
    const start = lines.findIndex((l) => /^##\s+Agent log\s*$/i.test(l));
    if (start < 0) return [];
    const out = [];
    for (const line of lines.slice(start + 1)) {
      if (/^##\s/.test(line)) break;
      const m = /^\s*[-*]\s+(\d{2})-(\d{2})\s+(\d{2}):(\d{2})\s+(.*\S)\s*$/.exec(line);
      if (m) out.push({id: 'notes-' + out.length, type: 'progress', text: m[5], at: legacyTime(m, now), legacy: true, added_by: {}});
    }
    return out.reverse();
  }

  function legacyTime(m, now) {
    const year = new Date(now * 1000).getFullYear();
    const at = (y) => new Date(y, Number(m[1]) - 1, Number(m[2]), Number(m[3]), Number(m[4])).getTime() / 1000;
    return at(year) > now + 86400 ? at(year - 1) : at(year);
  }

  // "#412" for owner/repo#412.
  function prNumber(ref) {
    const m = /#(\d+)$/.exec(String(ref || ''));
    return m ? '#' + m[1] : String(ref || '');
  }

  // A line of Markdown as plain text: emphasis and code marks dropped, a link as its text.
  function plain(line) {
    return String(line).replace(/\[([^\]]+)\]\([^)\s]+\)/g, '$1').replace(/\*\*([^*]+)\*\*/g, '$1')
      .replace(/\*([^*\s][^*]*)\*/g, '$1').replace(/`([^`]+)`/g, '$1').replace(/^\s*#{1,6}\s+/, '');
  }

  // The one-line summary a collapsed entry shows, as plain text.
  function headline(entry) {
    const first = (s) => plain(String(s || '').split('\n').find((l) => l.trim()) || '');
    if (entry.type === 'fix' && entry.problem) return first(entry.problem) + ' → ' + first(entry.text);
    return first(entry.text) || first(entry.command) || (entry.pr ? prNumber(entry.pr) : '') || first(entry.link);
  }

  // When: HH:MM today, else MM-DD.
  function when(at, now = Date.now() / 1000) {
    if (typeof at !== 'number') return '';
    const d = new Date(at * 1000), today = new Date(now * 1000);
    const pad = (n) => String(n).padStart(2, '0');
    return d.toDateString() === today.toDateString() ? pad(d.getHours()) + ':' + pad(d.getMinutes())
      : pad(d.getMonth() + 1) + '-' + pad(d.getDate());
  }

  // The fields an add form's TYPE and TEXT become: a link's URL goes in link, a command in command.
  function addFields(type, text) {
    const t = String(text || '').trim();
    if (type === 'link' && safeUrl(t)) return {type, link: t};
    if (type === 'command') return {type, command: t};
    return {type, text: t};
  }

  // --- DOM ----------------------------------------------------------------
  const el = (tag, text, cls) => {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  };

  function fill(parent, inlines) {
    for (const i of inlines) {
      if (i.t === 'text') parent.append(document.createTextNode(i.text));
      else if (i.t === 'link') parent.append(linkNode(i.href, i.text));
      else parent.append(el({code: 'code', strong: 'strong', em: 'em'}[i.t], i.text));
    }
  }

  // Markdown as nodes, through parseMarkdown: no raw HTML, http(s) links only.
  function renderMarkdown(src) {
    const M = root.devboxWorkspaceModel;
    const out = el('div', undefined, 'journal-md');
    for (const b of M.parseMarkdown(src || '')) {
      if (b.t === 'h') { const h = el('h' + Math.min(b.level + 3, 6)); fill(h, b.inline); out.append(h); }
      else if (b.t === 'p') { const p = el('p'); fill(p, b.inline); out.append(p); }
      else if (b.t === 'pre') out.append(el('pre', b.text));
      else if (b.t === 'hr') out.append(el('hr'));
      else if (b.t === 'list') out.append(listNode(b));
      else if (b.t === 'table') out.append(el('pre', [b.head, ...b.rows].map((r) => r.map((c) => c.map((i) => i.text).join('')).join(' | ')).join('\n')));
    }
    return out;
  }

  function listNode(b) {
    const l = el(b.ordered ? 'ol' : 'ul');
    b.items.forEach((item, i) => {
      const li = el('li');
      if (b.tasks[i]) li.append(b.tasks[i].checked ? '☑ ' : '☐ ');
      fill(li, item);
      l.append(li);
    });
    return l;
  }

  function linkNode(href, text) {
    const a = el('a', text || 'open ↗');
    a.href = href;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    a.title = href;
    return a;
  }

  function badge(text, tone) {
    return el('span', text, 'journal-badge' + (tone ? ' ' + tone : ''));
  }

  // The PR badge: its number (a link when known) and its state, kept live by devbox.
  function prBadge(entry) {
    const wrap = el('span', undefined, 'journal-pr');
    const href = safeUrl(entry.link);
    const num = href && entry.type === 'pr' ? linkNode(href, prNumber(entry.pr)) : el('span', prNumber(entry.pr));
    num.classList.add('journal-badge', 'acc');
    wrap.append(num);
    if (entry.state) wrap.append(badge(entry.state.replace(/_/g, ' '), PR_TONE[entry.state] || ''));
    return wrap;
  }

  // One entry: a one-line header (time, type, headline, PR badge, command copy) that toggles the
  // body (Markdown text, problem/why, command output, link, tags, author).
  // opts: {expanded, onToggle(entry), source (show the owning session), now, commandChip(command)}
  function renderEntry(entry, opts = {}) {
    const wrap = el('div', undefined, 'journal-entry' + (opts.expanded ? ' open' : ''));
    wrap.dataset.type = entry.type;
    const head = el('div', undefined, 'journal-head');
    head.tabIndex = 0;
    head.setAttribute('role', 'button');
    head.setAttribute('aria-expanded', String(!!opts.expanded));
    head.append(el('span', when(entry.at, opts.now), 'journal-when'), el('span', entry.type, 'journal-type t-' + entry.type));
    const line = el('span', undefined, 'journal-line');
    if (entry.type !== 'command' || entry.text) line.append(el('span', headline(entry), 'journal-headline'));
    if (entry.pr) line.append(' ', prBadge(entry));
    head.append(line);
    const toggle = (e) => {
      if (e.target.closest('a,button')) return;
      if (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') return;
      e.preventDefault();
      if (opts.onToggle) opts.onToggle(entry);
    };
    head.addEventListener('click', toggle);
    head.addEventListener('keydown', toggle);
    wrap.append(head);
    if (entry.command && opts.commandChip) wrap.append(opts.commandChip(entry.command));
    const meta = el('div', undefined, 'journal-meta');
    if (opts.source && entry.session) meta.append(el('span', entry.session, 'journal-src'));
    meta.append(el('span', authorLabel(entry)));
    if (opts.expanded) wrap.append(body(entry));
    wrap.append(meta);
    return wrap;
  }

  function body(entry) {
    const b = el('div', undefined, 'journal-body');
    if (entry.problem) { const p = el('div', undefined, 'journal-field'); p.append(el('b', 'Problem: ')); p.append(renderMarkdown(entry.problem)); b.append(p); }
    if (entry.text) b.append(renderMarkdown(entry.text));
    if (entry.why) { const w = el('div', undefined, 'journal-field'); w.append(el('b', 'Why: ')); w.append(renderMarkdown(entry.why)); b.append(w); }
    if (entry.output) b.append(el('pre', entry.output, 'journal-output'));
    const href = safeUrl(entry.link);
    if (href && entry.type !== 'pr') b.append(linkNode(href, entry.type === 'link' ? href : 'open link ↗'));
    if (entry.tags) {
      const tags = el('div', undefined, 'journal-tags');
      for (const t of String(entry.tags).split(',').map((s) => s.trim()).filter(Boolean)) tags.append(badge(t));
      b.append(tags);
    }
    return b;
  }

  // The status block: goal, state and next steps, as Markdown.
  function renderStatus(status, opts = {}) {
    const box = el('div', undefined, 'journal-status');
    const since = status.updated_at && opts.ago ? opts.ago(status.updated_at, opts.now || Date.now() / 1000) : '';
    const label = 'Status' + (since ? ' · hand-off ' + (since === 'just now' ? since : since + ' ago') : '');
    box.append(el('div', label, 'journal-status-k'));
    for (const [key, name] of [['goal', 'Goal'], ['state', 'State'], ['next', 'Next']]) {
      if (!String(status[key] || '').trim()) continue;
      const part = el('div', undefined, 'journal-field');
      part.append(el('b', name + ': '), renderMarkdown(status[key]));
      box.append(part);
    }
    return box;
  }

  root.devboxJournal = {TYPES, CURATED, AGENT, AUTHORS, SCOPES, USER_TYPES, authorKind, authorLabel, matchesQuery, filter,
    chipTypes, scopePath, merge, treeRevs, legacyAgentLog, prNumber, headline, when, addFields, safeUrl,
    renderMarkdown, renderEntry, renderStatus};
  if (typeof module !== 'undefined') module.exports = root.devboxJournal;
})(typeof window === 'undefined' ? globalThis : window);
