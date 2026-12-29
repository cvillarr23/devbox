// Settings sections that are more than registry fields: Updates, Telemetry and its collector, Environments, GitHub,
// Security, About.
// Each is a component; text from the server goes through htm, which escapes it.
import {
  html,
  useState,
  useEffect,
  useRef,
  Button,
  Badge,
  Field,
  Input,
  Textarea,
  Select,
  Switch,
  Cmd,
  List,
  Row,
  Modal,
  Overlay,
  Empty,
  usePoll,
} from 'devbox/ui';
import {api} from './settings-api.js';
import {UpdateBanner} from '../../ui/app/update-banner.js';
import {describe as describeUpdate} from '../../ui/app/update-model.js';
import {copyText} from '../../ui/base/cmd.js';
import {PushPreview} from './telemetry-preview.js';

const {rows: updateRows} = window.devboxSettingsUpdates;
const {
  rows: envRows,
  configFrom,
  testLines,
  nameTaken,
  providerOptions,
  linkLines,
  FIELDS,
  HINTS,
  PREFS,
} = window.devboxSettingsEnvironments;
const {view: telemetryView} = window.devboxSettingsTelemetry;
const {rows: collectorRows, nameError, pauseUntil, pauseNote, exportNote, PAUSES} = window.devboxSettingsCollector;
const {rows: githubRows, loginNote, envNote, canPush, otherRows, loggedOutOn, staleNote} = window.devboxSettingsGithub;

export function Pairs({pairs}) {
  return html`
    <${List}>
      ${pairs.map(
        ([name, value]) => html`
          <${Row} key=${name} title=${String(value)} meta=${name} />
        `,
      )}
    <//>
  `;
}

// A yes/no question in a modal; resolves through the two callbacks. `busy` holds the answer back while one is sent.
export function Confirm({title, children, confirm, danger, busy, onYes, onNo}) {
  return html`
    <${Overlay} onClose=${onNo}>
      <${Modal}
        title=${title}
        onClose=${onNo}
        footer=${html`
          <${Button} onClick=${onNo}>Cancel<//>
          <${Button} variant=${danger ? 'danger' : 'primary'} disabled=${busy} onClick=${onYes}>${confirm}<//>
        `}
      >
        ${children}
      <//>
    <//>
  `;
}

export function Status({status}) {
  return status
    ? html`
        <div role="status" class=${'dx-note' + (status.pending ? '' : status.err ? ' err' : ' ok')}>${status.text}</div>
      `
    : null;
}

export function UpdatesSection() {
  const [state, setState] = useState(null);
  const [error, setError] = useState('');
  const load = (refresh) =>
    api('/api/updates' + (refresh ? '?refresh=1' : '')).then(setState, (e) => setError(e.message));
  useEffect(() => {
    load(false);
  }, []);
  const check = (refresh) => {
    setError('');
    load(refresh);
  };
  if (!state)
    return error
      ? html`
          <${Empty}
            err
            title=${error}
            action=${html`
              <${Button} size="sm" onClick=${() => check(false)}>Retry<//>
            `}
          />
        `
      : html`
          <${Empty} title="Loading…" />
        `;
  return html`
    ${
      error &&
      html`
        <${Empty} err title=${error} />
      `
    }
    <${Pairs} pairs=${updateRows(state)} />
    <div><${Button} onClick=${() => check(true)}>Check now<//></div>
    <${UpdateBanner} d=${describeUpdate(state)} />
  `;
}

