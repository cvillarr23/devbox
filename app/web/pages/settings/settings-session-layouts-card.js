// The Session layouts card: a layout per kind of session, and the custom layouts. Every edit saves the
// whole sessions.layouts value.
import {html, useState, useEffect, useRef, Section, Field, Input, Select, Button, IconButton} from 'devbox/ui';

const {
  KINDS,
  MAX_SIDE,
  customOf,
  chosen,
  options,
  choose,
  without,
  newDraft,
  draftOf,
  withLayout,
  draftError,
  refusalOf,
} = window.devboxSettingsSessionLayouts;

// The stored value with the edits not yet saved on top, so a second quick edit builds on the first.
// A refused save drops them and the stored value shows again.
function usePending(stored, onSave) {
  const [local, setLocal] = useState(null);
  const latest = useRef(0);
  useEffect(() => setLocal(null), [stored]);
  const save = (next) => {
    const mine = ++latest.current;
    setLocal(next);
    return onSave({'sessions.layouts': next}).then((ok) => {
      if (!ok && mine === latest.current) setLocal(null);
      return ok;
    });
  };
  return [local || stored || {}, save];
}

function SidePane({index, command, onChange, onRemove}) {
  const id = 'layout-pane-' + index;
  return html`
    <div class="lpane">
      <${Field} id=${id} label=${'Side pane ' + (index + 1)} hint=${index ? undefined : 'Leave empty for a shell.'}>
        <${Input} id=${id} value=${command} placeholder="shell" onInput=${onChange} />
      <//>
      <${IconButton} icon="x" label=${'Remove side pane ' + (index + 1)} onClick=${onRemove} />
    </div>
  `;
}

// The form for one custom layout. It stays open with what was typed until the gateway takes it.
function Editor({value, initial, refusal, save, onClose}) {
  const [draft, setDraft] = useState(initial);
  const [problem, setProblem] = useState('');
  const [saving, setSaving] = useState(false);
  const [refused, setRefused] = useState(false);
  const live = useRef(true);
  useEffect(
    () => () => {
      live.current = false;
    },
    [],
  );
  const set = (fields) => setDraft((d) => ({...d, ...fields}));
  const setPane = (i, command) => set({side: draft.side.map((c, n) => (n === i ? command : c))});
  const submit = async (event) => {
    event.preventDefault();
    const error = draftError(value, draft);
    setProblem(error);
    if (error) return;
    setSaving(true);
    setRefused(false);
    const ok = await save(withLayout(value, draft));
    if (!live.current) return;
    setSaving(false);
    if (ok) onClose();
    else setRefused(true);
  };
  return html`
    <form class="lform" onSubmit=${submit}>
      <${Field} id="layout-name" label="Name" error=${problem}>
        <${Input} id="layout-name" value=${draft.name} disabled=${draft.editing} onInput=${(name) => set({name})} />
      <//>
      ${
        draft.side.length > 0 &&
        html`
          <${Field} id="layout-width" label="Agent width (percent)" hint="30 to 90. The side panes get the rest.">
            <${Input} id="layout-width" value=${draft.width} inputmode="numeric" onInput=${(width) => set({width})} />
          <//>
        `
      }
      ${draft.side.map(
        (command, i) => html`
          <${SidePane}
            key=${i}
            index=${i}
            command=${command}
            onChange=${(text) => setPane(i, text)}
            onRemove=${() => set({side: draft.side.filter((_, n) => n !== i)})}
          />
        `,
      )}
      ${
        refused &&
        refusal &&
        html`
          <p class="dx-note err" role="alert">Not saved: ${refusal}</p>
        `
      }
      <div class="dx-actions">
        ${
          draft.side.length < MAX_SIDE &&
          html`
            <${Button} size="sm" onClick=${() => set({side: [...draft.side, '']})}>Add side pane<//>
          `
        }
        <${Button} size="sm" variant="primary" type="submit" loading=${saving}>Save layout<//>
        <${Button} size="sm" variant="ghost" onClick=${onClose}>Cancel<//>
      </div>
    </form>
  `;
}

function CustomRow({name, spec, onEdit, onDelete}) {
  const count = spec.side.length;
  return html`
    <div class="wrow">
      <span class="wname">
        <span>${name}</span>
        <span class="dx-muted">${count ? `Agent and ${count} side pane${count > 1 ? 's' : ''}` : 'Agent only'}</span>
      </span>
      <${Button} size="sm" onClick=${onEdit} aria-label=${'Edit layout ' + name}>Edit<//>
      <${Button} size="sm" variant="ghost" onClick=${onDelete} aria-label=${'Delete layout ' + name}>Delete<//>
    </div>
  `;
}

export function SessionLayoutsSection({stored, error, onSave}) {
  const [value, save] = usePending(stored, onSave);
  const [draft, setDraft] = useState(null);
  const custom = Object.entries(customOf(value));
  const picker = ([kind, label]) => html`
    <${Field} key=${kind} id=${'layout-' + kind} label=${label}>
      <${Select}
        id=${'layout-' + kind}
        value=${chosen(value, kind)}
        options=${options(value)}
        onChange=${(name) => save(choose(value, kind, name))}
      />
    <//>
  `;
  return html`
    <${Section} title="Session layouts" heading=${2}>
      <p class="dx-note">
        The panes a new session starts with. Sessions that already exist keep theirs. Pane commands run in the session,
        also on a remote target.
      </p>
      ${KINDS.map(picker)}
      ${custom.map(
        ([name, spec]) => html`
          <${CustomRow}
            key=${name}
            name=${name}
            spec=${spec}
            onEdit=${() => setDraft(draftOf(name, spec))}
            onDelete=${() => {
              if (draft && draft.name === name) setDraft(null);
              save(without(value, name));
            }}
          />
        `,
      )}
      ${
        draft
          ? html`
              <${Editor}
                key=${draft.editing ? draft.name : ''}
                value=${value}
                initial=${draft}
                refusal=${refusalOf(error)}
                save=${save}
                onClose=${() => setDraft(null)}
              />
            `
          : html`
              <div class="dx-actions"><${Button} size="sm" onClick=${() => setDraft(newDraft())}>New layout<//></div>
            `
      }
    <//>
  `;
}
