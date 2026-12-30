// Intercepts the terminal's copy event before xterm.js serializes its selection, so Zellij's wrapped
// rows stay one line. Watches this page's own terminal and its same-origin terminal frames.
import {selectedText} from './selection-model.js';
import {withTerminal} from './with-terminal.js';

const watched = new WeakSet();

/** Copies TERM's selection through WIN, joining soft wraps when WIN's copy event fires. */
export function attachCopy(term, win = window) {
  if (!term || watched.has(term)) return;
  watched.add(term);
  win.addEventListener(
    'copy',
    (event) => {
      if (!term.hasSelection || !term.hasSelection()) return;
      if (!event.clipboardData) return;
      event.clipboardData.setData('text/plain', selectedText(term));
      event.preventDefault();
      event.stopImmediatePropagation();
    },
    true,
  );
}

function watchFrame(frame) {
  withTerminal(
    () => frame.contentWindow,
    (term, win) => attachCopy(term, win),
  );
}

function watch() {
  document.addEventListener(
    'load',
    (event) => {
      if (event.target instanceof HTMLIFrameElement) watchFrame(event.target);
    },
    true,
  );
  document.querySelectorAll('iframe').forEach(watchFrame);
  if (window.top === window && document.getElementById('terminal-container'))
    withTerminal(
      () => window,
      (term, win) => attachCopy(term, win),
    );
}

if (typeof document !== 'undefined') watch();
