// A pane without a terminal: an empty one, or one whose session is gone.
import {html, useEffect, useRef, Button, Empty, IconButton} from 'devbox/ui';

/** Picking a session or closing the pane. While FOCUSED the first one has the keyboard, not another terminal. */
export function PaneChoices({focused, onChoose, onClose}) {
  const first = useRef(null);
  useEffect(() => {
    if (focused) first.current?.querySelector('button').focus();
  }, [focused]);
  return html`
    <span class="pane-choices" ref=${first}>
      <${Button} size="sm" variant="primary" onClick=${onChoose}>Choose a session<//>
      <${Button} size="sm" onClick=${onClose}>Close pane<//>
    </span>
  `;
}

export function EmptyPane({focused, actions}) {
  return html`
    <section class="terminal-pane" aria-label="Empty pane">
      <header class="terminal-header">
        <b>Empty pane</b>
        <span class="terminal-actions">
          <${IconButton} icon="x" label="Close pane" onClick=${actions.close} />
        </span>
      </header>
      <${Empty}
        big
        title="No session here"
        action=${html`
          <${PaneChoices} focused=${focused} onChoose=${actions.choose} onClose=${actions.close} />
        `}
      />
    </section>
  `;
}
