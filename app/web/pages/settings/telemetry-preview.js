// "View next push": the exact body the next telemetry push would send, with Copy and Download.
// Its own module so the Telemetry card (settings-sections.js) only mounts it.
import {html, useState, useEffect, useRef, Button, Modal, Overlay, Empty} from 'devbox/ui';
import {api} from './settings-api.js';
import {copyText} from '../../ui/base/cmd.js';

const {view, FILE} = window.devboxSettingsTelemetryPreview;

function download(text) {
  const url = URL.createObjectURL(new Blob([text], {type: 'application/json'}));
  const link = Object.assign(document.createElement('a'), {href: url, download: FILE});
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

// PreviewBody is the view: DATA is the server's body or null, ERROR a failed load's message.
export function PreviewBody({data, error, copied, onRetry, onCopy, onDownload, onClose}) {
  const shown = data && view(data);
  const footer = html`
    <${Button} onClick=${onClose}>Close<//>
    <${Button} disabled=${!shown} onClick=${onCopy}>${copied ? 'Copied' : 'Copy'}<//>
    <${Button} variant="primary" disabled=${!shown} onClick=${onDownload}>Download<//>
  `;
  return html`
    <${Modal}
      title="Next push"
      sub="The exact body, before it is compressed."
      onClose=${onClose}
      scroll
      footer=${footer}
    >
      ${
        error &&
        html`
          <${Empty}
            err
            title=${error}
            action=${html`
              <${Button} size="sm" onClick=${onRetry}>Retry<//>
            `}
          />
        `
      }
      ${
        !shown &&
        !error &&
        html`
          <${Empty} title="Loading…" />
        `
      }
      ${
        shown &&
        shown.notes.map(
          (n) => html`
            <p key=${n} class="dx-muted" role="status">${n}</p>
          `,
        )
      }
      ${
        shown &&
        html`
          <pre class="dx-out" aria-label="Next push body" tabindex="0">${shown.text}</pre>
        `
      }
    <//>
  `;
}

export function PushPreview({onClose}) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);
  // A load that a newer one or the dialog closing superseded never lands.
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    setError('');
    return api('/api/telemetry/preview').then(
      (d) => {
        if (mine === ticket.current) setData(d);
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
  const copy = async () => {
    if (data && (await copyText(view(data).text))) setCopied(true);
  };
  return html`
    <${Overlay} onClose=${onClose}>
      <${PreviewBody}
        data=${data}
        error=${error}
        copied=${copied}
        onRetry=${load}
        onCopy=${copy}
        onDownload=${() => download(view(data).text)}
        onClose=${onClose}
      />
    <//>
  `;
}
