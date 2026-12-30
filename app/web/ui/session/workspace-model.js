// Pure logic of the PM workspace: no DOM, so node can test it. The Markdown parser is ui/base/markdown-model.js
// and the typing-lease timing is ui/terminal/typing-lease-model.js.
import {safeUrl} from '../base/safe-url.js';
import {HARNESSES, harnessFor} from './provider-model.js';
import {attentionOf, LEVELS} from './attention-model.js';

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
    if (seen.has(c) || !nodes[c] || nodes[c].kind === 'shell') continue; // a scratch shell is not a child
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

const rank = (node) => LEVELS.indexOf(attentionOf(node).level);
const sinceOf = (node) => attentionOf(node).since || Infinity;

// The most urgent level among a node and every node below it: a folded row's lead, and its rank.
function worstLevel(nodes, name) {
  return [nodes[name], ...descendants(nodes, name)].reduce(
    (best, n) => (n && rank(n) < LEVELS.indexOf(best) ? attentionOf(n).level : best),
    'idle',
  );
}

// Children by the most urgent level in their subtree (a sub-PM whose child needs you rises with it), the
// oldest attention first within a level, else in the server's order.
function byAttention(nodes, names) {
  const key = (c) => [LEVELS.indexOf(worstLevel(nodes, c)), sinceOf(nodes[c])];
  return names
    .map((c, i) => [c, i, nodes[c] ? key(c) : [LEVELS.length, Infinity]])
    .sort(([, i, x], [, j, y]) => x[0] - y[0] || x[1] - y[1] || i - j)
    .map(([c]) => c);
}

