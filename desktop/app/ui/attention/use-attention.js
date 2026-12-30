// What the page and the core tell each other about notifications: which session is on screen, so that it
// isn't notified, and which one a clicked notification asks for.
import {useEffect, useRef} from 'devbox/ui';
import {core} from './core.js';

const OPEN_EVENT = 'open-session';

/** Calls ONOPEN with {gateway, uid} until the function that it returns is called. */
export function hearOpenRequests(listen, onOpen) {
  let gone = false;
  let stop = null;
  listen(OPEN_EVENT, (event) => onOpen(event.payload))
    .then((unlisten) => {
      if (gone) unlisten();
      else stop = unlisten;
    })
    .catch((error) => console.error('A clicked notification can’t be heard:', error));
  return () => {
    gone = true;
    if (stop) stop();
  };
}

function useFocusReport(current) {
  const gateway = current?.gateway;
  const uid = current?.uid;
  useEffect(() => {
    const session = current ? {gateway, uid} : null;
    core.focus(session).catch((error) => console.error('The session on screen isn’t known:', error));
  }, [gateway, uid]);
}

function useOpenRequests(onOpen) {
  // The listener stays for the life of the window, so it calls through to the latest ONOPEN.
  const latest = useRef(onOpen);
  latest.current = onOpen;
  useEffect(() => {
    const listen = window.__TAURI__?.event?.listen;
    if (!listen) return undefined;
    return hearOpenRequests(listen, (session) => latest.current(session));
  }, []);
}

/** CURRENT is the session on screen, or null. ONOPEN shows the session of a clicked notification. */
export function useAttention({current, onOpen}) {
  useFocusReport(current);
  useOpenRequests(onOpen);
}
