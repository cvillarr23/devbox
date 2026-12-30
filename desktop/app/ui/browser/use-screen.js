// A Browser pane's connection: when it opens, and what Start, Stop and Reconnect do.
import {useEffect, useRef, useState} from 'devbox/ui';
import {problemText} from '../gateways/gateways-model.js';
import {isDown} from './browser-model.js';
import {core} from './core.js';
import {connectScreen} from './screen-connection.js';

const CONNECTING = {kind: 'connecting'};
/** A screen that was open for less than this is not asked for again, or a broken one would be without end. */
const WORKED_MS = 5000;

/**
 * How to draw into the element of HOST. noVNC tries a video decoder while it loads, which would hold up the
 * start of the window, so it loads with the first screen.
 */
async function loadDraw(host) {
  const {drawScreen} = await import('./surface.js');
  return (channel, onEnd) => drawScreen(host.current, channel, onEnd);
}

/**
 * The screen of GATEWAY drawn into the element of HOST, from the first time it is ONSCREEN until the pane
 * closes. OPENED is the last page that an agent opened there, or null.
 */
export function useScreen(host, gateway, {opened, onScreen}) {
  const [state, setState] = useState(CONNECTING);
  const connection = useRef(null);
  const gone = useRef(false);
  const openSince = useRef(null);
  /** A screen that worked is mostly lost because somebody stopped the browser, and only the gateway knows. */
  const hear = (next) => {
    const worked = openSince.current !== null && Date.now() - openSince.current >= WORKED_MS;
    openSince.current = next.kind === 'open' ? Date.now() : null;
    if (next.kind === 'lost' && worked) connect();
    else setState(next);
  };
  const connect = () => {
    connection.current?.close();
    openSince.current = null;
    setState(CONNECTING);
    connection.current = connectScreen({
      core,
      gateway: gateway.id,
      load: () => loadDraw(host),
      onState: hear,
    });
  };
  /** Shows KIND while CALL runs, and then what the gateway says. */
  const change = async (kind, call, onFailed) => {
    connection.current?.close();
    setState({kind});
    const failed = await call(gateway.id).then(() => null, problemText);
    if (gone.current) return;
    if (failed) onFailed(failed);
    else connect();
  };
  const reconnectIfDown = () => {
    if (isDown(state)) connect();
  };
  useEffect(() => {
    if (onScreen && !connection.current) connect();
  }, [onScreen]);
  useEffect(() => {
    if (opened) reconnectIfDown();
  }, [opened?.at]);
  useEffect(() => {
    if (!gateway.stale && state.kind === 'lost') connect();
  }, [gateway.stale]);
  useEffect(
    () => () => {
      gone.current = true;
      connection.current?.close();
    },
    [],
  );
  return {
    state,
    focus: () => connection.current?.screen()?.focus(),
    reconnect: connect,
    start: () => change('starting', core.start, (failed) => setState({kind: 'stopped', failed})),
    stop: (onFailed) =>
      change('stopping', core.stop, (failed) => {
        onFailed(failed);
        connect();
      }),
  };
}
