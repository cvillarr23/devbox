// The terminals that are open. All stay in the page, and one is on screen.
import {html, useState} from 'devbox/ui';
import {keyOf} from '../sidebar/sidebar-model.js';
import {withoutTerminal} from './pane-model.js';
import {TerminalPane} from './pane.js';

const has = (sessions, key) => sessions.some((session) => keyOf(session) === key);

/** {current, sessions, open(session), close(key)}: the session on screen, and all that have a terminal. */
export function useTerminals() {
  const [terminals, setTerminals] = useState({current: null, sessions: []});
  const open = (session) =>
    setTerminals((before) => ({
      current: session,
      sessions: has(before.sessions, keyOf(session)) ? before.sessions : [...before.sessions, session],
    }));
  const close = (key) => setTerminals((before) => withoutTerminal(before, key));
  return {...terminals, open, close};
}

/** SHOWN false keeps every pane mounted but off screen, so each stays connected until it returns. */
export function TerminalPanes({terminals: {current, sessions, close}, shown = true, onOpenSettings}) {
  return sessions.map((session) => {
    const key = keyOf(session);
    const isCurrent = !!current && key === keyOf(current);
    const onScreen = shown && isCurrent;
    return html`
      <${TerminalPane}
        key=${key}
        session=${session}
        isCurrent=${isCurrent}
        onScreen=${onScreen}
        onOver=${() => close(key)}
        onOpenSettings=${onOpenSettings}
      />
    `;
  });
}
