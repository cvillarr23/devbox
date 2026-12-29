// Settings > System > Dotfiles: whether the dotfiles checkout is up to date, and the buttons that bring it there.
// Sync and Run installer are user actions on /api/dotfiles/sync and /install. They return at once; the card then
// polls until the job ends. Text from the server goes through htm, which escapes it.
import {html, useState, useEffect, useRef, Badge, Button, List, Row, usePoll} from 'devbox/ui';
import {api} from './settings-api.js';
import {Confirm, Loading, Status} from './settings-sections.js';

const {view, question} = window.devboxSettingsDotfiles;
const RUNNING_POLL = 2000;
const IDLE_POLL = 60000;

// PATH is the saved checkout setting; a change of it reads the state again.
export function DotfilesSection({path}) {
  const [state, setState] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [asking, setAsking] = useState('');
  // Loads and starts share one counter, so an answer that a newer one superseded never lands.
  const ticket = useRef(0);
  const request = async (send) => {
    const mine = ++ticket.current;
    try {
      const next = await send();
      if (mine !== ticket.current) return;
      setState(next);
      setError('');
    } catch (e) {
      if (mine === ticket.current) setError(e.message);
    }
  };
  const load = () => request(() => api('/api/dotfiles'));
  const act = async (name, send) => {
    setBusy(name);
    await request(send);
    setBusy('');
  };
  const check = () => act('check', () => api('/api/dotfiles?refresh=1'));
  const start = (kind) => {
    setAsking('');
    act(kind, () => api('/api/dotfiles/' + kind, 'POST', {path: state.path}));
  };
  // A poll during a check would supersede the check's own answer.
  usePoll(() => busy || load(), state && state.running ? RUNNING_POLL : IDLE_POLL);
  const shownPath = useRef(path);
  useEffect(() => {
    if (shownPath.current === path) return;
    shownPath.current = path;
    setAsking('');
    load();
  }, [path]);
  if (!state)
    return html`
      <${Loading} error=${error} onRetry=${load} />
    `;
  const shown = view(state);
  return html`
    <p class="dx-note">
      This covers the machine or container the gateway runs on, not remote environments. devbox checks once an hour and
      pulls only when you press Sync.
    </p>
    ${
      error &&
      html`
        <${Status} status=${{text: error, err: true}} />
      `
    }
    ${
      shown.off
        ? html`
            <p class="dx-note">Set the checkout path to see whether it is up to date.</p>
          `
        : html`
            <${Checkout} shown=${shown} />
            <div class="dx-actions">
              <${Button} loading=${busy === 'check'} disabled=${!!busy || !!shown.step} onClick=${check}>Check now<//>
              <${Button} variant="primary" disabled=${!!busy || !shown.canSync} onClick=${() => setAsking('sync')}>
                Sync
              <//>
              <${Button} disabled=${!!busy || !shown.canInstall} onClick=${() => setAsking('install')}>Run installer<//>
              ${
                shown.checked &&
                html`
                  <span class="dx-note">${shown.checked}</span>
                `
              }
            </div>
            <${LastRun} last=${shown.last} />
          `
    }
    ${
      asking &&
      html`
        <${Ask} asked=${question(asking, state)} onYes=${() => start(asking)} onNo=${() => setAsking('')} />
      `
    }
  `;
}

function Checkout({shown}) {
  return html`
    <div class="dx-actions">
      <${Badge} tone=${shown.badge.tone}>${shown.badge.label}<//>
      <span class="dx-note">${shown.text}</span>
    </div>
    <${Files} names=${shown.files} more=${shown.more} />
    ${
      shown.step &&
      html`
        <${Status} status=${{text: shown.step, pending: true}} />
      `
    }
  `;
}

function Files({names, more, meta}) {
  if (!names.length) return null;
  return html`
    <${List}>
      ${names.map(
        (name) => html`
          <${Row} key=${name} title=${name} meta=${meta} />
        `,
      )}
      ${
        more > 0 &&
        html`
          <${Row} key="" title=${'and ' + more + ' more'} />
        `
      }
    <//>
  `;
}

function LastRun({last}) {
  if (!last) return null;
  return html`
    <${Status} status=${last} />
    <${Files} names=${last.files} meta="local edit in the way" />
    <${Files} names=${last.changed} meta="pulled" />
    ${
      last.output &&
      html`
        <div><pre class="dx-out" aria-label="Installer output" tabindex="0">${last.output}</pre></div>
      `
    }
  `;
}

function Ask({asked, onYes, onNo}) {
  return html`
    <${Confirm} title=${asked.title} confirm=${asked.confirm} onYes=${onYes} onNo=${onNo}>${asked.text}<//>
  `;
}
