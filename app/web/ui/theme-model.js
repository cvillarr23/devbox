// Themes and the modes each one supports. boot.js applies the result as the root's data-theme and
// data-mode, and Settings › Appearance offers the choices. A stored choice is a theme and a mode:
// light, dark or system (follow the OS). Only a theme with both modes can follow the OS.

export const THEMES = [
  {id: 'graphite', label: 'Graphite', modes: ['light', 'dark']},
  {id: 'grove', label: 'Grove', modes: ['light', 'dark']},
  {id: 'hc', label: 'High contrast', modes: ['dark']},
];
export const MODES = ['system', 'light', 'dark'];
export const DEFAULT = {theme: 'graphite', mode: 'system'};

// Before modes, one stored value named a theme or a mode of the default theme. A mode stored next to
// it was set after modes shipped (the gateway sends none while appearance.mode is at its default).
const LEGACY = {system: DEFAULT, light: {theme: 'graphite', mode: 'light'}, dark: {theme: 'graphite', mode: 'dark'}};

export const themeOf = (id) => THEMES.find((t) => t.id === id);
export const canFollow = (id) => themeOf(id)?.modes.length === 2;

/** The {theme, mode} a stored pair names, migrating a value from before modes; null when it names no theme. */
export function stored(theme, mode) {
  if (Object.hasOwn(LEGACY, theme)) return MODES.includes(mode) ? {theme: 'graphite', mode} : {...LEGACY[theme]};
  if (!themeOf(theme)) return null;
  return {theme, mode: MODES.includes(mode) ? mode : 'system'};
}

/** The data-theme and data-mode for CHOICE under the OS settings ({dark, moreContrast}).
 *
 * A one-mode theme is always that mode, so its stored mode is kept for when the user leaves it.
 * Graphite following the OS becomes High contrast when the OS asks for more contrast, as the
 * "system" choice did before modes. */
export function resolve(choice, os) {
  if (choice.theme === 'graphite' && choice.mode === 'system' && os.moreContrast) return {theme: 'hc', mode: 'dark'};
  const {modes} = themeOf(choice.theme);
  if (modes.length === 1) return {theme: choice.theme, mode: modes[0]};
  return {theme: choice.theme, mode: choice.mode === 'system' ? (os.dark ? 'dark' : 'light') : choice.mode};
}

export const modesText = (theme) => (theme.modes.length === 2 ? 'light and dark' : theme.modes[0] + ' only');

/** True when the OS contrast setting makes SHOWN a different theme from the LOOK the user picked. */
const overridden = (look, shown) => shown.theme !== look.theme;

/** Why the theme in effect is not the one picked, or which modes the picked one has. */
export function themeHint(look, shown) {
  if (overridden(look, shown)) return `Your system asks for more contrast, so ${themeOf(shown.theme).label} applies instead of ${themeOf(look.theme).label}. Turn off Follow system to use ${themeOf(look.theme).label}.`;
  return `Each theme says which modes it has. ${themeOf(look.theme).label}: ${modesText(themeOf(look.theme))}.`;
}

export function modeHint(look, shown) {
  if (overridden(look, shown)) return `Your system's contrast setting is overriding this choice: ${themeOf(shown.theme).label} has a ${shown.mode} mode only.`;
  if (!canFollow(shown.theme)) return `Fixed: ${themeOf(shown.theme).label} has a ${shown.mode} mode only.`;
  if (look.mode === 'system') return `Follows the system, which is ${shown.mode} now. Turn off Follow system to pick one.`;
  return 'Stays this way whatever the system uses.';
}

export function followHint(look) {
  if (!canFollow(look.theme)) return `${themeOf(look.theme).label} has one mode, so it can't follow the system.`;
  return 'Switch between light and dark when the system does.';
}
