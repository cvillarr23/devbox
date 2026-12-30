// The app's window: the sessions and gateways in the sidebar and one session's terminal in the main area,
// built from the dashboard's components. The page never calls a gateway; see desktop/README.md.
import {
  html,
  render,
  useEffect,
  useMemo,
  useRef,
  useState,
  Button,
  Empty,
  Loading,
  NewSessionModal,
  RailActions,
  RailGroup,
  Splitter,
} from 'devbox/ui';
import {logFrameTime} from './frame-time.js';
import {AddGateway} from './gateways/add-gateway.js';
import {core} from './gateways/core.js';
import {RemoveGateway, SignInAgain} from './gateways/gateway-dialogs.js';
import {GatewayList} from './gateways/gateway-list.js';
import {core as sessions} from './sidebar/core.js';
import {findSession, keyOf} from './sidebar/sidebar-model.js';
import {Sidebar, useSessions} from './sidebar/sidebar.js';
import {newSessionGateway, PENDING_MS, pendingDecision, sessionKeys, startCalls} from './sidebar/start-model.js';
import {useSettings} from './settings/open.js';
import {core as startupCore} from './overview/core.js';
import {OverviewPage} from './overview/overview-page.js';
import {startupChoice} from './overview/startup-model.js';
import {SettingsPage} from './settings/settings-page.js';
import {startup} from './settings/startup.js';
import {TerminalPanes, useTerminals} from './terminal/panes.js';

const SIDEBAR = {min: 200, initial: 290, max: 480};
const STEP = {ArrowLeft: -16, ArrowRight: 16};

const clamp = (width) => Math.min(SIDEBAR.max, Math.max(SIDEBAR.min, width));

/** The width a key asks for, or null when the key is not the splitter's. */
function widthForKey(key, width) {
  if (key === 'Home') return SIDEBAR.min;
  if (key === 'End') return SIDEBAR.max;
  return key in STEP ? clamp(width + STEP[key]) : null;
}

const DIALOGS = {add: AddGateway, 'sign-in': SignInAgain, remove: RemoveGateway};

/** What the core knows of the gateways: null until it says so the first time. */
function useOverview() {
  const [overview, setOverview] = useState(null);
  useEffect(() => {
    // An async function, so that a page without the core shows the error too.
    const watch = async () => core.watch(setOverview);
    watch().catch((problem) => setOverview({gateways: [], problem}));
  }, []);
  return overview;
}

/**
 * The open terminals, each with what its gateway says of the session now, or what it said when it was opened,
 * once it has ended. OPENSESSION also marks the session as seen.
 */
function useOpened(gateways) {
  const terminals = useTerminals();
  const now = (session) => findSession(gateways, session) || session;
  const openSession = (key) => {
    terminals.open(findSession(gateways, key));
    sessions.ack(key).catch((problem) => console.error('The session isn’t marked as seen:', problem));
  };
  return {terminals: {...terminals, sessions: terminals.sessions.map(now)}, openSession};
}

/** The main area under the terminals: the settings page, the Overview, or a session's terminal. */
function MainContent({
  settingsSection,
  onSection,
  onClose,
  overview,
  gateways,
  memory,
  starting,
  showingSession,
  onOpen,
  onOpenGateway,
  onAdd,
}) {
  if (settingsSection !== null)
    return html`
      <${SettingsPage}
        section=${settingsSection}
        onSection=${onSection}
        onClose=${onClose}
        overview=${overview}
        onOpenGateway=${onOpenGateway}
      />
    `;
  if (starting)
    return html`
      <${Loading} />
    `;
  if (showingSession) return null;
  return html`
    <${OverviewPage} gateways=${gateways} memory=${memory} onOpen=${onOpen} onAdd=${onAdd} />
  `;
}

const labelOf = (overview, id) => overview?.gateways.find((gateway) => gateway.id === id)?.label || id;

/** The New session dialog on GATEWAY, under PARENT for a child. `calls` keeps one identity for fetchJson. */
function StartDialog({core, gateway, label, parent, onClose, onCreated}) {
  const calls = useMemo(() => startCalls(core, gateway, parent), [core, gateway, parent?.uid]);
  const sub = parent ? `On gateway ${label}, under ${parent.name}` : `On gateway ${label}`;
  return html`
    <${NewSessionModal}
      key=${`${gateway}/${parent?.uid ?? ''}`}
      sub=${sub}
      parent=${parent}
      calls=${calls}
      openSession=${() => {}}
      onClose=${onClose}
      onCreated=${onCreated}
    />
  `;
}

