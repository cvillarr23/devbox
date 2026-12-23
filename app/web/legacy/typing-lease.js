// This tab's implicit typing lease on terminals: a key or a tap takes it, a short idle or a blur
// drops it (typingLease below has the timing). While it is held, message nudges to
// that session wait. One holder id per tab, so every terminal of the page shares it. The PM
// workspace and the full session page both use this.
(function (root) {
  const LEASE_TIMEOUT = 5000;  // ms: a stalled request gives up, so later ones in the chain still go out

  // When this tab takes and drops its typing lease. Only a key or a tap in the terminal takes it
  // (focus alone never does); it is renewed at most every TYPING_RENEW while keys keep coming and
  // dropped after TYPING_IDLE without one, or on blur. The server's lease outlives a renewal by
  // the idle time, so a page that dies lets it lapse on its own. EVENT is 'key', 'tick', 'blur' or
  // 'failed' (the latest take got no answer or an error); NOW is in ms. Returns the next state, the request to send
  // ('take', 'release' or null) and when to tick next (null: no timer).
  const TYPING_RENEW = 5000, TYPING_IDLE = 10000;
  function typingLease(state, event, now) {
    const s = {holding: false, lastSend: 0, lastKey: 0, ...state};
    const idleAt = () => s.holding ? s.lastKey + TYPING_IDLE : null;
    if (event === 'key') {
      s.lastKey = now;
      const send = !s.holding || now - s.lastSend >= TYPING_RENEW ? 'take' : null;
      if (send) Object.assign(s, {holding: true, lastSend: now});
      return {state: s, send, wakeAt: idleAt()};
    }
    if (!s.holding) return {state: s, send: null, wakeAt: null};
    // A take that failed may still have landed (or an earlier one is live): release, so a lease this
    // tab no longer counts can't make its own answer busy.
    if (event === 'failed') return {state: {...s, holding: false}, send: 'release', wakeAt: null};
    if (event === 'blur' || now >= s.lastKey + TYPING_IDLE) return {state: {...s, holding: false}, send: 'release', wakeAt: null};
    return {state: s, send: null, wakeAt: idleAt()};
  }

  // OPTIONS: {holder, via, fetch}. VIA is the PM page that audits the take. Set `onChange` on
  // the result to hear when a session's lease starts or stops being held.
  function create(options) {
    const {holder, via} = options;
    const doFetch = options.fetch || ((...a) => root.fetch(...a));
    const leases = new Map();  // session -> {state, timer}
    const chain = new Map();  // session -> its last lease request, so a take never lands after its release
    const seqs = new Map();  // session -> the number of its latest lease request

    const holding = (session) => !!(leases.get(session) && leases.get(session).state.holding);

    function event(session, kind) {
      const cur = leases.get(session);
      if (kind !== 'key' && !(cur && cur.state.holding)) return chain.get(session) || Promise.resolve();
      const r = typingLease(cur && cur.state, kind, Date.now());
      if (cur) clearTimeout(cur.timer);
      const timer = r.wakeAt === null ? null : setTimeout(() => event(session, 'tick'), r.wakeAt - Date.now());
      leases.set(session, {state: r.state, timer});
      if (r.state.holding !== !!(cur && cur.state.holding) && api.onChange) api.onChange(session);
      if (r.send) {
        const seq = (seqs.get(session) || 0) + 1;
        seqs.set(session, seq);
        chain.set(session, (chain.get(session) || Promise.resolve()).then(() => request(session, r.send, seq)));
      }
      return chain.get(session) || Promise.resolve();
    }

    // One lease request. A failed take counts only while it is still the latest request: an older
    // one must not undo a newer burst of typing.
    async function request(session, send, seq, keepalive) {
      const ok = await doFetch('/api/sessions/' + encodeURIComponent(session) + '/' + (send === 'take' ? 'typing' : 'typing/release'), {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({holder, via}),
        signal: AbortSignal.timeout(LEASE_TIMEOUT), keepalive}).then((res) => res.ok, () => false);
      if (send === 'take' && !ok && seqs.get(session) === seq) event(session, 'failed');  // released; the next key tries again
    }

    // A page that goes away releases what it holds; otherwise the leases lapse on their own. The
    // release goes out at once (the page may not live to send a queued one), and again behind any
    // take still in flight, so a late take cannot recreate the lease. The local state is dropped, so
    // a page restored from the back/forward cache takes the lease afresh on its first key.
    function releaseAll() {
      for (const [session, cur] of [...leases]) {
        if (!cur.state.holding) continue;
        clearTimeout(cur.timer);
        leases.delete(session);
        request(session, 'release', 0, true);
        chain.set(session, (chain.get(session) || Promise.resolve()).then(() => request(session, 'release', 0, true)));
      }
    }

    // Keys and taps in a terminal frame never reach this document, but the frame is same-origin, so
    // listen inside it, again on each load. The soft keyboard on a phone may send only input events.
    function watchFrame(session, iframe) {
      try {
        const win = iframe.contentWindow, doc = win.document;
        const active = () => event(session, 'key');
        for (const type of ['keydown', 'input', 'pointerdown']) doc.addEventListener(type, active, true);
        win.addEventListener('blur', () => setTimeout(() => {  // after focus has moved on
          if (root.document.activeElement !== iframe || !root.document.hasFocus()) event(session, 'blur');
        }));
      } catch {}  // not reachable: it takes no lease
    }

    // The terminal page opened on its own (no view page around it): listen in this document.
    function watchSelf(session) {
      const active = () => event(session, 'key');
      for (const type of ['keydown', 'input', 'pointerdown']) root.document.addEventListener(type, active, true);
      root.addEventListener('blur', () => event(session, 'blur'));
      root.addEventListener('pagehide', releaseAll);
    }

    const api = {holder, onChange: null, event, holding, releaseAll, watchFrame, watchSelf};
    return api;
  }

  root.devboxTypingLease = {create, typingLease, TYPING_RENEW, TYPING_IDLE};
  if (typeof module !== 'undefined') module.exports = root.devboxTypingLease;
})(typeof window === 'undefined' ? globalThis : window);
