// What the page and the core tell each other about notifications: which session is on screen, so that it
// isn't notified, and which one a clicked notification asks for.
import {useEffect} from 'devbox/ui';
import {hearEvent, useCoreEvent} from '../hear-event.js';
import {core} from './core.js';

const OPEN_EVENT = 'open-session';

/** Calls ONOPEN with {gateway, uid} until the function that it returns is called. */
export const hearOpenRequests = (listen, onOpen) => hearEvent(listen, OPEN_EVENT, onOpen);

function useFocusReport(current) {
  const gateway = current?.gateway;
  const uid = current?.uid;
  useEffect(() => {
    const session = current ? {gateway, uid} : null;
    core.focus(session).catch((error) => console.error('The session on screen isn’t known:', error));
  }, [gateway, uid]);
}

/** CURRENT is the session on screen, or null. ONOPEN shows the session of a clicked notification. */
export function useAttention({current, onOpen}) {
  useFocusReport(current);
  useCoreEvent(OPEN_EVENT, onOpen);
}
