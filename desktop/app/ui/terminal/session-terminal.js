// Joins a session's terminal in the core to the surface that draws it.
import {READY, WAKE} from '/static/ui/terminal/view-only-model.js';
import {createFlow} from './flow-model.js';
import {oneAtATime} from './one-at-a-time.js';
import {isOnlyMark} from './pane-model.js';

/** Joins keys with keys, and keeps the last of two sizes. The gateway reads READY and WAKE only on their own. */
function joinCalls(first, next) {
  if (first.keys !== undefined && next.keys !== undefined) return {keys: first.keys + next.keys};
  return first.size && next.size ? next : undefined;
}

/**
 * Opens SESSION {gateway, uid} at SIZE and draws it on SURFACE until close(). ONSTATE gets {kind, live}: a
 * terminal is live, and takes keys, from the first output of its connection.
 */
export function connectTerminal({core, surface, session, size, onState}) {
  let closed = false;
  let live = false;
  let flow = null;
  let sentSize = size;
  let woken = false;
  let shown = true; // as the core takes it until told otherwise

  function show(state) {
    live = state.live;
    surface.setTyping(live);
    onState(state);
  }

  /** The output of an older connection can still be drawing; what it asks for must not replace a newer pause. */
  function flowOf(connection) {
    const own = createFlow((paused) => {
      if (flow === own) setPaused({connection, paused});
    });
    return own;
  }

  function onCoreState(state) {
    if (closed) return;
    if (state.kind === 'open') flow = flowOf(state.connection);
    show({...state, live: false});
  }

  function onOutput(bytes) {
    if (closed) return;
    if (!live && !isOnlyMark(bytes)) {
      // Typing goes on first, because the terminal also answers the program's questions as input.
      show({kind: 'open', live: true});
      surface.startAgain();
    }
    surface.write(bytes, flow.count(bytes.length));
  }

  const opened = core.open({...session, ...size}, {onOutput, onState: onCoreState});
  const withPane = (call) => async (value) => {
    const pane = await opened;
    if (!closed) await call(pane, value);
  };
  // Keys and sizes go through one queue, so that they arrive in the order they were made.
  const call = oneAtATime(
    withPane((pane, {keys, size, answer}) => (size ? core.resize(pane, size) : core.input(pane, keys ?? answer))),
    joinCalls,
  );
  const setPaused = oneAtATime(
    withPane((pane, {connection, paused}) => core.pause(pane, connection, paused)),
    (_, next) => next,
  );
  const tellShown = oneAtATime(withPane(core.show), (_, next) => next);
  opened.catch((problem) => {
    if (!closed) show({kind: 'failed', problem, live: false});
  });

  function resize(next) {
    if (next.columns === sentSize?.columns && next.rows === sentSize.rows) return;
    sentSize = next;
    call({size: next});
  }

  return {
    isLive: () => live,
    type(keys) {
      if (live) call({keys});
    },
    resize,
    /** Whether the user can see the terminal now. */
    setShown(on) {
      if (on === shown) return;
      shown = on;
      tellShown(on);
    },
    /**
     * The grid now fits a new mode. SIZE is the grid's, or null while the terminal is view-only. The gateway
     * ignored every size since the mode before, so the next one goes out even when it is the same as the last.
     */
    modeReady(size) {
      woken = false;
      sentSize = null;
      if (size) resize(size);
      call({answer: READY});
    },
    /** The user used the view-only terminal with the mouse. A key wakes it by itself. */
    wake() {
      if (woken || !live) return;
      woken = true;
      call({answer: WAKE});
    },
    close() {
      closed = true;
      opened.then(core.close).catch(() => {}); // it never opened, or the app is quitting
    },
  };
}
