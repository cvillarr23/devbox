// The Notes pad: rendered Markdown by default, a text box in Edit mode, and the banner shown when
// the file changed outside the page. Presentational: the widget owns loading, saving and merging,
// so the catalog renders every state from fixtures.
import {useEffect, useRef} from 'preact/hooks';
import {html} from '../../base/html.js';
import {Button} from '../../base/button.js';
import {Textarea} from '../../base/fields.js';
import {Markdown} from '../../base/markdown.js';
import {Empty} from '../../base/states.js';

const PLACEHOLDER = 'Notes for this session. Agents can add to them with: devbox-notes append "..."';

function Conflict({theirs, onTheirs, onMine}) {
  return html`
    <div class="dx-banner" role="alert">
      Notes changed outside this page (probably an agent).
      ${
        theirs !== undefined &&
        html`
          <pre class="theirs" aria-label="The newer text" tabindex="0">${theirs}</pre>
        `
      }
      <div class="acts">
        <${Button} size="sm" onClick=${onTheirs}>Load theirs<//>
        <${Button} size="sm" onClick=${onMine}>Keep mine<//>
      </div>
    </div>
  `;
}

export function NotesPad({
  content,
  edit,
  onEdit,
  onInput,
  onToggleTask,
  folds,
  onFold,
  conflict,
  theirs,
  onTheirs,
  onMine,
  status,
  rev,
  onEscape,
}) {
  const root = useRef(null);
  // Entering Edit puts the cursor in the text box; autofocus is not reapplied on a remount.
  useEffect(() => {
    const t = edit && root.current && root.current.querySelector('textarea');
    if (t) t.focus();
  }, [edit]);
  const body = edit
    ? html`
        <${Textarea}
          rows=${16}
          value=${content}
          label="Notes"
          placeholder=${PLACEHOLDER}
          spellcheck="false"
          onKeyDown=${(e) => e.key === 'Escape' && onEscape && onEscape()}
          onInput=${onInput}
        />
      `
    : content.trim()
      ? html`
          <${Markdown}
            key=${rev}
            src=${content}
            onToggleTask=${onToggleTask}
            folds=${folds}
            onFold=${onFold}
            copyable
          />
        `
      : html`
          <${Empty} title="No notes yet. Press Edit to write some." />
        `;
  return html`
    <div class="dx-notes" ref=${root}>
      ${
        conflict &&
        html`
          <${Conflict} theirs=${theirs} onTheirs=${onTheirs} onMine=${onMine} />
        `
      }
      <div class="bar">
        <span class="status" role="status">${status}</span>
        <${Button} onClick=${onEdit}>${edit ? 'Done' : 'Edit'}<//>
      </div>
      ${body}
    </div>
  `;
}
