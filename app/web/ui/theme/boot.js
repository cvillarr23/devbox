// Sets the root's data-theme, data-mode and data-density before components render. Theme and mode:
// the stored pair (theme-model.js resolves it against the OS, and migrates a theme stored before modes),
// else the gateway default. Density: the stored choice, else compact for a fine pointer wider than 700px
// and comfortable otherwise. Settings › Appearance calls the setters.
import {DEFAULT, MODES, stored, resolve} from './theme-model.js';

const root = document.documentElement;
const DENSITIES = ['compact', 'comfortable'];
const dark = matchMedia('(prefers-color-scheme: dark)');
const contrast = matchMedia('(prefers-contrast: more)');
const desk = matchMedia('(pointer: fine) and (min-width: 700.02px)');

function load(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function save(key, value) {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
  } catch {}
}

const gateway = () => window.devboxAppearance || {};

/** This browser's theme and mode, else the gateway default the server put in the page (window.devboxAppearance). */
export function appearance() {
  return stored(load('devbox.theme'), load('devbox.mode')) || stored(gateway().theme, gateway().mode) || {...DEFAULT};
}

/** The data-theme and data-mode in effect now. */
export const resolved = () => resolve(appearance(), {dark: dark.matches, moreContrast: contrast.matches});

// The browser's own density, kept as 'auto' too so it keeps winning over a gateway default.
function densityChoice() {
  const own = load('devbox.density');
  if (DENSITIES.includes(own) || own === 'auto') return own;
  return DENSITIES.includes(gateway().density) ? gateway().density : 'auto';
}

function applyTheme() {
  const {theme, mode} = resolved();
  root.dataset.theme = theme;
  root.dataset.mode = mode;
}

function applyDensity() {
  const d = densityChoice();
  root.dataset.density = DENSITIES.includes(d) ? d : desk.matches ? 'compact' : 'comfortable';
}

/** Stores the theme and mode together, so a browser's choice never mixes with the gateway default. */
export function setAppearance({theme, mode}) {
  const choice = stored(theme, MODES.includes(mode) ? mode : 'system') || DEFAULT;
  save('devbox.theme', choice.theme);
  save('devbox.mode', choice.mode);
  applyTheme();
}
export function setDensity(d) {
  save('devbox.density', DENSITIES.includes(d) ? d : 'auto');
  applyDensity();
}
export const density = densityChoice;

applyTheme();
applyDensity();
dark.addEventListener('change', applyTheme);
contrast.addEventListener('change', applyTheme);
desk.addEventListener('change', applyDensity);
// A choice saved in another tab (Settings) reaches this one as a storage event.
addEventListener('storage', (e) => {
  if (e.key === 'devbox.theme' || e.key === 'devbox.mode' || e.key === null) applyTheme();
  if (e.key === 'devbox.density' || e.key === null) applyDensity();
});
