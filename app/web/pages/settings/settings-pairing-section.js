// Settings > Telemetry > Pairing: pair this install with a collector you run, see what a push sends, and unpair.
// Pair and Unpair are user actions on /api/telemetry/pair and /unpair; the tokens go to the gateway and are never
// shown again. Text from the server goes through htm, which escapes it.
import {html, useState, useRef, Button, Field, Input, List, Row, Empty, usePoll} from 'devbox/ui';
import {api} from './settings-api.js';
import {Pairs, Confirm, Status} from './settings-sections.js';

const {view: pairingView, urlError, formError, pairBody, NEVER_SENT} = window.devboxSettingsPairing;
const EMPTY_FORM = {url: '', token: '', access_id: '', access_secret: ''};

// onChange() hears each pair and unpair, so the Send switch beside it can read the consent again.
export function PairingSection({onChange} = {}) {
  const [state, setState] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  // Loads and writes share one counter, so an answer that a newer one superseded never lands.
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    return api('/api/telemetry/pairing').then(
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
  usePoll(load, 60000);
  const write = async (label, request) => {
    const mine = ++ticket.current;
    setBusy(true);
    setError('');
    try {
      const next = await request();
      if (mine === ticket.current) setState(next);
      if (onChange) onChange();
      return true;
    } catch (e) {
      if (mine === ticket.current) setError(label + ': ' + e.message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const pair = (values) => write('Pair', () => api('/api/telemetry/pair', 'POST', pairBody(values)));
  const unpair = () => {
    setAsking(false);
    write('Unpair', () => api('/api/telemetry/unpair', 'POST', {}));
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
  const shown = pairingView(state, Date.now());
  return html`
    <h3>Pairing</h3>
    ${
      error &&
      html`
        <${Empty} err title=${error} />
      `
    }
    ${shown.notes.map((n) =>
      n.err
        ? html`
            <${Status} key=${n.text} status=${n} />
          `
        : html`
            <p key=${n.text} class="dx-note">${n.text}</p>
          `,
    )}
    ${
      shown.paired
        ? html`
            <${Pairs} pairs=${shown.rows} />
            <div class="dx-actions">
              <${Button} variant="danger" disabled=${busy} onClick=${() => setAsking(true)}>Unpair<//>
            </div>
          `
        : html`
            <${WhatIsSent} sent=${state.sent} />
            <${PairForm} busy=${busy} dev=${state.dev} locked=${lockedOff(state.consent)} onPair=${pair} />
          `
    }
    ${
      asking &&
      html`
        <${Confirm}
          title=${'Unpair from ' + state.collector_host + '?'}
          confirm="Unpair"
          danger
          onYes=${unpair}
          onNo=${() => setAsking(false)}
        >
          Sending stops at once and the push token is deleted from this gateway. The rows the collector already has stay
          there until you forget this install on it.
        <//>
      `
    }
  `;
}

// Something other than the Send switch turned telemetry off, so pairing would be refused.
function lockedOff(consent) {
  return consent && !consent.enabled && !['unpaired', 'consent.json', 'default'].includes(consent.source)
    ? consent.source
    : '';
}

function WhatIsSent({sent}) {
  return html`
    <p class="dx-note">
      Pairing is the consent: once paired, this gateway pushes its daily counts to the collector every hour, or daily
      with Send every set to 24h. Only these events, with the fields the catalog declares, can be in a push.
    </p>
    <${Fold} label=${'What is sent (' + sent.length + ' events)'}>
      <${List}>
        ${sent.map(
          (e) => html`
            <${Row} key=${e.name} title=${e.name} meta=${e.purpose} />
          `,
        )}
      <//>
    <//>
    <${Fold} label="What is never sent">
      <${List}>
        ${NEVER_SENT.map(
          (text) => html`
            <${Row} key=${text} title=${text} />
          `,
        )}
      <//>
    <//>
  `;
}

// A list shown on demand, so the form stays near the top.
function Fold({label, children}) {
  const [open, setOpen] = useState(false);
  return html`
    <div>
      <${Button} variant="ghost" size="sm" aria-expanded=${open} onClick=${() => setOpen(!open)}>
        ${(open ? '▾ ' : '▸ ') + label}
      <//>
      ${open && children}
    </div>
  `;
}

// The form. It keeps what was typed when Pair fails, and clears it, tokens included, once the pairing is saved.
function PairForm({busy, dev, locked, onPair}) {
  const [values, setValues] = useState(EMPTY_FORM);
  const [tried, setTried] = useState(false);
  const set = (key) => (value) => setValues((v) => ({...v, [key]: value}));
  const problem = formError(values, dev);
  const submit = async (event) => {
    event.preventDefault();
    setTried(true);
    if (!problem && (await onPair(values))) {
      setValues(EMPTY_FORM);
      setTried(false);
    }
  };
  if (locked)
    return html`
      <p class="dx-note">
        Telemetry is turned off by ${locked}, so this install can't be paired. Change it where that is set.
      </p>
    `;
  return html`
    <form onSubmit=${submit}>
      <${Field}
        id="f-pair-url"
        label="Collector URL"
        hint="The address of the gateway you run as the collector."
        error=${urlError(values.url, dev)}
      >
        <${Input}
          id="f-pair-url"
          type="url"
          value=${values.url}
          placeholder="https://devbox.example.com"
          autocomplete="off"
          onInput=${set('url')}
        />
      <//>
      <${Field}
        id="f-pair-token"
        label="Push token"
        hint="From Add an install on the collector. It is shown there only once."
      >
        <${Input}
          id="f-pair-token"
          type="password"
          value=${values.token}
          placeholder="dbxp_…"
          autocomplete="off"
          onInput=${set('token')}
        />
      <//>
      <${Field}
        id="f-pair-access-id"
        label="Access client ID (optional)"
        hint="Only when the collector is behind Cloudflare Access: its service token."
      >
        <${Input} id="f-pair-access-id" value=${values.access_id} autocomplete="off" onInput=${set('access_id')} />
      <//>
      <${Field} id="f-pair-access-secret" label="Access client secret (optional)">
        <${Input}
          id="f-pair-access-secret"
          type="password"
          value=${values.access_secret}
          autocomplete="off"
          onInput=${set('access_secret')}
        />
      <//>
      ${
        tried &&
        problem &&
        html`
          <${Status} status=${{text: problem, err: true}} />
        `
      }
      <div class="dx-actions">
        <${Button} variant="primary" type="submit" loading=${busy} disabled=${busy}>Pair and start sending<//>
      </div>
    </form>
  `;
}
