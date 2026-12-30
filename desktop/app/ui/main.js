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
import {useControl} from './control/use-control.js';
import {logFrameTime} from './frame-time.js';
import {AddGateway} from './gateways/add-gateway.js';
import {core} from './gateways/core.js';
import {RemoveGateway, SignInAgain} from './gateways/gateway-dialogs.js';
import {GatewayList} from './gateways/gateway-list.js';
import {core as sessions} from './sidebar/core.js';
import {ActionError, EndDialog} from './sidebar/actions.js';
import {
  callsFor,
  errorOf,
  isUnseen,
  livePm,
  markSeen as markSeenBody,
  restartSessionFor,
  rowMenuIds,
} from './sidebar/action-model.js';
import {focusSidebar, focusTerminal} from './sidebar/keyboard.js';
import {findNode, findSession, followWaiting, keyOf, needsYou} from './sidebar/sidebar-model.js';
import {attentionError} from '/static/ui/session/session-actions.js';
import {actionBody, nudgeMessage, tellPmMessage} from '/static/ui/session/attention-model.js';
import {Sidebar, useMemory, useSessions} from './sidebar/sidebar.js';
import {newSessionGateway, PENDING_MS, pendingDecision, sessionKeys, startCalls} from './sidebar/start-model.js';
import {useSettings} from './settings/open.js';
import {WidgetPanel} from './widgets/panel.js';
import {panelShown} from './widgets/panel-model.js';
import {panelSettings, usePanelSettings} from './widgets/settings.js';
import {browserGateway} from './browser/browser-model.js';
import {BrowserToasts} from './browser/browser-toasts.js';
import {useBrowser} from './browser/use-browser.js';
import {LinkToasts} from './links/link-toasts.js';
import {useLinks} from './links/use-links.js';
import {OverviewPage} from './overview/overview-page.js';
import {useOpenOn, useView} from './overview/use-view.js';
import {SettingsPage} from './settings/settings-page.js';
import {LayoutView} from './layout/layout-view.js';
import {useWindowLayout} from './layout/use-window-layout.js';
import {panesShown} from './layout/view-model.js';
import {availableCommands, COMMAND_BY_ID, layoutContext} from './palette/commands.js';
import {HelpSheet} from './palette/help.js';
import {platform, useKeymap} from './palette/keymap-store.js';
import {CommandPalette, SessionSwitcher} from './palette/palette.js';
import {rankSessions, sessionsOf} from './palette/palette-model.js';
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
function StartDialog({core, gateway, label, parent, showPrompt, onClose, onCreated}) {
  const calls = useMemo(() => startCalls(core, gateway, parent), [core, gateway, parent?.uid]);
  const sub = parent ? `On gateway ${label}, under ${parent.name}` : `On gateway ${label}`;
  return html`
    <${NewSessionModal}
      key=${`${gateway}/${parent?.uid ?? ''}/${showPrompt ? 'prompt' : ''}`}
      sub=${sub}
      parent=${parent}
      showPrompt=${showPrompt}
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
  useControl({panes, gateways, reveal});
  const links = useLinks(panes.layout);
  useOpenOn(view, panes.layout);
  // With nothing in the panes the Overview stands in for them.
  const showingPanes = inPanes && panes.welcome === false;
  const current = showingPanes ? panes.current : null;
  const openKey = current ? keyOf(current) : null;
  const [dialog, setDialog] = useState(null);
  const [start, setStart] = useState(null);
  const [ending, setEnding] = useState(null);
  const [palette, setPalette] = useState(null);
  const [messages, setMessages] = useState(() => new Set());
  const [notice, setNotice] = useState('');
  const [actionError, setActionError] = useState('');
  const [pending, setPending] = useState(null);
  const settingsWasClosed = useRef(true);
  const browser = useBrowser({gateways, layout: panes.layout, openPane: panes.showBrowser, onError: setActionError});
  const rowActions = {...panes.rowActions, openPort: browser.openPort};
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
  const openStart = (gateway, parent = null, prompt = false) => setStart({gateway, parent, prompt});
  const onNew = () => {
    const gateway = newSessionGateway(overview, current);
    if (gateway) openStart(gateway);
  };
  const promptSpawn = () => {
    const gateway = newSessionGateway(overview, current);
    if (gateway) openStart(gateway, null, true);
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
  const panel = usePanelSettings();
  // The column stays while the panes show, so that a focus change doesn't resize the terminals.
  const showPanel = panelShown({showingPanes, settingsSection, settings: panel});
  const foldPanel = (folded) => {
    if (folded && document.querySelector('.widgets-panel')?.contains(document.activeElement)) focusTerminal();
    panelSettings.change({folded});
  };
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
  const openWaiting = (newest) =>
    followWaiting(waiting, {openKey, newest, onOpen: showSession, onFocus: focusTerminal});
  const currentInfo = current ? findNode(list, current) : null;
  const currentGateway = currentInfo ? list.find((gateway) => gateway.gateway === currentInfo.gateway) : null;
  const currentPm = currentInfo ? livePm(currentInfo.node, currentGateway) : null;
  const currentSession = currentInfo ? {...currentInfo, unseen: isUnseen(currentInfo.node)} : null;
  const currentMenuIds = currentInfo ? rowMenuIds(currentInfo.node, currentPm) : [];
  const paletteSessions = useMemo(() => rankSessions(sessionsOf(list), ''), [list]);
  const openInSplit = (key) => {
    if (!findSession(list, key)) return;
    reveal();
    panes.openSessionInSplit(key);
  };
  const showPicked = (session, split = false) => {
    const key = {gateway: session.gateway, uid: session.uid};
    if (split) openInSplit(key);
    else showSession(key);
  };
  const runSession = (call) => {
    setActionError('');
    return Promise.resolve()
      .then(call)
      .catch((problem) => setActionError(attentionError(errorOf(problem))));
  };
  const runAttention = (command) => {
    if (!currentInfo?.node.attention) return;
    const body = actionBody(command, currentInfo.node.attention);
    if (!body) return;
    runSession(() => sessions.attention({gateway: currentInfo.gateway, uid: currentInfo.node.uid}, body));
  };
  const snoozeAttention = (which) => {
    const command = which === '1h' ? 'snooze-1h' : which === 'tomorrow' ? 'snooze-tomorrow' : 'snooze-next';
    runAttention(command);
  };
  const callSession = (call) => {
    if (!currentInfo) return;
    runSession(() => call(callsFor(sessions, currentInfo.gateway)));
  };
  const toggleMessage = (key) =>
    setMessages((open) => {
      const next = new Set(open);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const toggleMessages = () => {
    if (!currentInfo || currentInfo.node.kind === 'shell') return;
    toggleMessage(keyOf({gateway: currentInfo.gateway, uid: currentInfo.node.uid}));
  };
  const commandContext = {
    ...layoutContext(uncovered, panes),
    currentNode: currentInfo?.node ?? null,
    currentSession,
    currentMenuIds,
    newSession: onNew,
    spawnPrompt: promptSpawn,
    addChild: () => {
      if (currentInfo && currentInfo.node.kind !== 'shell') openStart(currentInfo.gateway, currentInfo.node);
    },
    killSession: () => {
      if (currentInfo) setEnding({gateway: currentInfo.gateway, uid: currentInfo.node.uid});
    },
    reconnectSession: () => {
      if (currentInfo) {
        runSession(() => restartSessionFor(sessions, currentInfo.gateway, currentInfo.node));
      }
    },
    openInNewTab: () => {
      if (current) panes.rowActions.newTab(current);
    },
    openWithChildren: () => {
      if (current) panes.rowActions.withChildren(current);
    },
    markSeen: () => {
      if (currentInfo?.node.attention) {
        runSession(() =>
          sessions.attention({gateway: currentInfo.gateway, uid: currentInfo.node.uid}, markSeenBody(currentInfo.node)),
        );
      }
    },
    dismissAttention: () => runAttention('dismiss'),
    snoozeAttention,
    markUnseen: () => runAttention('unseen'),
    nudge: () => callSession((calls) => calls.message(currentInfo.node, nudgeMessage())),
    tellPm: () => {
      if (!currentPm) return;
      callSession((calls) => calls.message(currentPm, tellPmMessage(currentInfo.node.name)));
    },
    toggleMessages,
    openPalette: () => setPalette('commands'),
    openSwitcher: () => setPalette('sessions'),
    nextAttention: () => openWaiting(false),
    newestAttention: () => openWaiting(true),
    focusSidebar: () => {
      if (!sidebarOpen) {
        focusSidebarPending.current = true;
        setSidebarOpen(true);
      } else focusSidebar();
    },
    toggleSidebar,
    toggleWidgets: showPanel ? () => foldPanel(!panel.folded) : undefined,
    openShortcuts: () => setHelpOpen(true),
    openOverview: showOverview,
    browser: browserGateway(list, current),
    openBrowser: browser.show,
    openSettings: () => openSettings(),
  };
  const runCommand = (id) => COMMAND_BY_ID.get(id)?.run?.(commandContext);
  useKeymapKeys(keymap.keymap, runCommand);
  const paletteCommands = availableCommands(commandContext);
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
          rowActions=${rowActions}
          onOpen=${showSession}
          onStart=${(gateway, node) => openStart(gateway, node)}
          onEnd=${setEnding}
          notice=${notice}
          onDismissNotice=${() => setNotice('')}
        />
        <${RailGroup} label="Gateways">
          <${GatewayList}
            overview=${overview}
            browsers=${list.filter((gateway) => gateway.browser).map((gateway) => gateway.gateway)}
            onOpen=${open}
            onStart=${(gateway) => openStart(gateway)}
            onBrowser=${browser.show}
          />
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
        <${LayoutView}
          panes=${panes}
          gateways=${gateways}
          opened=${browser.opened}
          messages=${messages}
          onToggleMessages=${toggleMessage}
          onOpenSettings=${openSettings}
        />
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
        showPanel &&
        html`
          <${WidgetPanel}
            info=${currentInfo}
            nodes=${currentGateway?.nodes ?? []}
            folded=${panel.folded}
            onFold=${foldPanel}
            focusTerminal=${focusTerminal}
          />
        `
      }
      <div class="window-notices">
        <${LinkToasts} ...${links} />
        <${BrowserToasts} toasts=${browser.toasts} onShow=${browser.show} onDismiss=${browser.dismiss} />
        <div class="window-action-error">
          <${ActionError} text=${actionError} onDismiss=${() => setActionError('')} />
        </div>
      </div>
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
            key=${`${start.gateway}/${start.parent?.uid ?? ''}/${start.prompt ? 'prompt' : ''}`}
            core=${sessions}
            gateway=${start.gateway}
            label=${labelOf(overview, start.gateway)}
            parent=${start.parent}
            showPrompt=${start.prompt}
            onClose=${() => setStart(null)}
            onCreated=${(result) => created(start.gateway, result)}
          />
        `
      }
      ${
        ending &&
        html`
          <${EndDialog} gateways=${list} ending=${ending} onClose=${() => setEnding(null)} />
        `
      }
      ${
        helpOpen &&
        html`
          <${HelpSheet} keymap=${keymap.keymap} isMac=${platform} onClose=${() => setHelpOpen(false)} />
        `
      }
      ${
        palette === 'commands' &&
        html`
          <${CommandPalette}
            commands=${paletteCommands}
            sessions=${paletteSessions}
            onRun=${(id) => runCommand(id)}
            onPickSession=${showPicked}
            onClose=${() => setPalette(null)}
            isMac=${platform}
            keymap=${keymap.keymap}
          />
        `
      }
      ${
        palette === 'sessions' &&
        html`
          <${SessionSwitcher}
            sessions=${paletteSessions}
            onPickSession=${showPicked}
            onClose=${() => setPalette(null)}
            isMac=${platform}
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