// Rail rows: the root's children by attention level, each followed by its descendants when expanded.
function railRows(state, expanded) {
  const rows = [];
  const walk = (name, depth, seen) => {
    for (const c of byAttention(state.nodes, state.nodes[name].children || [])) {
      const node = state.nodes[c];
      if (!node || seen.has(c) || node.kind === 'shell') continue;
      const kids = descendants(state.nodes, c);
      const open = kids.length > 0 && expanded.has(c);
      rows.push({
        name: c,
        node,
        depth,
        descendants: kids.length,
        open,
        aggregate: kids.length ? aggregateText(aggregate(state.nodes, c)) : '',
        aggregateState: kids.length ? groupState(aggregate(state.nodes, c)) : node.state,
        level: attentionOf(node).level,
        groupLevel: kids.length ? worstLevel(state.nodes, c) : attentionOf(node).level,
      });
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

const supportedBy = (harnesses, test) =>
  (Array.isArray(harnesses) && harnesses.length ? harnesses : HARNESSES)
    .filter(test)
    .map((h) => h.id)
    .join(', ');

// The + New child form: only what was filled in, checked the way `devbox spawn` checks it.
function spawnBody(parent, f, harnesses) {
  const body = {parent};
  const name = String(f.name || '').trim();
  if (name) {
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(name))
      throw new Error('Use 1\u201364 letters, numbers, underscores or hyphens for the name');
    body.name = name;
  }
  const desc = harnessFor(f.agent || 'claude', harnesses);
  body.agent = desc.id;
  for (const k of ['model', 'effort']) if (String(f[k] || '').trim()) body[k] = String(f[k]).trim();
  if (f.provider) {
    if (desc.provider_source === 'devbox') body.provider = f.provider;
    else if (f.provider !== desc.login_provider) {
      throw new Error('A model provider is only for ' + supportedBy(harnesses, (h) => h.provider_source === 'devbox'));
    } else if (desc.provider_in_request) body.provider = f.provider;
  }
  if (f.permission_mode) {
    if (!(desc.permission_modes || []).includes(f.permission_mode)) {
      throw new Error(
        'Permission mode is only for ' + supportedBy(harnesses, (h) => (h.permission_modes || []).length),
      );
    }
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
    mine,
    locked: others,
    chip: mine ? '⌨ typing' : others ? '⌨ typing elsewhere' : '',
    note: others ? 'Paused: someone is typing into this child in another view.' : '',
  };
}

// --- answering cards (doc section 7) ------------------------------------------
// What a choice needs before it is sent. Confirm texts come from server-side record data
// (type, choice id, permission suggestions), never from text the agent wrote about itself.
function ruleText(prompt) {
  for (const s of (prompt.permission || {}).suggestions || []) {
    if (!s || typeof s !== 'object') continue;
    const rules = (Array.isArray(s.rules) ? s.rules : [])
      .map((r) => (r && r.toolName ? r.toolName + (r.ruleContent ? ' `' + r.ruleContent + '`' : '') : ''))
      .filter(Boolean);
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
      tier.confirm =
        'Always allow ' + (rule || 'this') + '? It changes this child’s settings for the rest of its life.';
    } else if (choiceId === 'no_note') tier.needsText = true;
  } else if (type === 'plan') {
    if (choiceId === 'feedback') tier.needsText = true;
    else {
      tier.needsScrollEnd = true;
      tier.confirm = 'Approve this plan and keep approving edits manually?';
      if (choiceId === 'yes_auto')
        tier.second = 'Auto mode: the child will make later edits without asking you. Really approve in this mode?';
    }
  } else if (type === 'trust' && choiceId === 'trust') {
    tier.confirm =
      'Trust ' +
      (String(((prompt || {}).trust || {}).path || '').trim() || 'this folder') +
      '? The agent will be allowed to read and run code there.';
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
  else {
    body.choice = choiceId;
    if (text !== undefined && text !== '') body.text = String(text);
  }
  return body;
}

// picks: one entry per question: a label, an array of labels (multi) or {text}.
function questionBody(questions, picks) {
  const answers = {};
  questions.forEach((q, i) => {
    answers[q.question] = picks[i];
  });
  return {answers};
}

// How a sentence about an undelivered answer ends. An older helper doesn't say what it typed (typed is missing).
function typedSoFar(typed) {
  if (!Array.isArray(typed)) return '. Check the terminal before you try again.';
  if (!typed.length) return ', so nothing was typed.';
  return ' after part of the answer was typed: ' + typed.join('; ') + '. Finish it in the terminal.';
}

function answerOutcome(status, data) {
  data = data || {};
  if (status >= 200 && status < 300) return {kind: 'done', message: ''};
  if (status === 409) {
    const why =
      data.reason && data.reason !== 'prompt changed'
        ? 'The screen didn’t match (' + data.reason + ')' + typedSoFar(data.typed)
        : 'The prompt changed, so nothing was sent.';
    return {kind: 'stale', message: why, prompt: data.prompt || null};
  }
  if (status === 423)
    return {
      kind: 'busy',
      message:
        data.reason === 'user typing'
          ? 'Someone is typing into this child, so it can’t be answered now.'
          : 'Another tab is answering this prompt.',
    };
  if (status === 503 && data.error && data.error !== 'target offline')
    return {kind: 'error', message: 'The answer failed (' + data.error + ')' + typedSoFar(data.typed)};
  if (status === 503) return {kind: 'offline', message: 'The child’s target is offline.'};
  if (status === 501)
    return {
      kind: 'old',
      message: 'The target’s helper is too old to answer prompts. Update it with `devbox env bootstrap`.',
    };
  return {kind: 'error', message: data.error || 'Could not send the answer (HTTP ' + status + ').'};
}

// Where an answer's result goes. A card is keyed by the prompt it first showed (cardKey); after a
// stale answer it may show the replacement, and the answer is for the prompt shown (answerKey).
// The sending, sent and error state belongs to the prompt it is about, so it moves with the
// replacement; the card only remembers which prompt to show (redirect) or that none is left (gone).
// keyFor(prompt) is the key a prompt's state is kept under.
function afterAnswer(outcome, cardKey, answerKey, keyFor) {
  if (outcome.kind === 'done')
    return {statusKey: answerKey, status: {sent: true}, redirect: null, gone: false, dropDraft: null};
  if (outcome.kind !== 'stale')
    return {statusKey: answerKey, status: {error: outcome.message}, redirect: null, gone: false, dropDraft: null};
  if (!outcome.prompt) return {statusKey: answerKey, status: {}, redirect: null, gone: true, dropDraft: answerKey};
  return {
    statusKey: keyFor(outcome.prompt),
    status: {error: outcome.message},
    redirect: outcome.prompt,
    gone: false,
    dropDraft: answerKey,
  };
}

// The children whose terminals the user can ask for: the selection must exist in the subtree.
function selectable(state, name) {
  return !!(name && state.nodes[name] && name !== state.root);
}

function ago(since, now) {
  if (typeof since !== 'number') return '';
  const s = Math.max(0, Math.floor(now - since));
  return s < 60
    ? 'just now'
    : s < 3600
      ? Math.floor(s / 60) + 'm'
      : s < 86400
        ? Math.floor(s / 3600) + 'h'
        : Math.floor(s / 86400) + 'd';
}

// Every PR of a node, best first: `prs` from the watcher, else the one `pr` of an older node.
function prList(node) {
  if (!node || typeof node !== 'object') return [];
  const list = Array.isArray(node.prs) && node.prs.length ? node.prs : node.pr ? [node.pr] : [];
  return list.filter((pr) => pr && typeof pr === 'object');
}

// A work item {provider, key, title, state, url} from any provider; only these generic fields are read.
function workItemLabel(item) {
  if (!item || typeof item !== 'object' || !item.key) return null;
  const key = String(item.key).replace(/^.*(?=#)/, '');
  const title = String(item.title || '');
  return {
    text: key + (title ? ' ' + title : ''),
    title: [item.provider, item.key, item.state, title].filter(Boolean).join(' · '),
    url: safeUrl(item.url),
    state: String(item.state || ''),
  };
}

// What a card shows, from a prompt record. Agent text stays text; only structure is read.
function cardModel(prompt) {
  const p = prompt || {};
  const base = {
    id: String(p.id || ''),
    type: p.type || 'input',
    agent: p.agent || '',
    context: String(p.context || '').slice(0, 2048),
  };
  if (p.type === 'question') {
    const questions = ((p.question || {}).questions || []).map((q) => ({
      header: String(q.header || ''),
      question: String(q.question || ''),
      multi: !!q.multiSelect,
      options: (q.options || []).map((o, i) => ({
        digit: i + 1,
        label: String(o.label || ''),
        description: String(o.description || ''),
      })),
    }));
    return {...base, title: 'Question', questions};
  }
  const choices = (p.choices || []).map((c, i) => ({
    digit: i + 1,
    id: String(c.id || ''),
    label: String(c.label || ''),
    text: !!c.text,
  }));
  if (p.type === 'plan') return {...base, title: 'Plan approval', plan: String((p.plan || {}).text || ''), choices};
  if (p.type === 'permission') {
    const perm = p.permission || {};
    return {
      ...base,
      title: 'Permission' + (perm.tool ? ' · ' + perm.tool : ''),
      summary: String(perm.summary || ''),
      command:
        perm.input && typeof perm.input.command === 'string'
          ? perm.input.command
          : JSON.stringify(perm.input || {}, null, 2),
      choices,
    };
  }
  if (p.type === 'trust') return {...base, title: 'Folder trust', choices};
  return {...base, title: 'Waiting for input', choices};
}

const MESSAGE_KINDS = ['update', 'question', 'blocker', 'contract', 'review', 'done', 'github'];

// The PM and its direct and nested children, as thread tabs: unread first, then by name. ENDED lists
// senders in the PM's inbox that are not in the tree ({name, live, unread}); each gets a thread after the tree's, read-only once ended.
function messageThreads(state, ended = []) {
  const rows = [state.nodes[state.root], ...descendants(state.nodes, state.root)].filter(
    (n) => n && n.kind !== 'shell',
  );
  const live = rows
    .map((n) => ({name: n.name, title: n.title || n.name, unread: n.unread || 0}))
    .sort((a, b) =>
      a.name === state.root
        ? -1
        : b.name === state.root
          ? 1
          : (b.unread > 0) - (a.unread > 0) || a.title.localeCompare(b.title),
    );
  const gone = ended
    .filter((e) => !state.nodes[e.name])
    .map((e) => ({name: e.name, title: e.live ? e.name : e.name + ' (ended)', unread: e.unread || 0, ended: !e.live}));
  return live.concat(gone);
}

// POST body for the messages route. TO is a session name, or 'children'; the PM's own thread sends to the PM.
function messageBody(to, pm, kind, body, urgency) {
  const out = {to: to === pm ? 'pm' : to, kind, body};
  if (urgency) out.urgency = urgency;
  return out;
}

// Display rows for a thread: who sent it, kind, time and read state. Sender `user` is "You"; a gateway sender
// (`devbox`, `github`) is labelled by name and marked `system`.
const SYSTEM_SENDERS = ['devbox', 'github'];
function threadRows(messages, pm) {
  return messages.map((m) => ({
    from: m.from.session,
    system: SYSTEM_SENDERS.includes(m.from.session),
    label: m.from.session === 'user' ? 'You' : m.from.session === pm ? 'PM' : m.from.session,
    kind: m.kind,
    at: m.at,
    read: m.read_at ? 'read' : 'unread',
    body: m.body,
  }));
}

// A child's full terminal page. On a phone it opens the Driftty client and links back to the PM.
function terminalHref(child, pm, mobile) {
  return (
    '/view/' + encodeURIComponent(child) + '?' + (mobile ? 'display=mobile&' : '') + 'from=' + encodeURIComponent(pm)
  );
}

// Which bottom tab is lit: the Children tab covers the child, messages and new-child views.
const MODE_TAB = {prompts: 'prompts', pm: 'terminal', board: 'board', graph: 'graph'};
function activeTab(mode, railOpen) {
  if (railOpen) return 'children';
  return MODE_TAB[mode] || 'children';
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

// True once another session has taken the name of the one a frame was loaded for.
function frameReplaced(uid, node) {
  return !!uid && !!node && !!node.uid && node.uid !== uid;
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

// The frames a phone drops: each kept frame would size its child to the phone's width for every
// other viewer, so a phone keeps only the frame it shows, and none while no terminal is shown.
function framePhoneDrops(order, {selected, shown}) {
  return order.filter((n) => !shown || n !== selected);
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
  const w = (parent && parent.width) || 0,
    h = (parent && parent.height) || 0;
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

const clock = (at) => new Date(at * 1000).toLocaleString([], {dateStyle: 'short', timeStyle: 'short'});

export {
  MESSAGE_KINDS,
  messageThreads,
  messageBody,
  threadRows,
  clock,
  reduce,
  aggregate,
  aggregateText,
  groupState,
  promptCount,
  railRows,
  selectable,
  shells,
  lastRemoteOpen,
  spawnBody,
  typing,
  confirmTier,
  atScrollEnd,
  answerBody,
  questionBody,
  answerOutcome,
  afterAnswer,
  ago,
  prList,
  terminalHref,
  activeTab,
  FRAME_CAP,
  frameKeep,
  frameTouch,
  framePrune,
  frameReplaced,
  framePrewarm,
  framePhoneDrops,
  frameView,
  frameSlotHeight,
  slotReserve,
  maxHostBox,
  maxActive,
  cardsEnabled,
  workItemLabel,
  cardModel,
  descendants,
};
