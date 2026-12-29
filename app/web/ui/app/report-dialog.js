// "Report a problem": review the redacted report, then open a prefilled GitHub issue in this browser.
// ReportDialog is the view, so the catalog renders every state; openReport() runs it from a page.
import {useEffect, useRef, useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {Button} from '../base/button.js';
import {Field, Input, Textarea} from '../base/fields.js';
import {Check} from '../containers/list.js';
import {Modal, Overlay, openOverlay} from '../containers/overlay.js';
import {ALL, LABELS, TOO_LONG, initialState, needsClipboard, requestBody, withSection} from './report-model.js';

const INTRO =
  'This opens a public issue on GitHub in your browser, signed in as you. Secrets, emails and home paths are removed, but read the text first: nothing is sent until you submit on GitHub.';

function Box({label, checked, onChange}) {
  return html`
    <label class="dx-report-box">
      <${Check} checked=${checked} label=${label} onChange=${onChange} />
      ${label}
    </label>
  `;
}

// state: initialState(); preview: the server's {body, url, full} or null; note: the status line.
export function ReportDialog({state, preview, note, onSection, onNames, onTitle, onSubmit, onClose}) {
  return html`
    <${Modal}
      title="Report a problem"
      sub=${INTRO}
      onClose=${onClose}
      scroll
      footer=${html`
        <${Button} variant="ghost" onClick=${onClose}>Cancel<//>
        <${Button} variant="primary" disabled=${!preview} onClick=${onSubmit}>Open GitHub issue<//>
      `}
    >
      <${Field} id="report-title" label="Issue title (optional)">
        <${Input} id="report-title" value=${state.title} onChange=${(e) => onTitle(e.target.value)} />
      <//>
      <div class="dx-report-boxes">
        ${ALL.map(
          (id) => html`
            <${Box}
              key=${id}
              label=${LABELS[id]}
              checked=${state.selected.includes(id)}
              onChange=${(on) => onSection(id, on)}
            />
          `,
        )}
        <${Box} label="Show real session names" checked=${state.names} onChange=${onNames} />
      </div>
      <${Textarea} id="report-body" label="Report text" rows=${14} readOnly value=${preview ? preview.body : ''} />
      <p class="dx-muted" role="status">${note}</p>
    <//>
  `;
}

async function fetchPreview(state) {
  const res = await fetch('/api/report', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(requestBody(state)),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || 'Could not build the report');
  return data;
}

// The dialog with its state: every change rebuilds the preview, and only the latest answer lands.
function ReportFlow({session, onClose}) {
  const [state, setState] = useState(() => initialState(session));
  const [preview, setPreview] = useState(null);
  const [note, setNote] = useState('');
  const ticket = useRef(0);
  useEffect(() => {
    const mine = ++ticket.current;
    setPreview(null);
    setNote('Building the report…');
    fetchPreview(state).then(
      (p) => {
        if (mine === ticket.current) {
          setPreview(p);
          setNote(needsClipboard(p) ? TOO_LONG : '');
        }
      },
      (e) => {
        if (mine === ticket.current) setNote(e.message);
      },
    );
  }, [state]);
  useEffect(
    () => () => {
      ticket.current++;
    },
    [],
  );
  const submit = async () => {
    if (!preview) return;
    // The link opens inside the click so popup blockers allow it; the preview is already fetched.
    window.open(preview.url, '_blank', 'noopener');
    if (needsClipboard(preview)) {
      try {
        await navigator.clipboard.writeText(preview.full);
        setNote('Full report copied: paste it into the issue.');
      } catch (e) {
        setNote('Could not reach the clipboard: run devbox report in a terminal for the full text.');
        return;
      }
    }
    onClose();
  };
  return html`
    <${Overlay} onClose=${onClose}>
      <${ReportDialog}
        state=${state}
        preview=${preview}
        note=${note}
        onClose=${onClose}
        onSubmit=${submit}
        onSection=${(id, on) => setState((s) => ({...s, selected: withSection(s.selected, id, on)}))}
        onNames=${(names) => setState((s) => ({...s, names}))}
        onTitle=${(title) => setState((s) => ({...s, title}))}
      />
    <//>
  `;
}

// OPTIONS: {session}, the one session the report is about, if any.
export function openReport(options) {
  openOverlay(
    (close) => html`
      <${ReportFlow} session=${options && options.session} onClose=${close} />
    `,
  );
}
