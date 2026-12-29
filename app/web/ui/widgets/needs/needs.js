// The Needs-me list: what only the user can do, check or decide. NeedsList is the sidebar widget's
// body (one session's items); PmNeeds is the PM workspace's rolled-up panel (a subtree's items,
// each with its session). Presentational: the widget and the workspace own loading and writing,
// so the catalog renders every state from fixtures. needs-model.js builds the rows.
import {useState} from 'preact/hooks';
import {html, cx} from '../../base/html.js';
import {Icon} from '../../base/icons.js';
import {Badge, Kind, Time} from '../../base/badge.js';
import {Button} from '../../base/button.js';
import {Chip} from '../../base/chip.js';
import {List, ListGroup, Row, Check} from '../../containers/list.js';
import {Field, Input, Textarea, Select} from '../../base/fields.js';
import {Cmd} from '../../base/cmd.js';
import {Empty, ErrorRetry, Loading} from '../../base/states.js';
import {KINDS, sections, rowFacts, isOpen, closedRow} from './needs-model.js';

function OpenLink({href}) {
  return html`
    <a class="dx-ibtn" href=${href} target="_blank" rel="noopener noreferrer" aria-label="Open link" title=${href}>
      <${Icon} n="ext" />
    </a>
  `;
}

// A row action. A text action is named by its visible text (label is only the tooltip), so speech
// input can say what it sees; a symbol has no text to say, so its label is the name.
function Act({glyph, label, onClick, disabled, symbol = false}) {
  return symbol
    ? html`
        <${Button} variant="ghost" size="sm" title=${label} disabled=${disabled} onClick=${onClick}>
          <span aria-hidden="true">${glyph}</span>
          <span class="dx-sr">${label}</span>
        <//>
      `
    : html`
        <${Button} variant="ghost" size="sm" title=${label} disabled=${disabled} onClick=${onClick}>${glyph}<//>
      `;
}

function rowMeta(row, facts) {
  const n = row.items.length;
  return html`
    <${Kind} k=${row.kind} />
    ${
      n > 1 &&
      html`
        <${Badge} tone="accent" title=${n + ' items share the key ' + row.key + '; one tick closes them all'}>×${n}<//>
      `
    }
    ${facts.sessions.map(
      (s) => html`
        <span class="dx-src" key=${s}>${s}</span>
      `,
    )}
    ${facts.who.map(
      (w) => html`
        <span key=${w}>${w}</span>
      `,
    )}
    ${facts.links.map(
      (href) => html`
        <${OpenLink} key=${href} href=${href} />
      `,
    )}
    ${facts.commands.map(
      (c) => html`
        <${Cmd} key=${c} text=${c} />
      `,
    )}
    ${
      facts.note &&
      html`
        <span class="dx-note-q">“${facts.note}”</span>
      `
    }
    ${
      facts.key &&
      html`
        <span class="mono">key ${facts.key}</span>
      `
    }
  `;
}

// One item or keyed group. actions: buttons shown under the meta line. merging: the row picked
// with Merge…, drawn with an outline.
export function NeedRow({row, source = false, now, onTick, actions, merging = false, disabled = false}) {
  const first = row.items[0];
  const facts = rowFacts(row, {source, now});
  const label = (facts.done ? 'Reopen: ' : 'Done: ') + (first.text || '');
  return html`
    <div class=${cx('dx-needrow', merging && 'merging')} data-row=${row.id}>
      <${Row}
        done=${facts.done}
        lead=${html`
          <${Check}
            checked=${facts.done}
            label=${label}
            disabled=${disabled}
            onChange=${(checked) => onTick && onTick(row, checked)}
          />
        `}
        title=${first.text || ''}
        meta=${rowMeta(row, facts)}
        trail=${
          facts.when &&
          html`
            <${Time} t=${facts.when} />
          `
        }
        detail=${
          actions &&
          html`
            <div class="dx-acts">${actions}</div>
          `
        }
      />
    </div>
  `;
}

function Status({text}) {
  return html`
    <div class="dx-needs-status" role="status">${text}</div>
  `;
}

// The widget's add form: a line of text and its kind.
function AddForm({onAdd, disabled, onTyping}) {
  const [text, setText] = useState('');
  const [kind, setKind] = useState(KINDS[0]);
  const submit = async (e) => {
    e.preventDefault();
    const value = text.trim();
    if (value && (await onAdd({text: value, kind}))) {
      setText('');
      if (onTyping) onTyping('');
    }
  };
  return html`
    <form class="dx-add" onSubmit=${submit}>
      <${Input}
        label="New item"
        placeholder="Add something you need to do…"
        value=${text}
        onInput=${(v) => {
          setText(v);
          if (onTyping) onTyping(v);
        }}
        autocomplete="off"
      />
      <${Select} label="Kind" value=${kind} options=${KINDS} onChange=${setKind} />
      <${Button} type="submit" size="sm" icon="plus" disabled=${disabled || !text.trim()}>Add<//>
    </form>
  `;
}

