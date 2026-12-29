/**
 * Sends to the core with one call at a time, because calls that overlap can arrive in another order. What
 * waits is joined by JOIN(first, next), which gives undefined for two that must stay apart.
 */
export function oneAtATime(send, join) {
  const waiting = [];
  let busy = false;

  /** The first that waits, with as many after it as can be joined. */
  function takeNext() {
    let next = waiting.shift();
    while (waiting.length) {
      const joined = join(next, waiting[0]);
      if (joined === undefined) break;
      next = joined;
      waiting.shift();
    }
    return next;
  }

  async function sendAll() {
    busy = true;
    // The core refuses only what a later call can't repair, so the rest still goes.
    while (waiting.length) await send(takeNext()).catch((error) => console.error('The core refused a call:', error));
    busy = false;
  }

  return (value) => {
    waiting.push(value);
    if (!busy) sendAll();
  };
}
