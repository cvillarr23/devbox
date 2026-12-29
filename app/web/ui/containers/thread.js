// A message thread and its compose box (the PM's threads with its children): rows of who, kind,
// time and read state over the text, then who it goes to, its kind and urgency, the text and Send.
import {html, cx} from '../base/html.js';
import {Icon} from '../base/icons.js';
import {Button} from '../base/button.js';
import {Select} from '../base/fields.js';

// rows: [{key, label, kind, at (text), read, body, mine}]. Message text is plain text.
export function Thread({rows, empty = 'No messages yet.'}) {
  if (!rows.length)
    return html`
      <div class="dx-thread"><div class="dx-empty">${empty}</div></div>
    `;
  return html`
    <div class="dx-thread">
      ${rows.map(
        (r) => html`
          <div key=${r.key} class=${cx('dx-msg', r.mine && 'me')}>
            <span class="av" aria-hidden="true"><${Icon} n=${r.mine ? 'send' : 'message'} /></span>
            <div>
              <div class="who">
                <span>${r.label}</span>
                <span class="dx-time">${[r.kind, r.at, r.read].filter(Boolean).join(' · ')}</span>
              </div>
              <div class="body">${r.body}</div>
            </div>
          </div>
        `,
      )}
    </div>
  `;
}

// value: {to, kind, urgency, text}; recipients, kinds and urgencies are Select options; onChange(patch).
export function Compose({
  value,
  recipients,
  kinds,
  urgencies,
  onChange,
  onSend,
  busy,
  note,
  error,
  sendingAs = 'Sending as you',
}) {
  const submit = (e) => {
    e.preventDefault();
    if (value.text.trim() && !busy) onSend();
  };
  return html`
    <form class="dx-compose" onSubmit=${submit}>
      <div class="row">
        <span class="as">${sendingAs}</span>
        <${Select} value=${value.to} options=${recipients} label="Recipient" onChange=${(to) => onChange({to})} />
        <${Select} value=${value.kind} options=${kinds} label="Kind" onChange=${(kind) => onChange({kind})} />
        <${Select}
          value=${value.urgency}
          options=${urgencies}
          label="Urgency"
          onChange=${(urgency) => onChange({urgency})}
        />
      </div>
      <textarea
        class="dx-textarea"
        rows="3"
        placeholder="Message"
        aria-label="Message"
        value=${value.text}
        onInput=${(e) => onChange({text: e.target.value})}
      ></textarea>
      <div class="row">
        <${Button} type="submit" variant="primary" icon="send" loading=${busy}>Send<//>
        ${
          (error || note) &&
          html`
            <span class=${cx('note', error && 'err')} role=${error ? 'alert' : 'status'}>${error || note}</span>
          `
        }
      </div>
    </form>
  `;
}
