// The Agent todo list: the agent's plan and progress, from the session's `todo` widget state.
// TodoList is the sidebar widget's body. Presentational: the widget owns loading and writing, so
// the catalog renders every state from fixtures. todo-model.js orders the steps.
import {useState} from 'preact/hooks';
import {html, cx} from '../../base/html.js';
import {Badge} from '../../base/badge.js';
import {Button, IconButton} from '../../base/button.js';
import {Progress} from '../../base/progress.js';
import {List, Row, Check} from '../../containers/list.js';
import {Input} from '../../base/fields.js';
import {Empty, ErrorRetry, Loading} from '../../base/states.js';
import {ordered, summary} from './todo-model.js';

const STATE_LABEL = {in_progress: 'In progress', blocked: 'Blocked'};

function StepMeta({item}) {
  return html`
    ${
      STATE_LABEL[item.state] &&
      html`
        <${Badge} tone=${item.state === 'blocked' ? 'bad' : 'accent'}>${STATE_LABEL[item.state]}<//>
      `
    }
    ${
      item.state === 'blocked' &&
      item.note &&
      html`
        <span class="dx-note-q">${item.note}</span>
      `
    }
  `;
}

function Step({item, disabled, onTick, onRemove}) {
  const done = item.state === 'done';
  return html`
    <div class=${cx('dx-step', item.state)} data-step=${item.id}>
      <${Row}
        done=${done}
        lead=${html`
          <${Check}
            checked=${done}
            label=${(done ? 'Reopen: ' : 'Done: ') + (item.text || '')}
            disabled=${disabled}
            onChange=${(checked) => onTick(item, checked)}
          />
        `}
        title=${item.text || ''}
        meta=${
          (STATE_LABEL[item.state] || item.note) &&
          html`
            <${StepMeta} item=${item} />
          `
        }
        trail=${
          onRemove &&
          html`
            <${IconButton}
              icon="trash"
              label=${'Remove: ' + (item.text || '')}
              onClick=${() => !disabled && onRemove(item)}
            />
          `
        }
      />
    </div>
  `;
}

function AddForm({onAdd, disabled}) {
  const [text, setText] = useState('');
  const submit = async (e) => {
    e.preventDefault();
    const value = text.trim();
    // Text typed while the add was pending stays.
    if (value && (await onAdd(value))) setText((now) => (now.trim() === value ? '' : now));
  };
  return html`
    <form class="dx-add" onSubmit=${submit}>
      <${Input} label="New step" placeholder="Add a step…" value=${text} onInput=${setText} autocomplete="off" />
      <${Button} type="submit" size="sm" icon="plus" disabled=${disabled || !text.trim()}>Add<//>
    </form>
  `;
}

// items: the todo items, or null while loading. status: the last outcome line; error: a failed read.
// onTick(item, checked), onRemove(item), onAdd(text) -> Promise<boolean>.
export function TodoList({items, status, error, saving = false, onTick, onRemove, onAdd, onRetry}) {
  const s = summary(items);
  const body =
    items === null
      ? error
        ? null
        : html`
            <${Loading} />
          `
      : !items.length
        ? html`
            <${Empty} title="No plan yet." hint="The agent adds its steps with devbox todo add." />
          `
        : html`
            <${Progress} done=${s.done} total=${s.total} blocked=${s.blocked} />
            <${List}>
              ${ordered(items).map(
                (item) => html`
                  <${Step} key=${item.id} item=${item} disabled=${saving} onTick=${onTick} onRemove=${onRemove} />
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
      status &&
      html`
        <div class="dx-needs-status" role="status">${status}</div>
      `
    }
    ${
      onAdd &&
      html`
        <${AddForm} onAdd=${onAdd} disabled=${saving} />
      `
    }
  `;
}
