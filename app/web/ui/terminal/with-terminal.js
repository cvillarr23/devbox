// The xterm of a terminal page, which ttyd's page and Driftty both expose as window.term.

/** Calls USE(term, win) with the terminal of the window that WIN_OF returns. It appears a moment after the page
 *  loads, so it is looked for during 10 seconds. A cross-origin window is left alone. */
export function withTerminal(winOf, use, tries = 40) {
  let win = null,
    term = null;
  try {
    win = winOf();
    term = win && win.term;
  } catch {
    return;
  }
  if (term && term.options) use(term, win);
  else if (tries > 0) setTimeout(() => withTerminal(winOf, use, tries - 1), 250);
}
