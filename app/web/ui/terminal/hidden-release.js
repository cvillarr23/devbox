// Lets a page's terminals go while the page is hidden. Every terminal is a zellij client, and zellij
// sizes a session to its smallest client: a background tab or a phone in a pocket would keep the
// session at its size for every other viewer. RELEASE runs once the page has been hidden for GRACE_MS
// (0 on a phone, whose timers may freeze in the background) or at once on pagehide. RESTORE runs when
// the page is shown again, only after a release. Returns {released(), dispose()}.
function releaseWhenHidden({
  release,
  restore,
  graceMs = 30000,
  doc = document,
  win = window,
  setTimer = setTimeout,
  clearTimer = clearTimeout,
}) {
  let timer = null,
    released = false;
  const cancel = () => {
    if (timer !== null) clearTimer(timer);
    timer = null;
  };
  const letGo = () => {
    cancel();
    if (released) return;
    released = true;
    release();
  };
  const onVisibility = () => {
    if (doc.visibilityState === 'hidden') {
      if (graceMs <= 0) letGo();
      else if (!released && timer === null) timer = setTimer(letGo, graceMs);
      return;
    }
    cancel();
    if (!released) return;
    released = false;
    restore();
  };
  // A page restored from the back/forward cache fires pageshow, not visibilitychange.
  const onPageShow = () => {
    if (doc.visibilityState !== 'hidden') onVisibility();
  };
  doc.addEventListener('visibilitychange', onVisibility);
  win.addEventListener('pagehide', letGo);
  win.addEventListener('pageshow', onPageShow);
  if (doc.visibilityState === 'hidden') onVisibility();
  return {
    released: () => released,
    dispose() {
      cancel();
      doc.removeEventListener('visibilitychange', onVisibility);
      win.removeEventListener('pagehide', letGo);
      win.removeEventListener('pageshow', onPageShow);
    },
  };
}

export {releaseWhenHidden};
