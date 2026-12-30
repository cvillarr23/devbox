// One connection to a gateway's screen: from the core's bytes to the picture and back. It never reconnects;
// the pane opens another one.
import {oneAtATime} from '../terminal/one-at-a-time.js';
import {screenChannel} from './channel.js';

const NOT_DRAWN = {message: 'the picture of the browser can’t be drawn.'};

function joined(first, next) {
  const both = new Uint8Array(first.length + next.length);
  both.set(first);
  both.set(next, first.length);
  return both;
}

/**
 * LOAD() promises draw(channel, onEnd), which puts the picture in the page once the screen is open and gives
 * {disconnect()}. The gateway is asked for the screen after that, so its first bytes find a reader.
 * ONSTATE gets the core's states, of which every one but `open` is the last. Gives {screen(), close()}.
 */
export function connectScreen({core, gateway, load, onState}) {
  let ended = false;
  let screen = null;
  let draw = null;
  const send = oneAtATime(async (bytes) => core.send(await opened, bytes), joined);
  const {channel, receive, end} = screenChannel(send);

  /** Also for a connection that the core ended: it keeps the pane's number until then. */
  function release() {
    ended = true;
    end();
    screen?.disconnect();
    opened.then(core.close).catch((error) => console.error('The browser’s screen didn’t close:', error));
  }

  function finish(state) {
    if (ended) return;
    release();
    onState(state);
  }

  function hear(state) {
    if (ended) return;
    if (state.kind !== 'open') return finish(state);
    screen = draw(channel, () => finish({kind: 'lost', problem: NOT_DRAWN}));
    onState(state);
  }

  const opened = load().then((loaded) => {
    draw = loaded;
    return core.open(gateway, {onBytes: receive, onState: hear});
  });
  opened.catch((problem) => finish({kind: 'lost', problem}));
  return {screen: () => screen, close: () => ended || release()};
}
