// SessionSettings: a session's own settings (auto-nudge, auto-approve plans, workflow) as one panel.
// Props: session (a tree node: name, auto_nudge, auto_approve_plans, attention), onChanged() after a
// saved change so the caller refreshes, disabled. Each control saves on change, shows its error and
// stays usable for a retry; a response that a newer change superseded is dropped.
import {html, useState, useRef, useEffect, Field, Select, Switch} from 'devbox/ui';
import {AUTO_SETTINGS, WORKFLOWS, workflowChoice, metaRequest, workflowRequest} from './auto-settings.js';
import {gatewayCalls} from './gateway-calls.js';

export async function saveSettingChange(session, request, calls = gatewayCalls) {
  try {
    await calls.saveSetting(session, request);
    return {};
  } catch (e) {
    if (e && e.status != null) return {error: e.message || 'Could not save'};
    return {error: 'could not reach devbox'};
  }
}

export function SessionSettings({session, onChanged, disabled, calls = gatewayCalls}) {
  const [local, setLocal] = useState({}); // values saved or being saved, over the session's own
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const ticket = useRef(0);
  useEffect(
    () => () => {
      ticket.current = -1;
    },
    [],
  );
  const value = (key) => (key in local ? local[key] : session[key]);
  const change = async (key, next, request) => {
    const mine = ++ticket.current;
    setBusy(key);
    setError('');
    setLocal((l) => ({...l, [key]: next}));
    const result = await saveSettingChange(session, request, calls);
    if (mine !== ticket.current) return;
    setBusy('');
    if (result.error) {
      setLocal((l) => {
        const {[key]: _, ...rest} = l;
        return rest;
      });
      setError(result.error);
    } else if (onChanged) onChanged();
  };
  const off = disabled || !!busy;
  return html`
    <div class="session-settings">
      ${AUTO_SETTINGS.map(
        ({key, label, hint}) => html`
          <${Field} key=${key} id=${'ss-' + key} label=${label} hint=${hint}>
            <${Switch}
              id=${'ss-' + key}
              label=${label}
              checked=${value(key)}
              disabled=${off}
              onChange=${(on) => change(key, on, metaRequest(session, key, on))}
            />
          <//>
        `,
      )}
      <${Field} id="ss-workflow" label="Workflow" hint="The steps its attention shows. Inferred unless you pick one.">
        <${Select}
          id="ss-workflow"
          label="Workflow"
          value=${value('workflow') || workflowChoice(session)}
          options=${WORKFLOWS}
          disabled=${off}
          onChange=${(w) => change('workflow', w, workflowRequest(session, w))}
        />
      <//>
      ${
        error &&
        html`
          <p class="err" role="alert">${error}</p>
        `
      }
    </div>
  `;
}
