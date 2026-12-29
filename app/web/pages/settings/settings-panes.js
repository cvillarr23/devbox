// The Settings panes that aren't plain cards of fields: the service lists (Agents, Integrations), the
// default sidebar layout (Widgets) and restarting the gateway.
import {
  html,
  useState,
  useEffect,
  useRef,
  Section,
  ServiceList,
  ServiceRow,
  SortableList,
  Seg,
  Switch,
  Button,
  Badge,
  Empty,
} from 'devbox/ui';
import {resolveLayout, overrideOf, withFold, withHidden} from '../../ui/session/layout-model.js';
import {api} from './settings-api.js';
import {Fields} from './settings-fields.js';
import {Confirm, EnvironmentsSection, GitHubSection} from './settings-sections.js';
import {ProvidersSection} from './settings-providers.js';

const {SERVICE_LISTS, fieldsStatus} = window.devboxSettingsCategories;
const {LEVELS, widgetsFrom} = window.devboxSettingsWidgets;

// GET PATH once while the pane is shown: {data} or {error}, null while loading or without a PATH. An
// answer for a pane since closed, or for another PATH, is dropped.
function useLoad(path) {
  const [state, setState] = useState(null);
  useEffect(() => {
    setState(null);
    if (!path) return undefined;
    let live = true;
    api(path).then(
      (data) => live && setState({data}),
      (e) => live && setState({error: e.message}),
    );
    return () => {
      live = false;
    };
  }, [path]);
  return state;
}

function githubStatus(load) {
  if (!load) return null;
  if (load.error || (load.data.watcher && !load.data.watcher.ok)) return {text: "Can't read GitHub", tone: 'bad'};
  return load.data.logged_in ? {text: 'Signed in', tone: 'done'} : {text: 'Not signed in', tone: 'waiting'};
}

const agentStatus = (about, id) =>
  about.agents &&
  about.agents[id] &&
  (about.agents[id].installed ? {text: 'Installed', tone: 'done'} : {text: 'Not found', tone: ''});
const envSummary = (load) =>
  load && load.data ? `${load.data.length} target${load.data.length === 1 ? '' : 's'} new sessions can run on` : null;

// What one service row shows: {status, summary, body}. A row with no body is not a button.
function serviceView(card, {about, github, envs, onSave, onGithub}) {
  const fields =
    card.settings.length > 0 &&
    html`
      <${Fields} settings=${card.settings} onSave=${onSave} />
    `;
  if (card.service === 'agent') return {status: agentStatus(about, card.id), body: fields};
  if (card.service === 'github')
    return {
      status: githubStatus(github),
      summary: github && github.data && github.data.logged_in ? github.data.user : null,
      body: html`
        <${GitHubSection} onState=${onGithub} />
      `,
    };
  if (card.service === 'environments')
    return {
      summary: envSummary(envs),
      body: html`
        <${EnvironmentsSection} />
      `,
    };
  if (card.service === 'providers')
    return {
      body: html`
        <${ProvidersSection} />
      `,
    };
  if (card.service === 'peers') return {status: {text: 'Coming soon', tone: ''}};
  return {status: fieldsStatus(card), body: fields};
}

