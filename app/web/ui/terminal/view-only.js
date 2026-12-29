// Draws the terminals that the gateway made view-only: this page's own (a terminal opened as a tab) or those in
// its same-origin frames. An idle viewer stops setting the session's size, so it draws the session at the size
// the others give it, scaled to fit, with a "View only" label. A tap or a scroll asks the gateway for the normal
// client; a key does so by itself, because the gateway sees it.
import {READY, WAKE, parseMode, placeGrid} from './view-only-model.js';
import {withTerminal} from './with-terminal.js';

const SEQUENCE = 7075;
const LABEL_TOKENS = ['--waiting', '--waiting-soft', '--fs-xs', '--font-sans'];
const watched = new WeakSet(); // terminals that have their handlers

export function watchTerminal(term, win) {
  if (watched.has(term)) return;
  watched.add(term);
  const doc = win.document;
  let size = null,
    label = null,
    asked = false;

  function setMode(next) {
    asked = false;
    const was = size;
    size = next;
    if (size) draw();
    else if (was) restore();
  }

  function draw() {
    if (term.cols !== size.cols || term.rows !== size.rows) term.resize(size.cols, size.rows);
    label = label || addLabel(doc);
    place();
  }

  function place() {
    const el = term.element,
      screen = el && el.querySelector('.xterm-screen');
    if (!size || !screen) return;
    const box = el.parentElement,
      grid = {width: screen.offsetWidth, height: screen.offsetHeight};
    const {scale, top} = placeGrid({width: box.clientWidth, height: box.clientHeight}, grid);
    box.style.overflow = 'hidden';
    Object.assign(el.style, {
      width: grid.width + 'px',
      height: grid.height + 'px',
      transformOrigin: '0 0',
      transform: `translateY(${top}px) scale(${scale})`,
    });
  }

  function restore() {
    label.remove();
    label = null;
    term.element.parentElement.style.overflow = '';
    Object.assign(term.element.style, {width: '', height: '', transformOrigin: '', transform: ''});
    term.fit();
  }

  function wake() {
    if (!size || asked) return;
    asked = true;
    term.input(WAKE, false);
  }

  term.parser.registerOscHandler(SEQUENCE, (data) => {
    const next = parseMode(data);
    // After the write that carries it: a resize inside the parser would work on a half-written buffer.
    if (next !== undefined)
      win.setTimeout(() => {
        setMode(next);
        term.input(READY, false);
      });
    return true;
  });
  // The terminal page fits the grid to its window by itself; while view-only the session's size counts.
  term.onResize(() => {
    if (size)
      win.setTimeout(() => {
        if (size) draw();
      });
  });
  const observer = new win.ResizeObserver(place);
  observer.observe(term.element.parentElement);
  observer.observe(term.element.querySelector('.xterm-screen'));
  for (const type of ['pointerdown', 'wheel']) doc.addEventListener(type, wake, {capture: true, passive: true});
}

// In a shadow root, so that the dashboard's badge style can't change the terminal page. The tokens are copied
// from this module's page, because a framed terminal page has none.
function addLabel(doc) {
  const host = doc.createElement('div'),
    tokens = getComputedStyle(document.documentElement);
  for (const name of LABEL_TOKENS) host.style.setProperty(name, tokens.getPropertyValue(name));
  Object.assign(host.style, {position: 'fixed', top: '8px', right: '16px', zIndex: '10', pointerEvents: 'none'});
  const style = doc.createElement('link'),
    badge = doc.createElement('span');
  style.rel = 'stylesheet';
  style.href = new URL('../theme/base.css', import.meta.url).href;
  badge.className = 'dx-badge waiting';
  badge.setAttribute('role', 'status');
  badge.textContent = 'View only';
  host.attachShadow({mode: 'open'}).append(style, badge);
  doc.body.append(host);
  return host;
}

function watchFrame(frame) {
  withTerminal(() => frame.contentWindow, watchTerminal);
}

function watch() {
  document.addEventListener(
    'load',
    (e) => {
      if (e.target instanceof HTMLIFrameElement) watchFrame(e.target);
    },
    true,
  );
  document.querySelectorAll('iframe').forEach(watchFrame);
  if (window.top === window && document.getElementById('terminal-container')) withTerminal(() => window, watchTerminal);
}

if (typeof document !== 'undefined') watch();
