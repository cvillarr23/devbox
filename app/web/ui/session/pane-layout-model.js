// The session page's panes: rail | terminal | widgets. Which layout a window width gets, how wide
// each pane is in effect, and the clamps a drag or a key applies. Pure, so the page, the catalog and
// the tests share one rule. Sizes are per browser (localStorage, through the page's prefs).

// wide: rail, terminal and widgets side by side. dots: the rail folds to status dots. drawer: the
// widgets become a drawer over the terminal. phone: one pane at a time with bottom tabs.
export const LAYOUTS = ['wide', 'dots', 'drawer', 'phone'];
export const WIDE_MIN = 1440;
export const DOTS_MIN = 1100;
export const PHONE_MAX = 700;

export const RAIL = {min: 220, max: 480, def: 290};
export const SIDE = {min: 280, max: 720, def: 340};
export const DOTS_W = 56; // the folded rail's column; panes.css's .dx-panes uses the same width
export const TERM_MIN = 480; // the terminal never gets less while a pane can still give way
const STEP = 16;

export function layoutOf(width) {
  if (width <= PHONE_MAX) return 'phone';
  if (width < DOTS_MIN) return 'drawer';
  if (width < WIDE_MIN) return 'dots';
  return 'wide';
}

// What this browser stored. devbox.width and devbox.collapsed are the widget sidebar's keys from
// before the rail could resize, so a stored width carries over. Anything unreadable is the default.
export function readPrefs(prefs) {
  const num = (k, b) => {
    const v = prefs.get(k, b.def);
    return Number.isFinite(v) ? clamp(v, b.min, b.max) : b.def;
  };
  return {
    rail: num('railWidth', RAIL),
    side: num('width', SIDE),
    railFolded: prefs.get('railFolded', false) === true,
    sideFolded: prefs.get('collapsed', false) === true,
  };
}

// Whether the rail shows as dots: always below wide, and at wide once the user folded it.
export const railDots = (layout, railFolded) =>
  layout === 'dots' || layout === 'drawer' || (layout === 'wide' && railFolded);

// The widths in effect, in px: {rail, side}. rail is 0 with no rail (a worker's page, and the phone,
// whose rail is an overlay) and DOTS_W as dots. side is 0 where the widgets are a drawer, the phone's
// Widgets tab or folded to their strip. Stored widths give way, rail first, until the terminal has
// TERM_MIN; they are never written back, so widening the window brings them back.
export function paneWidths({viewport, layout, rail, side, railFolded, sideFolded, hasRail}) {
  let r = !hasRail || layout === 'phone' ? 0 : railDots(layout, railFolded) ? DOTS_W : rail;
  let s = layout === 'drawer' || layout === 'phone' || sideFolded ? 0 : side;
  let over = r + s + TERM_MIN - viewport;
  if (over > 0 && r > DOTS_W) {
    const give = Math.min(over, r - RAIL.min);
    r -= give;
    over -= give;
  }
  if (over > 0 && s > 0) s -= Math.min(over, s - SIDE.min);
  return {rail: r, side: s};
}

// The width a drag gives KIND ('rail' from the left edge, 'side' from the right) with the pointer at
// X, leaving the terminal TERM_MIN beside OTHER (the other pane's width in effect).
export function dragWidth(kind, x, viewport, other) {
  const b = kind === 'rail' ? RAIL : SIDE;
  const want = kind === 'rail' ? x : viewport - x;
  return clamp(Math.round(want), b.min, Math.max(b.min, Math.min(b.max, viewport - other - TERM_MIN)));
}

// The width a key on KIND's splitter gives, or null for a key it doesn't handle. The rail's splitter
// is on its right edge and the sidebar's on its left, so → widens the rail and narrows the sidebar.
export function keyStep(kind, width, key) {
  const b = kind === 'rail' ? RAIL : SIDE;
  const grow = kind === 'rail' ? 'ArrowRight' : 'ArrowLeft';
  const shrink = kind === 'rail' ? 'ArrowLeft' : 'ArrowRight';
  if (key === grow) return clamp(width + STEP, b.min, b.max);
  if (key === shrink) return clamp(width - STEP, b.min, b.max);
  if (key === 'Home') return b.min;
  if (key === 'End') return b.max;
  return null;
}

const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
