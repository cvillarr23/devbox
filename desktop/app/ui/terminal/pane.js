// One session's terminal with its header, and what to know while it isn't live.
import {html, cx, useEffect, useLayoutEffect, useRef, useState, Badge, Button, IconButton, LevelDot} from 'devbox/ui';
import {problemText} from '../gateways/gateways-model.js';
import {PaneChoices} from '../layout/placeholder.js';
import {messagesLabel} from '../messages/messages-model.js';
import {MessagesView} from '../messages/messages-view.js';
import {PromptStack} from '../prompts/prompt-stack.js';
import {core} from './core.js';
import {isGone, isOver, overlayOf} from './pane-model.js';
import {connectTerminal} from './session-terminal.js';
import {settings} from './settings.js';
import {TerminalSurface, loadFont} from './surface.js';
import {watchTyping} from './typing.js';

/**
 * Draws SESSION into HOST and keeps its size right. ONSCREEN says whether its pane is on screen. Gives
 * {setOnScreen, focus, unmount}. The host has no size while it is hidden, so the terminal opens with the first size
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
  const setOnScreen = (on) => {
    onScreen = on;
    tellShown();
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
  return {setOnScreen, focus: () => surface.focus(), unmount};
}

/** The user works in a card above HOST. A click into a pane that had no focus must not take the keyboard away. */
const usesPrompts = (host) => !!document.activeElement?.closest('.prompt-stack')?.parentElement.contains(host);

