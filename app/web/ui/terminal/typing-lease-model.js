// The typing-lease timing, pure so node tests cover it; typing-lease.js runs it against the page.
// When this tab takes and drops its typing lease. Only a key or a tap in the terminal takes it
// (focus alone never does); it is renewed at most every TYPING_RENEW while keys keep coming and
// dropped after TYPING_IDLE without one, or on blur. The server's lease outlives a renewal by
// the idle time, so a page that dies lets it lapse on its own. EVENT is 'key', 'tick', 'blur' or
// 'failed' (the latest take got no answer or an error); NOW is in ms. Returns the next state, the request to send
// ('take', 'release' or null) and when to tick next (null: no timer).
export const TYPING_RENEW = 5000,
  TYPING_IDLE = 10000;
export function typingLease(state, event, now) {
  const s = {holding: false, lastSend: 0, lastKey: 0, ...state};
  const idleAt = () => (s.holding ? s.lastKey + TYPING_IDLE : null);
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
  if (event === 'blur' || now >= s.lastKey + TYPING_IDLE)
    return {state: {...s, holding: false}, send: 'release', wakeAt: null};
  return {state: s, send: null, wakeAt: idleAt()};
}
