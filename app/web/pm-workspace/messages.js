import {M, ws} from './state.js';
import {el, post} from './dom.js';

let msgTimer = null;

// --- messages: the PM's threads with its children, sent as the user ---------
export function stopMessagePoll() { if (msgTimer) { clearInterval(msgTimer); msgTimer = null; } }

export function renderMessages() {
  const threads = M.messageThreads(ws.state);
  if (!ws.msgThread || !threads.some(t => t.name === ws.msgThread)) ws.msgThread = (threads.find(t => t.unread) || threads[0] || {}).name || null;
  const out = document.createDocumentFragment();
  const tabs = el('div', undefined, 'ws-actions');
  for (const t of threads) {
    const b = el('button', (t.name === ws.state.root ? 'PM' : t.title) + (t.unread ? ' ✉ ' + t.unread : ''), 'btn');
    b.type = 'button';
    b.classList.toggle('active', t.name === ws.msgThread);
    b.onclick = () => { ws.msgThread = t.name; renderMessages(); };
    tabs.append(b);
  }
  out.append(tabs);
  const list = el('div', undefined, 'ws-thread');
  const form = el('form', undefined, 'ws-compose');
  out.append(list, form);
  ws.msgBox.replaceChildren(out);
  if (!ws.msgThread) { list.append(el('div', 'No children yet.', 'muted')); return; }
  const thread = ws.msgThread;
  const load = async () => {
    const res = await fetch('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/messages?with=' + encodeURIComponent(thread === ws.state.root ? 'user' : thread));
    const data = await res.json().catch(() => ({}));
    if (thread !== ws.msgThread || ws.mode !== 'messages') return;
    list.replaceChildren(...M.threadRows(data.messages || [], ws.ctx.pm).map(r => {
      const row = el('div', undefined, 'ws-msg');
      row.dataset.from = r.from;
      row.append(el('strong', r.label), el('span', ' ' + r.kind + ' · ' + M.clock(r.at) + ' · ' + r.read, 'muted'), el('div', r.body));
      return row;
    }));
    if (!list.children.length) list.append(el('div', 'No messages yet.', 'muted'));
  };
  load();
  stopMessagePoll();
  msgTimer = setInterval(load, 5000);

  form.append(el('div', 'Sending as you', 'muted'));
  const to = document.createElement('select');
  to.title = 'Recipient';
  const choices = thread === ws.state.root ? [[ws.state.root, 'PM (this session)']] : [[thread, thread]];
  if (thread !== ws.state.root) choices.push(['children', 'Send to all children']);
  for (const [v, l] of choices) { const o = document.createElement('option'); o.value = v; o.textContent = l; to.append(o); }
  const kind = document.createElement('select');
  kind.title = 'Kind';
  for (const k of M.MESSAGE_KINDS) { const o = document.createElement('option'); o.value = k; o.textContent = k; kind.append(o); }
  kind.value = 'update';
  const urgency = document.createElement('select');
  urgency.title = 'Urgency';
  for (const [v, l] of [['', 'default urgency'], ['urgent', 'urgent'], ['quiet', 'quiet']]) { const o = document.createElement('option'); o.value = v; o.textContent = l; urgency.append(o); }
  const text = document.createElement('textarea');
  text.rows = 3;
  text.placeholder = 'Message';
  const send = el('button', 'Send', 'btn');
  send.type = 'submit';
  const note = el('span', '', 'muted');
  form.append(to, kind, urgency, text, send, note);
  form.onsubmit = async e => {
    e.preventDefault();
    if (!text.value.trim()) return;
    send.disabled = true;
    const r = await post('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/messages',
      M.messageBody(to.value, ws.state.root, kind.value, text.value, urgency.value));
    send.disabled = false;
    note.textContent = r.ok ? 'Sent' : ((r.data && r.data.error) || 'Failed');
    if (r.ok) { text.value = ''; load(); }
  };
}