// CATEGORY's service cards as one list. OPEN is the row a deep link named; any row opens on its own.
export function ServicesPane({category, about, open, onSave}) {
  const services = category.cards.filter((card) => card.kind === 'service');
  const integrations = category.id === 'integrations';
  const [opened, setOpened] = useState(() => new Set(open ? [open] : []));
  useEffect(() => {
    if (open) setOpened((s) => new Set([...s, open]));
  }, [open]);
  const github = useLoad(integrations && '/api/github');
  const envs = useLoad(integrations && '/api/environments');
  const [live, setLive] = useState(null);
  const ctx = {about, github: live ? {data: live} : github, envs, onSave, onGithub: setLive};
  const toggle = (id) => (on) =>
    setOpened((s) => {
      const next = new Set(s);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  return html`
    <${ServiceList} title=${SERVICE_LISTS[category.id]}>
      ${services.map((card) => {
        const view = serviceView(card, ctx);
        return html`
          <${ServiceRow}
            key=${card.id}
            id=${'card-' + card.id}
            name=${card.title}
            icon=${card.icon}
            status=${view.status}
            summary=${view.summary || card.summary}
            open=${opened.has(card.id)}
            onToggle=${toggle(card.id)}
          >
            ${view.body || null}
          <//>
        `;
      })}
    <//>
  `;
}

// One widget in the list: its name and id, whether it starts folded, and whether it shows at all.
function WidgetRow({row, onFold, onShow}) {
  const {widget} = row;
  return html`
    <div class="wrow">
      <div class="wname">
        <span>
          <b>${widget.name}</b>
          ${' '}
          <code class="key">${widget.id}</code>
          ${
            !widget.builtIn &&
            html`
              ${' '}
              <${Badge}>not built in<//>
            `
          }
        </span>
        <label class="wfold">
          <${Switch}
            label=${'Start ' + widget.name + ' folded'}
            checked=${row.closed}
            disabled=${row.hidden}
            onChange=${onFold}
          />
          ${' '}Starts folded
        </label>
      </div>
      <${Switch} label=${'Show ' + widget.name} checked=${!row.hidden} onChange=${onShow} />
    </div>
  `;
}

// The user's default sidebar layout for each level, as a session's layout menu saves it (widgets.layout):
// the order, what shows and what starts folded. A session's own layout still wins over it. onSave
// resolves true once the write is saved.
export function WidgetsSection({stored, onSave}) {
  const files = useLoad('/api/widgets');
  const [level, setLevel] = useState('worker');
  // Edits not yet saved, by level, so a second quick edit builds on the first; a failed save drops its
  // edit and the stored layout shows again.
  const [local, setLocal] = useState({});
  useEffect(() => setLocal({}), [stored]);
  if (!files)
    return html`
      <${Section} title="Default sidebar layout" heading=${2}><${Empty} title="Loading…" /><//>
    `;
  if (files.error)
    return html`
      <${Section} title="Default sidebar layout" heading=${2}>
        <${Empty} err title=${'Could not list the widgets: ' + files.error} />
      <//>
    `;
  const widgets = widgetsFrom(files.data, stored);
  const mine = level in local ? local[level] : (stored || {})[level];
  const rows = resolveLayout(widgets, level, null, mine);
  const save = (next) => {
    const value = next && overrideOf(next);
    setLocal((l) => ({...l, [level]: value}));
    onSave({'widgets.layout': {[level]: value}}).then((ok) => {
      if (!ok)
        setLocal((l) => {
          const {[level]: _, ...rest} = l;
          return rest;
        });
    });
  };
  const move = (from, to) => {
    const next = rows.slice();
    next.splice(to, 0, next.splice(from, 1)[0]);
    save(next);
  };
  const items = rows.map((row) => ({id: row.widget.id, name: row.widget.name, row}));
  const labels = Object.fromEntries(LEVELS);
  return html`
    <${Section} title="Default sidebar layout" heading=${2}>
      <p class="dx-note">
        The widgets a session's sidebar shows, in order. A session's own layout menu can still change its own.
      </p>
      <div>
        <${Seg}
          label="Sessions"
          options=${LEVELS.map(([, text]) => text)}
          value=${labels[level]}
          onChange=${(text) => setLevel(LEVELS.find(([, t]) => t === text)[0])}
        />
      </div>
      <${SortableList}
        label=${'Widget order for ' + labels[level]}
        items=${items}
        onMove=${move}
        render=${({id, row}) => html`
          <${WidgetRow}
            row=${row}
            onFold=${(on) => save(withFold(rows, id, on))}
            onShow=${(on) => save(withHidden(rows, id, !on))}
          />
        `}
      />
      <div class="dx-actions">
        ${
          mine
            ? html`
                <${Button} size="sm" variant="ghost" onClick=${() => save(null)}>Reset to built-in order<//>
              `
            : html`
                <span class="dx-muted">Built-in order</span>
              `
        }
      </div>
    <//>
  `;
}

// Asks, then restarts the gateway and reloads the page once it is back; if it never seems to go down, after 20s.
export function Restarter({label = 'Restart gateway', size}) {
  const [asking, setAsking] = useState(false);
  const [status, setStatus] = useState('');
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  const restart = async () => {
    setAsking(false);
    try {
      await api('/api/settings/restart', 'POST', {});
    } catch (e) {
      return setStatus(e.message);
    }
    setStatus('Restarting...');
    const started = Date.now();
    let wentDown = false;
    const poll = async () => {
      try {
        if ((await fetch('/healthz', {cache: 'no-store'})).ok && (wentDown || Date.now() - started > 20000))
          return location.reload();
      } catch {
        wentDown = true;
      }
      if (Date.now() - started < 120000) timer.current = setTimeout(poll, 1500);
      else setStatus('The gateway did not come back; check its log.');
    };
    timer.current = setTimeout(poll, 1500);
  };
  return html`
    <${Button} size=${size} variant="danger" onClick=${() => setAsking(true)}>${label}<//>
    <span role="status" class="dx-muted">${status}</span>
    ${
      asking &&
      html`
        <${Confirm}
          title="Restart the gateway?"
          confirm="Restart"
          danger
          onYes=${restart}
          onNo=${() => setAsking(false)}
        >
          The dashboard reconnects in a few seconds; running sessions are kept.
        <//>
      `
    }
  `;
}

// The strip over the pane while a saved change waits for a restart, naming those settings.
export function RestartBanner({keys}) {
  return html`
    <span>
      Restart the gateway to
      apply${' '}${keys.map(
        (k, i) => html`
          ${i ? ', ' : ''}
          <code>${k}</code>
        `,
      )}.
    </span>
    <${Restarter} size="sm" />
  `;
}

export function RestartCard() {
  return html`
    <${Section} title="Restart gateway" heading=${2}>
      <p class="dx-note">Running sessions are kept; the dashboard reconnects in a few seconds.</p>
      <div class="dx-actions"><${Restarter} /></div>
    <//>
  `;
}