// The Send switch. It reads and writes /api/telemetry/consent, not a registry setting; an env value, DO_NOT_TRACK
// or a config lock decides instead and shows as "Set by ...".
export function TelemetrySection() {
  const [consent, setConsent] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [viewing, setViewing] = useState(false);
  // Loads and writes share one counter, so a load that was in flight never lands after a newer answer.
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    return api('/api/telemetry/consent').then(
      (c) => {
        if (mine === ticket.current) {
          setConsent(c);
          setError('');
        }
      },
      (e) => {
        if (mine === ticket.current) setError(e.message);
      },
    );
  };
  useEffect(() => {
    load();
    return () => {
      ++ticket.current;
    };
  }, []);
  const send = async (enabled) => {
    const mine = ++ticket.current;
    setBusy(true);
    setError('');
    try {
      const c = await api('/api/telemetry/consent', 'POST', {enabled});
      if (mine === ticket.current) setConsent(c);
    } catch (e) {
      if (mine === ticket.current) setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  if (!consent)
    return error
      ? html`
          <${Empty}
            err
            title=${error}
            action=${html`
              <${Button} size="sm" onClick=${load}>Retry<//>
            `}
          />
        `
      : html`
          <${Empty} title="Loading…" />
        `;
  const shown = telemetryView(consent);
  return html`
    ${
      error &&
      html`
        <${Empty} err title=${error} />
      `
    }
    <${Field} id="f-telemetry-send" label="Send anonymous usage data" hint=${shown.note}>
      <${Switch}
        id="f-telemetry-send"
        label="Send anonymous usage data"
        checked=${shown.checked}
        disabled=${shown.disabled || busy}
        onChange=${send}
      />
    <//>
    <div><${Button} onClick=${() => setViewing(true)}>View next push<//></div>
    ${
      viewing &&
      html`
        <${PushPreview} onClose=${() => setViewing(false)} />
      `
    }
  `;
}

// The collector: whether this gateway takes other installs' pushes, the installs that may push, and the controls
// it sends back, and the export token. Every write is a user action on /api/stats/collector, /api/stats/installs
// or /api/stats/export-token.
export function CollectorSection() {
  const [state, setState] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(null); // {kind: 'revoke' | 'forget' | 'revoke-export', name?}
  const [added, setAdded] = useState(null); // {name, token}: shown once, until Done
  const [exportToken, setExportToken] = useState(''); // shown once, until Done
  // Loads and writes share one counter, so an answer that a newer one superseded never lands.
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    return api('/api/stats/collector').then(
      (s) => {
        if (mine === ticket.current) {
          setState(s);
          setError('');
        }
      },
      (e) => {
        if (mine === ticket.current) setError(e.message);
      },
    );
  };
  useEffect(() => {
    load();
    return () => {
      ++ticket.current;
    };
  }, []);
  const write = async (label, request) => {
    const mine = ++ticket.current;
    setBusy(true);
    setError('');
    try {
      const next = await request();
      if (mine === ticket.current) setState(next);
    } catch (e) {
      if (mine === ticket.current) setError(label + ': ' + e.message);
    } finally {
      setBusy(false);
    }
  };
  const patch = (changes) => write('Save', () => api('/api/stats/collector', 'PATCH', changes));
  const add = (name) =>
    write('Add', async () => {
      const made = await api('/api/stats/installs', 'POST', {name});
      setAdded(made);
      return api('/api/stats/collector');
    });
  const createExport = () =>
    write('Create', async () => {
      setExportToken((await api('/api/stats/export-token', 'POST', {})).token);
      return api('/api/stats/collector');
    });
  const revokeExport = () => write('Revoke', () => api('/api/stats/export-token/revoke', 'POST', {}));
  const path = (name) => '/api/stats/installs/' + encodeURIComponent(name);
  const revoke = (name) => write('Revoke', () => api(path(name) + '/revoke', 'POST', {}));
  const forget = (name, keep) => write('Forget', () => api(path(name), 'DELETE', {keep_token: keep}));
  if (!state)
    return error
      ? html`
          <${Empty}
            err
            title=${error}
            action=${html`
              <${Button} size="sm" onClick=${load}>Retry<//>
            `}
          />
        `
      : html`
          <${Empty} title="Loading…" />
        `;
  const answer = (fn) => () => {
    const a = asking;
    setAsking(null);
    fn(a);
  };
  return html`
    <h3>Collector</h3>
    ${
      error &&
      html`
        <${Empty} err title=${error} />
      `
    }
    <${Field}
      id="f-collect"
      label="Collect from other installs"
      hint="Other gateways you run push their daily numbers here, as the installs below."
    >
      <${Switch}
        id="f-collect"
        label="Collect from other installs"
        checked=${state.collect}
        disabled=${busy}
        onChange=${(collect) => patch({collect})}
      />
    <//>
    <${InstallList} state=${state} busy=${busy} onAsk=${setAsking} />
    ${
      added
        ? html`
            <${AddedToken} added=${added} onDone=${() => setAdded(null)} />
          `
        : html`
            <${AddInstall} installs=${state.installs} busy=${busy} onAdd=${add} />
          `
    }
    <${Field} id="f-collect-pause" label="Pause senders" hint=${pauseNote(state.pause_until)}>
      <${Select}
        id="f-collect-pause"
        value=""
        disabled=${busy}
        options=${PAUSES.map(({value, label}) => ({value, label: value ? label : state.pause_until ? 'Resume now' : label}))}
        onChange=${(choice) => patch({pause_until: pauseUntil(choice, Date.now())})}
      />
    <//>
    <${Field}
      id="f-collect-schema"
      label="Lowest schema accepted"
      hint="A sender on an older catalog schema stops and asks to update devbox."
    >
      <${Select}
        id="f-collect-schema"
        value=${String(state.min_schema)}
        disabled=${busy || state.schemas.length < 2}
        options=${state.schemas.map(String)}
        onChange=${(value) => patch({min_schema: Number(value)})}
      />
    <//>
    <${ExportBlock}
      token=${exportToken}
      current=${state.export}
      busy=${busy}
      onCreate=${createExport}
      onRevoke=${() => setAsking({kind: 'revoke-export'})}
      onDone=${() => setExportToken('')}
    />
    ${
      asking &&
      asking.kind === 'revoke' &&
      html`
        <${Confirm}
          title=${'Revoke ' + asking.name + '?'}
          confirm="Revoke"
          danger
          onYes=${answer((a) => revoke(a.name))}
          onNo=${() => setAsking(null)}
        >
          Its next push is refused. The rows it already sent stay until you forget it.
        <//>
      `
    }
    ${
      asking &&
      asking.kind === 'forget' &&
      html`
        <${ForgetConfirm}
          asking=${asking}
          onYes=${(keep) => {
            setAsking(null);
            forget(asking.name, keep);
          }}
          onNo=${() => setAsking(null)}
        />
      `
    }
    ${
      asking &&
      asking.kind === 'revoke-export' &&
      html`
        <${Confirm}
          title="Revoke the export token?"
          confirm="Revoke"
          danger
          onYes=${answer(revokeExport)}
          onNo=${() => setAsking(null)}
        >
          Grafana stops reading until you give it a new token.
        <//>
      `
    }
  `;
}

