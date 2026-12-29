// The "devbox vX.Y.Z is available" banner: on the home page (mountUpdateBanner, refreshed on focus
// and every minute) and under Settings > Updates. update-model.js decides what it says.
import {render} from 'preact';
import {useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {Button} from '../base/button.js';
import {DISMISSED, applyUpdate, describe, dismissedFor, laterRecord} from './update-model.js';

const REFRESH_MS = 60000;

function stored() {
  try {
    return localStorage.getItem(DISMISSED) || '';
  } catch (e) {
    return '';
  }
}

function Commands({group}) {
  const [copy, setCopy] = useState('Copy');
  const text = group.commands.join('\n');
  const onCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopy('Copied');
    } catch (e) {
      setCopy('Select and copy');
    }
  };
  return html`
    <div class="update-commands">
      ${
        group.label &&
        html`
          <div class="dx-muted">${group.label}</div>
        `
      }
      <pre>${text}</pre>
      <${Button} size="sm" onClick=${onCopy}>${copy}<//>
    </div>
  `;
}

// Update now, asking again for a busy moment or an unverified release.
function UpdateNow({safe}) {
  const [status, setStatus] = useState({text: safe ? `Busy now: ${safe}.` : '', retry: null});
  const run = async (extra) => {
    setStatus({text: 'Starting the update…', retry: null});
    setStatus(await applyUpdate(extra));
  };
  return html`
    <div class="update-commands">
      <${Button} size="sm" variant="primary" onClick=${() => run({})}>Update now<//>
      <span class="dx-muted">
        ${status.text}${
          status.retry &&
          html`
            ${' '}
            <${Button} size="sm" onClick=${() => run(status.retry.extra)}>${status.retry.label}<//>
          `
        }
      </span>
    </div>
  `;
}

// d: describe(GET /api/updates), or null for nothing to show.
export function UpdateBanner({d}) {
  const [later, setLater] = useState('');
  if (!d || (d.version && (later === d.version || dismissedFor(stored(), d.version, Date.now())))) return null;
  const onLater = () => {
    try {
      localStorage.setItem(DISMISSED, laterRecord(d.version, Date.now()));
    } catch (e) {}
    setLater(d.version);
  };
  return html`
    <section class="dx-update" aria-label="devbox update">
      <div class="update-head">
        <strong>${d.title}</strong>
        ${
          d.url &&
          html`
            <a class="dx-link" href=${d.url} target="_blank" rel="noopener">Release</a>
          `
        }
        ${
          d.version &&
          html`
            <${Button} size="sm" variant="ghost" onClick=${onLater}>Later<//>
          `
        }
      </div>
      ${
        d.detail &&
        html`
          <div class="dx-muted">${d.detail}</div>
        `
      }
      ${
        d.result &&
        html`
          <div class="update-warning">${d.result}</div>
        `
      }
      ${
        d.warning &&
        html`
          <div class="update-warning">${d.warning}</div>
        `
      }
      ${
        d.canUpdate &&
        html`
          <${UpdateNow} key=${d.version} safe=${d.safe} />
        `
      }
      ${d.groups.map(
        (group) => html`
          <${Commands} key=${group.label} group=${group} />
        `,
      )}
      ${
        d.notes &&
        html`
          <details>
            <summary>Release notes</summary>
            <div class="update-notes">${d.notes}</div>
          </details>
        `
      }
    </section>
  `;
}

// Fills BOX from GET /api/updates now, on focus and every minute; only the latest answer lands.
export function mountUpdateBanner(box) {
  let ticket = 0;
  const refresh = async () => {
    const mine = ++ticket;
    try {
      const d = describe(await (await fetch('/api/updates')).json());
      if (mine === ticket)
        render(
          html`
            <${UpdateBanner} d=${d} />
          `,
          box,
        );
    } catch (e) {}
  };
  addEventListener('focus', refresh);
  setInterval(refresh, REFRESH_MS);
  refresh();
}
