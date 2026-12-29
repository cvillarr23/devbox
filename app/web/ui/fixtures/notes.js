import {html} from '../base/html.js';
import {NotesPad} from '../widgets/notes/notes.js';
import {HOSTILE} from './data.js';

const NOTES =
  '# Hand-off\n\n## Checks before merge\n- [ ] Safari: drag to reorder in Needs me\n- [x] Chrome: copy button\n\nSee [the PR](https://github.com/acme/web/pull/412) and `devbox-notes append`.\n\n## Commands\n```\nnode --test app/tests/ui\n```\n\n## Later\n- tidy the catalog';
const noop = () => {};
const pad = (props) => html`
  <div class="dx-section">
    <${NotesPad}
      content=${NOTES}
      onEdit=${noop}
      onInput=${noop}
      onToggleTask=${noop}
      onFold=${noop}
      folds=${[]}
      ...${props}
    />
  </div>
`;

export const notes = {
  name: 'Notes',
  note: 'Rendered Markdown with foldable sections, tickable tasks and copyable code; Edit swaps in a text box; a banner asks when the file changed outside the page',
  states: {
    rendered: () => pad({status: 'Saved 11:30:02'}),
    'section folded': () => pad({folds: ['Commands']}),
    edit: () => pad({edit: true, status: 'Editing...'}),
    empty: () => pad({content: ''}),
    conflict: () => pad({conflict: {content: 'x', version: 2}, status: 'Not saved - resolve the change above.'}),
    'save failed': () => pad({status: 'Save failed: 500'}),
    hostile: () => pad({content: HOSTILE + '\n\n## <img src=x onerror=1>\n[data](data:text/html,x)'}),
  },
};