function Window() {
  const [width, setWidth] = useState(SIDEBAR.initial);
  const overview = useOverview();
  const gateways = useSessions();
  const list = gateways || [];
  const {terminals, openSession} = useOpened(list);
  const {section: settingsSection, open: openSettings, close: closeSettings, setSection} = useSettings();
  const {current} = terminals;
  const overviewMemory = useRef(new Map());
  const [view, setView] = useState('overview');
  const [starting, setStarting] = useState(true);
  const [settingsReady, setSettingsReady] = useState(false);
  const [last, setLast] = useState(null);
  const decided = useRef(false);
  const showingSession = !starting && view === 'session' && !!current;
  const openKey = showingSession ? keyOf(current) : null;
  const [dialog, setDialog] = useState(null);
  const [start, setStart] = useState(null);
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState(null);
  const settingsWasClosed = useRef(true);
  const open = (name, gateway) => setDialog({view: DIALOGS[name], gateway});
  useEffect(() => {
    let alive = true;
    const saved = Promise.resolve()
      .then(() => startupCore.lastSession())
      .catch(() => null);
    Promise.all([
      startup.load().catch(() => {}),
      saved.then((session) => {
        if (alive) setLast(session);
      }),
    ]).then(() => {
      if (alive) setSettingsReady(true);
    });
    return () => {
      alive = false;
    };
  }, []);
  const choice = startupChoice({openOn: settingsReady ? startup.get().openOn : null, last, gateways});
  useEffect(() => {
    if (decided.current || choice === 'wait') return;
    decided.current = true;
    if (choice === 'session') {
      const key = {gateway: last.gateway, uid: last.uid};
      if (findSession(list, key)) {
        openSession(key);
        setView('session');
      }
    }
    setStarting(false);
  }, [choice, last, list]);
  const showSession = (key) => {
    if (!findSession(list, key)) return;
    decided.current = true;
    setStarting(false);
    closeSettings();
    openSession(key);
    setView('session');
    Promise.resolve()
      .then(() => startupCore.saveLastSession({gateway: key.gateway, uid: key.uid}))
      .catch((problem) => console.error('The last session can’t be saved:', problem));
  };
  const showOverview = () => {
    decided.current = true;
    setStarting(false);
    closeSettings();
    setView('overview');
  };
  const openStart = (gateway, parent = null) => setStart({gateway, parent});
  const onNew = () => {
    const gateway = newSessionGateway(overview, showingSession ? current : null);
    if (gateway) openStart(gateway);
  };
  const created = (gateway, result) => {
    setStart(null);
    if (result?.warning) setNotice(result.warning);
    setPending({gateway, uid: result?.uid ?? null, openedKey: openKey, at: Date.now()});
  };
  useEffect(() => {
    const opened = settingsSection !== null && settingsWasClosed.current;
    settingsWasClosed.current = settingsSection === null;
    if (opened) setPending(null);
  }, [settingsSection]);
  useEffect(() => {
    if (!pending) return undefined;
    const now = Date.now();
    const decision = pendingDecision(pending, {keys: sessionKeys(list), openKey, now});
    if (decision === 'open') {
      setPending(null);
      showSession({gateway: pending.gateway, uid: pending.uid});
      return undefined;
    }
    if (decision === 'drop') {
      setPending(null);
      return undefined;
    }
    const wait = Math.max(0, PENDING_MS - (now - pending.at));
    const timer = setTimeout(() => setPending((old) => (old === pending ? null : old)), wait);
    return () => clearTimeout(timer);
  }, [pending, gateways, openKey]);
  const onKey = (key) => {
    const next = widthForKey(key, width);
    if (next !== null) setWidth(next);
    return next !== null;
  };
  return html`
    <div class="dx-panes app-window" style=${{'--rail-w': `${width}px`}}>
      <nav id="sidebar" class="dx-pane-rail" aria-label="Sessions and gateways">
        <${Sidebar}
          gateways=${list}
          openKey=${openKey}
          showingOverview=${!starting && settingsSection === null && !showingSession}
          onOverview=${showOverview}
          onOpen=${showSession}
          onStart=${(gateway, node) => openStart(gateway, node)}
          notice=${notice}
          onDismissNotice=${() => setNotice('')}
          onNew=${onNew}
        />
        <${RailGroup} label="Gateways">
          <${GatewayList} overview=${overview} onOpen=${open} onStart=${(gateway) => openStart(gateway)} />
        <//>
        <${RailActions}>
          <${Button} size="sm" icon="sliders" onClick=${() => openSettings()}>Settings<//>
        <//>
      </nav>
      <${Splitter}
        label="Resize sidebar"
        controls="sidebar"
        value=${width}
        min=${SIDEBAR.min}
        max=${SIDEBAR.max}
        onDrag=${(x) => setWidth(clamp(x))}
        onKey=${onKey}
        onReset=${() => setWidth(SIDEBAR.initial)}
      />
      <main class="dx-pane-main">
        ${
          terminals.sessions.length > 0 &&
          html`
            <${TerminalPanes}
              terminals=${terminals}
              shown=${!starting && settingsSection === null && showingSession}
              onOpenSettings=${openSettings}
            />
          `
        }
        <${MainContent}
          settingsSection=${settingsSection}
          onSection=${setSection}
          onClose=${closeSettings}
          overview=${overview}
          gateways=${gateways}
          memory=${overviewMemory}
          starting=${starting}
          showingSession=${showingSession}
          onOpen=${showSession}
          onOpenGateway=${open}
          onAdd=${() => open('add')}
        />
      </main>
      ${
        dialog &&
        html`
          <${dialog.view} core=${core} gateway=${dialog.gateway} onClose=${() => setDialog(null)} />
        `
      }
      ${
        start &&
        html`
          <${StartDialog}
            key=${`${start.gateway}/${start.parent?.uid ?? ''}`}
            core=${sessions}
            gateway=${start.gateway}
            label=${labelOf(overview, start.gateway)}
            parent=${start.parent}
            onClose=${() => setStart(null)}
            onCreated=${(result) => created(start.gateway, result)}
          />
        `
      }
    </div>
  `;
}

render(
  html`
    <${Window} />
  `,
  document.body,
);
logFrameTime().catch((error) => console.warn('The time between frames is unknown:', error));
