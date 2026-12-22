import {M, ws, isPhone, cardsOn, hideKey} from './state.js';
import {el, action, post, reconcile} from './dom.js';
import {dot, prSlot, workItemSlot} from './badges.js';
import {keepFocus, sessionMenu} from './menus.js';
import {select, showMessages} from './index.js';
import {syncChip} from './typing.js';
import {renderCard, lockedFor} from './prompt-cards.js';

// --- child pane ----------------------------------------------------------
let shellShown = null;
const viewer = (crypto.randomUUID && crypto.randomUUID()) || String(Math.random());

export function renderChild() {
  const n = ws.state.nodes[ws.selected];
  const text = JSON.stringify(n);
  if (ws.lastText.child === ws.selected && ws.lastText.node === text) return;
  ws.lastText = {child: ws.selected, node: text};

  const h = document.createDocumentFragment();
  const title = el('div', undefined, 'ws-title');
  title.append(dot(n.state), el('strong', n.title || n.name), el('span', n.title ? n.name : '', 'muted'));
  const bar = el('div', undefined, 'ws-bar');
  const parts = [n.state + (n.agents && n.agents[0] ? ' · ' + n.agents[0].agent : '')];
  if (n.branch) parts.push(n.branch);
  bar.append(el('span', parts.join(' · ')), prSlot(n, 'header'), ws.typingChip);
  const headerItem = workItemSlot(n);
  if (headerItem) bar.append(headerItem);
  if (n.unread) {
    const mail = el('button', '✉ ' + n.unread, 'btn');
    mail.type = 'button';
    mail.title = 'Open the message thread';
    mail.onclick = () => showMessages(n.name);
    bar.append(mail);
  }
  const actions = el('div', undefined, 'ws-actions');
  actions.append(sessionMenu(n, 'header'));
  title.append(actions);
  h.append(title, bar);
  keepFocus(() => ws.header.replaceChildren(h));
  syncChip();
  ws.termBox.hidden = !!ws.ctx.prefs.get(hideKey(), false) && cardsOn();
  renderLinks(n);
  renderCards(n);
}

function renderCards(n) {
  const items = !cardsOn() ? [] : (n.prompts || []).length
    ? n.prompts.map((p) => ({key: n.name + '/' + p.id, sig: JSON.stringify([p, lockedFor(n)]), build: () => renderCard(p, n)}))
    : [{key: '#none', sig: '', build: () => el('div', 'No pending prompt.', 'muted ws-none')}];
  reconcile(ws.cards, items);
  const target = ws.focusPrompt && [...ws.cards.children].find((k) => k.dataset.promptId === ws.focusPrompt);
  if (target) { target.dataset.focus = ''; target.scrollIntoView({block: 'nearest'}); ws.focusPrompt = null; }
}

// Opens a scratch shell and shows it; resolves to the error to show, or '' when it opened.
export async function openShell() {
  let r;
  try { r = await post('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/shell'); } catch (e) { r = {ok: false, data: {error: (e && e.message) || 'network error'}}; }
  if (!r.ok) return 'Could not open a shell: ' + ((r.data && r.data.error) || 'failed');
  select(r.data.name);
  return '';
}

export async function renderShell() {
  const name = ws.selected;
  const sh = ws.state.nodes[name];
  const t = document.createDocumentFragment();
  t.append(el('strong', name), el('span', sh.environment ? ' · ' + sh.environment : '', 'muted'));
  const end = action('End shell', async () => {
    if (!confirm('End shell "' + name + '"? Its terminal and anything running in it are closed.')) return;
    await fetch('/api/sessions/' + encodeURIComponent(name), {method: 'DELETE'});
    shellShown = null;
    ws.shellFrame.removeAttribute('src');
    select(null);
  });
  const full = el('a', 'Open full page ↗', 'btn');
  full.href = M.terminalHref(name, ws.ctx.pm, isPhone());
  const keep = action('Close view', () => select(null));
  keep.title = 'The shell keeps running; open it again from Shells';
  t.append(full, keep, end);
  ws.shellTitle.replaceChildren(t);
  if (shellShown === name) return;
  shellShown = name;
  ws.shellFrame.removeAttribute('src');
  const res = await fetch('/api/sessions/' + encodeURIComponent(name));
  const info = await res.json().catch(() => ({}));
  if (shellShown === name && res.ok) ws.shellFrame.src = '/s/' + (info.port - 7690) + '/';
}

