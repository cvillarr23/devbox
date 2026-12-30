// A session's messages, in the place of its terminal. What an agent wrote is always plain text.
import {html, Button, Compose, FilterBar, Thread} from 'devbox/ui';
import {useEffect, useLayoutEffect, useMemo, useRef, useState, usePoll} from 'devbox/ui';
import {MESSAGE_KINDS} from '/static/ui/session/workspace-model.js';
import {problemText} from '../gateways/gateways-model.js';
import {releaseTyping, typedElsewhere} from '../terminal/typing.js';
import {core} from './core.js';
import * as Model from './messages-model.js';

const POLL_MS = 5000;
const URGENCIES = [
  {value: '', label: 'default urgency'},
  {value: 'urgent', label: 'urgent'},
  {value: 'quiet', label: 'quiet'},
];

const drafts = new Map(); // what is written but not sent, also while the view is closed

function draftFor(key, blank) {
  if (!drafts.has(key)) drafts.set(key, blank);
  return drafts.get(key);
}

const inWords = (problem) => {
  throw new Error(problemText(problem));
};

/** A line typed into the agent. This window's own hold on the terminal would refuse it. */
async function typeLine(session, text) {
  await releaseTyping(session);
  const failure = Model.inputFailure(await core.input(session, text).catch(inWords));
  if (failure) throw new Error(failure);
}

/** What CREATE makes, once per mounted component, which it draws again through the REDRAW it is given. */
function useController(create) {
  const [, redraw] = useState(0);
  return useMemo(() => create(() => redraw((count) => count + 1)), []);
}

/** The newest message is at the bottom, and stays in sight unless the user scrolled away from it. */
function useBottom(count) {
  const box = useRef(null);
  const atEnd = useRef(true);
  useLayoutEffect(() => {
    if (atEnd.current) box.current.scrollTop = box.current.scrollHeight;
  }, [count]);
  const onScroll = () => {
    const {scrollTop, clientHeight, scrollHeight} = box.current;
    atEnd.current = scrollHeight - scrollTop - clientHeight < 24;
  };
  return {box, onScroll};
}

function Messages({reader, session}) {
  const {messages, error} = reader;
  const {box, onScroll} = useBottom(messages?.length);
  return html`
    <div class="messages-thread" ref=${box} onScroll=${onScroll} tabindex="0" role="log" aria-label="Messages">
      ${
        error &&
        html`
          <p class="messages-note err" role="alert">The messages could not be read. ${error}</p>
        `
      }
      ${
        messages
          ? html`
              <${Thread} rows=${Model.rowsOf(messages, session)} />
            `
          : !error &&
            html`
              <p class="messages-note" role="status">Loading…</p>
            `
      }
    </div>
  `;
}

/** One line for an idle agent, as if typed in its terminal. */
function AgentInput({session}) {
  const sender = useController((redraw) =>
    Model.createSender({
      draft: draftFor(`${session.gateway}/${session.uid}/input`, {text: ''}),
      send: ({text}) => typeLine(session, text),
      redraw,
      sent: 'Typed',
    }),
  );
  const wait = Model.inputWait(session, typedElsewhere(session));
  const submit = (event) => {
    event.preventDefault();
    if (!wait) sender.submit();
  };
  return html`
    <form class="messages-input" onSubmit=${submit}>
      <input
        class="dx-input"
        aria-label="Type into the agent"
        placeholder="Type into the agent"
        value=${sender.draft.text}
        onInput=${(event) => sender.change({text: event.target.value})}
      />
      <${Button} type="submit" disabled=${!!wait} loading=${sender.busy}>Type<//>
      <span class=${`messages-note ${sender.error ? 'err' : ''}`} role=${sender.error ? 'alert' : 'status'}>
        ${sender.error || sender.note || wait}
      </span>
    </form>
  `;
}

/** THREAD of SESSION. Give it a key: another thread is another read and another draft. */
function ThreadView({session, thread, polls}) {
  const reader = useController((redraw) =>
    Model.createReader({read: () => core.read(session, thread || undefined), redraw}),
  );
  const sender = useController((redraw) =>
    Model.createSender({
      draft: draftFor(`${session.gateway}/${session.uid}/thread/${thread}`, Model.blankDraft(thread)),
      send: (draft) => core.send(session, ...Model.sendArgs(draft, thread)).catch(inWords),
      redraw,
    }),
  );
  useEffect(() => reader.close, []);
  usePoll(reader.load, POLL_MS, {enabled: polls});
  const send = async () => (await sender.submit()) && reader.load();
  const blocked = Model.blockedReason(session);
  return html`
    <${Messages} reader=${reader} session=${session} />
    ${
      blocked &&
      html`
        <p class="messages-note" role="note">${blocked}</p>
      `
    }
    <fieldset class="messages-write" disabled=${!!blocked}>
      <${Compose}
        value=${sender.draft}
        recipients=${Model.recipientsOf(session, thread)}
        kinds=${MESSAGE_KINDS}
        urgencies=${URGENCIES}
        onChange=${sender.change}
        onSend=${send}
        busy=${sender.busy}
        note=${sender.note}
        error=${sender.error}
      />
      ${
        thread === Model.OWN &&
        html`
          <${AgentInput} session=${session} />
        `
      }
    </fieldset>
  `;
}

/** SESSION is findSession's. POLLS says whether the view is on screen, and FOCUSED whether its pane has the keyboard. */
export function MessagesView({session, polls, focused}) {
  const [picked, pick] = useState(Model.OWN);
  const root = useRef(null);
  const threads = Model.threadsOf(session);
  const thread = threads.some(({value}) => value === picked) ? picked : Model.OWN; // a child can end
  useEffect(() => {
    if (focused && polls) root.current.querySelector('textarea:enabled')?.focus();
  }, []);
  return html`
    <div class="messages-view" ref=${root}>
      ${
        threads.length > 1 &&
        html`
          <${FilterBar} label="Threads" value=${thread} options=${threads} onChange=${pick} />
        `
      }
      <${ThreadView} key=${thread} session=${session} thread=${thread} polls=${polls} />
    </div>
  `;
}