/** The terminal's state and whether it is view-only, drawn into the element of HOST. */
function useTerminal(host, {gateway, uid}, onScreen, focused) {
  const [state, setState] = useState({kind: 'connecting', live: false});
  const [viewOnly, setViewOnly] = useState(false);
  const mounted = useRef(null);
  const wanted = useRef({onScreen, focused}); // for a font that loads after the user went on
  useEffect(() => {
    let gone = false;
    Promise.all([loadFont(), settings.load()]).then(() => {
      if (gone) return;
      const handlers = {onState: setState, onViewOnly: setViewOnly};
      mounted.current = mountTerminal(host.current, {gateway, uid}, wanted.current.onScreen, handlers);
      if (wanted.current.focused && !usesPrompts(host.current)) mounted.current.focus();
    });
    return () => {
      gone = true;
      mounted.current?.unmount();
    };
  }, []);
  // Before the size is measured: WebGL's cells are not as wide as the ones a hidden terminal is drawn with.
  useLayoutEffect(() => {
    wanted.current = {onScreen, focused};
    mounted.current?.setOnScreen(onScreen);
  }, [onScreen, focused]);
  // The user picked this pane to type into. Apart from this the focus never moves by itself. A pane without a
  // terminal any more gives the keyboard to its buttons.
  useEffect(() => {
    if (focused && onScreen && !isGone(state) && !usesPrompts(host.current)) mounted.current?.focus();
  }, [focused, onScreen]);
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

/** A header button must not take the focus from the terminal. */
const keepFocus = (event) => event.preventDefault();

/** The header is what a pane is moved by. Pressing it selects no text. */
function grabHeader(event, label, actions) {
  event.preventDefault();
  actions.grab?.(event, label);
}

/** MESSAGES is {open, unread, toggle}. */
function MessagesButton({messages: {open, unread, toggle}}) {
  return html`
    <${IconButton}
      icon=${open ? 'terminal' : 'message'}
      label=${messagesLabel(open, unread)}
      data-messages
      onClick=${toggle}
    />
    ${
      !open &&
      unread > 0 &&
      html`
        <span class="terminal-unread" aria-hidden="true">${unread}</span>
      `
    }
  `;
}

/** ACTIONS is {zoomed, splitRight, splitDown, zoom, close} of the pane the terminal is in. */
function PaneActions({actions, messages, onOpenSettings}) {
  const {zoomed, splitRight, splitDown, zoom, close} = actions;
  return html`
    <span class="terminal-actions" onMouseDown=${keepFocus}>
      ${
        messages &&
        html`
          <${MessagesButton} messages=${messages} />
        `
      }
      <${IconButton} icon="splitRight" label="Split right" data-split onClick=${splitRight} />
      <${IconButton} icon="splitDown" label="Split down" data-split onClick=${splitDown} />
      <${IconButton}
        icon=${zoomed ? 'unzoom' : 'zoom'}
        label=${zoomed ? 'Show all panes' : 'Zoom pane'}
        onClick=${zoom}
      />
      <${IconButton}
        icon="sliders"
        label="Terminal settings"
        onClick=${() => onOpenSettings && onOpenSettings('terminal')}
      />
      <${IconButton} icon="x" label="Close pane" onClick=${close} />
    </span>
  `;
}

export function PaneHeader({session, viewOnly, actions, messages, onOpenSettings}) {
  const title = session.title || session.name;
  return html`
    <header class="terminal-header grabbable" onPointerDown=${(event) => grabHeader(event, title, actions)}>
      ${
        session.needs &&
        html`
          <${LevelDot} level="needs" />
        `
      }
      <b>${title}</b>
      <span>${session.gatewayLabel}</span>
      ${
        viewOnly &&
        html`
          <${Badge} tone="waiting" title="Used elsewhere. Type or click to use it here.">View only<//>
        `
      }
      <${PaneActions} actions=${actions} messages=${messages} onOpenSettings=${onOpenSettings} />
    </header>
  `;
}

export function PaneOverlay({state, session, focused, actions}) {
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
            ${
              isGone(state) &&
              html`
                <${PaneChoices} focused=${focused} onChoose=${actions.choose} onClose=${actions.close} />
              `
            }
          </div>
        `
      }
    </div>
  `;
}

/** Whether SESSION has an agent to write to. One that is gone has no kind, and a scratch shell no agent. */
const hasMessages = (session) => !!session.prompts && session.kind !== 'shell';

/** Whether the messages take the terminal's place, and the header button that changes it. */
function useMessages(session, wanted, onToggle) {
  const [local, setLocal] = useState(false);
  const possible = hasMessages(session);
  const controlled = onToggle !== undefined;
  const open = (controlled ? wanted : local) && possible;
  const toggle = () => (controlled ? onToggle() : setLocal(!open));
  return possible ? {open, unread: session.unread, toggle} : null;
}

/**
 * SESSION is findSession's; a pane whose session is gone has no `prompts`. Give it a key: another session is another terminal.
 * ONSCREEN says whether it is drawn, and FOCUSED whether its pane is the one with the keyboard. One that isn't
 * ONSCREEN stays connected. INLAYOUT says whether a pane holds it; ONOVER is called when it can be taken away.
 */
export function TerminalPane({
  session,
  onScreen,
  focused,
  inLayout,
  actions,
  onOver,
  onOpenSettings,
  messagesOpen,
  onToggleMessages,
}) {
  const host = useRef(null);
  const messages = useMessages(session, messagesOpen, onToggleMessages);
  const reading = !!messages?.open;
  const {state, viewOnly} = useTerminal(host, session, onScreen && !reading, focused);
  const over = isOver(state, inLayout);
  useEffect(() => {
    if (over) onOver();
  }, [over]);
  return html`
    <section
      class=${cx('terminal-pane', session.needs && 'needs')}
      aria-label=${`Terminal of ${session.name}`}
      hidden=${!onScreen}
    >
      <${PaneHeader}
        session=${session}
        viewOnly=${viewOnly}
        actions=${actions}
        messages=${messages}
        onOpenSettings=${onOpenSettings}
      />
      ${
        session.prompts &&
        html`
          <${PromptStack} session=${session} />
        `
      }
      ${
        reading &&
        html`
          <${MessagesView} session=${session} polls=${onScreen} focused=${focused} />
        `
      }
      <div class=${cx('terminal-body', !state.live && 'waiting')} hidden=${reading}>
        <div class="terminal-host" ref=${host}></div>
        <${PaneOverlay}
          state=${state}
          session=${session}
          focused=${focused && onScreen && !reading}
          actions=${actions}
        />
      </div>
    </section>
  `;
}
