import {useEffect, useRef} from 'preact/hooks';

// The scheduling behind usePoll, with no DOM, so node can test it: run FN now and every MS
// while enabled and visible, never overlapping runs; stop() clears everything.
// env: {setTimeout, clearTimeout, visible(), onVisibility(cb) -> unsubscribe}.
export function pollScheduler(fn, ms, env) {
  let timer = null,
    running = false,
    stopped = false,
    again = false;
  const tick = async () => {
    timer = null;
    if (stopped || !env.visible()) return;
    running = true;
    try {
      await fn();
    } catch (e) {
      console.error(e);
    }
    running = false;
    if (stopped || !env.visible() || timer) return;
    if (again) {
      again = false;
      tick();
    } else timer = env.setTimeout(tick, ms);
  };
  // Hidden: drop the pending poll. Visible again or back online: poll now, or right after the
  // run in flight finishes, since that one may have started before the tab came back.
  const off = env.onVisibility(() => {
    if (stopped) return;
    env.clearTimeout(timer);
    timer = null;
    if (!env.visible()) return;
    if (running) again = true;
    else tick();
  });
  tick();
  return {
    stop() {
      stopped = true;
      env.clearTimeout(timer);
      timer = null;
      off();
    },
    get pending() {
      return timer !== null;
    },
  };
}

// pollScheduler's environment in the browser: real timers, the page's visibility and the online event.
export const browserEnv = () => ({
  setTimeout: (f, ms) => setTimeout(f, ms),
  clearTimeout: (t) => clearTimeout(t),
  visible: () => document.visibilityState !== 'hidden',
  onVisibility(cb) {
    document.addEventListener('visibilitychange', cb);
    addEventListener('online', cb);
    return () => {
      document.removeEventListener('visibilitychange', cb);
      removeEventListener('online', cb);
    };
  },
});

// Polls fn every ms while `enabled` (a widget passes its open state) and the tab is visible.
// It refreshes at once on becoming visible or reconnecting, and leaves no timer when unmounted.
// Calls never overlap, even across a fold and unfold, so an older answer can't land after a newer one.
export function usePoll(fn, ms, {enabled = true} = {}) {
  const latest = useRef(fn);
  const inflight = useRef(Promise.resolve());
  latest.current = fn;
  useEffect(() => {
    if (!enabled) return undefined;
    const run = () => (inflight.current = inflight.current.catch(() => {}).then(() => latest.current()));
    const s = pollScheduler(run, ms, browserEnv());
    return () => s.stop();
  }, [enabled, ms]);
}
