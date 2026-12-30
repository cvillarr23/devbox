// Lets go of keys for a screen that loses the keyboard. A shortcut of the app, such as Ctrl+Shift+T, moves
// the keyboard while Ctrl and Shift are down, and the browser would take them as held from then on.

/** RELEASE gets the {code, key} of each key that went down in HOST and was not up when the keyboard left it. */
export function releaseOnLeave(host, release) {
  const held = new Map();
  // In the capture phase, because noVNC stops these events at its own element.
  host.addEventListener('keydown', ({code, key}) => held.set(code, key), true);
  host.addEventListener('keyup', ({code}) => held.delete(code), true);
  host.addEventListener('focusout', () => {
    const down = [...held].map(([code, key]) => ({code, key}));
    held.clear();
    down.forEach(release);
  });
}