// The inline editor for one item. draft: {id, v, fields}, kept by the owner across re-renders.
function EditForm({draft, onChange, onSave, onCancel, error, saving}) {
  const set = (name) => (value) => onChange({...draft, fields: {...draft.fields, [name]: value}});
  const f = draft.fields;
  return html`
    <form
      class="dx-edit"
      onSubmit=${(e) => {
        e.preventDefault();
        onSave(draft);
      }}
    >
      <${Input} label="Text" placeholder="Text" value=${f.text || ''} onInput=${set('text')} />
      <${Select} label="Kind" value=${f.kind} options=${KINDS} onChange=${set('kind')} />
      <${Input} label="Link (https://…)" placeholder="Link (https://…)" value=${f.link || ''} onInput=${set('link')} />
      <${Textarea} label="Command" placeholder="Command" rows=${3} value=${f.command || ''} onInput=${set('command')} />
      ${
        error &&
        html`
          <span class="err">${error}</span>
        `
      }
      <div class="dx-acts">
        <${Button} type="submit" size="sm" variant="primary" disabled=${saving}>Save<//>
        <${Button} size="sm" onClick=${onCancel}>Cancel<//>
      </div>
    </form>
  `;
}

function EditActions({row, at, last, onMove, onEdit, onDismiss, disabled}) {
  return html`
    <${Act} symbol glyph="↑" label="Move up" disabled=${disabled || at === 0} onClick=${() => onMove(row, at, -1)} />
    <${Act} symbol glyph="↓" label="Move down" disabled=${disabled || last} onClick=${() => onMove(row, at, 1)} />
    <${Act} symbol glyph="✎" label="Edit" disabled=${disabled} onClick=${() => onEdit(row)} />
    <${Act} glyph="Dismiss" label="No longer needed" disabled=${disabled} onClick=${() => onDismiss(row)} />
  `;
}

// The widget body.
// rows: open rows (needs-model rows(...)), or null while loading; closed: closed items, newest first.
// status: the last outcome line ("Done. The agent that asked was told."); error: a failed read.
// draft + onDraft: the open edit, owned by the widget so it survives a reload; saveError: why it was refused.
// onTick(row, checked), onMove(row, at, dir), onDismiss(row), onSave(draft), onAdd({text, kind}) -> Promise<boolean>.
export function NeedsList({
  rows,
  closed: shown = [],
  now,
  status,
  error,
  saving = false,
  editing = false,
  onEditing,
  draft,
  onDraft,
  saveError,
  onTick,
  onMove,
  onDismiss,
  onSave,
  onAdd,
  doneOpen = false,
  onDoneOpen,
  onRetry,
}) {
  const closed = rows === null ? [] : shown;
  const [adding, setAdding] = useState(false);
  // With nothing to do the widget is one line; the add form opens from it.
  const idle = !!onAdd && rows !== null && !rows.length && !closed.length && !adding && !editing && !error && !status;
  const noop = () => {};
  const edit = (row) =>
    onDraft &&
    onDraft({
      id: row.items[0].id,
      v: row.items[0].v,
      fields: {
        text: row.items[0].text,
        kind: row.items[0].kind,
        link: row.items[0].link,
        command: row.items[0].command,
      },
    });
  const body =
    rows === null
      ? error
        ? null
        : html`
            <${Loading} />
          `
      : !rows.length
        ? html`
            <${Empty}
              title="Nothing needs you right now."
              action=${
                idle &&
                html`
                  <${Button} variant="ghost" size="sm" icon="plus" onClick=${() => setAdding(true)}>Add<//>
                `
              }
            />
          `
        : html`
            <${List}>
              ${rows.map((row, at) =>
                draft && draft.id === row.items[0].id
                  ? html`
                      <${EditForm}
                        key=${row.id}
                        draft=${draft}
                        onChange=${onDraft || noop}
                        onSave=${onSave || noop}
                        onCancel=${() => onDraft && onDraft(null)}
                        error=${saveError}
                        saving=${saving}
                      />
                    `
                  : html`
                      <${NeedRow}
                        key=${row.id}
                        row=${row}
                        now=${now}
                        onTick=${onTick}
                        disabled=${saving}
                        actions=${
                          editing &&
                          isOpen(row.items[0]) &&
                          html`
                            <${EditActions}
                              row=${row}
                              at=${at}
                              last=${at === rows.length - 1}
                              onMove=${onMove || noop}
                              onEdit=${edit}
                              onDismiss=${onDismiss || noop}
                              disabled=${saving}
                            />
                          `
                        }
                      />
                    `,
              )}
            <//>
          `;
  return html`
    ${
      error &&
      html`
        <${ErrorRetry} text=${error} onRetry=${onRetry} />
      `
    }${body}
    ${
      closed.length > 0 &&
      doneOpen &&
      html`
        <${ListGroup} label=${closed.length + ' done'}>
          ${closed.map(
            (i) => html`
              <${NeedRow}
                key=${i.session + '/' + i.id}
                row=${closedRow(i)}
                now=${now}
                onTick=${onTick}
                disabled=${saving}
              />
            `,
          )}
        <//>
      `
    }
    ${
      onAdd &&
      rows !== null &&
      !idle &&
      html`
        <${AddForm}
          onAdd=${onAdd}
          disabled=${saving}
          onTyping=${(v) => {
            if (v) setAdding(true);
          }}
        />
      `
    }
    <div class="dx-add">
      ${
        rows &&
        (rows.length > 0 || editing) &&
        html`
          <${Button} variant="ghost" size="sm" onClick=${() => onEditing && onEditing(!editing)}>
            ${editing ? 'Done editing' : 'Edit'}
          <//>
        `
      }
      ${
        closed.length > 0 &&
        html`
          <${Button}
            variant="ghost"
            size="sm"
            aria-expanded=${String(doneOpen)}
            onClick=${() => onDoneOpen && onDoneOpen(!doneOpen)}
          >
            ${doneOpen ? 'Hide done' : closed.length + ' done'}
          <//>
        `
      }
    </div>
    ${
      status &&
      html`
        <${Status} text=${status} />
      `
    }
  `;
}

