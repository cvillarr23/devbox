// One session's terminal with its header, and what to know while it isn't live.
import {html, cx, useEffect, useRef, useState, Badge, Button, IconButton} from 'devbox/ui';
import {problemText} from '../gateways/gateways-model.js';
import {core} from './core.js';
import {overlayOf} from './pane-model.js';
import {connectTerminal} from './session-terminal.js';
import {openSettings} from './settings-dialog.js';
import {settings} from './settings.js';
import {TerminalSurface, loadFont} from './surface.js';
import {watchTyping} from './typing.js';

/**
 * Draws SESSION into HOST and keeps its size right. Gives a function that ends it. The host has no size while
 * it is hidden, so the terminal opens with the first size there is.
 */
function mountTerminal(host, session, {onState, onViewOnly}) {
  let terminal = null;
  const surface = new TerminalSurface(host, {
    settings: settings.get(),
    onInput: (text) => terminal?.type(text),
    onMode: (mode) => {
      surface.setFixedSize(mode);
      onViewOnly(mode !== null);
      terminal.modeReady(surface.fit());
    },
    clipboard: core,
  });
  const fit = () => {
    const size = surface.fit();
    if (!size) return;
    if (terminal) terminal.resize(size);
    else terminal = connectTerminal({core, surface, session, size, onState});
  };
  const observer = new ResizeObserver(fit);
  observer.observe(host);
  const stopSettings = settings.onChange(() => {
    surface.setSettings(settings.get());
    fit();
  });
  const stopTyping = watchTyping(host, session, () => terminal?.isLive());
  const uses = ['pointerdown', 'wheel'];
  const wake = () => surface.isFixed && terminal?.wake();
  for (const type of uses) host.addEventListener(type, wake, {capture: true, passive: true});
  const stopUses = () => uses.forEach((type) => host.removeEventListener(type, wake, {capture: true}));
  // The user opened it to type. After this the focus never moves by itself.
  surface.focus();
  return () => {
    observer.disconnect();
    stopSettings();
    stopTyping();
    stopUses();
    terminal?.close();
    surface.dispose();
  };
}

/** The terminal's state and whether it is view-only, drawn into the element of HOST. */
function useTerminal(host, {gateway, uid}) {
  const [state, setState] = useState({kind: 'connecting', live: false});
  const [viewOnly, setViewOnly] = useState(false);
  useEffect(() => {
    let unmount = null;
    let gone = false;
    Promise.all([loadFont(), settings.load()]).then(() => {
      if (!gone) unmount = mountTerminal(host.current, {gateway, uid}, {onState: setState, onViewOnly: setViewOnly});
    });
    return () => {
      gone = true;
      unmount?.();
    };
  }, []);
  return {state, viewOnly};
}

function Reconnect({session}) {
  const [{busy, failed}, setCall] = useState({busy: false, failed: null});
  const reconnect = async () => {
    setCall({busy: true, failed: null});
    // Once it worked, the session's own state takes this button away.
    const failed = await core.reconnect(session).then(() => null, problemText);
    setCall({busy: false, failed});
  };
  return html`
    ${
      failed &&
      html`
        <span role="alert">It did not reconnect. ${failed}</span>
      `
    }
    <${Button} size="sm" variant="primary" loading=${busy} onClick=${reconnect}>Reconnect<//>
  `;
}

/** A click leaves the focus in the terminal, so that typing goes on there once the dialog closes. */
const keepFocus = (event) => event.preventDefault();

export function PaneHeader({session, viewOnly}) {
  return html`
    <header class="terminal-header">
      <b>${session.title || session.name}</b>
      <span>${session.gatewayLabel}</span>
      ${
        viewOnly &&
        html`
          <${Badge} tone="waiting" title="Used elsewhere. Type or click to use it here.">View only<//>
        `
      }
      <${IconButton} icon="sliders" label="Terminal settings" onMouseDown=${keepFocus} onClick=${openSettings} />
    </header>
  `;
}

export function PaneOverlay({state, session}) {
  const overlay = overlayOf(state, session.gatewayLabel);
  return html`
    <div class="terminal-overlay" role="status">
      ${
        overlay &&
        html`
          <div class="terminal-note">
            <span>${overlay.text}</span>
            ${
              overlay.canReconnect &&
              html`
                <${Reconnect} session=${session} />
              `
            }
          </div>
        `
      }
    </div>
  `;
}

/** SESSION is {gateway, gatewayLabel, uid, name, title}. Give it a key: another session is another pane. */
export function TerminalPane({session}) {
  const host = useRef(null);
  const {state, viewOnly} = useTerminal(host, session);
  return html`
    <section class="terminal-pane" aria-label=${`Terminal of ${session.name}`}>
      <${PaneHeader} session=${session} viewOnly=${viewOnly} />
      <div class=${cx('terminal-body', !state.live && 'waiting')}>
        <div class="terminal-host" ref=${host}></div>
        <${PaneOverlay} state=${state} session=${session} />
      </div>
    </section>
  `;
}
