// Terminal palette: recolours the xterm in every same-origin terminal iframe (ttyd's page and
// Driftty both expose it as window.term) from the active theme tokens, now and on every theme
// change. Background, foreground and cursor come from --term-bg and --term-fg; the 16 ANSI
// colours come from the sets below. The terminal stays dark in the light theme, so light and
// dark share one set and high contrast has its own.
import {withTerminal} from '../terminal/with-terminal.js';

const NORMAL = {
  black: '#1d2024',
  red: '#ff6b6b',
  green: '#5fd37a',
  yellow: '#e6b450',
  blue: '#6aaeff',
  magenta: '#c49bff',
  cyan: '#4fd6d6',
  white: '#d3d7dc',
  brightBlack: '#8a929b',
  brightRed: '#ff8f8f',
  brightGreen: '#8be59f',
  brightYellow: '#f4cd7c',
  brightBlue: '#92c4ff',
  brightMagenta: '#d9bcff',
  brightCyan: '#82e6e6',
  brightWhite: '#f4f6f8',
};
const HIGH_CONTRAST = {
  black: '#000000',
  red: '#ff7a6b',
  green: '#5cf08b',
  yellow: '#ffd60a',
  blue: '#8cc4ff',
  magenta: '#e0b8ff',
  cyan: '#5eeeee',
  white: '#ffffff',
  brightBlack: '#bdbdbd',
  brightRed: '#ffa398',
  brightGreen: '#9ff7b8',
  brightYellow: '#ffe666',
  brightBlue: '#b5d8ff',
  brightMagenta: '#efd3ff',
  brightCyan: '#a0f5f5',
  brightWhite: '#ffffff',
};

/** The xterm theme for the resolved dashboard theme ('hc' or anything else) and its terminal colours. */
export function terminalTheme(theme, bg, fg) {
  const ansi = theme === 'hc' ? HIGH_CONTRAST : NORMAL;
  return {
    ...ansi,
    background: bg,
    foreground: fg,
    cursor: fg,
    cursorAccent: bg,
    selectionBackground: theme === 'hc' ? '#ffd60a' : '#3b6ea8',
    selectionForeground: theme === 'hc' ? '#000000' : undefined,
  };
}

function luminance(hex) {
  const [r, g, b] = [1, 3, 5]
    .map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio of two #rrggbb colours. */
export function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** The xterm theme for the page as it looks now. */
export function currentTheme() {
  const root = document.documentElement,
    cs = getComputedStyle(root);
  const theme = root.dataset.theme === 'hc' ? 'hc' : 'normal';
  return terminalTheme(theme, cs.getPropertyValue('--term-bg').trim(), cs.getPropertyValue('--term-fg').trim());
}

const paint = (frame) =>
  withTerminal(
    () => frame.contentWindow,
    (term) => {
      term.options.theme = currentTheme();
    },
  );

const paintAll = () => document.querySelectorAll('iframe').forEach((f) => paint(f));

/** Calls REPAINT after every change of the theme, until the function that it returns is called. */
export function onThemeChange(repaint) {
  const observer = new MutationObserver(repaint);
  observer.observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme', 'data-mode']});
  const dark = matchMedia('(prefers-color-scheme: dark)');
  dark.addEventListener('change', repaint);
  return () => {
    observer.disconnect();
    dark.removeEventListener('change', repaint);
  };
}

function watch() {
  onThemeChange(paintAll);
  document.addEventListener(
    'load',
    (e) => {
      if (e.target instanceof HTMLIFrameElement) paint(e.target);
    },
    true,
  );
  paintAll();
}

if (typeof document !== 'undefined') watch();
