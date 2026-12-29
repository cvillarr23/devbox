// The terminal's settings, without the page. The core keeps them (desktop/app/src/settings.rs).
export const DEFAULTS = {fontFamily: '', fontSize: 13, optionAsMeta: false};
export const FONT_SIZES = {min: 6, max: 40};

/** The font size that TEXT asks for, or null while it isn't one. */
export function parseFontSize(text) {
  const size = Number(text);
  return Number.isInteger(size) && size >= FONT_SIZES.min && size <= FONT_SIZES.max ? size : null;
}

const quote = (name) => `"${name.trim().replace(/["\\]/g, '')}"`;

/** CSS for the fonts that the user typed, separated by commas, with FALLBACK for what they don't have. */
export function fontStack(typed, fallback) {
  const names = typed.split(',').filter((name) => name.trim());
  return [...names.map(quote), fallback].join(', ');
}
