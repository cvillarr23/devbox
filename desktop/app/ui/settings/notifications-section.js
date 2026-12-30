// The Notifications section: the quiet hours, which gateways notify, and whether the system lets the app.
import {html, useEffect, useRef, useState, Button, Field, Input, Switch} from 'devbox/ui';
import {core} from '../attention/core.js';
import {oneAtATime} from '../terminal/one-at-a-time.js';
import {permissionNote, savable, timeError, withGateway} from './notifications-model.js';
import {unreadableNotes} from './problems.js';

function TimeField({id, label, value, hint, onInput}) {
  return html`
    <${Field} id=${id} label=${label} hint=${hint} error=${timeError(value)}>
      <${Input} id=${id} type="time" value=${value} onInput=${onInput} />
    <//>
  `;
}

function GatewaySwitches({gateways, muted, onChange}) {
  return gateways.map(
    ({id, label}) => html`
      <${Field} key=${id} id=${`notify-${id}`} label=${`Notify for ${label || id}`}>
        <${Switch}
          id=${`notify-${id}`}
          checked=${!muted.includes(id)}
          onChange=${(notify) => onChange(withGateway(muted, id, notify))}
        />
      <//>
    `,
  );
}

/** VALUES is {quietFrom, quietTo, muted}. ONCHANGE gets the part that the user changed. */
export function NotificationsForm({values, unreadable, gateways, permission, failed, onChange}) {
  const note = permissionNote(permission);
  return html`
    ${unreadableNotes(unreadable).map(
      (problem) => html`
        <p class="dx-note err" role="status" key=${problem.id}>${problem.text}</p>
      `,
    )}
    ${
      note &&
      html`
        <p class="dx-note err" role="status">${note}</p>
      `
    }
    <${TimeField}
      id="quiet-from"
      label="Quiet from"
      value=${values.quietFrom}
      onInput=${(quietFrom) => onChange({quietFrom})}
    />
    <${TimeField}
      id="quiet-to"
      label="Quiet until"
      hint="No notifications between these times; the badge still counts. Leave one empty for no quiet hours."
      value=${values.quietTo}
      onInput=${(quietTo) => onChange({quietTo})}
    />
    <${GatewaySwitches} gateways=${gateways} muted=${values.muted} onChange=${(muted) => onChange({muted})} />
    ${
      failed &&
      html`
        <p class="dx-note err" role="alert">Not saved: ${String(failed)}</p>
      `
    }
  `;
}

/** The permission, asked again when the window gets the focus back, as from the system's settings. */
function usePermission() {
  const [permission, setPermission] = useState(null);
  useEffect(() => {
    let gone = false;
    let asked = 0;
    const ask = () => {
      const ticket = ++asked;
      core.permission().then(
        (answer) => !gone && ticket === asked && setPermission(answer),
        (error) => console.error('The notification permission is unknown:', error),
      );
    };
    ask();
    window.addEventListener('focus', ask);
    return () => {
      gone = true;
      window.removeEventListener('focus', ask);
    };
  }, []);
  return permission;
}

/** The settings, saved on every change: {values, unreadable, loadFailure, failed, load, change}. */
function useNotificationSettings() {
  const [state, setState] = useState({values: null, unreadable: {}, loadFailure: null, failed: null});
  const saved = useRef(null);
  const sender = useRef(null);
  const update = (part) => setState((old) => ({...old, ...part}));
  const load = () => {
    update({loadFailure: null});
    core.settings().then(
      ({settings, unreadable}) => {
        saved.current = settings;
        update({values: settings, unreadable});
      },
      (loadFailure) => update({loadFailure}),
    );
  };
  const send = (settings) =>
    core.saveSettings(settings).then(
      () => update({unreadable: {}, failed: null}),
      (failed) => update({failed}),
    );
  const change = (part) => {
    const values = {...state.values, ...part};
    saved.current = savable(values, saved.current);
    sender.current ??= oneAtATime(send, (_, next) => next);
    sender.current(saved.current);
    update({values});
  };
  useEffect(load, []);
  return {...state, load, change};
}

export function NotificationsSection({overview}) {
  const {values, unreadable, loadFailure, failed, load, change} = useNotificationSettings();
  const permission = usePermission();
  if (loadFailure)
    return html`
      <p class="dx-note err" role="alert">The settings couldn’t be read: ${String(loadFailure)}</p>
      <${Button} onClick=${load}>Try again<//>
    `;
  if (!values) return null;
  return html`
    <${NotificationsForm}
      values=${values}
      unreadable=${unreadable}
      gateways=${overview?.gateways || []}
      permission=${permission}
      failed=${failed}
      onChange=${change}
    />
  `;
}
