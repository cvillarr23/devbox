// What the window does about the gateways' browsers: it follows the pages that agents open, and shows one
// when the user asks.
import {useEffect, useRef, useState} from 'devbox/ui';
import {problemText} from '../gateways/gateways-model.js';
import {browserPane} from '../layout/layout-model.js';
import {followOpens, gatewayNow} from './browser-model.js';
import {core} from './core.js';

const without = (map, key) => new Map([...map].filter(([each]) => each !== key));

/** The last page that an agent opened in each gateway's browser since the app started, by the gateway's id. */
function useOpens(gateways, onFresh) {
  const [opened, setOpened] = useState(() => new Map());
  const seen = useRef(null);
  useEffect(() => {
    if (!gateways) return;
    const {seen: next, fresh} = followOpens(seen.current, gateways);
    seen.current = next;
    if (!fresh.length) return;
    setOpened((now) => new Map([...now, ...fresh.map((open) => [open.gateway, open])]));
    onFresh(fresh);
  }, [gateways]);
  return opened;
}

/**
 * OPENPANE(gateway) shows its browser in a pane; nothing else does. LAYOUT is null until it is read, and
 * GATEWAYS until the core has sent them.
 */
export function useBrowser({gateways, layout, openPane, onError}) {
  const [untold, setUntold] = useState(() => new Map());
  const isShown = (gateway) => !!layout && !!browserPane(layout, gateway);
  const tell = (fresh) => {
    const hidden = fresh.filter((open) => !isShown(open.gateway));
    if (hidden.length) setUntold((now) => new Map([...now, ...hidden.map((open) => [open.gateway, open])]));
  };
  const opened = useOpens(gateways, tell);
  const dismiss = (gateway) => setUntold((now) => without(now, gateway));
  const show = (gateway) => {
    dismiss(gateway);
    openPane(gateway);
  };
  const openPort = ({gateway, uid}, port) =>
    core.openPort({gateway, uid}, port).then(
      () => show(gateway),
      (problem) => onError(`Port ${port} did not open. ${problemText(problem)}`),
    );
  const toasts = [...untold.values()]
    .filter((open) => !isShown(open.gateway))
    .map((open) => ({...open, label: gatewayNow(gateways ?? [], open.gateway).label}));
  return {opened, toasts, show, dismiss, openPort};
}
