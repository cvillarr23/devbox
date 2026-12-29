// A registry setting as a field: its plain title with the key beside it, where its value comes from,
// and the control its type calls for. Text from the server goes through htm, which escapes it.
import {html, useState, useEffect, Section, Field, Input, Select, Switch, Seg, Check, Button, Badge} from 'devbox/ui';
import {REASONS_BY_LEVEL, LEVELS, LEVEL_LABEL, parseLevels, withLevel} from '../../ui/session/attention-model.js';

const {labelOf} = window.devboxSettingsCategories;
const DEFAULT_KINDS = (choices) => choices.filter((kind) => !['update', 'done'].includes(kind));
const LEVEL_OPTIONS = LEVELS.map((l) => ({value: l, label: LEVEL_LABEL[l]}));
const SOURCE_TONE = {env: 'waiting', default: ''};

// The picked kinds are kept here too, so two quick ticks both build on the first before it is saved.
function Kinds({setting, onSave}) {
  const initial = () => new Set(setting.value || DEFAULT_KINDS(setting.choices));
  const [picked, setPicked] = useState(initial);
  useEffect(() => setPicked(initial()), [setting.value]);
  const toggle = (kind, on) => {
    const next = setting.choices.filter((k) => (k === kind ? on : picked.has(k)));
    setPicked(new Set(next));
    onSave(next);
  };
  return html`
    <div class="dx-checks">
      ${setting.choices.map(
        (kind) => html`
          <label key=${kind}>
            <${Check}
              label=${kind}
              checked=${picked.has(kind)}
              disabled=${setting.read_only}
              onChange=${(on) => toggle(kind, on)}
            />
            ${' '}${kind}
          </label>
        `,
      )}
    </div>
  `;
}

function Control({setting, onSave}) {
  const id = 'f-' + setting.key.replace(/\./g, '-');
  const disabled = setting.read_only;
  const [text, setText] = useState(String(setting.value ?? ''));
  useEffect(() => setText(String(setting.value ?? '')), [setting.value]);
  if (setting.type === 'bool')
    return html`
      <${Switch} id=${id} label=${labelOf(setting)} checked=${setting.value} disabled=${disabled} onChange=${onSave} />
    `;
  if (setting.type === 'choice') {
    return setting.choices.length <= 4
      ? html`
          <${Seg}
            label=${labelOf(setting)}
            options=${setting.choices}
            value=${setting.value}
            disabled=${disabled}
            onChange=${onSave}
          />
        `
      : html`
          <${Select}
            id=${id}
            value=${setting.value}
            options=${setting.choices}
            disabled=${disabled}
            onChange=${onSave}
          />
        `;
  }
  if (setting.type === 'kinds')
    return html`
      <${Kinds} setting=${setting} onSave=${onSave} />
    `;
  const commit = () => onSave(setting.type === 'int' ? Number(text) : text.trim());
  return html`
    <${Input}
      id=${id}
      type=${setting.type === 'int' ? 'number' : 'text'}
      value=${text}
      disabled=${disabled}
      onInput=${setText}
      onChange=${commit}
    />
  `;
}

// The title, then the key when the title isn't the key, the source and whether a change waits for a restart.
function FieldLabel({setting}) {
  return html`
    <span class="lbl">${labelOf(setting)}</span>
    ${
      setting.label &&
      html`
        ${' '}
        <code class="key">${setting.key}</code>
      `
    }${' '}
    <${Badge} tone=${SOURCE_TONE[setting.source] ?? 'accent'}>${setting.source}<//>
    ${
      setting.apply === 'restart' &&
      html`
        ${' '}
        <${Badge}>needs restart<//>
      `
    }
  `;
}

const ResetButton = ({setting, onSave}) =>
  !setting.read_only &&
  setting.source === 'local.toml' &&
  html`
    <${Button} size="sm" variant="ghost" onClick=${() => onSave(setting.key, null)}>Reset to default<//>
  `;

function SettingField({setting, onSave}) {
  const id = 'f-' + setting.key.replace(/\./g, '-');
  const note = setting.read_only
    ? `${setting.description} Set by the environment variable ${setting.env}; change it where it is set.`
    : setting.description;
  return html`
    <div data-key=${setting.key}>
      <${Field}
        id=${id}
        label=${html`
          <${FieldLabel} setting=${setting} />
        `}
        hint=${note}
      >
        <${Control} setting=${setting} onSave=${(value) => onSave(setting.key, value)} />
      <//>
      <${ResetButton} setting=${setting} onSave=${onSave} />
    </div>
  `;
}

// attention.levels as one level picker per reason; each change saves the whole override list. The text
// is kept here too, so two quick picks both build on the first before it is saved.
function AttentionLevels({setting, onSave}) {
  const [text, setText] = useState(setting.value || '');
  useEffect(() => setText(setting.value || ''), [setting.value]);
  const moved = parseLevels(text);
  const pick = (reason) => (level) => {
    const next = withLevel(text, reason, level);
    setText(next);
    onSave(setting.key, next);
  };
  return html`
    <div data-key=${setting.key}>
      <${Field}
        id="f-attention-levels"
        label=${html`
          <${FieldLabel} setting=${setting} />
        `}
        hint="The level each reason raises. Needs you notifies, Check soon and On track don't, Idle hides the reason."
      >
        <div class="att-levels" role="group" aria-label="Level for each reason">
          ${REASONS_BY_LEVEL.map(
            ([reason, level, what]) => html`
              <div class="att-level" key=${reason}>
                <label for=${'f-level-' + reason}>
                  <code>${reason}</code>
                  <span>${what}</span>
                </label>
                <${Select}
                  id=${'f-level-' + reason}
                  value=${moved[reason] || level}
                  options=${LEVEL_OPTIONS}
                  disabled=${setting.read_only}
                  onChange=${pick(reason)}
                />
              </div>
            `,
          )}
        </div>
      <//>
      <${ResetButton} setting=${setting} onSave=${onSave} />
    </div>
  `;
}

// The field for any registry setting: attention.levels as pickers rather than text, the rest by type.
export function FieldFor({setting, onSave}) {
  return setting.key === 'attention.levels'
    ? html`
        <${AttentionLevels} setting=${setting} onSave=${onSave} />
      `
    : html`
        <${SettingField} setting=${setting} onSave=${onSave} />
      `;
}

export const Fields = ({settings, onSave}) =>
  settings.map(
    (s) => html`
      <${FieldFor} key=${s.key} setting=${s} onSave=${onSave} />
    `,
  );

// A card of registry settings, with the card's note under its title. children follow the fields.
export function FieldsCard({card, onSave, children}) {
  return html`
    <${Section} title=${card.title} heading=${2}>
      ${
        card.note &&
        html`
          <p class="dx-note">${card.note}</p>
        `
      }
      <${Fields} settings=${card.settings} onSave=${onSave} />
      ${children}
    <//>
  `;
}
