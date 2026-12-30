// Answers the requests about panes that scripts send over the control socket.
import {useEffect, useRef} from 'devbox/ui';
import {NOT_READY, perform} from './control-model.js';
import {core} from './core.js';

/** Works on the layout as it is now, which can be newer than the last one drawn: APPLY runs its change at once. */
export function answer({panes, gateways, reveal}, question) {
  let done = NOT_READY;
  panes.apply((layout) => {
    done = perform({layout, gateways, uncovered: panes.shown}, question);
    return done.layout;
  });
  if (done.reveal) reveal();
  return done.error ? {error: done.error} : {result: done.result};
}

/** PANES is `useWindowLayout`'s. REVEAL uncovers them, for a script that asks for the focus. */
export function useControl(window) {
  // The core knows one listener for the life of the page, so it calls through to the latest window.
  const latest = useRef(window);
  latest.current = window;
  useEffect(() => {
    const onQuestion = (question) =>
      core
        .reply(question.id, answer(latest.current, question))
        .catch((error) => console.error('A script’s request has no answer:', error));
    core.watch(onQuestion).catch((error) => console.error('Scripts can’t reach the panes:', error));
  }, []);
}
