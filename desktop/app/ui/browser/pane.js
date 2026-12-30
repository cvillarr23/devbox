// The Browser pane: the gateway's own Chrome, where agents open pages for the user.
import {html, useEffect, useRef, useState, Button} from 'devbox/ui';
import {grabHeader, PaneButtons} from '../layout/pane-buttons.js';
import {noteOf} from './browser-model.js';
import {useScreen} from './use-screen.js';

const isLive = (state) => state.kind === 'open';

/** The user picked this pane. Without a screen the keyboard goes to its button, not to another pane's terminal. */
function takeKeyboard(section, screen) {
  if (isLive(screen.state)) screen.focus();
  else (section.querySelector('.terminal-note button') ?? section).focus();
}

/** Whether the keyboard is here or nowhere, so that a change of the screen takes it from nobody. */
function hasKeyboard(section) {
  const {activeElement} = document;
  return !activeElement || activeElement === document.body || section.contains(activeElement);
}

function useKeyboard(section, screen, focused) {
  useEffect(() => {
    if (focused) takeKeyboard(section.current, screen);
  }, [focused]);
  useEffect(() => {
    if (focused && hasKeyboard(section.current)) takeKeyboard(section.current, screen);
  }, [screen.state.kind]);
}

function Header({gateway, opened, screen, failed, onStop, actions}) {
  return html`
    <header class="terminal-header grabbable" onPointerDown=${(event) => grabHeader(event, 'Browser', actions)}>
      <b>Browser</b>
      <span>${gateway.label}</span>
      <span role="status">${opened ? `${opened.name} opened a page` : ''}</span>
      ${
        failed &&
        html`
          <span class="browser-failed" role="alert" title=${failed}>It did not stop. ${failed}</span>
        `
      }
      <${PaneButtons} actions=${actions}>
        ${
          isLive(screen.state) &&
          html`
            <${Button} size="sm" variant="ghost" title="Stop the browser for everyone" onClick=${onStop}>Stop<//>
          `
        }
      <//>
    </header>
  `;
}

const LABELS = {start: 'Start the browser', reconnect: 'Reconnect'};

function Note({note, screen}) {
  return html`
    <div class="terminal-overlay" role="status">
      ${
        note &&
        html`
          <div class="terminal-note">
            <span>${note.text}</span>
            ${
              note.action &&
              html`
                <${Button} size="sm" variant="primary" onClick=${screen[note.action]}>${LABELS[note.action]}<//>
              `
            }
          </div>
        `
      }
    </div>
  `;
}

/**
 * GATEWAY is {id, label, stale}, and OPENED the last page that an agent opened there, or null. The pane stays
 * connected while it isn't ONSCREEN. FOCUSED says whether it is the pane with the keyboard.
 */
export function BrowserPane({gateway, opened, onScreen, focused, actions}) {
  const section = useRef(null);
  const host = useRef(null);
  const [failed, setFailed] = useState('');
  const screen = useScreen(host, gateway, {opened, onScreen});
  useKeyboard(section, screen, focused && onScreen);
  const stop = () => {
    setFailed('');
    screen.stop(setFailed);
  };
  return html`
    <section
      class="terminal-pane browser-pane"
      aria-label=${`Browser of ${gateway.label}`}
      tabindex="-1"
      hidden=${!onScreen}
      ref=${section}
    >
      <${Header}
        gateway=${gateway}
        opened=${opened}
        screen=${screen}
        failed=${failed}
        onStop=${stop}
        actions=${actions}
      />
      <div class="browser-body">
        <div class="browser-host" ref=${host}></div>
        <${Note} note=${noteOf(screen.state, gateway.label)} screen=${screen} />
      </div>
    </section>
  `;
}
