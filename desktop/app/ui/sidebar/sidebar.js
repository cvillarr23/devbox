// Every session of every gateway, live from the core.
import {html, useEffect, useMemo, useRef, useState} from 'devbox/ui';
import {core} from './core.js';
import {GatewayTree} from './session-tree.js';
import {remember, rowsOf} from './sidebar-model.js';

/** How often the ages in the rows count on while nothing changes. */
const TICK = 30000;

/** What the core knows of the sessions, one entry per gateway. */
export function useSessions() {
  const [gateways, setGateways] = useState([]);
  useEffect(() => {
    // An async function, so that a page without the core stays usable too.
    const watch = async () => core.watch(setGateways);
    watch().catch((error) => console.error('The sessions can’t be read:', error));
  }, []);
  return gateways;
}

function useNow() {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), TICK);
    return () => clearInterval(timer);
  }, []);
  return now;
}

/** The keys of the folded PMs, and what folds or unfolds one. */
function useFolded() {
  const [folded, setFolded] = useState(() => new Set());
  const toggle = (key) =>
    setFolded((before) => {
      const next = new Set(before);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  return [folded, toggle];
}

/** `remember` over every list the core sends, from the one before. */
function useMemory(gateways) {
  const memory = useRef(new Map());
  return useMemo(() => {
    memory.current = remember(memory.current, gateways);
    return memory.current;
  }, [gateways]);
}

export function Sidebar({gateways, openKey, onOpen}) {
  const memory = useMemory(gateways);
  const [folded, toggle] = useFolded();
  const now = useNow();
  return gateways
    .filter((gateway) => gateway.nodes.length > 0)
    .map(
      (gateway) => html`
        <${GatewayTree}
          key=${gateway.gateway}
          gateway=${gateway}
          rows=${rowsOf(gateway, memory, folded)}
          openKey=${openKey}
          now=${now}
          onOpen=${onOpen}
          onToggle=${toggle}
        />
      `,
    );
}