function PmActions({row, merging, onDismiss, onMerge, busy}) {
  const pick = merging && merging !== row.id;
  return html`
    <${Act}
      glyph="Dismiss"
      label="No longer needed: closes every item in this row"
      disabled=${busy}
      onClick=${() => onDismiss(row)}
    />
    ${
      merging === row.id
        ? html`
            <${Act} glyph="Cancel merge" label="Cancel merge" onClick=${() => onMerge(null)} />
          `
        : pick
          ? html`
              <${Act}
                glyph="Merge here"
                label="Give both one key: they show as one row and one tick closes both"
                disabled=${busy}
                onClick=${() => onMerge(row, true)}
              />
            `
          : html`
              <${Act}
                glyph="Merge…"
                label="Pick another item that asks for the same thing"
                onClick=${() => onMerge(row)}
              />
            `
    }
  `;
}

// The PM panel's items: Decide first, then Do / check, then the done ones when asked for.
// rows: open rows across the subtree, or null while loading. prompts: how many pending prompts sit above (they
// make "Nothing needs you" untrue). merging: the id of the row picked with Merge…; onMerge(row) picks,
// onMerge(row, true) merges the pick into ROW, onMerge(null) cancels.
export function PmNeeds({
  rows,
  closed = [],
  now,
  prompts = 0,
  error,
  note,
  showDone = false,
  onShowDone,
  merging = null,
  onTick,
  onDismiss,
  onMerge,
  onRetry,
  busy = false,
}) {
  const {decide, work} = sections(rows || []);
  const group = (label, list) =>
    list.length > 0 &&
    html`
      <${ListGroup} label=${label + ' · ' + list.length}>
        ${list.map(
          (row) => html`
            <${NeedRow}
              key=${row.id}
              row=${row}
              source
              now=${now}
              disabled=${busy}
              merging=${merging === row.id}
              onTick=${onTick}
              actions=${html`
                <${PmActions} row=${row} merging=${merging} busy=${busy} onDismiss=${onDismiss} onMerge=${onMerge} />
              `}
            />
          `,
        )}
      <//>
    `;
  const closedRows = closed.map(closedRow);
  return html`
    <div class="dx-filter">
      <${Chip} icon="check" pressed=${showDone} onClick=${() => onShowDone && onShowDone(!showDone)}>Show done<//>
    </div>
    ${
      error &&
      html`
        <${ErrorRetry} text=${error} onRetry=${onRetry} />
      `
    }
    ${
      rows === null &&
      !error &&
      html`
        <${Loading} />
      `
    }
    ${
      rows &&
      !rows.length &&
      !prompts &&
      html`
        <${Empty} title="Nothing needs you." />
      `
    }
    ${group('Decide', decide)}${group('Do / check', work)}
    ${
      showDone &&
      html`
        <${ListGroup} label=${'Done · ' + closed.length + (closed.length ? ' · newest first' : '')}>
          ${closedRows.map(
            (row) => html`
              <${NeedRow} key=${row.id} row=${row} source now=${now} disabled=${busy} onTick=${onTick} />
            `,
          )}
        <//>
      `
    }
    ${
      note &&
      html`
        <${Status} text=${note} />
      `
    }
  `;
}
