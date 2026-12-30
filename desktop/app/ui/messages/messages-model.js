// What the messages view shows and how it reads and sends. No DOM, so node tests cover it.
import * as M from '/static/ui/session/workspace-model.js';
import {problemText} from '../gateways/gateways-model.js';

/** The thread between the session itself and the user. The other threads are known by the child's uid. */
export const OWN = '';

/** The threads of SESSION, which is findSession's: its own, then one for each child. */
export function threadsOf({unread, children}) {
  const own = {value: OWN, label: 'This session', count: unread || undefined};
  return [own, ...children.map((child) => ({value: child.uid, label: child.title, count: child.unread || undefined}))];
}

/** Whom the compose box of THREAD can send to. */
export function recipientsOf({children}, thread) {
  const child = children.find(({uid}) => uid === thread);
  if (!child) return [{value: 'pm', label: 'This session'}];
  return [
    {value: 'child', label: child.title},
    {value: 'children', label: 'Send to all children'},
  ];
}

export const blankDraft = (thread) => ({to: thread === OWN ? 'pm' : 'child', kind: 'update', urgency: '', text: ''});

/** The arguments of core.send for DRAFT, written in THREAD. */
export function sendArgs({to, kind, urgency, text}, thread) {
  const child = to === 'child' ? thread : undefined;
  const message = M.messageBody(child ? 'pm' : to, null, kind, text, urgency);
  return [message, child];
}

/** The rows of <Thread>. Only a session with children is called PM. */
export function rowsOf(messages, {name, children}) {
  return M.threadRows(messages, children.length ? name : null).map((row, at) => ({
    key: messages[at].id ? `${row.from}/${messages[at].id}` : `at-${at}`,
    label: row.label,
    kind: row.kind,
    at: M.clock(row.at),
    read: row.read,
    body: row.body,
    mine: row.from === 'user',
  }));
}

/**
 * Reads a thread with READ() and calls REDRAW after each change. `messages` is null until the first read. A failed
 * read keeps what was there; one that a later one overtook, or that ends after close(), is dropped.
 */
export function createReader({read, redraw}) {
  const reader = {messages: null, error: '', load, close: () => (latest = -1)};
  let latest = 0;
  async function load() {
    if (latest < 0) return;
    const mine = ++latest;
    const change = await read().then(
      (messages) => ({messages, error: ''}),
      (problem) => ({error: problemText(problem)}),
    );
    if (mine !== latest) return;
    Object.assign(reader, change);
    redraw();
  }
  return reader;
}

/**
 * Sends DRAFT with SEND(draft), which rejects with an Error that says why. A failure keeps the text. A success clears it, but
 * only while it is still what was sent. DRAFT outlives this, so that text survives a closed view.
 */
export function createSender({draft, send, redraw, sent = 'Sent'}) {
  const sender = {draft, busy: false, note: '', error: '', change, submit};
  const show = (state) => {
    Object.assign(sender, state);
    redraw();
  };
  function change(patch) {
    Object.assign(draft, patch);
    show({note: ''});
  }
  async function submit() {
    if (sender.busy || !draft.text.trim()) return false;
    const copy = {...draft};
    show({busy: true, note: '', error: ''});
    const error = await send(copy).then(
      () => '',
      (failure) => failure.message,
    );
    if (!error && draft.text === copy.text) draft.text = '';
    show({busy: false, error, note: error ? '' : sent});
    return !error;
  }
  return sender;
}

/** Why a line did not reach the agent, or '' when it did. ANSWER is {status, data}. */
export function inputFailure({status, data}) {
  if (status === 409 && data?.reason === 'agent is not idle' && !data.typed?.length)
    return 'The agent is not idle any more, so nothing was typed.';
  return M.answerOutcome(status, data).message;
}

/** Why the user can't write to SESSION from here, or ''. */
export function blockedReason({stale, canAct}) {
  if (!canAct)
    return 'You can’t write here: this gateway takes messages only from people who sign in through Cloudflare Access. Write in the dashboard.';
  return stale ? 'The gateway is out of reach, so nothing can be sent now.' : '';
}

/** Why no line can be typed into the agent of SESSION now, or ''. ELSEWHERE says that somebody else types into it. */
export function inputWait({state, prompts}, elsewhere) {
  if (prompts.length) return 'The agent waits for an answer to its prompt.';
  if (state !== 'idle' && state !== 'done') return 'The agent is busy. You can type into it once it is idle.';
  return elsewhere ? 'Someone is typing into this session elsewhere.' : '';
}

/** What the header button does, and how many messages the agent has not read. */
export function messagesLabel(open, unread) {
  if (open) return 'Back to the terminal';
  return unread ? `Messages, ${unread} not read by the agent yet` : 'Messages';
}
