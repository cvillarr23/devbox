// The app's window: the sessions and gateways in the sidebar and the sessions' terminals in the main area,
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
import {useAttention} from './attention/use-attention.js';
import {logFrameTime} from './frame-time.js';
import {AddGateway} from './gateways/add-gateway.js';
import {core} from './gateways/core.js';
import {RemoveGateway, SignInAgain} from './gateways/gateway-dialogs.js';
import {GatewayList} from './gateways/gateway-list.js';
import {core as sessions} from './sidebar/core.js';
import {focusSidebar, focusTerminal} from './sidebar/keyboard.js';
import {findSession, keyOf, needsYou, newestWaiting, nextWaiting} from './sidebar/sidebar-model.js';
import {Sidebar, useMemory, useSessions} from './sidebar/sidebar.js';
import {newSessionGateway, PENDING_MS, pendingDecision, sessionKeys, startCalls} from './sidebar/start-model.js';
import {useSettings} from './settings/open.js';
import {OverviewPage} from './overview/overview-page.js';
import {useOpenOn, useView} from './overview/use-view.js';
import {SettingsPage} from './settings/settings-page.js';
import {LayoutView} from './layout/layout-view.js';
import {useWindowLayout} from './layout/use-window-layout.js';
import {panesShown} from './layout/view-model.js';
import {COMMAND_BY_ID} from './palette/commands.js';
import {HelpSheet} from './palette/help.js';
import {platform, useKeymap} from './palette/keymap-store.js';
import {useKeymapKeys} from './palette/use-keymap.js';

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

/** The main area besides the panes: the settings page, or the Overview. */
function MainContent({
  settingsSection,
  onSection,
  onClose,
  overview,
  gateways,
  memory,
  starting,
  showingPanes,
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
  if (showingPanes) return null;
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
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [helpOpen, setHelpOpen] = useState(false);
  const focusSidebarPending = useRef(false);
  const overview = useOverview();
  const gateways = useSessions();
  const list = gateways || [];
  const memory = useMemory(list);
  const waiting = useMemo(() => needsYou(list, memory), [list, memory]);
  const keymap = useKeymap();
  const {section: settingsSection, open: openSettings, close: closeSettings, setSection} = useSettings();
  const overviewMemory = useRef(new Map());
  const view = useView();
  const {starting} = view;
  const inPanes = !starting && view.view === 'panes';
  const uncovered = panesShown({starting, view: view.view, settingsSection});
  // Opening a session from anywhere goes to the panes.
  const reveal = () => {
    closeSettings();
    view.show('panes');
  };
  const panes = useWindowLayout(gateways, uncovered, reveal);
  useOpenOn(view, panes.layout);
  // With nothing in the panes the Overview stands in for them.
  const showingPanes = inPanes && panes.welcome === false;
  const current = showingPanes ? panes.current : null;
  const openKey = current ? keyOf(current) : null;
  const [dialog, setDialog] = useState(null);
  const [start, setStart] = useState(null);
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState(null);
  const settingsWasClosed = useRef(true);
  const open = (name, gateway) => setDialog({view: DIALOGS[name], gateway});
  const showSession = (key) => {
    if (!findSession(list, key)) return;
    reveal();
    panes.openSession(key);
  };
  const showOverview = () => {
    closeSettings();
    view.show('overview');
  };
  useAttention({current: panes.focused, onOpen: showSession});
  const openStart = (gateway, parent = null) => setStart({gateway, parent});
  const onNew = () => {
    const gateway = newSessionGateway(overview, current);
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
  const toggleSidebar = () => {
    if (sidebarOpen && document.getElementById('sidebar')?.contains(document.activeElement)) focusTerminal();
    setSidebarOpen((open) => !open);
  };
  useEffect(() => {
    if (!sidebarOpen || !focusSidebarPending.current) return;
    focusSidebarPending.current = false;
    focusSidebar();
  }, [sidebarOpen]);
  const commandContext = {
    panesVisible: uncovered && !panes.welcome,
    layout: (command) => {
      if (!uncovered || panes.welcome) return;
      panes.runLayout(command);
    },
    newSession: onNew,
    nextAttention: () => {
      const next = nextWaiting(waiting, openKey);
      if (next) showSession({gateway: next.gateway, uid: next.node.uid});
    },
    newestAttention: () => {
      const next = newestWaiting(waiting);
      if (next) showSession({gateway: next.gateway, uid: next.node.uid});
    },
    focusSidebar: () => {
      if (!sidebarOpen) {
        focusSidebarPending.current = true;
        setSidebarOpen(true);
      } else focusSidebar();
    },
    toggleSidebar,
    openShortcuts: () => setHelpOpen(true),
    openOverview: showOverview,
    openSettings: () => openSettings(),
  };
  const runCommand = (id) => COMMAND_BY_ID.get(id)?.run?.(commandContext);
  useKeymapKeys(keymap.keymap, runCommand);
  return html`
    <div class=${`dx-panes app-window${sidebarOpen ? '' : ' sidebar-hidden'}`} style=${{'--rail-w': `${width}px`}}>
      <nav
        id="sidebar"
        class="dx-pane-rail"
        aria-label="Sessions and gateways"
        hidden=${!sidebarOpen}
        inert=${!sidebarOpen}
      >
        <${Sidebar}
          gateways=${list}
          memory=${memory}
          waiting=${waiting}
          openKey=${openKey}
          showingOverview=${!starting && settingsSection === null && !showingPanes}
          onOverview=${showOverview}
          rowActions=${panes.rowActions}
          onOpen=${showSession}
          onStart=${(gateway, node) => openStart(gateway, node)}
          notice=${notice}
          onDismissNotice=${() => setNotice('')}
        />
        <${RailGroup} label="Gateways">
          <${GatewayList} overview=${overview} onOpen=${open} onStart=${(gateway) => openStart(gateway)} />
        <//>
        <${RailActions}>
          <${Button} size="sm" icon="sliders" onClick=${() => openSettings()}>Settings<//>
        <//>
      </nav>
      ${
        sidebarOpen &&
        html`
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
        `
      }
      <main class="dx-pane-main">
        <${LayoutView} panes=${panes} gateways=${gateways} onOpenSettings=${openSettings} />
        <${MainContent}
          settingsSection=${settingsSection}
          onSection=${setSection}
          onClose=${closeSettings}
          overview=${overview}
          gateways=${gateways}
          memory=${overviewMemory}
          starting=${starting}
          showingPanes=${showingPanes}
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
      ${
        helpOpen &&
        html`
          <${HelpSheet} keymap=${keymap.keymap} isMac=${platform} onClose=${() => setHelpOpen(false)} />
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
