// Sets the root's data-theme and data-density before components render. Theme: the stored
// choice (light, dark, hc, grove), else the OS — tokens.css follows prefers-color-scheme by itself and
// this adds hc for prefers-contrast: more. With no stored choice the gateway default applies. Density: the stored choice, else compact for a fine
// pointer wider than 700px and comfortable otherwise. Settings › Appearance calls the setters.
const root = document.documentElement;
const THEMES = ['light', 'dark', 'hc', 'grove'];
const DENSITIES = ['compact', 'comfortable'];
const contrast = matchMedia('(prefers-contrast: more)');
const desk = matchMedia('(pointer: fine) and (min-width: 700.02px)');

function load(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function save(key, value) {
  try { if (value) localStorage.setItem(key, value); else localStorage.removeItem(key); } catch {}
}

// The browser's own choice, kept as 'system' or 'auto' too so it keeps winning over a gateway
// default; with none stored, the gateway default the server put in the page (window.devboxAppearance).
function choice(key, allowed, own) {
  const stored = load(key);
  if (allowed.includes(stored) || stored === own) return stored;
  const gateway = (window.devboxAppearance || {})[key === 'devbox.theme' ? 'theme' : 'density'];
  return allowed.includes(gateway) ? gateway : own;
}

function applyTheme() {
  const t = choice('devbox.theme', THEMES, 'system');
  const theme = THEMES.includes(t) ? t : contrast.matches ? 'hc' : null;
  if (theme) root.dataset.theme = theme; else delete root.dataset.theme;
}

function applyDensity() {
  const d = choice('devbox.density', DENSITIES, 'auto');
  root.dataset.density = DENSITIES.includes(d) ? d : desk.matches ? 'compact' : 'comfortable';
}

export function setTheme(t) { save('devbox.theme', THEMES.includes(t) ? t : 'system'); applyTheme(); }
export function setDensity(d) { save('devbox.density', DENSITIES.includes(d) ? d : 'auto'); applyDensity(); }
export const theme = () => choice('devbox.theme', THEMES, 'system');
export const density = () => choice('devbox.density', DENSITIES, 'auto');

applyTheme();
applyDensity();
contrast.addEventListener('change', applyTheme);
desk.addEventListener('change', applyDensity);
// A choice saved in another tab (Settings) reaches this one as a storage event.
addEventListener('storage', (e) => {
  if (e.key === 'devbox.theme' || e.key === null) applyTheme();
  if (e.key === 'devbox.density' || e.key === null) applyDensity();
});
