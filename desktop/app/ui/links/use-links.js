// What the page and the core tell each other about links: which sessions are in a pane, and what became of
// each link that an agent opened.
import {useEffect, useState} from 'devbox/ui';
import {problemText} from '../gateways/gateways-model.js';
import {useCoreEvent} from '../hear-event.js';
import {core} from './core.js';
import {ELSEWHERE, shownSessions, withChange, withNote, without} from './links-model.js';

const NOTE_EVENT = 'agent-link';

/** Nothing is reported before the layout is read: the core then opens no link for a pane it doesn't know. */
function useShownReport(layout) {
  const sessions = layout ? JSON.stringify(shownSessions(layout)) : null;
  useEffect(() => {
    if (sessions === null) return;
    core
      .shown(JSON.parse(sessions))
      .catch((error) => console.error('The sessions in a pane aren’t known, so their links don’t open:', error));
  }, [sessions]);
}

/** The props of LinkToasts for the window with LAYOUT, which is null until it is read. */
export function useLinks(layout) {
  const [toasts, setToasts] = useState([]);
  useShownReport(layout);
  const hear = (note) => setToasts((now) => withNote(now, note));
  const change = (key, part) => setToasts((now) => withChange(now, key, part));
  useCoreEvent(NOTE_EVENT, hear);
  const onOpen = ({key, note}) => {
    change(key, {busy: true, problem: ''});
    core
      .open(note, note.id)
      .then((after) => (after ? hear(after) : change(key, {busy: false, problem: ELSEWHERE})))
      .catch((problem) => change(key, {busy: false, problem: problemText(problem)}));
  };
  const onCopy = ({key, note}) =>
    core
      .copy(note.url)
      .then(() => change(key, {copied: true, problem: ''}))
      .catch((error) => change(key, {problem: `Not copied: ${String(error)}`}));
  const onDismiss = ({key}) => setToasts((now) => without(now, key));
  return {toasts, onOpen, onCopy, onDismiss};
}
