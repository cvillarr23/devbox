// The app's window: the sessions and gateways in the sidebar and one session's terminal in the main area,
// built from the dashboard's components. The page never calls a gateway; see desktop/README.md.
import {html, render, useEffect, useState, Button, Empty, RailActions, RailGroup, Splitter} from 'devbox/ui';
import {logFrameTime} from './frame-time.js';
import {AddGateway} from './gateways/add-gateway.js';
import {core} from './gateways/core.js';
import {RemoveGateway, SignInAgain} from './gateways/gateway-dialogs.js';
import {GatewayList} from './gateways/gateway-list.js';
import {core as sessions} from './sidebar/core.js';
import {findSession, keyOf} from './sidebar/sidebar-model.js';
import {Sidebar, useSessions} from './sidebar/sidebar.js';
import {useSettings} from './settings/open.js';
import {SettingsPage} from './settings/settings-page.js';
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

/** The main area until a session is opened. */
function Welcome({overview, onAdd}) {
  if (!overview || overview.problem) return null;
  if (overview.gateways.length)
    return html`
      <${Empty} big title="Devbox Desktop" hint="Open a session to see its terminal." />
    `;
  return html`
    <${Empty}
      big
      title="Add your first gateway"
      hint="A gateway is the devbox server whose dashboard you open in the browser."
      action=${html`
        <${Button} variant="primary" onClick=${onAdd}>Add gateway<//>
      `}
    />
  `;
}

/** The main area under the terminals: the settings page, or the welcome until a session is open. */
function MainContent({settingsSection, onSection, onClose, overview, onOpenGateway, onAdd, hasCurrent}) {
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
  if (hasCurrent) return null;
  return html`
    <${Welcome} overview=${overview} onAdd=${onAdd} />
  `;
}

function Window() {
  const [width, setWidth] = useState(SIDEBAR.initial);
  const overview = useOverview();
  const gateways = useSessions();
  const {terminals, openSession} = useOpened(gateways);
  const {section: settingsSection, open: openSettings, close: closeSettings, setSection} = useSettings();
  const {current} = terminals;
  const [dialog, setDialog] = useState(null);
  const open = (name, gateway) => setDialog({view: DIALOGS[name], gateway});
  const showSession = (key) => {
    closeSettings();
    openSession(key);
  };
  const onKey = (key) => {
    const next = widthForKey(key, width);
    if (next !== null) setWidth(next);
    return next !== null;
  };
  return html`
    <div class="dx-panes app-window" style=${{'--rail-w': `${width}px`}}>
      <nav id="sidebar" class="dx-pane-rail" aria-label="Sessions and gateways">
        <${Sidebar} gateways=${gateways} openKey=${current && keyOf(current)} onOpen=${showSession} />
        <${RailGroup} label="Gateways">
          <${GatewayList} overview=${overview} onOpen=${open} />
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
            <${TerminalPanes} terminals=${terminals} shown=${settingsSection === null} onOpenSettings=${openSettings} />
          `
        }
        <${MainContent}
          settingsSection=${settingsSection}
          onSection=${setSection}
          onClose=${closeSettings}
          overview=${overview}
          onOpenGateway=${open}
          onAdd=${() => open('add')}
          hasCurrent=${!!current}
        />
      </main>
      ${
        dialog &&
        html`
          <${dialog.view} core=${core} gateway=${dialog.gateway} onClose=${() => setDialog(null)} />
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
