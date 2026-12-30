// The widgets of the session in the pane with the keyboard, in a column on the right. The widgets are the
// dashboard's, drawn by its own slot; which show and in which order comes from the gateway's settings and the
// session's layout. The app writes neither: a fold here lasts while the app runs.
import {html, useEffect, useMemo, useState, Button, Empty, IconButton, Loading, Stack} from 'devbox/ui';
import {WidgetSlot} from '/static/pages/widget-host.js';
import {levelOf, resolveLayout} from '/static/ui/session/layout-model.js';
import {errorOf} from '../sidebar/action-model.js';
import {keyOf} from '../sidebar/sidebar-model.js';
import {core as coreCalls} from './core.js';
import {panelContext, prefsIn} from './host.js';
import {copyable, notShown} from './panel-model.js';
import {bundledWidgets} from './scripts.js';

const prefs = prefsIn(() => window.localStorage);

/** The folds chosen in the app, by session and widget. */
const folds = new Map();

async function open(core, session) {
  const [opened, widgets] = await Promise.all([core.open(session), bundledWidgets()]);
  return {opened, widgets};
}

/** {value, error, retry} for the session's panel. An answer for a panel that is gone is dropped. */
function useOpened(core, session) {
  const [state, setState] = useState({value: null, error: ''});
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setState({value: null, error: ''});
    open(core, session).then(
      (value) => live && setState({value, error: ''}),
      (problem) => live && setState({value: null, error: errorOf(problem).message}),
    );
    return () => {
      live = false;
    };
  }, [attempt]);
  return {...state, retry: () => setAttempt((n) => n + 1)};
}

/** The layout in the session's meta, which the Work widget reads again as the dashboard does. */
function useLayoutOf(ctx) {
  const [layout, setLayout] = useState(() => ctx.meta.layout);
  useEffect(() => ctx.onMetaChange((meta) => setLayout(meta.layout)), [ctx]);
  return layout;
}

function useFolds(scope) {
  const [, redraw] = useState(0);
  const own = folds.get(scope) || {};
  const fold = (id, closed) => {
    folds.set(scope, {...folds.get(scope), [id]: closed});
    redraw((n) => n + 1);
  };
  return {own, fold};
}

/** The widgets that show, each with whether it is folded. */
function rowsOf(widgets, {node, layout, layouts, own}) {
  const level = levelOf((node.children || []).length > 0);
  const rows = resolveLayout(widgets, level, layout, layouts?.[level]);
  return rows.filter((row) => !row.hidden).map((row) => ({...row, closed: own[row.widget.id] ?? row.closed}));
}

function LeftOut({names}) {
  if (!names.length) return null;
  return html`
    <p class="dx-note">Not shown in the app: ${names.join(', ')}. The dashboard has them.</p>
  `;
}

function Widgets({core, session, node, nodes, value, focusTerminal}) {
  const {opened, widgets} = value;
  const host = useMemo(() => panelContext({core, session, opened, nodes, prefs, focusTerminal}), [opened]);
  useEffect(() => host.update(nodes), [host, nodes]);
  const layout = useLayoutOf(host.ctx);
  const {own, fold} = useFolds(host.ctx.scope);
  const rows = rowsOf(widgets, {node, layout, layouts: opened.layouts, own});
  return html`
    <${Stack}>
      ${rows.map(
        (row) => html`
          <${WidgetSlot}
            key=${row.widget.id}
            widget=${row.widget}
            base=${host.ctx}
            closed=${row.closed}
            onFold=${fold}
          />
        `,
      )}
      <${LeftOut} names=${notShown(opened.widgets)} />
    <//>
  `;
}

/** One session's panel. A new one is made for every session, so nothing of the last one stays. */
function SessionWidgets({core, session, node, nodes, focusTerminal}) {
  const {value, error, retry} = useOpened(core, session);
  if (error) {
    const again = html`
      <${Button} size="sm" onClick=${retry}>Try again<//>
    `;
    return html`
      <div role="alert"><${Empty} err title=${error} action=${again} /></div>
    `;
  }
  if (!value)
    return html`
      <${Loading} />
    `;
  return html`
    <${Widgets}
      core=${core}
      session=${session}
      node=${node}
      nodes=${nodes}
      value=${value}
      focusTerminal=${focusTerminal}
    />
  `;
}

/** The web view can't follow a link, and the core opens one only by the id an agent gave it. */
function useLinkCopy(core) {
  const [notice, setNotice] = useState('');
  const onClick = (event) => {
    const link = event.target.closest?.('a[href]');
    if (!link) return;
    event.preventDefault();
    const address = copyable(link.getAttribute('href'));
    if (!address) return setNotice('The app can’t open that link.');
    core.copy(address).then(
      () => setNotice(`Link copied: ${address}`),
      () => setNotice(`The link isn’t copied: ${address}`),
    );
  };
  return {notice, dismiss: () => setNotice(''), onClick};
}

function FoldedStrip({waiting, onUnfold}) {
  return html`
    <aside class="widgets-strip" aria-label="Session widgets">
      <${IconButton} icon="left" label="Show the widgets" onClick=${onUnfold} />
      ${
        waiting > 0 &&
        html`
          <span class="widgets-waiting" aria-label=${`${waiting} waiting for you`}>${waiting}</span>
        `
      }
    </aside>
  `;
}

/**
 * INFO is the focused session as `findNode` gives it, or null when the pane with the keyboard has none.
 * NODES are its gateway's sessions.
 */
export function WidgetPanel({info, nodes, folded, onFold, focusTerminal, core = coreCalls}) {
  const links = useLinkCopy(core);
  if (folded)
    return html`
      <${FoldedStrip} waiting=${info?.node.needs_open || 0} onUnfold=${() => onFold(false)} />
    `;
  const session = info && {gateway: info.gateway, uid: info.node.uid};
  return html`
    <aside class="widgets-panel" aria-label="Session widgets" onClick=${links.onClick} onAuxClick=${links.onClick}>
      <header class="widgets-head">
        <h2>${info ? info.node.title || info.node.name : 'Widgets'}</h2>
        <${IconButton} icon="right" label="Fold the widgets" onClick=${() => onFold(true)} />
      </header>
      <div class="widgets-body">
        ${
          session
            ? html`
                <${SessionWidgets}
                  key=${keyOf(session)}
                  core=${core}
                  session=${session}
                  node=${info.node}
                  nodes=${nodes}
                  focusTerminal=${focusTerminal}
                />
              `
            : html`
                <p class="dx-note">No session in this pane.</p>
              `
        }
      </div>
      <p class="dx-note widgets-notice" role="status" onDblClick=${links.dismiss}>${links.notice}</p>
    </aside>
  `;
}
