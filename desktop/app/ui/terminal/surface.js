// TerminalSurface: draws one terminal. The only file that knows xterm.js, so that another renderer can take
// its place.
import {Unicode11Addon} from '/static/vendor/xterm/addon-unicode11.mjs';
import {WebglAddon} from '/static/vendor/xterm/addon-webgl.mjs';
import {Terminal} from '/static/vendor/xterm/xterm.mjs';
import {currentTheme, onThemeChange} from '/static/ui/theme/terminal-theme.js';
import {clipboardAction, copiedText} from './clipboard-model.js';
import {fitGrid} from './pane-model.js';

const FONT_SIZE = 13;
const RESET = '\x1bc';
const OSC_COPY = 52;
const isMac = navigator.platform.startsWith('Mac');

const fontFamily = () => getComputedStyle(document.documentElement).getPropertyValue('--font-mono').trim();

/** Waits for the font, because xterm.js measures it once. A font that fails to load has a fallback. */
export async function loadFont() {
  const load = (weight) => document.fonts.load(`${weight} ${FONT_SIZE}px ${fontFamily()}`);
  await Promise.all(['400', '700'].map(load)).catch(() => {});
}

export class TerminalSurface {
  #term;
  #host;
  #clipboard;
  #stopTheme;

  /** Draws into HOST. ONINPUT gets what the user types, as text. CLIPBOARD is {copy(text), clipboard()}. */
  constructor(host, {onInput, clipboard}) {
    this.#host = host;
    this.#clipboard = clipboard;
    this.#term = new Terminal({
      allowProposedApi: true,
      disableStdin: true,
      fontFamily: fontFamily(),
      fontSize: FONT_SIZE,
      macOptionClickForcesSelection: true,
      scrollback: 1000,
      theme: currentTheme(),
    });
    this.#term.loadAddon(new Unicode11Addon());
    this.#term.unicode.activeVersion = '11';
    this.#term.onData(onInput);
    this.#useClipboard();
    this.#term.open(host);
    this.#useWebgl();
    this.#stopTheme = onThemeChange(() => {
      this.#term.options.theme = currentTheme();
    });
  }

  #useClipboard() {
    this.#term.parser.registerOscHandler(OSC_COPY, (data) => {
      const text = copiedText(data);
      // A program must not change the clipboard while the user is in another app.
      if (text !== null && document.visibilityState === 'visible') this.#copy(text);
      return true;
    });
    this.#term.attachCustomKeyEventHandler((event) => {
      const action = clipboardAction(event, isMac);
      if (!action) return true;
      event.preventDefault(); // or the web view would paste as well
      if (action === 'copy') this.#copySelection();
      else this.#paste();
      return false;
    });
  }

  #copy(text) {
    this.#clipboard.copy(text).catch((error) => console.error('Copying failed:', error));
  }

  #copySelection() {
    if (this.#term.hasSelection()) this.#copy(this.#term.getSelection());
  }

  async #paste() {
    const text = await this.#clipboard.clipboard().catch(() => ''); // empty, or a picture
    if (text) this.#term.paste(text);
  }

  /** Without WebGL, or once the system takes its context away, xterm.js draws with DOM elements. */
  #useWebgl() {
    const webgl = new WebglAddon();
    try {
      this.#term.loadAddon(webgl);
      webgl.onContextLoss(() => webgl.dispose());
    } catch (error) {
      console.warn('Drawing the terminal without WebGL:', error);
      webgl.dispose();
    }
  }

  /** Draws BYTES, then calls DRAWN if there is one. */
  write(bytes, drawn) {
    this.#term.write(bytes, drawn);
  }

  /** Clears everything for a new connection, in turn with the writes. */
  startAgain() {
    this.#term.write(RESET);
  }

  /** While typing is off, keys are dropped. */
  setTyping(on) {
    this.#term.options.disableStdin = !on;
  }

  /** Fits the grid into the host and gives its size, or null while the host isn't laid out. */
  fit() {
    const screen = this.#term.element.querySelector('.xterm-screen').getBoundingClientRect();
    const cell = {width: screen.width / this.#term.cols, height: screen.height / this.#term.rows};
    const size = fitGrid({width: this.#host.clientWidth, height: this.#host.clientHeight}, cell);
    if (size) this.#term.resize(size.columns, size.rows);
    return size;
  }

  focus() {
    this.#term.focus();
  }

  dispose() {
    this.#stopTheme();
    this.#term.dispose();
  }
}
