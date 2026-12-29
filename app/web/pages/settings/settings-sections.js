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
  const footer = html`
    <${Button} onClick=${onNo}>Cancel<//>
    <${Button} variant=${danger ? 'danger' : 'primary'} disabled=${busy} onClick=${onYes}>${confirm}<//>
  `;
  return html`
    <${Overlay} onClose=${onNo}>
      <${Modal} title=${title} onClose=${onNo} footer=${footer}>${children}<//>
    <//>
  `;
}

function statusTone(status) {
  if (status.pending) return '';
  return status.err ? ' err' : ' ok';
}

export function Status({status}) {
  if (!status) return null;
  return html`
    <div role="status" class=${'dx-note' + statusTone(status)}>${status.text}</div>
  `;
}

// A read that failed, with a button that tries it again.
export function LoadError({error, onRetry}) {
  const retry = html`
    <${Button} size="sm" onClick=${onRetry}>Retry<//>
  `;
  return html`
    <${Empty} err title=${error} action=${retry} />
  `;
}

// What a section shows until its data is here.
export function Loading({error, onRetry}) {
  if (error)
    return html`
      <${LoadError} error=${error} onRetry=${onRetry} />
    `;
  return html`
    <${Empty} title="Loading…" />
  `;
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
    return html`
      <${Loading} error=${error} onRetry=${() => check(false)} />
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
    return html`
      <${Loading} error=${error} onRetry=${load} />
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
    return html`
      <${Loading} error=${error} onRetry=${load} />
    `;
  const answered = (action) => {
    setAsking(null);
    action();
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
    <${PauseField} until=${state.pause_until} busy=${busy} onPatch=${patch} />
    <${SchemaField} state=${state} busy=${busy} onPatch=${patch} />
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
      html`
        <${CollectorConfirm}
          asking=${asking}
          onRevoke=${() => answered(() => revoke(asking.name))}
          onForget=${(keep) => answered(() => forget(asking.name, keep))}
          onRevokeExport=${() => answered(revokeExport)}
          onNo=${() => setAsking(null)}
        />
      `
    }
  `;
}

// The Pause senders choices; the empty one is Resume now while a pause is on.
const pauseOptions = (paused) =>
  PAUSES.map(({value, label}) => ({value, label: !value && paused ? 'Resume now' : label}));

function PauseField({until, busy, onPatch}) {
  return html`
    <${Field} id="f-collect-pause" label="Pause senders" hint=${pauseNote(until)}>
      <${Select}
        id="f-collect-pause"
        value=""
        disabled=${busy}
        options=${pauseOptions(until)}
        onChange=${(choice) => onPatch({pause_until: pauseUntil(choice, Date.now())})}
      />
    <//>
  `;
}

function SchemaField({state, busy, onPatch}) {
  return html`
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
        onChange=${(value) => onPatch({min_schema: Number(value)})}
      />
    <//>
  `;
}

// The question for ASKING, {kind: 'revoke' | 'forget' | 'revoke-export', name?}.
function CollectorConfirm({asking, onRevoke, onForget, onRevokeExport, onNo}) {
  if (asking.kind === 'forget')
    return html`
      <${ForgetConfirm} asking=${asking} onYes=${onForget} onNo=${onNo} />
    `;
  if (asking.kind === 'revoke') {
    return html`
      <${Confirm} title=${'Revoke ' + asking.name + '?'} confirm="Revoke" danger onYes=${onRevoke} onNo=${onNo}>
        Its next push is refused. The rows it already sent stay until you forget it.
      <//>
    `;
  }
  return html`
    <${Confirm} title="Revoke the export token?" confirm="Revoke" danger onYes=${onRevokeExport} onNo=${onNo}>
      Grafana stops reading until you give it a new token.
    <//>
  `;
}

function InstallList({state, busy, onAsk}) {
  if (!state.installs.length)
    return html`
      <p class="dx-note">No installs yet. Add one below, then pair that gateway with its token.</p>
    `;
  const installs = collectorRows(state.installs, Date.now());
  return html`
    <${List}>
      ${installs.map(
        (install) => html`
          <${InstallRow} key=${install.name} install=${install} busy=${busy} onAsk=${onAsk} />
        `,
      )}
    <//>
  `;
}

function InstallRow({install, busy, onAsk}) {
  const {name, meta, token} = install;
  const revoke = html`
    <${Button} size="sm" disabled=${busy} aria-label=${'Revoke ' + name} onClick=${() => onAsk({kind: 'revoke', name})}>
      Revoke
    <//>
  `;
  const actions = html`
    <div class="dx-actions">
      ${token && revoke}
      <${Button}
        size="sm"
        variant="danger"
        disabled=${busy}
        aria-label=${'Forget ' + name}
        onClick=${() => onAsk({kind: 'forget', name})}
      >
        Forget
      <//>
    </div>
  `;
  return html`
    <${Row} title=${name} meta=${meta} trail=${actions} />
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
  const action = current
    ? html`
        <${Button} variant="danger" disabled=${busy} onClick=${onRevoke}>Revoke export token<//>
      `
    : html`
        <${Button} disabled=${busy} onClick=${onCreate}>Create export token<//>
      `;
  return html`
    <p class="dx-note">
      <strong>Export for Grafana.</strong>
      ${' '}${exportNote(current, Date.now())}
    </p>
    <div class="dx-actions">${action}</div>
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
  const forget = () => {
    setAsking(null);
    onForget(asking);
  };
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
          onYes=${forget}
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
  const item = ({environment, meta, action}) => {
    const send = html`
      <${Button}
        size="sm"
        aria-label=${action + ' to ' + environment}
        disabled=${disabled}
        onClick=${() => onSend(environment)}
      >
        ${action}
      <//>
    `;
    return html`
      <${Row} key=${environment} title=${environment} meta=${meta} trail=${send} />
    `;
  };
  return html`
    <p class="dx-note">Other environments</p>
    <${List}>${rows.map(item)}<//>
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
    return html`
      <${Loading} error=${error} onRetry=${load} />
    `;
  const locked = Boolean(state.env_token);
  const problem = error || state.error;
  const failure = problem || leftover;
  const status = failure ? {text: failure, err: true} : loginNote(login);
  return html`
    <${Pairs} pairs=${githubRows(state)} />
    ${
      pending &&
      html`
        <${DeviceCode} login=${login} />
      `
    }
    <${GitHubActions}
      state=${state}
      busy=${busy}
      locked=${locked}
      pending=${pending}
      problem=${problem}
      onLogin=${start}
      onPush=${() => push()}
      onLogout=${() => setAsking(true)}
      onCheck=${load}
    />
    ${
      locked &&
      html`
        <p class="dx-note">${envNote(state)}</p>
      `
    }
    <${Status} status=${status} />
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

// The login's buttons. A token from the environment (LOCKED) can't be changed from here.
function GitHubActions({state, busy, locked, pending, problem, onLogin, onPush, onLogout, onCheck}) {
  const loggedIn = state.logged_in;
  return html`
    <div class="dx-actions">
      <${Button} variant=${loggedIn ? '' : 'primary'} loading=${busy} disabled=${locked || pending} onClick=${onLogin}>
        ${loggedIn ? 'Log in again' : 'Log in to GitHub'}
      <//>
      ${
        canPush(state) &&
        html`
          <${Button} loading=${busy} onClick=${onPush}>Copy login to ${state.target.environment}<//>
        `
      }
      ${
        loggedIn &&
        html`
          <${Button} variant="danger" disabled=${locked || busy} onClick=${onLogout}>Log out<//>
        `
      }
      ${
        problem &&
        html`
          <${Button} variant="ghost" onClick=${onCheck}>Check again<//>
        `
      }
    </div>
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
  const facts = [
    ['Auth mode', about.auth_mode],
    ['User actions', about.user_actions],
    ['Token-only listener', about.token_port ? 'on' : 'off'],
  ];
  return html`
    <${Pairs} pairs=${facts} />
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
  const facts = [
    ['Version', about.version],
    ['Install', about.install],
    ['Log', about.logs],
  ];
  return html`
    <${Pairs} pairs=${facts} />
    <div><${Button} loading=${busy} onClick=${run}>Run doctor<//></div>
    ${
      output !== null &&
      html`
        <pre class="dx-out">${output}</pre>
      `
    }
  `;
}

const isRemote = (env) => env.type !== 'local';
const isFromDashboard = (env) => env.source === 'dashboard';
const asJson = (value) => JSON.stringify(value, null, 2);

function EnvBadges({env}) {
  const isDefault = html`
    ${' '}
    <${Badge}>default<//>
  `;
  const replaces = html`
    ${' '}
    <${Badge}>replaces the file's entry<//>
  `;
  return html`
    <${Badge}>${env.type}<//>
    ${' '}
    <${Badge} tone=${isFromDashboard(env) ? 'accent' : ''}>${env.source}<//>
    ${env.default && isDefault}${env.shadows && replaces}
  `;
}

// An entry of the environments file can only be copied; one of the dashboard's own can also be removed.
function EnvActions({env, onTest, onDoctor, onEdit, onAsk}) {
  const editable = !isRemote(env) || isFromDashboard(env);
  const removable = isRemote(env) && isFromDashboard(env);
  const remoteActions = html`
    <${Button} size="sm" onClick=${onTest}>Test<//>
    <${Button} size="sm" onClick=${() => onAsk('bootstrap')}>Bootstrap<//>
  `;
  return html`
    <div class="dx-actions">
      ${isRemote(env) && remoteActions}
      <${Button} size="sm" onClick=${onDoctor}>Doctor<//>
      <${Button} size="sm" onClick=${() => onEdit(env)}>${editable ? 'Edit' : 'Copy to edit'}<//>
      ${
        removable &&
        html`
          <${Button} size="sm" variant="danger" onClick=${() => onAsk('remove')}>Remove<//>
        `
      }
    </div>
  `;
}

// The question before ACTION, 'bootstrap' or 'remove'.
function EnvConfirm({env, action, onYes, onNo}) {
  if (action === 'bootstrap') {
    return html`
      <${Confirm} title=${'Bootstrap ' + env.name + '?'} confirm="Bootstrap" onYes=${onYes} onNo=${onNo}>
        It installs the devbox helper, agent hooks and MCP server in your home directory on the target.
      <//>
    `;
  }
  const consequence = env.shadows
    ? 'The entry in the environments file takes its place again.'
    : 'This environment is removed from the dashboard.';
  return html`
    <${Confirm} title=${'Remove ' + env.name + '?'} confirm="Remove" danger onYes=${onYes} onNo=${onNo}>
      ${consequence}
    <//>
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
  const show = (label, request) => run(label, async () => setOutput(await request()));
  const test = () => show('Test', async () => testLines(await api(path + '/test', 'POST', {})));
  const doctor = () => show('Doctor', async () => asJson(await api(path + '/doctor')));
  const actions = {
    bootstrap: () =>
      show('Bootstrap', async () => (await api(path + '/bootstrap', 'POST', {})).message || 'Bootstrapped.'),
    remove: () => run('Remove', async () => onListing(await api(path, 'DELETE'))),
  };
  const confirmed = () => {
    setAsking(null);
    actions[asking]();
  };
  const details = envRows(env);
  const badges = html`
    <${EnvBadges} env=${env} />
  `;
  return html`
    <div data-env=${env.name}>
      <${Row} title=${env.name} meta=${badges} />
      ${
        details.length > 0 &&
        html`
          <${Pairs} pairs=${details} />
        `
      }
      ${
        isRemote(env) &&
        !isFromDashboard(env) &&
        html`
          <div class="dx-note">
            From ${files.base || 'the environments file'}; edit it there, or Copy to edit to save a replacement in the
            dashboard's file.
          </div>
        `
      }
      <${EnvActions} env=${env} onTest=${test} onDoctor=${doctor} onEdit=${onEdit} onAsk=${setAsking} />
      <${Status} status=${status} />
      ${
        output &&
        html`
          <pre class="dx-out">${output}</pre>
        `
      }
      ${
        asking &&
        html`
          <${EnvConfirm} env=${env} action=${asking} onYes=${confirmed} onNo=${() => setAsking(null)} />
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

// A preference as its select's value; '' leaves it to the gateway.
function prefOf(config, key) {
  if (typeof config[key] !== 'boolean') return '';
  return config[key] ? 'on' : 'off';
}

// What the form starts with for ENV, or for a new environment without one.
function editorValues(env) {
  const config = env ? env.config : {type: 'ssh'};
  const fields = Object.values(FIELDS).flat();
  return {
    name: env ? env.name : '',
    type: config.type,
    path: (config.path || []).join('\n'),
    links: linkLines(config.links),
    auto_bootstrap: !!config.auto_bootstrap,
    ...Object.fromEntries(fields.map((key) => [key, config[key] || ''])),
    ...Object.fromEntries(PREFS.map(([key]) => [key, prefOf(config, key)])),
    default_provider: config.default_provider || '',
  };
}

const LINKS_HINT =
  "Shown on each session's page, one 'Label = URL' per line. The URL may use {namespace}, {pod}, {container}, " +
  '{context}, {environment} and {session}';

// The add/edit form. NAME is fixed when editing; Copy to edit keeps the name so the copy replaces the file's entry.
// The built-in local environment shows only its default provider.
function EnvEditor({env, listing, providers, onSaved, onCancel}) {
  const [values, setValues] = useState(() => editorValues(env));
  const [status, setStatus] = useState(null);
  const set = (key) => (value) => setValues((v) => ({...v, [key]: value}));
  const submit = async (event) => {
    event.preventDefault();
    const target = values.name.trim();
    if (!env && nameTaken(listing, target))
      return setStatus({text: `${target} already exists; edit it instead, or choose another name.`, err: true});
    try {
      const url = `/api/environments/${encodeURIComponent(target)}${env ? '' : '?create=1'}`;
      onSaved(await api(url, 'PUT', configFrom(values)), target);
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
  const links = html`
    <${Field} id="env-links" label="links" hint=${LINKS_HINT}>
      <${Textarea} id="env-links" rows=${3} value=${values.links} onInput=${set('links')} />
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
      ${values.type === 'kubernetes' && links}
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
  // Read when the editor opens, so a provider added below a moment ago is a choice; an answer for an editor since
  // closed is dropped.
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
