// Every session of every gateway, live from the core.
import {html, useEffect, useMemo, useRef, useState} from 'devbox/ui';
import {core} from './core.js';
import {ActionError, EndDialog} from './actions.js';
import {focusTerminal, useKeptFocus, useKeys} from './keyboard.js';
import {OverviewRow} from '../overview/overview-row.js';
import {NeedsYou} from './needs-you.js';
import {GatewayTree} from './session-tree.js';
import {keyOf, needsYou, nextWaiting, remember, rowsOf} from './sidebar-model.js';

/** How often the ages in the rows count on while nothing changes. */
const TICK = 30000;

/** What the core knows of the sessions, one entry per gateway. */
export function useSessions() {
  const [gateways, setGateways] = useState(null);
  useEffect(() => {
    // An async function, so that a page without the core stays usable too.
    const watch = async () => core.watch(setGateways);
    watch().catch((error) => {
      console.error('The sessions can’t be read:', error);
      setGateways([]);
    });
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

/**
 * Opens a session by {gateway, uid}. The one in the pane already doesn't come on screen again, so its terminal
 * takes the focus here.
 */
const opener = (openKey, onOpen) => (session) => {
  onOpen(session);
  if (keyOf(session) === openKey) focusTerminal();
};

export function Sidebar({
  gateways,
  openKey,
  showingOverview,
  onOverview,
  rowActions,
  onOpen,
  onStart,
  onNew,
  notice,
  onDismissNotice,
}) {
  const memory = useMemory(gateways);
  const [folded, toggle] = useFolded();
  const now = useNow();
  const waiting = needsYou(gateways, memory);
  const open = opener(openKey, onOpen);
  useKeys({
    next: () => {
      const next = nextWaiting(waiting, openKey);
      if (next) open({gateway: next.gateway, uid: next.node.uid});
    },
    new: onNew,
  });
  useKeptFocus();
  const [ending, setEnding] = useState(null);
  const [failed, setFailed] = useState('');
  const trees = gateways
    .filter((gateway) => gateway.nodes.length > 0)
    .map(
      (gateway) => html`
        <${GatewayTree}
          key=${gateway.gateway}
          gateway=${gateway}
          rows=${rowsOf(gateway, memory, folded)}
          openKey=${openKey}
          now=${now}
          rowActions=${rowActions}
          onOpen=${open}
          onToggle=${toggle}
          onEnd=${setEnding}
          onError=${setFailed}
          onStart=${onStart}
        />
      `,
    );
  return html`
    <${ActionError} key="failed" text=${failed} onDismiss=${() => setFailed('')} />
    <${ActionError} key="notice" text=${notice} onDismiss=${onDismissNotice} />
    <${OverviewRow} key="overview" current=${showingOverview} onClick=${onOverview} />
    <${NeedsYou} key="needs-you" waiting=${waiting} openKey=${openKey} now=${now} onOpen=${open} />
    ${trees}
    <${EndDialog} key="ending" gateways=${gateways} ending=${ending} onClose=${() => setEnding(null)} />
  `;
}
