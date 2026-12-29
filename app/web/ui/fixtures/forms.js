import {useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {Field, Input, Textarea, Select, Switch, Seg} from '../base/fields.js';
import {Combobox} from '../base/combobox.js';
import {Markdown} from '../base/markdown.js';
import {MODELS, MODEL_ROWS, HOSTILE} from './data.js';

function SwitchDemo() {
  const [on, setOn] = useState(true);
  return html`
    <div class="cat-row">
      <${Switch} label="Allow plugin widgets" checked=${on} onChange=${setOn} />
      <span>Allow plugin widgets</span>
    </div>
  `;
}

function SegDemo() {
  const [v, setV] = useState('Auto');
  return html`
    <${Seg} label="Size" options=${['Auto', 'Compact', 'Comfortable']} value=${v} onChange=${setV} />
  `;
}

export const fields = {
  name: 'Form fields',
  note: 'Text, textarea, select, switch and segmented controls with hint, error and disabled states',
  states: {
    text: () => html`
      <${Field} id="fx-title" label="Title" hint="What this session is about, in a few words.">
        <${Input} id="fx-title" value="Needs-me widget and card badge" />
      <//>
    `,
    error: () => html`
      <${Field} id="fx-wi" label="Work item" error="JIRA-9999 was not found in Jira.">
        <${Input} id="fx-wi" value="JIRA-9999" />
      <//>
    `,
    disabled: () => html`
      <${Field} id="fx-port" label="Port (managed)"><${Input} id="fx-port" value="7690" disabled /><//>
    `,
    textarea: () => html`
      <${Field} id="fx-notes" label="Notes"><${Textarea} id="fx-notes" value=${'## Checks\n- [ ] Safari'} /><//>
    `,
    switch: () => html`
      <${SwitchDemo} />
    `,
    segmented: () => html`
      <${SegDemo} />
    `,
  },
};

export const select = {
  name: 'Select and combobox',
  note: 'Segmented for up to four fixed options, a select for longer fixed lists, a combobox for open-ended lists',
  states: {
    select: () => html`
      <${Field} id="fx-prov" label="Provider">
        <${Select}
          id="fx-prov"
          value="OpenRouter"
          options=${['OpenRouter', 'Local (Ollama)', 'OpenAI-compatible URL…']}
        />
      <//>
    `,
    'select, disabled': () => html`
      <${Field} id="fx-prov2" label="Provider">
        <${Select} id="fx-prov2" value="OpenRouter" options=${['OpenRouter']} disabled />
      <//>
    `,
    'combobox, closed': () => html`
      <${Field} id="fx-cb0" label="Model"><${Combobox} id="fx-cb0" value="qwen/qwen3-coder" options=${MODELS} /><//>
    `,
    'combobox, typing': () => html`
      <div class="cat-tall">
        <${Field} id="fx-cb1" label="Model" hint="Type to search, or enter any model id.">
          <${Combobox} id="fx-cb1" value="co" options=${MODELS} defaultOpen />
        <//>
      </div>
    `,
    'combobox, details': () => html`
      <div class="cat-tall">
        <${Field} id="fx-cb3" label="Model">
          <${Combobox}
            id="fx-cb3"
            value=""
            options=${MODEL_ROWS}
            defaultOpen
            foot="Tool-capable models only · per 1M tokens in/out"
          />
        <//>
      </div>
    `,
    'combobox, labelled option': () => html`
      <div class="cat-tall">
        <${Field} id="fx-cb4" label="Model">
          <${Combobox}
            id="fx-cb4"
            value=""
            options=${[{value: 'auto', label: 'Automatic', detail: 'now z-ai/glm-5 · $0.06'}, ...MODEL_ROWS]}
            defaultOpen
          />
        <//>
      </div>
    `,
    'combobox, no match': () => html`
      <div class="cat-tall short">
        <${Field} id="fx-cb2" label="Model">
          <${Combobox} id="fx-cb2" value="my-finetune-v2" options=${MODELS} defaultOpen />
        <//>
      </div>
    `,
  },
};

const NOTES =
  '## Checks before merge\n- [ ] Safari: drag to reorder in Needs me\n- [x] Chrome: copy button\n\nSee [the PR](https://github.com/acme/web/pull/412), `code`, *em* and **strong**.\n\n| Repo | PR |\n|---|---|\n| acme/web | 412 |\n\n---\n1. first\n2. second\n```\ndevbox upgrade --restart\n```';

export const markdown = {
  name: 'Markdown',
  note: 'parseMarkdown to vnodes: tasks, tables, code, http(s) links only',
  states: {
    notes: () => html`
      <div class="dx-section"><${Markdown} src=${NOTES} /></div>
    `,
    'live tasks': () => html`
      <div class="dx-section"><${Markdown} src=${'- [ ] tick me\n- [x] done'} onToggleTask=${() => {}} /></div>
    `,
    hostile: () => html`
      <div class="dx-section">
        <${Markdown} src=${HOSTILE + '\n\n[data](data:text/html,x) [ok](https://example.com)'} />
      </div>
    `,
  },
};
