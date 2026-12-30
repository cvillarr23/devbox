// Events that the Rust core sends to the page by name.
import {useEffect, useRef} from 'devbox/ui';

/** Calls ONPAYLOAD with what comes with each event NAME, until the function that it returns is called. */
export function hearEvent(listen, name, onPayload) {
  let gone = false;
  let stop = null;
  listen(name, (event) => onPayload(event.payload))
    .then((unlisten) => {
      if (gone) unlisten();
      else stop = unlisten;
    })
    .catch((error) => console.error(`The app’s event ${name} can’t be heard:`, error));
  return () => {
    gone = true;
    if (stop) stop();
  };
}

/** The listener stays for the life of the window, so it calls through to the latest ONPAYLOAD. */
export function useCoreEvent(name, onPayload) {
  const latest = useRef(onPayload);
  latest.current = onPayload;
  useEffect(() => {
    const listen = window.__TAURI__?.event?.listen;
    if (!listen) return undefined;
    return hearEvent(listen, name, (payload) => latest.current(payload));
  }, [name]);
}
