// Adopt, detach and adoption requests, for the dashboard and the PM workspace. Every action is a user
// action: the server refuses these routes to agents. Names come from the server and render as text.
import {render} from 'preact';
import {useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {Button} from '../base/button.js';
import {Field, Select} from '../base/fields.js';
import {usePoll} from '../base/use-poll.js';
import {List, Row} from '../containers/list.js';
import {Modal, Overlay, openOverlay} from '../containers/overlay.js';
import {parentOf} from './cards-model.js';

const REQUESTS_MS = 5000;

const post = async (path, body) => {
  const res = await fetch(path, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body || {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || 'Request failed');
  return data;
};
const path = (name) => '/api/sessions/' + encodeURIComponent(name);
const sessions = async () => (await fetch('/api/sessions')).json();
const joinText = (child, parent) =>
  'Make ' + child + ' a child of ' + parent + '? ' + parent + ' will be able to end it and wait on it.';

// The picker's view. options: [{value, label}]; an empty list disables Adopt and says so.
export function AdoptPicker({title, options, value, error, onSelect, onAdopt, onClose}) {
  const none = !options.length;
  return html`
    <${Modal}
      title=${title}
      onClose=${onClose}
      footer=${html`
        <${Button} variant="ghost" onClick=${onClose}>Cancel<//>
        <${Button} variant="primary" disabled=${none} onClick=${onAdopt}>Adopt<//>
      `}
    >
      <${Field} id="adopt-session" label="Session" error=${none ? 'No sessions to choose from' : error}>
        <${Select} id="adopt-session" value=${value} options=${options} onChange=${onSelect} disabled=${none} />
      <//>
    <//>
  `;
}

function PickerFlow({title, options, label, confirmText, run, onClose}) {
  const [value, setValue] = useState(options.length ? options[0].name : '');
  const [error, setError] = useState('');
  const adopt = async () => {
    const s = options.find((o) => o.name === value);
    if (!s || !confirm(confirmText(s))) return;
    try {
      await run(s);
      onClose();
    } catch (e) {
      setError(e.message);
    }
  };
  return html`
    <${Overlay} onClose=${onClose}>
      <${AdoptPicker}
        title=${title}
        options=${options.map((s) => ({value: s.name, label: label(s)}))}
        value=${value}
        error=${error}
        onSelect=${setValue}
        onAdopt=${adopt}
        onClose=${onClose}
      />
    <//>
  `;
}

function pick(title, options, label, confirmText, run) {
  openOverlay(
    (close) => html`
      <${PickerFlow}
        title=${title}
        options=${options}
        label=${label}
        confirmText=${confirmText}
        run=${run}
        onClose=${close}
      />
    `,
  );
}

// Picks a session to link under `parent` (a PM) from the sessions that are free to move.
export async function adopt(parent, done) {
  const options = (await sessions()).filter(
    (s) => s.name !== parent && s.kind !== 'shell' && (parentOf(s) !== parent || s.parent_gone),
  );
  pick(
    'Adopt a session under ' + parent,
    options,
    (s) =>
      s.name +
      (s.parent && !s.parent_gone ? ' (now under ' + parentOf(s) + ')' : s.parent_gone ? ' (parent ended)' : ''),
    (s) => joinText(s.name, parent),
    async (s) => {
      await post(path(s.name) + '/adopt', {parent});
      done && done();
    },
  );
}

// Picks a PM for `child`: the dashboard's "Adopt…" on a card.
export async function joinPm(child, done) {
  const options = (await sessions()).filter((s) => s.name !== child && s.kind !== 'shell');
  pick(
    'Put ' + child + ' under a session',
    options,
    (s) => s.name,
    (s) => joinText(child, s.name),
    async (s) => {
      await post(path(child) + '/adopt', {parent: s.name});
      done && done();
    },
  );
}

export async function detach(child, parent, done) {
  if (!confirm('Detach ' + child + ' from ' + parent + '? It keeps running and moves to the top level.')) return;
  try {
    await post(path(child) + '/detach');
    done && done();
  } catch (e) {
    alert(e.message);
  }
}

const requestText = (pm, r) =>
  r.direction === 'child' ? r.child + ' asks to join ' + pm : pm + ' wants to adopt ' + r.child;

// The requests a PM's page shows ("billing-hotfix asks to join pm-billing"), each with Accept and Decline.
export function MembershipRequests({pm, requests, onAnswer}) {
  if (!requests.length) return null;
  return html`
    <${List}>
      ${requests.map(
        (r) => html`
          <${Row}
            key=${r.id}
            title=${requestText(pm, r)}
            trail=${html`
              <${Button} size="sm" onClick=${() => onAnswer(r, 'accept')}>Accept<//>
              <${Button} size="sm" onClick=${() => onAnswer(r, 'decline')}>Decline<//>
            `}
          />
        `,
      )}
    <//>
  `;
}

// Polled, because requests live on the gateway and do not ride the tree stream.
function RequestsPoll({pm}) {
  const [requests, setRequests] = useState([]);
  const load = async () => {
    try {
      setRequests((await (await fetch(path(pm) + '/membership')).json()).requests);
    } catch (e) {
      /* the next poll retries */
    }
  };
  usePoll(load, REQUESTS_MS);
  const answer = async (r, verb) => {
    if (verb === 'accept' && !confirm(joinText(r.child, pm))) return;
    try {
      await post(path(pm) + '/membership/' + verb, {id: r.id});
    } catch (e) {
      alert(e.message);
    }
    load();
  };
  return html`
    <${MembershipRequests} pm=${pm} requests=${requests} onAnswer=${answer} />
  `;
}

// Shows PM's requests just above ANCHOR.
export function watchRequests(pm, anchor) {
  const box = document.createElement('div');
  box.className = 'ws-requests';
  anchor.parentNode.insertBefore(box, anchor);
  render(
    html`
      <${RequestsPoll} pm=${pm} />
    `,
    box,
  );
}
