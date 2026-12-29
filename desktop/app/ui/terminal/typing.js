// While the user types into a terminal, devbox holds back what it would type there itself.
import {create} from '/static/ui/terminal/typing-lease.js';
import {core} from './core.js';

const sessions = new Map(); // key -> {gateway, uid}
const requests = {take: core.takeTyping, release: core.releaseTyping};

const leases = create({
  holder: crypto.randomUUID(),
  send: (key, action) =>
    requests[action](sessions.get(key), leases.holder).then(
      () => true,
      () => false,
    ),
});

/** Watches HOST, which draws SESSION's terminal. ISLIVE says whether it takes keys. Gives what ends it. */
export function watchTyping(host, {gateway, uid}, isLive) {
  const key = `${gateway}/${uid}`;
  sessions.set(key, {gateway, uid});
  const typed = () => isLive() && leases.event(key, 'key');
  const left = () => leases.event(key, 'blur');
  const uses = ['keydown', 'input', 'pointerdown'];
  for (const type of uses) host.addEventListener(type, typed, true);
  host.addEventListener('focusout', left);
  window.addEventListener('blur', left);
  return () => {
    for (const type of uses) host.removeEventListener(type, typed, true);
    host.removeEventListener('focusout', left);
    window.removeEventListener('blur', left);
    left();
  };
}
