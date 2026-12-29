// The sessions of every gateway, as a plain list.
import {html, Dot, RailRow, useEffect, useState} from 'devbox/ui';

/** Calls SHOW with every session now and after each change. */
function watchSessions(show) {
  const {Channel, invoke} = window.__TAURI__.core;
  const channel = new Channel();
  channel.onmessage = show;
  return invoke('sessions_watch', {channel});
}

/** What the core knows of the sessions: [{gateway, gatewayLabel, uid, name, title, connection}]. */
export function useSessions() {
  const [sessions, setSessions] = useState([]);
  useEffect(() => {
    // An async function, so that a page without the core stays usable too.
    const watch = async () => watchSessions(setSessions);
    watch().catch((error) => console.error('The sessions can’t be read:', error));
  }, []);
  return sessions;
}

/** A name can pass to another session, so a session is known by its gateway and uid. */
export const keyOf = ({gateway, uid}) => `${gateway}/${uid}`;

const TONES = {connected: 'done', starting: 'soon'};

/** OPENKEY is the `keyOf` the session whose terminal is open. */
export function SessionList({sessions, openKey, onOpen}) {
  return sessions.map(
    (session) => html`
      <${RailRow}
        key=${keyOf(session)}
        lead=${html`
          <${Dot} tone=${TONES[session.connection]} />
        `}
        title=${session.title || session.name}
        hint=${session.name}
        meta=${session.gatewayLabel}
        current=${keyOf(session) === openKey}
        onClick=${() => onOpen(session)}
      />
    `,
  );
}
