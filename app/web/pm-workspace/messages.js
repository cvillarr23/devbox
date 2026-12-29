// --- messages: the PM's threads with its children, sent as the user ---------
import {html, render, useState, useRef, useEffect, usePoll, FilterBar, Thread, Compose, Empty} from 'devbox/ui';
import {M, ws} from './state.js';
import {post} from './dom.js';
import {rerender} from './index.js';

// Leaving the Messages view unmounts it, which stops its poll.
export function stopMessagePoll() {
  endedTicket++;
  render(null, ws.msgBox);
}

// Senders in the PM's inbox that left the tree, read with the Messages view; a failed or superseded read keeps the last list.
let endedSenders = [];
let endedTicket = 0;
async function loadEnded() {
  const mine = ++endedTicket;
  const res = await fetch('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/messages?threads=1');
  if (!res.ok) throw new Error('HTTP ' + res.status);
  const data = await res.json();
  if (mine === endedTicket) {
    endedSenders = data.threads || [];
    renderMessages();
  }
}

export function renderMessages() {
  const threads = M.messageThreads(ws.state, endedSenders);
  if (!ws.msgThread || !threads.some((t) => t.name === ws.msgThread))
    ws.msgThread = (threads.find((t) => t.unread) || threads[0] || {}).name || null;
  render(
    html`
      <${Messages} threads=${threads} current=${ws.msgThread} />
    `,
    ws.msgBox,
  );
}

function Messages({threads, current}) {
  usePoll(loadEnded, 10000);
  const options = threads.map((t) => ({
    value: t.name,
    label: t.name === ws.state.root ? 'PM' : t.title,
    count: t.unread || undefined,
  }));
  return html`
    <div class="dx-section">
      ${
        threads.length > 0 &&
        html`
          <${FilterBar} label="Threads" value=${current} options=${options} onChange=${pick} />
        `
      }
      ${
        current
          ? html`
              <${ThreadView} key=${current + '/' + threadUid(current)} thread=${current} threads=${threads} />
            `
          : html`
              <${Empty} title="No children yet." />
            `
      }
    </div>
  `;
}

// A killed child recreated under the same name while the tree stream was down is another thread.
const threadUid = (name) => (ws.state.nodes[name] || {}).uid || '';

function pick(name) {
  ws.msgThread = name;
  rerender();
}

const KINDS = M.MESSAGE_KINDS.map((k) => ({value: k, label: k}));
const URGENCY = [
  {value: '', label: 'default urgency'},
  {value: 'urgent', label: 'urgent'},
  {value: 'quiet', label: 'quiet'},
];

// One thread, read every 5 seconds while it is shown, and its compose box. Keyed by thread and its session uid, so a
// switch starts a fresh read and draft, and a read for a thread no longer shown is dropped.
function ThreadView({thread, threads}) {
  const root = ws.state.root;
  const [rows, setRows] = useState(null);
  const [draft, setDraft] = useState({to: thread, kind: 'update', urgency: '', text: ''});
  const [send, setSend] = useState({busy: false, note: '', error: ''});
  const live = useRef(true);
  const ticket = useRef(0);
  useEffect(
    () => () => {
      live.current = false;
    },
    [],
  );
  // A failed read keeps the rows shown; a read that a later one started after is dropped.
  const load = async () => {
    const mine = ++ticket.current;
    const res = await fetch(
      '/api/sessions/' +
        encodeURIComponent(ws.ctx.pm) +
        '/messages?with=' +
        encodeURIComponent(thread === root ? 'user' : thread),
    );
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    if (live.current && mine === ticket.current) setRows(M.threadRows(data.messages || [], ws.ctx.pm));
  };
  usePoll(load, 5000);
  const ended = (threads.find((t) => t.name === thread) || {}).ended;
  const recipients =
    thread === root
      ? [{value: root, label: 'PM (this session)'}]
      : [
          {value: thread, label: thread},
          {value: 'children', label: 'Send to all children'},
        ];
  // The fields stay editable while it sends: on success only the text clears, and only if it is still what was sent.
  const submit = async () => {
    const sent = draft;
    setSend({busy: true, note: '', error: ''});
    try {
      const r = await post(
        '/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/messages',
        M.messageBody(sent.to, root, sent.kind, sent.text, sent.urgency),
      );
      if (!live.current) return;
      setSend({busy: false, note: r.ok ? 'Sent' : '', error: r.ok ? '' : (r.data && r.data.error) || 'Failed'});
      if (r.ok) {
        setDraft((now) => (now.text === sent.text ? {...now, text: ''} : now));
        load().catch(() => {});
      } // the poll retries
    } catch (e) {
      if (live.current) setSend({busy: false, note: '', error: 'Not sent: ' + ((e && e.message) || 'network error')});
    }
  };
  return html`
    ${
      rows === null
        ? html`
            <${Empty} title="Loading…" />
          `
        : html`
            <${Thread} rows=${rows.map(threadRow)} />
          `
    }
    ${
      ended
        ? html`
            <${Empty} title="This session ended. Its messages stay readable here." />
          `
        : html`
            <${Compose}
              value=${draft}
              recipients=${recipients}
              kinds=${KINDS}
              urgencies=${URGENCY}
              onChange=${(patch) => setDraft((now) => ({...now, ...patch}))}
              onSend=${submit}
              busy=${send.busy}
              note=${send.note}
              error=${send.error}
            />
          `
    }
  `;
}

const threadRow = (r, i) => ({
  key: i,
  label: r.label,
  kind: r.kind,
  at: M.clock(r.at),
  read: r.read,
  body: r.body,
  mine: r.from === 'user',
});