function InstallList({state, busy, onAsk}) {
  if (!state.installs.length)
    return html`
      <p class="dx-note">No installs yet. Add one below, then pair that gateway with its token.</p>
    `;
  return html`
    <${List}>
      ${collectorRows(state.installs, Date.now()).map(
        (r) => html`
          <${Row}
            key=${r.name}
            title=${r.name}
            meta=${r.meta}
            trail=${html`
              <div class="dx-actions">
                ${
                  r.token &&
                  html`
                    <${Button}
                      size="sm"
                      disabled=${busy}
                      aria-label=${'Revoke ' + r.name}
                      onClick=${() => onAsk({kind: 'revoke', name: r.name})}
                    >
                      Revoke
                    <//>
                  `
                }
                <${Button}
                  size="sm"
                  variant="danger"
                  disabled=${busy}
                  aria-label=${'Forget ' + r.name}
                  onClick=${() => onAsk({kind: 'forget', name: r.name})}
                >
                  Forget
                <//>
              </div>
            `}
          />
        `,
      )}
    <//>
  `;
}

function AddInstall({installs, busy, onAdd}) {
  const [name, setName] = useState('');
  const problem = nameError(name, installs);
  const submit = (event) => {
    event.preventDefault();
    if (name && !problem) {
      onAdd(name);
      setName('');
    }
  };
  return html`
    <form onSubmit=${submit}>
      <${Field}
        id="f-collect-add"
        label="Add an install"
        hint="1-32 lowercase letters, digits and dashes."
        error=${problem}
      >
        <${Input} id="f-collect-add" value=${name} placeholder="laptop" onInput=${setName} />
      <//>
      <div class="dx-actions"><${Button} type="submit" disabled=${busy || !name || !!problem}>Add install<//></div>
    </form>
  `;
}

