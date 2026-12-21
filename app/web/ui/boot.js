// Sets the root's data-theme and data-density before components render. Theme: the stored
// choice (light, dark, hc), else the OS — tokens.css follows prefers-color-scheme by itself and
// this adds hc for prefers-contrast: more. Density: the stored choice, else compact for a fine
// pointer wider than 700px and comfortable otherwise. Settings › Appearance calls the setters.
const root = document.documentElement;
const THEMES = ['light', 'dark', 'hc'];
const DENSITIES = ['compact', 'comfortable'];
const contrast = matchMedia('(prefers-contrast: more)');
const desk = matchMedia('(pointer: fine) and (min-width: 701px)');

function load(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function save(key, value) {
  try { if (value) localStorage.setItem(key, value); else localStorage.removeItem(key); } catch {}
}

function applyTheme() {
  const t = load('devbox.theme');
  const theme = THEMES.includes(t) ? t : contrast.matches ? 'hc' : null;
  if (theme) root.dataset.theme = theme; else delete root.dataset.theme;
}

function applyDensity() {
  const d = load('devbox.density');
  root.dataset.density = DENSITIES.includes(d) ? d : desk.matches ? 'compact' : 'comfortable';
}

// 'system' (or null) clears the choice.
export function setTheme(t) { save('devbox.theme', THEMES.includes(t) ? t : null); applyTheme(); }
export function setDensity(d) { save('devbox.density', DENSITIES.includes(d) ? d : null); applyDensity(); }
export const theme = () => load('devbox.theme') || 'system';
export const density = () => load('devbox.density') || 'auto';

applyTheme();
applyDensity();
contrast.addEventListener('change', applyTheme);
desk.addEventListener('change', applyDensity);
