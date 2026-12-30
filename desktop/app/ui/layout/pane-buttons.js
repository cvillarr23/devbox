// What the header of every pane has: the buttons for the pane, and the header itself to move it by.
import {html, IconButton} from 'devbox/ui';

/** A header button must not take the focus from what is in the pane. */
const keepFocus = (event) => event.preventDefault();

/** The header is what a pane is moved by. Pressing it selects no text. */
export function grabHeader(event, label, actions) {
  event.preventDefault();
  actions.grab?.(event, label);
}

/** ACTIONS is {zoomed, splitRight, splitDown, zoom, close}. CHILDREN come first, and MORE before Close. */
export function PaneButtons({actions, more, children}) {
  const {zoomed, splitRight, splitDown, zoom, close} = actions;
  return html`
    <span class="terminal-actions" onMouseDown=${keepFocus}>
      ${children}
      <${IconButton} icon="splitRight" label="Split right" data-split onClick=${splitRight} />
      <${IconButton} icon="splitDown" label="Split down" data-split onClick=${splitDown} />
      <${IconButton}
        icon=${zoomed ? 'unzoom' : 'zoom'}
        label=${zoomed ? 'Show all panes' : 'Zoom pane'}
        onClick=${zoom}
      />
      ${more}
      <${IconButton} icon="x" label="Close pane" onClick=${close} />
    </span>
  `;
}
