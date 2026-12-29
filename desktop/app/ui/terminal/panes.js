// The terminals that are open. All stay in the page, and one is on screen.
import {html, useState} from 'devbox/ui';
import {keyOf} from '../sidebar/sidebar-model.js';
import {TerminalPane} from './pane.js';

const without = (sessions, key) => sessions.filter((session) => keyOf(session) !== key);
const has = (sessions, key) => sessions.some((session) => keyOf(session) === key);

/** {current, sessions, open(session), close(key)}: the session on screen, and all that have a terminal. */
export function useTerminals() {
  const [sessions, setSessions] = useState([]);
  const [current, setCurrent] = useState(null);
  const open = (session) => {
    setSessions((all) => (has(all, keyOf(session)) ? all : [...all, session]));
    setCurrent(session);
  };
  const close = (key) => setSessions((all) => without(all, key));
  return {current, sessions, open, close};
}

export function TerminalPanes({terminals: {current, sessions, close}}) {
  return sessions.map((session) => {
    const key = keyOf(session);
    return html`
      <${TerminalPane} key=${key} session=${session} onScreen=${key === keyOf(current)} onOver=${() => close(key)} />
    `;
  });
}