export function renderForm() {
  if (ws.formBox.firstChild) return;  // keep what the user typed while the stream updates
  const f = el('form', undefined, 'ws-newform');
  f.append(el('strong', 'New child of ' + ws.ctx.pm));
  const field = (label, node) => { const l = el('label', label); l.append(node); f.append(l); return node; };
  const input = (name, placeholder) => { const i = el('input'); i.name = name; i.placeholder = placeholder || ''; return i; };
  const select_ = (name, values) => { const s_ = el('select'); s_.name = name; for (const [v, t] of values) { const o = el('option', t); o.value = v; s_.append(o); } return s_; };
  field('Name (optional)', input('name', 'generated from the parent when empty'));
  const agent = field('Agent', select_('agent', [['claude', 'Claude'], ['codex', 'Codex']]));
  field('Model (optional)', input('model', 'opus, sonnet, haiku or a codex model'));
  const mode_ = field('Permission mode', select_('permission_mode', [['', 'default'], ['plan', 'plan'], ['auto', 'auto']]));
  field('Worktree branch (optional)', input('worktree', 'feat/x: a new worktree beside the parent’s repository'));
  field('Working directory (optional)', input('cwd', 'instead of a worktree'));
  const prompt = el('textarea'); prompt.name = 'prompt'; prompt.rows = 6;
  field('Prompt', prompt);
  agent.onchange = () => { mode_.disabled = agent.value !== 'claude'; if (mode_.disabled) mode_.value = ''; };
  const msg = el('div', '', 'ws-error');
  const row = el('div', undefined, 'ws-actions');
  const go = el('button', 'Start child', 'btn');
  go.type = 'submit';
  row.append(go, action('Cancel', () => { ws.formBox.replaceChildren(); select(null); }));
  f.append(row, msg);
  f.onsubmit = async (e) => {
    e.preventDefault();
    msg.textContent = '';
    let body;
    try { body = M.spawnBody(ws.ctx.pm, Object.fromEntries(new FormData(f))); } catch (err) { msg.textContent = err.message; return; }
    go.disabled = true;
    try {
      const r = await post('/api/spawn', body);
      if (!r.ok) { msg.textContent = (r.data && r.data.error) || 'Could not start the child'; return; }
      ws.formBox.replaceChildren();
      select(r.data.name);
    } finally { go.disabled = false; }
  };
  ws.formBox.append(f);
}

// Links an agent asked this viewer to open; claim-once, as in the sidebar's list for this session.
let linksFor = null;
async function renderLinks(n) {
  if (!n.links) { linksFor = null; ws.linksBox.replaceChildren(); return; }
  const child = n.name;
  linksFor = child;
  const res = await fetch('/api/sessions/' + encodeURIComponent(child) + '/links?viewer=' + viewer + '&active=1');
  const data = await res.json().catch(() => ({links: []}));
  if (linksFor !== child) return;
  const out = document.createDocumentFragment();
  if ((data.links || []).length) out.append(el('div', 'Links from agents', 'muted'));
  for (const item of data.links || []) {
    const row = el('div', undefined, 'ws-link');
    row.append(el('span', item.url));
    const b = action('Open link', async () => {
      const tab = window.open('about:blank', '_blank');  // inside the click, so it isn't blocked
      const claim = await post('/api/sessions/' + encodeURIComponent(child) + '/links/claim', {id: item.id, viewer});
      if (!claim.ok || !claim.data.claimed) { if (tab) tab.close(); return; }
      if (tab) { tab.opener = null; tab.location = claim.data.url; }
      await post('/api/sessions/' + encodeURIComponent(child) + '/links/ack', {id: item.id, viewer, status: tab ? 'opened' : 'blocked'});
      renderLinks(ws.state.nodes[child] || n);
    });
    row.append(b);
    out.append(row);
  }
  ws.linksBox.replaceChildren(out);
}