function AddedToken({added, onDone}) {
  return html`
    <div role="status">
      <p class="dx-note">
        Push token for${' '}
        <strong>${added.name}</strong>
        . It is shown only this once: pair that gateway with it and this gateway's URL.
      </p>
      <${Cmd} text=${added.token} label=${'Copy the push token for ' + added.name} />
      <div class="dx-actions"><${Button} onClick=${onDone}>Done<//></div>
    </div>
  `;
}

// The export token for Grafana: create it, see it once, or revoke it. No Field here: its label would replace the
// button's own accessible name.
function ExportBlock({token, current, busy, onCreate, onRevoke, onDone}) {
  if (token)
    return html`
      <div role="status">
        <p class="dx-note">
          Export token. It is shown only this once: give it to Grafana's datasource as a secret. It can only read these
          numbers.
        </p>
        <${Cmd} text=${token} label="Copy the export token" />
        <div class="dx-actions"><${Button} onClick=${onDone}>Done<//></div>
      </div>
    `;
  return html`
    <p class="dx-note">
      <strong>Export for Grafana.</strong>
      ${' '}${exportNote(current, Date.now())}
    </p>
    <div class="dx-actions">
      ${
        current
          ? html`
              <${Button} variant="danger" disabled=${busy} onClick=${onRevoke}>Revoke export token<//>
            `
          : html`
              <${Button} disabled=${busy} onClick=${onCreate}>Create export token<//>
            `
      }
    </div>
  `;
}

function ForgetConfirm({asking, onYes, onNo}) {
  const [keep, setKeep] = useState(false);
  return html`
    <${Confirm} title=${'Forget ' + asking.name + '?'} confirm="Forget" danger onYes=${() => onYes(keep)} onNo=${onNo}>
      <p>Its rows are deleted. This can't be undone.</p>
      <${Field} id="f-forget-keep" label="Keep its token" hint="It keeps pushing, starting from new rows.">
        <${Switch} id="f-forget-keep" label="Keep its token" checked=${keep} onChange=${setKeep} />
      <//>
    <//>
  `;
}

// The one-time code of a pending GitHub login and where to enter it.
function DeviceCode({login}) {
  return html`
    <div class="dx-actions">
      <span class="dx-note">
        Enter this code at${' '}
        <a href=${login.verification_uri} target="_blank" rel="noopener noreferrer">${login.verification_uri}</a>
      </span>
      <${Cmd} text=${login.user_code} label="Copy code" />
    </div>
  `;
}

// Targets that may still hold the login although no environment names them, so Log out cannot reach them.
function StaleTargets({stale, disabled, onForget}) {
  const [asking, setAsking] = useState(null);
  return html`
    ${stale.map(
      (old) => html`
        <div class="dx-actions" key=${old.environment + ' ' + old.target}>
          <span role="status" class="dx-note err">${staleNote(old)}</span>
          <${Button}
            size="sm"
            aria-label=${'Forget ' + old.target}
            disabled=${disabled}
            onClick=${() => setAsking(old)}
          >
            Forget
          <//>
        </div>
      `,
    )}
    ${
      asking &&
      html`
        <${Confirm}
          title=${'Forget ' + asking.target + '?'}
          confirm="Forget"
          danger
          onYes=${() => {
            setAsking(null);
            onForget(asking);
          }}
          onNo=${() => setAsking(null)}
        >
          devbox stops warning about it. The token stays there unless you ran gh auth logout on it.
        <//>
      `
    }
  `;
}

// The remote environments besides the default one, each with the action that gives it the gateway's login.
function OtherEnvironments({rows, disabled, onSend}) {
  if (!rows.length) return null;
  return html`
    <p class="dx-note">Other environments</p>
    <${List}>
      ${rows.map(
        ({environment, meta, action}) => html`
          <${Row}
            key=${environment}
            title=${environment}
            meta=${meta}
            trail=${html`
              <${Button}
                size="sm"
                aria-label=${action + ' to ' + environment}
                disabled=${disabled}
                onClick=${() => onSend(environment)}
              >
                ${action}
              <//>
            `}
          />
        `,
      )}
    <//>
  `;
}

