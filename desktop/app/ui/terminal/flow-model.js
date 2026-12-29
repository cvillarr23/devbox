// Flow control with the limits of ttyd's own page: without it a program that prints a lot fills the page's
// memory, and Ctrl+C shows only after everything before it was drawn.
const BATCH = 100000; // bytes
const PAUSE_ABOVE = 10; // batches that wait to be drawn
const RESUME_BELOW = 4;

/** Flow control for one connection. SETPAUSED(paused) asks for the output to stop, or to go on. */
export function createFlow(setPaused) {
  let bytes = 0;
  let waiting = 0;
  let paused = false;

  function check() {
    const next = paused ? waiting >= RESUME_BELOW : waiting > PAUSE_ABOVE;
    if (next === paused) return;
    paused = next;
    setPaused(paused);
  }

  return {
    /** Counts LENGTH more bytes. Gives what to call once they are drawn, or undefined inside a batch. */
    count(length) {
      bytes += length;
      if (bytes < BATCH) return undefined;
      bytes = 0;
      waiting += 1;
      check();
      return () => {
        waiting -= 1;
        check();
      };
    },
  };
}
