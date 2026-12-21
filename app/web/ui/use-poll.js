import {useEffect, useRef} from 'preact/hooks';

// The scheduling behind usePoll, with no DOM, so node can test it: run FN now and every MS
// while enabled and visible, never overlapping runs; stop() clears everything.
// env: {setTimeout, clearTimeout, visible(), onVisibility(cb) -> unsubscribe}.
export function pollScheduler(fn, ms, env) {
  let timer = null, running = false, stopped = false;
  const tick = async () => {
    timer = null;
    if (stopped || !env.visible()) return;
    running = true;
    try { await fn(); } catch (e) { console.error(e); }
    running = false;
    if (!stopped && env.visible() && !timer) timer = env.setTimeout(tick, ms);
  };
  const off = env.onVisibility(() => {
    if (stopped) return;
    if (!env.visible()) { env.clearTimeout(timer); timer = null; } else if (!timer && !running) tick();
  });
  tick();
  return {
    stop() { stopped = true; env.clearTimeout(timer); timer = null; off(); },
    get pending() { return timer !== null; },
  };
}

const browserEnv = () => ({
  setTimeout: (f, ms) => setTimeout(f, ms),
  clearTimeout: (t) => clearTimeout(t),
  visible: () => document.visibilityState !== 'hidden',
  onVisibility(cb) {
    document.addEventListener('visibilitychange', cb);
    addEventListener('online', cb);
    return () => { document.removeEventListener('visibilitychange', cb); removeEventListener('online', cb); };
  },
});

// Polls fn every ms while `enabled` (a widget passes its open state) and the tab is visible.
// It refreshes at once on becoming visible or reconnecting, and leaves no timer when unmounted.
export function usePoll(fn, ms, {enabled = true} = {}) {
  const latest = useRef(fn);
  latest.current = fn;
  useEffect(() => {
    if (!enabled) return undefined;
    const s = pollScheduler(() => latest.current(), ms, browserEnv());
    return () => s.stop();
  }, [enabled, ms]);
}
