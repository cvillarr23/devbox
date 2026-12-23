// Pure logic of the PM workspace: no DOM, so node can test it.
(function (root) {
  const ORDER = ['waiting', 'working', 'done', 'idle'];

  // The tree stream: a snapshot replaces everything, a patch replaces whole nodes (null removes one).
  function reduce(state, kind, data) {
    if (kind === 'snapshot') return {rev: data.rev, root: data.root, nodes: {...data.nodes}, ended: data.ended || []};
    if (kind !== 'patch' || !state || data.rev < state.rev) return state;
    const nodes = {...state.nodes};
    const ended = [...state.ended];
    for (const [name, node] of Object.entries(data.nodes || {})) {
      if (node === null) {
        const gone = nodes[name];
        delete nodes[name];
        if (gone && !ended.some((e) => e.name === name)) ended.unshift({...gone, ended_at: Date.now() / 1000});
      } else {
        nodes[name] = node;
      }
    }
    return {rev: data.rev, root: state.root, nodes, ended: ended.slice(0, 50)};
  }

  const descendants = (nodes, name, seen = new Set()) => {
    const out = [];
    for (const c of (nodes[name] && nodes[name].children) || []) {
      if (seen.has(c) || !nodes[c] || nodes[c].kind === 'shell') continue;  // a scratch shell is not a child
      seen.add(c);
      out.push(nodes[c], ...descendants(nodes, c, seen));
    }
    return out;
  };

  // {waiting: 1, working: 2}: a collapsed group still counts every level below it.
  function aggregate(nodes, name) {
    const counts = {};
    for (const n of descendants(nodes, name)) counts[n.state] = (counts[n.state] || 0) + 1;
    return counts;
  }
  function aggregateText(counts) {
    const keys = Object.keys(counts).sort((a, b) => (ORDER.indexOf(a) + 1 || 9) - (ORDER.indexOf(b) + 1 || 9));
    return keys.map((k) => `${counts[k]} ${k}`).join(', ');
  }
  // The most urgent state of a group, for the dot on a collapsed row.
  function groupState(counts) {
    return ORDER.find((s) => counts[s]) || Object.keys(counts)[0] || 'idle';
  }

  // Pending prompts across the whole subtree, collapsed or not.
  function promptCount(nodes, name) {
    return descendants(nodes, name).reduce((n, c) => n + (c.prompts || []).length, 0);
  }

  // Rail rows: the root's children, each followed by its descendants when expanded.
  function railRows(state, expanded) {
    const rows = [];
    const walk = (name, depth, seen) => {
      for (const c of state.nodes[name].children || []) {
        const node = state.nodes[c];
        if (!node || seen.has(c) || node.kind === 'shell') continue;
        const kids = descendants(state.nodes, c);
        const open = kids.length > 0 && expanded.has(c);
        rows.push({name: c, node, depth, descendants: kids.length, open,
          aggregate: kids.length ? aggregateText(aggregate(state.nodes, c)) : '',
          aggregateState: kids.length ? groupState(aggregate(state.nodes, c)) : node.state});
        if (open) walk(c, depth + 1, new Set([...seen, c]));
      }
    };
    if (state.nodes[state.root]) walk(state.root, 0, new Set([state.root]));
    return rows;
  }

  // The PM's scratch shells, by name.
  function shells(state) {
    const root = state.nodes[state.root];
    return ((root && root.children) || []).map((c) => state.nodes[c]).filter((n) => n && n.kind === 'shell');
  }

  // Newest time any child opened a page in the shared browser (0 when none has).
  const lastRemoteOpen = (state) => Math.max(0, ...M_values(state.nodes).map((n) => n.last_remote_open || 0));
  const M_values = (o) => Object.values(o);

  // The + New child form: only what was filled in, checked the way `devbox spawn` checks it.
  function spawnBody(parent, f) {
    const body = {parent};
    const name = String(f.name || '').trim();
    if (name) {
      if (!/^[A-Za-z0-9_-]{1,64}$/.test(name)) throw new Error('Use 1\u201364 letters, numbers, underscores or hyphens for the name');
      body.name = name;
    }
    const agent = f.agent === 'codex' ? 'codex' : 'claude';
    body.agent = agent;
    for (const k of ['model', 'effort']) if (String(f[k] || '').trim()) body[k] = String(f[k]).trim();
    if (f.permission_mode) {
      if (agent !== 'claude') throw new Error('Permission mode is only for claude');
      body.permission_mode = f.permission_mode;
    }
    const worktree = String(f.worktree || '').trim();
    const cwd = String(f.cwd || '').trim();
    if (worktree && cwd) throw new Error('Use a worktree branch or a working directory, not both');
    if (worktree) body.worktree = worktree;
    if (cwd) body.cwd = cwd;
    if (String(f.prompt || '').trim()) body.prompt = String(f.prompt);
    return body;
  }

  // The user-typing lease on a child: any number of tabs may hold it, each under its own holder id.
  // HOLDER is this tab's and HOLDING whether it holds the lease now (known here before the tree says
  // so). Prompt cards pause only while someone else types, so a keystroke there and a button here
  // never race on the same dialog; this tab's own lease is dropped before it answers.
  function typing(node, holder, holding) {
    const mine = !!holding;
    const others = ((node && node.typing_by) || []).some((h) => h !== holder);
    return {
      mine, locked: others,
      chip: mine ? '⌨ typing' : others ? '⌨ typing elsewhere' : '',
      note: others ? 'Paused: someone is typing into this child in another view.' : '',
    };
  }

  // When this tab takes and drops its typing lease. Only a key or a tap in the terminal takes it
  // (focus alone never does); it is renewed at most every TYPING_RENEW while keys keep coming and
  // dropped after TYPING_IDLE without one, or on blur. The server's lease outlives a renewal by
  // the idle time, so a page that dies lets it lapse on its own. EVENT is 'key', 'tick', 'blur' or
  // 'failed' (the latest take got no answer or an error); NOW is in ms. Returns the next state, the request to send
  // ('take', 'release' or null) and when to tick next (null: no timer).
  const TYPING_RENEW = 5000, TYPING_IDLE = 10000;
  function typingLease(state, event, now) {
    const s = {holding: false, lastSend: 0, lastKey: 0, ...state};
    const idleAt = () => s.holding ? s.lastKey + TYPING_IDLE : null;
    if (event === 'key') {
      s.lastKey = now;
      const send = !s.holding || now - s.lastSend >= TYPING_RENEW ? 'take' : null;
      if (send) Object.assign(s, {holding: true, lastSend: now});
      return {state: s, send, wakeAt: idleAt()};
    }
    if (!s.holding) return {state: s, send: null, wakeAt: null};
    // A take that failed may still have landed (or an earlier one is live): release, so a lease this
    // tab no longer counts can't make its own answer busy.
    if (event === 'failed') return {state: {...s, holding: false}, send: 'release', wakeAt: null};
    if (event === 'blur' || now >= s.lastKey + TYPING_IDLE) return {state: {...s, holding: false}, send: 'release', wakeAt: null};
    return {state: s, send: null, wakeAt: idleAt()};
  }

  // --- answering cards (doc section 7) ------------------------------------------
  // What a choice needs before it is sent. Confirm texts come from server-side record data
  // (type, choice id, permission suggestions), never from text the agent wrote about itself.
  function ruleText(prompt) {
    for (const s of (prompt.permission || {}).suggestions || []) {
      if (!s || typeof s !== 'object') continue;
      const rules = (Array.isArray(s.rules) ? s.rules : []).map((r) => r && r.toolName ? r.toolName + (r.ruleContent ? ' `' + r.ruleContent + '`' : '') : '').filter(Boolean);
      const mode = s.type === 'setMode' && s.mode ? 'switch to ' + s.mode + ' mode' : '';
      const dirs = Array.isArray(s.directories) ? s.directories.map((d) => 'access to ' + d) : [];
      const parts = [...rules, ...dirs, mode].filter(Boolean);
      if (parts.length) return parts.join(', ') + (s.destination ? ' (' + s.destination + ')' : '');
    }
    return '';
  }

  function confirmTier(prompt, choiceId) {
    const tier = {confirm: null, second: null, needsScrollEnd: false, needsText: false};
    const type = (prompt || {}).type;
    if (type === 'permission') {
      if (choiceId === 'always') {
        const rule = ruleText(prompt);
        tier.confirm = 'Always allow ' + (rule || 'this') + '? It changes this child’s settings for the rest of its life.';
      } else if (choiceId === 'no_note') tier.needsText = true;
    } else if (type === 'plan') {
      if (choiceId === 'feedback') tier.needsText = true;
      else {
        tier.needsScrollEnd = true;
        tier.confirm = 'Approve this plan and keep approving edits manually?';
        if (choiceId === 'yes_auto') tier.second = 'Auto mode: the child will make later edits without asking you. Really approve in this mode?';
      }
    } else if (type === 'trust' && choiceId === 'trust') {
      tier.confirm = 'Trust ' + (String(((prompt || {}).trust || {}).path || '').trim() || 'this folder') + '? The agent will be allowed to read and run code there.';
    } else if (type === 'input') tier.needsText = true;
    return tier;
  }

  // The plan was seen to its end only when its box is laid out: a hidden pane reports 0/0/0.
  function atScrollEnd(m) {
    return !!m && m.connected !== false && m.clientHeight > 0 && m.scrollTop + m.clientHeight >= m.scrollHeight - 2;
  }

  function answerBody(prompt, choiceId, text) {
    const body = {};
    if (prompt.type === 'input') body.text = String(text || '');
    else { body.choice = choiceId; if (text !== undefined && text !== '') body.text = String(text); }
    return body;
  }

  // picks: one entry per question: a label, an array of labels (multi) or {text}.
  function questionBody(questions, picks) {
    const answers = {};
    questions.forEach((q, i) => { answers[q.question] = picks[i]; });
    return {answers};
  }

  function answerOutcome(status, data) {
    data = data || {};
    if (status >= 200 && status < 300) return {kind: 'done', message: ''};
    if (status === 409) {
      const why = data.reason && data.reason !== 'prompt changed' ? 'The screen didn’t match (' + data.reason + '), so nothing was typed.' : 'The prompt changed, so nothing was sent.';
      return {kind: 'stale', message: why, prompt: data.prompt || null};
    }
    if (status === 423) return {kind: 'busy', message: data.reason === 'user typing' ? 'Someone is typing into this child, so it can’t be answered now.' : 'Another tab is answering this prompt.'};
    if (status === 503) return {kind: 'offline', message: 'The child’s target is offline.'};
    if (status === 501) return {kind: 'old', message: 'The target’s helper is too old to answer prompts; upgrade it.'};
    return {kind: 'error', message: data.error || 'Could not send the answer (HTTP ' + status + ').'};
  }

  // Where an answer's result goes. A card is keyed by the prompt it first showed (cardKey); after a
  // stale answer it may show the replacement, and the answer is for the prompt shown (answerKey).
  // The sending, sent and error state belongs to the prompt it is about, so it moves with the
  // replacement; the card only remembers which prompt to show (redirect) or that none is left (gone).
  // keyFor(prompt) is the key a prompt's state is kept under.
  function afterAnswer(outcome, cardKey, answerKey, keyFor) {
    if (outcome.kind === 'done') return {statusKey: answerKey, status: {sent: true}, redirect: null, gone: false, dropDraft: null};
    if (outcome.kind !== 'stale') return {statusKey: answerKey, status: {error: outcome.message}, redirect: null, gone: false, dropDraft: null};
    if (!outcome.prompt) return {statusKey: answerKey, status: {}, redirect: null, gone: true, dropDraft: answerKey};
    return {statusKey: keyFor(outcome.prompt), status: {error: outcome.message}, redirect: outcome.prompt, gone: false, dropDraft: answerKey};
  }

  // The children whose terminals the user can ask for: the selection must exist in the subtree.
  function selectable(state, name) {
    return !!(name && state.nodes[name] && name !== state.root);
  }

  function ago(since, now) {
    if (typeof since !== 'number') return '';
    const s = Math.max(0, Math.floor(now - since));
    return s < 60 ? 'just now' : s < 3600 ? Math.floor(s / 60) + 'm' : s < 86400 ? Math.floor(s / 3600) + 'h' : Math.floor(s / 86400) + 'd';
  }

  // Every PR of a node, best first: `prs` from the watcher, else the one `pr` of an older node.
  function prList(node) {
    if (!node || typeof node !== 'object') return [];
    const list = Array.isArray(node.prs) && node.prs.length ? node.prs : (node.pr ? [node.pr] : []);
    return list.filter((pr) => pr && typeof pr === 'object');
  }

  // A work item {provider, key, title, state, url} from any provider; only these generic fields are read.
  function workItemLabel(item) {
    if (!item || typeof item !== 'object' || !item.key) return null;
    const key = String(item.key).replace(/^.*(?=#)/, '');
    const title = String(item.title || '');
    return {text: key + (title ? ' ' + title : ''), title: [item.provider, item.key, item.state, title].filter(Boolean).join(' · '),
      url: safeUrl(item.url), state: String(item.state || '')};
  }

  const safeUrl = (u) => (typeof u === 'string' && /^https?:\/\//i.test(u) ? u : '');

  // What a card shows, from a prompt record. Agent text stays text; only structure is read.
  function cardModel(prompt) {
    const p = prompt || {};
    const base = {id: String(p.id || ''), type: p.type || 'input', agent: p.agent || '', context: String(p.context || '').slice(0, 2048)};
    if (p.type === 'question') {
      const questions = ((p.question || {}).questions || []).map((q) => ({
        header: String(q.header || ''), question: String(q.question || ''), multi: !!q.multiSelect,
        options: (q.options || []).map((o, i) => ({digit: i + 1, label: String(o.label || ''), description: String(o.description || '')})),
      }));
      return {...base, title: 'Question', questions};
    }
    const choices = (p.choices || []).map((c, i) => ({digit: i + 1, id: String(c.id || ''), label: String(c.label || ''), text: !!c.text}));
    if (p.type === 'plan') return {...base, title: 'Plan approval', plan: String((p.plan || {}).text || ''), choices};
    if (p.type === 'permission') {
      const perm = p.permission || {};
      return {...base, title: 'Permission' + (perm.tool ? ' · ' + perm.tool : ''), summary: String(perm.summary || ''),
        command: perm.input && typeof perm.input.command === 'string' ? perm.input.command : JSON.stringify(perm.input || {}, null, 2), choices};
    }
    if (p.type === 'trust') return {...base, title: 'Folder trust', choices};
    return {...base, title: 'Waiting for input', choices};
  }

  // --- Markdown: plans only, parsed to a small tree that is built with textContent. ---
  // No raw HTML ever passes through: `<b>` is just text. Links keep only http(s) targets.
  function inline(text) {
    const out = [];
    const re = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\*[^*\s][^*]*\*)|(\[([^\]]+)\]\(([^)\s]+)\))/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) out.push({t: 'text', text: text.slice(last, m.index)});
      if (m[1]) out.push({t: 'code', text: m[1].slice(1, -1)});
      else if (m[2]) out.push({t: 'strong', text: m[2].slice(2, -2)});
      else if (m[3]) out.push({t: 'em', text: m[3].slice(1, -1)});
      else {
        const href = safeUrl(m[6]);
        out.push(href ? {t: 'link', text: m[5], href} : {t: 'text', text: m[5]});
      }
      last = re.lastIndex;
    }
    if (last < text.length) out.push({t: 'text', text: text.slice(last)});
    return out;
  }

  const TASK_ITEM = /^(\s*(?:[-*]|\d+[.)])\s+)\[( |x|X)\](?:\s+(.*))?$/;
  const TABLE_RULE = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

  function tableCells(line) {
    return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
  }

  // A table needs a header row and a rule row of dashes under it.
  function startsTable(line, next) {
    return line.includes('|') && next !== undefined && next.includes('-') && TABLE_RULE.test(next);
  }

  // Blocks: h, p, pre, hr, list (items are inline arrays; tasks[i] is null or {checked, line, label}) and table.
  // `line` is the 0-based source line of a task, so a view can tick it against the file.
  function parseMarkdown(src) {
    const blocks = [];
    const lines = String(src).replace(/\r\n?/g, '\n').split('\n');
    let para = [], list = null, fence = null;
    const flush = () => {
      if (para.length) blocks.push({t: 'p', inline: inline(para.join(' '))});
      para = [];
    };
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (fence) {
        if (/^```/.test(line)) { blocks.push({t: 'pre', text: fence.join('\n')}); fence = null; } else fence.push(line);
        continue;
      }
      let m;
      if (/^```/.test(line)) { flush(); list = null; fence = []; continue; }
      if ((m = /^(#{1,6})\s+(.*)$/.exec(line))) { flush(); list = null; blocks.push({t: 'h', level: m[1].length, text: m[2].trim(), inline: inline(m[2])}); continue; }
      if (!para.length && /^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) { list = null; blocks.push({t: 'hr'}); continue; }
      if (startsTable(line, lines[i + 1])) {
        flush(); list = null;
        const rows = [];
        i += 2;
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) rows.push(tableCells(lines[i++]).map(inline));
        i--;
        blocks.push({t: 'table', head: tableCells(line).map(inline), rows});
        continue;
      }
      if ((m = /^\s*([-*]|\d+[.)])\s+(.*)$/.exec(line))) {
        flush();
        const ordered = /\d/.test(m[1]);
        if (!list || list.ordered !== ordered) { list = {t: 'list', ordered, items: [], tasks: []}; blocks.push(list); }
        const task = TASK_ITEM.exec(line);
        list.items.push(inline(task ? task[3] || '' : m[2]));
        list.tasks.push(task ? {checked: task[2] !== ' ', line: i, label: task[3] || ''} : null);
        continue;
      }
      if (!line.trim()) { flush(); list = null; continue; }
      list = null;
      para.push(line.trim());
    }
    if (fence) blocks.push({t: 'pre', text: fence.join('\n')});
    flush();
    return blocks;
  }

  // The 0-based line of the task LABEL, or -1: LINE when it still holds that task, else the nearest line that does.
  // Only tasks parseMarkdown lists count, so a task-looking line in a code block is never ticked.
  function locateTask(src, line, label) {
    const lines = parseMarkdown(src).filter((b) => b.t === 'list')
      .flatMap((b) => b.tasks.filter((t) => t && t.label === label).map((t) => t.line));
    return lines.reduce((best, i) => (best < 0 || Math.abs(i - line) < Math.abs(best - line) ? i : best), -1);
  }

  // SRC with the task LABEL (near LINE) set to CHECKED, touching nothing else; null when the task is gone.
  function setTask(src, line, label, checked) {
    const at = locateTask(src, line, label);
    if (at < 0) return null;
    const ends = [...String(src).matchAll(/\r\n|\r|\n/g)];
    const start = at === 0 ? 0 : ends[at - 1].index + ends[at - 1][0].length;
    const stop = at < ends.length ? ends[at].index : src.length;
    const fixed = src.slice(start, stop).replace(/\[( |x|X)\]/, checked ? '[x]' : '[ ]');
    return src.slice(0, start) + fixed + src.slice(stop);
  }

  const MESSAGE_KINDS = ['update', 'question', 'blocker', 'contract', 'review', 'done', 'github'];

  // The PM and its direct and nested children, as thread tabs: unread first, then by name.
  function messageThreads(state) {
    const rows = [state.nodes[state.root], ...descendants(state.nodes, state.root)].filter(n => n && n.kind !== 'shell');
    return rows.map(n => ({name: n.name, title: n.title || n.name, unread: n.unread || 0}))
      .sort((a, b) => (a.name === state.root ? -1 : b.name === state.root ? 1 : (b.unread > 0) - (a.unread > 0) || a.title.localeCompare(b.title)));
  }

  // POST body for the messages route. TO is a session name, or 'children'; the PM's own thread sends to the PM.
  function messageBody(to, pm, kind, body, urgency) {
    const out = {to: to === pm ? 'pm' : to, kind, body};
    if (urgency) out.urgency = urgency;
    return out;
  }

  // Display rows for a thread: who sent it, kind, time and read state. Sender `user` is "You".
  function threadRows(messages, pm) {
    return messages.map(m => ({from: m.from.session, label: m.from.session === 'user' ? 'You' : m.from.session === pm ? 'PM' : m.from.session,
      kind: m.kind, at: m.at, read: m.read_at ? 'read' : 'unread', body: m.body}));
  }

  // A child's full terminal page. On a phone it opens the Driftty client and links back to the PM.
  function terminalHref(child, pm, mobile) {
    return '/view/' + encodeURIComponent(child) + '?' + (mobile ? 'display=mobile&' : '') + 'from=' + encodeURIComponent(pm);
  }

  // Which bottom tab is lit: the Children tab covers the child, messages and new-child views.
  function activeTab(mode, railOpen) {
    if (railOpen) return 'children';
    return mode === 'prompts' ? 'prompts' : mode === 'pm' ? 'terminal' : mode === 'board' ? 'board' : 'children';
  }

  // --- child terminal frames (doc section 3) --------------------------------------
  // Each child keeps one writable terminal frame, loaded once and kept connected, so a switch or a
  // click-in never reloads. ORDER lists the cached children, most recently viewed last.
  const FRAME_CAP = 8;

  function frameKeep(state, name) {
    const n = state && name && state.nodes[name];
    return !!n && name !== state.root && n.kind !== 'shell' && n.connection === 'connected';
  }

  // Marks NAME as just viewed; past CAP the least recently viewed are evicted.
  function frameTouch(order, name, cap = FRAME_CAP) {
    const next = order.filter((n) => n !== name).concat(name);
    const evicted = next.splice(0, Math.max(0, next.length - cap));
    return {order: next, evicted};
  }

  // Drops children that ended or disconnected.
  function framePrune(order, state) {
    const keep = order.filter((n) => frameKeep(state, n));
    return {order: keep, evicted: order.filter((n) => !keep.includes(n))};
  }

  // The PM's own children not cached yet, in rail order, that still fit under the cap.
  function framePrewarm(state, order, cap = FRAME_CAP) {
    const room = cap - order.length;
    if (room <= 0) return [];
    const top = railRows(state, new Set()).map((r) => r.name);
    return top.filter((n) => frameKeep(state, n) && !order.includes(n)).slice(0, room);
  }

  // How NAME's frame shows: 'live' (the selected, shown terminal: a click goes straight in) or
  // 'hidden' (inert, so a key can never reach a terminal the user can't see).
  function frameView(name, {selected, shown}) {
    return name === selected && shown ? 'live' : 'hidden';
  }

  // The terminal's height is the pane's height less a reserve for the fixed chrome above it (header,
  // the frame note). Cards, links, queued and messages scroll the pane instead, so they never refit it.
  function frameSlotHeight(paneHeight, reserve = 96, min = 192) {
    return Math.max(min, Math.round((paneHeight || 0) - reserve));
  }

  // The reserve, from a measurement: ABOVE is the slot's offset from the top of the pane's content,
  // SCROLLING the height of the boxes that scroll instead, PADDING the pane's bottom padding. It only
  // grows while the pane keeps its height (PREV is {height, reserve} from the last call), so a shorter
  // header on the next child does not refit every frame; a new pane height starts over.
  function slotReserve(paneHeight, above, scrolling, padding, prev, min = 96) {
    const measured = Math.ceil((above || 0) - (scrolling || 0) + (padding || 0));
    const kept = prev && prev.height === paneHeight ? prev.reserve : 0;
    return {height: paneHeight, reserve: Math.max(min, kept, measured)};
  }

  // Maximized, the frame host covers its whole offset parent (the area below the top bar) in place of the slot.
  function maxHostBox(parent) {
    const w = (parent && parent.width) || 0, h = (parent && parent.height) || 0;
    return {left: 0, top: 0, width: Math.max(0, w), height: Math.max(0, h)};
  }

  // Maximize holds only while a real child terminal is on screen on a desktop layout.
  function maxActive(want, mode, node, phone) {
    return !!want && mode === 'child' && !phone && !!node && node.kind !== 'shell';
  }

  // Prompt cards: ON/OFF force it; AUTO (and anything unknown) follows the client mode.
  function cardsEnabled(pref, clientMode) {
    if (pref === 'on') return true;
    if (pref === 'off') return false;
    return clientMode === 'mobile';
  }

  const clock = at => new Date(at * 1000).toLocaleString([], {dateStyle: 'short', timeStyle: 'short'});

  root.devboxWorkspaceModel = {MESSAGE_KINDS, messageThreads, messageBody, threadRows, clock, reduce, aggregate, aggregateText, groupState, promptCount, railRows, selectable, shells, lastRemoteOpen, spawnBody, typing, TYPING_RENEW, TYPING_IDLE, typingLease, confirmTier, atScrollEnd, answerBody, questionBody, answerOutcome, afterAnswer,
    ago, prList, terminalHref, activeTab, FRAME_CAP, frameKeep, frameTouch, framePrune, framePrewarm, frameView, frameSlotHeight, slotReserve, maxHostBox, maxActive, cardsEnabled, workItemLabel, cardModel, parseMarkdown, setTask, locateTask, safeUrl, descendants};
  if (typeof module !== 'undefined') module.exports = root.devboxWorkspaceModel;
})(typeof window === 'undefined' ? globalThis : window);