// The gateway's gh login. The gateway runs gh's device flow; the browser only sees the one-time code,
// the URL to enter it at and a status, never the token.
// onState(status) hears each status this section shows, so a row around it can follow a login or logout.
export function GitHubSection({onState} = {}) {
  const [state, setState] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  // What the last logout could not reach; the status polls say nothing about other environments.
  const [leftover, setLeftover] = useState('');
  // Loads and writes share one counter, so a status that was in flight never lands after a newer answer.
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    return api('/api/github').then(
      (s) => {
        if (mine === ticket.current) {
          setState(s);
          setError('');
        }
      },
      (e) => {
        if (mine === ticket.current) setError(e.message);
      },
    );
  };
  useEffect(() => {
    if (state && onState) onState(state);
  }, [state]);
  const login = (state && state.login) || {state: 'idle'};
  const pending = login.state === 'pending';
  usePoll(load, pending ? 3000 : 60000);
  const start = async () => {
    // Open the tab inside the click so popup blockers allow it, then point it at the verification URL.
    const tab = window.open('', '_blank');
    setBusy(true);
    setError('');
    setLeftover('');
    try {
      const progress = await api('/api/github/login', 'POST', {});
      ++ticket.current;
      setState((s) => ({...s, login: progress}));
      copyText(progress.user_code);
      if (tab) {
        tab.opener = null;
        tab.location = progress.verification_uri;
      }
    } catch (e) {
      if (tab) tab.close();
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  // With no environment, the default one. A failed send may still have changed which environments receive
  // the login, so the status is read again.
  const push = async (environment) => {
    setBusy(true);
    setError('');
    setLeftover('');
    try {
      const t = await api('/api/github/push', 'POST', environment ? {environment} : {});
      ++ticket.current;
      setState((s) => ({...s, ...t}));
    } catch (e) {
      await load();
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const logout = async () => {
    setAsking(false);
    setBusy(true);
    setError('');
    try {
      const s = await api('/api/github/logout', 'POST', {});
      ++ticket.current;
      setState(s);
      setLeftover(Object.values(s.other_errors || {}).join('; '));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  // The response lists what is still stale, and nothing when the list is empty.
  const forget = async (old) => {
    setBusy(true);
    setError('');
    try {
      const t = await api('/api/github/forget', 'POST', old);
      ++ticket.current;
      setState((s) => ({...s, stale: t.stale}));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  if (!state)
    return error
      ? html`
          <${Empty}
            err
            title=${error}
            action=${html`
              <${Button} size="sm" onClick=${load}>Retry<//>
            `}
          />
        `
      : html`
          <${Empty} title="Loading…" />
        `;
  const locked = Boolean(state.env_token);
  const problem = error || state.error;
  return html`
    <${Pairs} pairs=${githubRows(state)} />
    ${
      pending &&
      html`
        <${DeviceCode} login=${login} />
      `
    }
    <div class="dx-actions">
      <${Button}
        variant=${state.logged_in ? '' : 'primary'}
        loading=${busy}
        disabled=${locked || pending}
        onClick=${start}
      >
        ${state.logged_in ? 'Log in again' : 'Log in to GitHub'}
      <//>
      ${
        canPush(state) &&
        html`
          <${Button} loading=${busy} onClick=${() => push()}>Copy login to ${state.target.environment}<//>
        `
      }
      ${
        state.logged_in &&
        html`
          <${Button} variant="danger" disabled=${locked || busy} onClick=${() => setAsking(true)}>Log out<//>
        `
      }
      ${
        problem &&
        html`
          <${Button} variant="ghost" onClick=${load}>Check again<//>
        `
      }
    </div>
    ${
      locked &&
      html`
        <p class="dx-note">${envNote(state)}</p>
      `
    }
    <${Status} status=${problem || leftover ? {text: problem || leftover, err: true} : loginNote(login)} />
    <${StaleTargets} stale=${state.stale || []} disabled=${busy} onForget=${forget} />
    <${OtherEnvironments} rows=${otherRows(state)} disabled=${!state.logged_in || busy || pending} onSend=${push} />
    ${
      asking &&
      html`
        <${Confirm} title="Log out of GitHub?" confirm="Log out" danger onYes=${logout} onNo=${() => setAsking(false)}>
          gh on the gateway${loggedOutOn(state)} forgets its github.com accounts. The PR watcher and wait-ci stop
          working until you log in again. The token itself stays valid until you revoke it on github.com.
        <//>
      `
    }
  `;
}

export function SecuritySection({about}) {
  const [asking, setAsking] = useState(false);
  const [status, setStatus] = useState(null);
  const rotate = async () => {
    setAsking(false);
    try {
      await api('/api/settings/rotate-token', 'POST', {});
      setStatus({text: 'Token rotated. This browser stays signed in.'});
    } catch (e) {
      setStatus({text: e.message, err: true});
    }
  };
  return html`
    <${Pairs}
      pairs=${[
        ['Auth mode', about.auth_mode],
        ['User actions', about.user_actions],
        ['Token-only listener', about.token_port ? 'on' : 'off'],
      ]}
    />
    ${
      about.token_login &&
      html`
        <div><${Button} variant="danger" onClick=${() => setAsking(true)}>Rotate access token<//></div>
      `
    }
    <${Status} status=${status} />
    ${
      asking &&
      html`
        <${Confirm}
          title="Rotate the access token?"
          confirm="Rotate"
          danger
          onYes=${rotate}
          onNo=${() => setAsking(false)}
        >
          Every other signed-in browser and device has to sign in again with the new token from the token file.
        <//>
      `
    }
  `;
}

export function AboutSection({about}) {
  const [output, setOutput] = useState(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    try {
      setOutput(JSON.stringify(await api('/api/doctor'), null, 2));
    } catch (e) {
      setOutput(e.message);
    }
    setBusy(false);
  };
  return html`
    <${Pairs}
      pairs=${[
        ['Version', about.version],
        ['Install', about.install],
        ['Log', about.logs],
      ]}
    />
    <div><${Button} loading=${busy} onClick=${run}>Run doctor<//></div>
    ${
      output !== null &&
      html`
        <pre class="dx-out">${output}</pre>
      `
    }
  `;
}

// One environment: what it is, where it comes from, and its actions with one output area.
function EnvItem({env, files, onEdit, onListing}) {
  const [status, setStatus] = useState(null);
  const [output, setOutput] = useState('');
  const [asking, setAsking] = useState(null);
  const path = `/api/environments/${encodeURIComponent(env.name)}`;
  const busy = useRef(false);
  // One action at a time per environment: a second click while one runs is ignored.
  const run = async (label, fn) => {
    if (busy.current) return;
    busy.current = true;
    setStatus({text: label + '...', pending: true});
    try {
      await fn();
      setStatus(null);
    } catch (e) {
      setStatus({text: label + ': ' + e.message, err: true});
    }
    busy.current = false;
  };
  const bootstrap = () =>
    run('Bootstrap', async () => setOutput((await api(path + '/bootstrap', 'POST', {})).message || 'Bootstrapped.'));
  const remove = () => run('Remove', async () => onListing(await api(path, 'DELETE')));
  const details = envRows(env);
  const dashboard = env.source === 'dashboard';
  return html`
    <div data-env=${env.name}>
      <${Row}
        title=${env.name}
        meta=${html`
          <${Badge}>${env.type}<//>
          ${' '}
          <${Badge} tone=${dashboard ? 'accent' : ''}>${env.source}<//>
          ${
            env.default &&
            html`
              ${' '}
              <${Badge}>default<//>
            `
          }${
            env.shadows &&
            html`
              ${' '}
              <${Badge}>replaces the file's entry<//>
            `
          }
        `}
      />
      ${
        details.length > 0 &&
        html`
          <${Pairs} pairs=${details} />
        `
      }
      ${
        env.type !== 'local' &&
        !dashboard &&
        html`
          <div class="dx-note">
            From ${files.base || 'the environments file'}; edit it there, or Copy to edit to save a replacement in the
            dashboard's file.
          </div>
        `
      }
      <div class="dx-actions">
        ${
          env.type !== 'local' &&
          html`
            <${Button}
              size="sm"
              onClick=${() => run('Test', async () => setOutput(testLines(await api(path + '/test', 'POST', {}))))}
            >
              Test
            <//>
            <${Button} size="sm" onClick=${() => setAsking('bootstrap')}>Bootstrap<//>
          `
        }
        <${Button}
          size="sm"
          onClick=${() => run('Doctor', async () => setOutput(JSON.stringify(await api(path + '/doctor'), null, 2)))}
        >
          Doctor
        <//>
        ${
          env.type === 'local'
            ? html`
                <${Button} size="sm" onClick=${() => onEdit(env)}>Edit<//>
              `
            : dashboard
              ? html`
                  <${Button} size="sm" onClick=${() => onEdit(env)}>Edit<//>
                  <${Button} size="sm" variant="danger" onClick=${() => setAsking('remove')}>Remove<//>
                `
              : html`
                  <${Button} size="sm" onClick=${() => onEdit(env)}>Copy to edit<//>
                `
        }
      </div>
      <${Status} status=${status} />
      ${
        output &&
        html`
          <pre class="dx-out">${output}</pre>
        `
      }
      ${
        asking === 'bootstrap' &&
        html`
          <${Confirm}
            title=${'Bootstrap ' + env.name + '?'}
            confirm="Bootstrap"
            onYes=${() => {
              setAsking(null);
              bootstrap();
            }}
            onNo=${() => setAsking(null)}
          >
            It installs the devbox helper, agent hooks and MCP server in your home directory on the target.
          <//>
        `
      }
      ${
        asking === 'remove' &&
        html`
          <${Confirm}
            title=${'Remove ' + env.name + '?'}
            confirm="Remove"
            danger
            onYes=${() => {
              setAsking(null);
              remove();
            }}
            onNo=${() => setAsking(null)}
          >
            ${env.shadows ? 'The entry in the environments file takes its place again.' : 'This environment is removed from the dashboard.'}
          <//>
        `
      }
    </div>
  `;
}

const PREF_OPTIONS = [
  {value: '', label: 'Gateway default'},
  {value: 'on', label: 'On'},
  {value: 'off', label: 'Off'},
];
const prefOf = (c, key) => (typeof c[key] === 'boolean' ? (c[key] ? 'on' : 'off') : '');

// The add/edit form. NAME is fixed when editing; Copy to edit keeps the name so the copy replaces the file's entry.
// The built-in local environment shows only its default provider.
function EnvEditor({env, listing, providers, onSaved, onCancel}) {
  const c = env ? env.config : {type: 'ssh'};
  const [values, setValues] = useState(() => ({
    name: env ? env.name : '',
    type: c.type,
    path: (c.path || []).join('\n'),
    links: linkLines(c.links),
    auto_bootstrap: !!c.auto_bootstrap,
    ...Object.fromEntries(
      Object.values(FIELDS)
        .flat()
        .map((k) => [k, c[k] || '']),
    ),
    ...Object.fromEntries(PREFS.map(([k]) => [k, prefOf(c, k)])),
    default_provider: c.default_provider || '',
  }));
  const [status, setStatus] = useState(null);
  const set = (key) => (value) => setValues((v) => ({...v, [key]: value}));
  const submit = async (event) => {
    event.preventDefault();
    const target = values.name.trim();
    if (!env && nameTaken(listing, target))
      return setStatus({text: `${target} already exists; edit it instead, or choose another name.`, err: true});
    try {
      onSaved(
        await api(
          `/api/environments/${encodeURIComponent(target)}${env ? '' : '?create=1'}`,
          'PUT',
          configFrom(values),
        ),
        target,
      );
    } catch (e) {
      setStatus({text: e.message, err: true});
    }
  };
  const text = (key, label, hint) => html`
    <${Field} id=${'env-' + key} label=${label} hint=${hint}>
      <${Input} id=${'env-' + key} value=${values[key]} onInput=${set(key)} />
    <//>
  `;
  const provider = html`
    <${Field}
      id="env-provider"
      label="Default provider"
      hint="What new sessions here use unless the spawn picks another"
    >
      <${Select}
        id="env-provider"
        value=${values.default_provider}
        options=${providerOptions(providers, values.default_provider)}
        onChange=${set('default_provider')}
      />
    <//>
  `;
  const actions = html`
    <div class="dx-actions">
      <${Button} variant="primary" type="submit">Save<//>
      <${Button} onClick=${onCancel}>Cancel<//>
    </div>
    <${Status} status=${status} />
  `;
  if (values.type === 'local')
    return html`
      <form onSubmit=${submit}>
        <h3>Edit ${env.name}</h3>
        ${provider}${actions}
      </form>
    `;
  return html`
    <form onSubmit=${submit}>
      <h3>${env ? 'Edit ' + env.name : 'Add an environment'}</h3>
      <${Field} id="env-name" label="Name" hint="Letters, digits, - and _">
        <${Input} id="env-name" value=${values.name} disabled=${!!env} onInput=${set('name')} />
      <//>
      <${Field} id="env-type" label="Type">
        <${Select}
          id="env-type"
          value=${values.type}
          disabled=${!!env}
          options=${['ssh', 'kubernetes']}
          onChange=${set('type')}
        />
      <//>
      ${FIELDS[values.type].map(
        (key) => html`
          <div key=${key}>${text(key, key, HINTS[key])}</div>
        `,
      )}
      <${Field}
        id="env-path"
        label="path"
        hint="Directories put ahead of PATH on the target, one per line (e.g. /opt/homebrew/bin on a Mac)"
      >
        <${Textarea} id="env-path" rows=${2} value=${values.path} onInput=${set('path')} />
      <//>
      ${
        values.type === 'kubernetes' &&
        html`
          <${Field}
            id="env-links"
            label="links"
            hint="Shown on each session's page, one 'Label = URL' per line. The URL may use {namespace}, {pod}, {container}, {context}, {environment} and {session}"
          >
            <${Textarea} id="env-links" rows=${3} value=${values.links} onInput=${set('links')} />
          <//>
        `
      }
      <${Field}
        id="env-auto"
        label="auto_bootstrap"
        hint="Reinstall the helper when it is another release. It writes agent hooks into your home on the target."
      >
        <${Switch}
          id="env-auto"
          label="auto_bootstrap"
          checked=${values.auto_bootstrap}
          onChange=${set('auto_bootstrap')}
        />
      <//>
      ${PREFS.map(
        ([key, label]) => html`
          <${Field} key=${key} id=${'env-' + key} label=${label} hint="Set when this target is bootstrapped">
            <${Select} id=${'env-' + key} value=${values[key]} options=${PREF_OPTIONS} onChange=${set(key)} />
          <//>
        `,
      )}
      ${provider}${actions}
    </form>
  `;
}

export function EnvironmentsSection() {
  const [listing, setListing] = useState(null);
  const [files, setFiles] = useState({});
  const [editing, setEditing] = useState(undefined); // undefined: closed, null: adding, env: editing
  const [error, setError] = useState('');
  const [providers, setProviders] = useState([]);
  useEffect(() => {
    Promise.all([api('/api/settings/about').catch(() => ({})), api('/api/environments')]).then(
      ([about, list]) => {
        setFiles({base: about.environments_file, local: about.environments_local_file});
        setListing(list);
      },
      (e) => setError(e.message),
    );
  }, []);
  // Read when the editor opens, so a provider added below a moment ago is a choice; an answer for an editor since closed is dropped.
  useEffect(() => {
    if (editing === undefined) return undefined;
    let live = true;
    api('/api/providers').then(
      (r) => live && setProviders(r.providers.filter((p) => !p.error)),
      () => {},
    );
    return () => {
      live = false;
    };
  }, [editing]);
  if (error)
    return html`
      <${Empty} err title=${error} />
    `;
  if (!listing)
    return html`
      <${Empty} title="Loading…" />
    `;
  const where = files.local ? `Added and edited environments are saved in ${files.local}.` : '';
  // A saved remote target runs Test, its first action; the local environment has nothing to test.
  const saved = (next, name) => {
    setListing(next);
    setEditing(undefined);
    if (name !== 'local')
      setTimeout(() => document.querySelector(`[data-env="${CSS.escape(name)}"] button`)?.click(), 0);
  };
  return html`
    <p class="dx-note">
      Targets new sessions can run on. ${where} Changes apply to new sessions at once; running sessions keep their
      connection.
    </p>
    <${List}>
      ${listing.map(
        (env) => html`
          <${EnvItem} key=${env.name} env=${env} files=${files} onEdit=${setEditing} onListing=${setListing} />
        `,
      )}
    <//>
    ${
      editing === undefined
        ? html`
            <div><${Button} onClick=${() => setEditing(null)}>Add environment<//></div>
          `
        : html`
            <${EnvEditor}
              key=${editing ? 'edit:' + editing.name : 'add'}
              env=${editing}
              listing=${listing}
              providers=${providers}
              onSaved=${saved}
              onCancel=${() => setEditing(undefined)}
            />
          `
    }
  `;
}
