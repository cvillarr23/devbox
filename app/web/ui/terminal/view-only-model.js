// How a view-only terminal is drawn: it has the session's size, whatever size its own page is.
export const WAKE = '\x1b]7075;wake\x07';    // the user tapped or scrolled
export const READY = '\x1b]7075;ready\x07';  // the page took the size of the mode; the gateway draws the screen then
const MIN_SCALE = 0.5;  // smaller text can't be read

/** The mode in the gateway's private sequence: {cols, rows} while view-only, null while live, undefined if unknown. */
export function parseMode(data) {
  if (data === 'live') return null;
  const m = /^view-only;(\d{1,4});(\d{1,4})$/.exec(data);
  return m && +m[1] && +m[2] ? {cols: +m[1], rows: +m[2]} : undefined;
}

/** {scale, top} that fits a GRID of pixels in a BOX, both {width, height}. It is never enlarged. One that doesn't
 *  fit at half size keeps its bottom left corner in view, where the prompt is. */
export function placeGrid(box, grid) {
  if (!(box.width > 0 && box.height > 0 && grid.width > 0 && grid.height > 0)) return {scale: 1, top: 0};
  const scale = Math.max(MIN_SCALE, Math.min(1, box.width / grid.width, box.height / grid.height));
  return {scale, top: Math.min(0, box.height - grid.height * scale)};
}
