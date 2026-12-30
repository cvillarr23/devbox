// TerminalSurface: draws one terminal. The only file that knows xterm.js, so that another renderer can take
// its place.
import {Unicode11Addon} from '/static/vendor/xterm/addon-unicode11.mjs';
import {WebglAddon} from '/static/vendor/xterm/addon-webgl.mjs';
import {Terminal} from '/static/vendor/xterm/xterm.mjs';
import {currentTheme, onThemeChange} from '/static/ui/theme/terminal-theme.js';
import {selectedText} from '/static/ui/terminal/selection-model.js';
import {parseMode, placeGrid} from '/static/ui/terminal/view-only-model.js';
import {clipboardAction, copiedText} from './clipboard-model.js';
import {fitGrid} from './pane-model.js';
import {fontStack} from './settings-model.js';

const RESET = '\x1bc';
const OSC_COPY = 52;
const OSC_MODE = 7075;
const isMac = navigator.platform.startsWith('Mac');

const appFonts = () => getComputedStyle(document.documentElement).getPropertyValue('--font-mono').trim();

/** xterm.js's options for the user's settings. */
const optionsFor = ({fontFamily, fontSize, optionAsMeta}) => ({
  fontFamily: fontStack(fontFamily, appFonts()),
  fontSize,
  macOptionIsMeta: optionAsMeta,
});

/** Waits for the app's font, because xterm.js measures it once. One that fails to load has a fallback. */
export async function loadFont() {
  const load = (weight) => document.fonts.load(`${weight} 13px ${appFonts()}`);
  await Promise.all(['400', '700'].map(load)).catch(() => {});
}

export class TerminalSurface {
  #term;
  #host;
  #clipboard;
  #stopTheme;
  #onCells;
  #webgl = null;
  #shown = true;
  #fixed = null; // the session's {cols, rows} while the terminal is view-only

  /**
   * Draws into HOST. ONINPUT gets what the user types, as text. ONMODE gets the session's {cols, rows} when the
   * terminal becomes view-only, and null when it is normal. ONCELLS is called when the
   * cells got another size by themselves, so fit() must follow. CLIPBOARD is {copy(text), clipboard()}.
   */
  constructor(host, {settings, onInput, onMode, onCells, clipboard}) {
    this.#onCells = onCells;
    this.#host = host;
    this.#clipboard = clipboard;
    this.#term = new Terminal({
      allowProposedApi: true,
      disableStdin: true,
      ...optionsFor(settings),
      macOptionClickForcesSelection: true,
      scrollback: 1000,
      theme: currentTheme(),
    });
    this.#term.loadAddon(new Unicode11Addon());
    this.#term.unicode.activeVersion = '11';
    this.#term.onData(onInput);
    this.#useClipboard();
    this.#watchMode(onMode);
    this.#term.open(host);
    this.#useWebgl();
    this.#stopTheme = onThemeChange(() => {
      this.#term.options.theme = currentTheme();
    });
  }

  #useClipboard() {
    this.#term.parser.registerOscHandler(OSC_COPY, (data) => {
      const text = copiedText(data);
      // A program that the user can't see must not change the clipboard.
      if (text !== null && this.#shown) this.#copy(text);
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

  #watchMode(onMode) {
    this.#term.parser.registerOscHandler(OSC_MODE, (data) => {
      const mode = parseMode(data);
      // After the write that carries it: a resize inside the parser would work on a half-written buffer.
      if (mode !== undefined) setTimeout(() => this.#term.element && onMode(mode));
      return true;
    });
  }

  #copy(text) {
    this.#clipboard.copy(text).catch((error) => console.error('Copying failed:', error));
  }

  #copySelection() {
    if (this.#term.hasSelection()) this.#copy(selectedText(this.#term));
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
      webgl.onContextLoss(() => {
        this.#dropWebgl();
        this.#onCells();
      });
      this.#webgl = webgl;
    } catch (error) {
      console.warn('Drawing the terminal without WebGL:', error);
      webgl.dispose();
    }
  }

  #dropWebgl() {
    this.#webgl?.dispose();
    this.#webgl = null;
  }

  /** Whether the user can see it. A hidden one reads on without WebGL: a browser allows only a few contexts. */
  setShown(on) {
    if (on === this.#shown) return;
    this.#shown = on;
    if (on) this.#useWebgl();
    else this.#dropWebgl();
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

  /** Applies the user's settings. The cells can have another size then, so fit() must follow. */
  setSettings(settings) {
    Object.assign(this.#term.options, optionsFor(settings));
  }

  /** Draws a grid of exactly this {cols, rows}, scaled to fit, or with null one that fit() sizes. */
  setFixedSize(size) {
    this.#fixed = size;
    if (size) {
      this.#term.resize(size.cols, size.rows);
      this.#scale();
    } else {
      Object.assign(this.#term.element.style, {width: '', height: '', transformOrigin: '', transform: ''});
    }
  }

  get isFixed() {
    return this.#fixed !== null;
  }

  #scale() {
    if (!this.#host.clientWidth) return; // hidden: fit() comes again when it is shown
    const screen = this.#term.element.querySelector('.xterm-screen');
    const grid = {width: screen.offsetWidth, height: screen.offsetHeight};
    const {scale, top} = placeGrid({width: this.#host.clientWidth, height: this.#host.clientHeight}, grid);
    Object.assign(this.#term.element.style, {
      width: `${grid.width}px`,
      height: `${grid.height}px`,
      transformOrigin: '0 0',
      transform: `translateY(${top}px) scale(${scale})`,
    });
  }

  /**
   * Fits the grid into the host and gives its size. Gives null while the host isn't laid out, and while the
   * session sets the size.
   */
  fit() {
    if (this.#fixed) {
      this.#scale();
      return null;
    }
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
