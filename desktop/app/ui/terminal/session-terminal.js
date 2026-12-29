// Joins a session's terminal in the core to the surface that draws it.
import {createFlow} from './flow-model.js';
import {oneAtATime} from './one-at-a-time.js';
import {isOnlyMark} from './pane-model.js';

const joinText = (waiting, next) => waiting + next;
const keepLast = (_, next) => next;

/**
 * Opens SESSION {gateway, uid} at SIZE and draws it on SURFACE until close(). ONSTATE gets {kind, live}: a
 * terminal is live, and takes keys, from the first output of its connection.
 */
export function connectTerminal({core, surface, session, size, onState}) {
  let closed = false;
  let live = false;
  let flow = null;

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
  const type = oneAtATime(withPane(core.input), joinText);
  const resize = oneAtATime(withPane(core.resize), keepLast);
  const setPaused = oneAtATime(
    withPane((pane, {connection, paused}) => core.pause(pane, connection, paused)),
    keepLast,
  );
  opened.catch((problem) => {
    if (!closed) show({kind: 'failed', problem, live: false});
  });

  return {
    type(text) {
      if (live) type(text);
    },
    resize,
    close() {
      closed = true;
      opened.then(core.close).catch(() => {}); // it never opened, or the app is quitting
    },
  };
}
