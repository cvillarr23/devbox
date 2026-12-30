// One session's terminal with its header, and what to know while it isn't live.
import {html, cx, useEffect, useLayoutEffect, useRef, useState, Badge, Button, IconButton} from 'devbox/ui';
import {problemText} from '../gateways/gateways-model.js';
import {core} from './core.js';
import {isOver, overlayOf} from './pane-model.js';
import {connectTerminal} from './session-terminal.js';
import {settings} from './settings.js';
import {TerminalSurface, loadFont} from './surface.js';
import {watchTyping} from './typing.js';

/**
 * Draws SESSION into HOST and keeps its size right. ONSCREEN says whether its pane is the one on screen. Gives
 * {setOnScreen, unmount}. The host has no size while it is hidden, so the terminal opens with the first size
 * there is.
 */
function mountTerminal(host, session, onScreen, {onState, onViewOnly}) {
  let terminal = null;
  const surface = new TerminalSurface(host, {
    settings: settings.get(),
    onInput: (text) => terminal?.type(text),
    onMode: (mode) => {
      surface.setFixedSize(mode);
      onViewOnly(mode !== null);
      terminal.modeReady(surface.fit());
    },
    onCells: () => fit(),
    clipboard: core,
  });
  const connect = (size) => {
    terminal = connectTerminal({core, surface, session, size, onState});
    tellShown();
  };
  const fit = () => {
    const size = surface.fit();
    if (!size) return;
    if (terminal) terminal.resize(size);
    else connect(size);
  };
  const tellShown = () => {
    const shown = onScreen && document.visibilityState === 'visible';
    surface.setShown(shown);
    terminal?.setShown(shown);
  };
  /** The user opened it to type. Apart from this the focus never moves by itself. */
  const setOnScreen = (on) => {
    onScreen = on;
    tellShown();
    if (on) surface.focus();
  };
  document.addEventListener('visibilitychange', tellShown);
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
  setOnScreen(onScreen);
  const unmount = () => {
    document.removeEventListener('visibilitychange', tellShown);
    observer.disconnect();
    stopSettings();
    stopTyping();
    stopUses();
    terminal?.close();
    surface.dispose();
  };
  return {setOnScreen, unmount};
}

/** The terminal's state and whether it is view-only, drawn into the element of HOST. */
function useTerminal(host, {gateway, uid}, onScreen) {
  const [state, setState] = useState({kind: 'connecting', live: false});
  const [viewOnly, setViewOnly] = useState(false);
  const mounted = useRef(null);
  const wanted = useRef(onScreen); // for a font that loads after the user went on
  useEffect(() => {
    let gone = false;
    Promise.all([loadFont(), settings.load()]).then(() => {
      if (gone) return;
      const handlers = {onState: setState, onViewOnly: setViewOnly};
      mounted.current = mountTerminal(host.current, {gateway, uid}, wanted.current, handlers);
    });
    return () => {
      gone = true;
      mounted.current?.unmount();
    };
  }, []);
  // Before the size is measured: WebGL's cells are not as wide as the ones a hidden terminal is drawn with.
  useLayoutEffect(() => {
    wanted.current = onScreen;
    mounted.current?.setOnScreen(onScreen);
  }, [onScreen]);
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

export function PaneHeader({session, viewOnly, onOpenSettings}) {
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
      <${IconButton}
        icon="sliders"
        label="Terminal settings"
        onClick=${() => onOpenSettings && onOpenSettings('terminal')}
      />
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

/**
 * SESSION is {gateway, gatewayLabel, uid, name, title}. Give it a key: another session is another pane.
 * ISCURRENT says whether it is the session the user opened, which stays current while Settings hides it;
 * ONSCREEN says whether it is drawn. One that isn't ONSCREEN stays connected. ONOVER is called when it
 * can be taken away.
 */
export function TerminalPane({session, onScreen, isCurrent, onOver, onOpenSettings}) {
  const host = useRef(null);
  const {state, viewOnly} = useTerminal(host, session, onScreen);
  const over = isOver(state, isCurrent);
  useEffect(() => {
    if (over) onOver();
  }, [over]);
  return html`
    <section class="terminal-pane" aria-label=${`Terminal of ${session.name}`} hidden=${!onScreen}>
      <${PaneHeader} session=${session} viewOnly=${viewOnly} onOpenSettings=${onOpenSettings} />
      <div class=${cx('terminal-body', !state.live && 'waiting')}>
        <div class="terminal-host" ref=${host}></div>
        <${PaneOverlay} state=${state} session=${session} />
      </div>
    </section>
  `;
}
