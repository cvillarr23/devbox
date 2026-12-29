/**
 * Sends to the core with one call at a time, because calls that overlap can arrive in another order. What is
 * pushed meanwhile is joined into the next call by JOIN(waiting, next).
 */
export function oneAtATime(send, join) {
  let waiting = [];
  let busy = false;

  async function sendAll() {
    busy = true;
    while (waiting.length) {
      const next = waiting.reduce(join);
      waiting = [];
      // The core refuses only what a later call can't repair, so the rest still goes.
      await send(next).catch((error) => console.error('The core refused a call:', error));
    }
    busy = false;
  }

  return (value) => {
    waiting.push(value);
    if (!busy) sendAll();
  };
}
