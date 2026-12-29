// Settings > Providers: named model providers a session can use instead of the Claude plan or Codex login.
// The page sees key references and whether they resolve, never a key; a pasted key goes to the server
// once and comes back as a reference. Text from the server goes through htm, which escapes it.
import {
  html,
  useState,
  useEffect,
  useMemo,
  useRef,
  Button,
  Badge,
  Field,
  Input,
  Select,
  Seg,
  List,
  Row,
  Empty,
  Progress,
  Switch,
} from 'devbox/ui';
import {api} from './settings-api.js';
import {Confirm, Pairs, Status} from './settings-sections.js';
import {modelLoader, spendLoader} from '../../ui/session/provider-model.js';
import {
  BUILT_IN,
  MODEL_SOURCES,
  LIMIT_PERIODS,
  MODEL_CHOICES,
  CLAUDE_CHOICES,
  LIMIT_DEFAULTS,
  canLimit,
  canChoose,
  isAutomatic,
  candidateText,
  spendText,
  keyLimitText,
  spendBadge,
  keyBadge,
  loginNote,
  pasteHint,
  pastedKeyNote,
  movedStatus,
  rows,
  presetOptions,
  keyModes,
  PASTE_MODES,
  editorValues,
  fromPreset,
  configFrom,
  problem,
} from './settings-providers-model.js';

const RELOADED =
  'Providers changed in another tab or file since this page loaded. The list is reloaded; check it and try again.';

// A provider's spend against its limit. It is read apart from the listing, so a slow provider holds nothing
// up, and again whenever the listing is; an answer to an earlier read is dropped.
function Spend({row}) {
  const loader = useMemo(() => spendLoader((path) => api(path)), []);
  const [spend, setSpend] = useState(null);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    setSpend(null);
    loader.load(row.id).then((s) => {
      if (s !== undefined) setSpend(s);
    });
    return () => loader.cancel();
  }, [row, again]);
  if (!spend)
    return html`
      <div class="dx-note" role="status">Reading the spend…</div>
    `;
  if (spend.level === 'unknown')
    return html`
      <div class="dx-actions">
        <span class="dx-note err" role="status">${spend.message}</span>
        <${Button} size="sm" aria-label=${`Retry reading the spend of ${row.id}`} onClick=${() => setAgain(again + 1)}>
          Retry
        <//>
      </div>
    `;
  return typeof spend.spent === 'number'
    ? html`
        <${SpendBar} spend=${spend} name=${`Spending limit of ${row.id}`} />
      `
    : null;
}

function SpendBar({spend, name}) {
  const badge = spendBadge(spend);
  const ownLimit = keyLimitText(spend);
  return html`
    <div>
      <${Progress}
        done=${Math.min(spend.spent, spend.limit)}
        total=${spend.limit}
        label=${false}
        tone=${badge && badge[0]}
        name=${name}
        text=${spendText(spend)}
      />
      <p class="dx-note">
        ${spendText(spend)}${
          badge &&
          html`
            ${' '}
            <${Badge} tone=${badge[0]}>${badge[1]}<//>
          `
        }
      </p>
      ${
        ownLimit &&
        html`
          <p class="dx-note">${ownLimit}</p>
        `
      }
    </div>
  `;
}

// The models Automatic picks from with the saved limits, read when opened and again after a save. An answer to
// an earlier read is dropped.
function ModelsThatFit({row}) {
  const loader = useMemo(() => modelLoader((path) => api(path)), []);
  const [result, setResult] = useState(null);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    setResult(null);
    loader.load(row.id, 'claude', '').then((r) => {
      if (r !== undefined) setResult(r);
    });
    return () => loader.cancel();
  }, [row, again]);
  if (!result)
    return html`
      <div class="dx-note" role="status">Reading the models…</div>
    `;
  const auto = result.auto || {candidates: [], reason: result.error || 'the gateway sent no choice'};
  if (!auto.candidates.length)
    return html`
      <div class="dx-actions">
        <span class="dx-note err" role="status">No model to pick: ${auto.reason}</span>
        <${Button} size="sm" aria-label=${`Retry reading the models of ${row.id}`} onClick=${() => setAgain(again + 1)}>
          Retry
        <//>
      </div>
    `;
  return html`
    <${List}>
      ${auto.candidates.map(
        (c) => html`
          <${Row}
            key=${c.id}
            title=${c.id}
            meta=${html`
              <span>${candidateText(c)}</span>
              ${
                c.pick &&
                html`
                  ${' '}
                  <${Badge} tone="done">Picked now<//>
                `
              }
            `}
          />
        `,
      )}
    <//>
    <p class="dx-note">
      With the saved limits, cheapest first. The cost is an estimate for a typical small ticket. The score
      is${' '}${auto.score_source}: one public benchmark, not a measure of your work.
    </p>
  `;
}

// Moves a key from the user's path to devbox's own. It stays open with the error when the move fails, so a retry keeps
// the choice about the old copy, and while a move runs, so its failure is always seen.
function MoveKeyDialog({row, secrets, onMove, onClose}) {
  const [removeOld, setRemoveOld] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const move = async () => {
    setBusy(true);
    setError('');
    try {
      await onMove(row, removeOld);
      onClose();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };
  return html`
    <${Confirm}
      title=${'Move the key of ' + row.id + '?'}
      confirm="Move key"
      busy=${busy}
      onYes=${move}
      onNo=${() => busy || onClose()}
    >
      <p>
        The key is copied from your ${secrets.label} path to devbox's own, ${secrets.provider_path}. Sessions can then
        start without your login, and every session on that machine can read the key.
      </p>
      <${Field} id="prov-move-old" label="Also delete the old copy" hint="Deletes every version at your own path.">
        <${Switch}
          id="prov-move-old"
          label="Also delete the old copy"
          checked=${removeOld}
          disabled=${busy}
          onChange=${setRemoveOld}
        />
      <//>
      <${Status} status=${busy ? {text: 'Moving…', pending: true} : error && {text: error, err: true}} />
    <//>
  `;
}

function ProviderItem({row, secrets, onEdit, onMove, onRemove}) {
  const [asking, setAsking] = useState(false);
  const [moving, setMoving] = useState(false);
  const [showModels, setShowModels] = useState(false);
  const choosable = !row.error && canChoose(row.config || {});
  const [tone, text, detail] = keyBadge(row);
  const login = loginNote(row, secrets.label);
  const dashboard = row.source === 'dashboard';
  return html`
    <div data-provider=${row.id}>
      <${Row}
        title=${(row.config || {}).label || row.id}
        meta=${html`
          <${Badge} tone=${tone}>${text}<//>
          ${' '}
          <${Badge}>${row.id}<//>
          ${' '}
          <${Badge} tone=${dashboard ? 'accent' : ''}>${row.source}<//>
          ${
            row.shadows &&
            html`
              ${' '}
              <${Badge}>replaces the file's entry<//>
            `
          }
        `}
      />
      ${
        detail &&
        html`
          <div class=${'dx-note' + (tone === 'bad' ? ' err' : '')}>${detail}</div>
        `
      }
      ${
        login &&
        html`
          <div class="dx-note">${login}</div>
        `
      }
      <${Pairs} pairs=${rows(row)} />
      ${
        !row.error &&
        row.config &&
        row.config.limit_usd &&
        html`
          <${Spend} row=${row} />
        `
      }
      ${
        choosable &&
        showModels &&
        html`
          <${ModelsThatFit} row=${row} />
        `
      }
      <div class="dx-actions">
        <${Button} size="sm" onClick=${() => onEdit(row)}>${dashboard ? 'Edit' : 'Copy to edit'}<//>
        ${
          choosable &&
          html`
            <${Button}
              size="sm"
              aria-expanded=${String(showModels)}
              aria-label=${`Models that fit on ${row.id}`}
              onClick=${() => setShowModels(!showModels)}
            >
              ${showModels ? 'Hide models' : 'Models that fit'}
            <//>
          `
        }
        ${
          row.movable &&
          html`
            <${Button}
              size="sm"
              aria-label=${`Move key of ${row.id} to devbox's own path`}
              onClick=${() => setMoving(true)}
            >
              Move key
            <//>
          `
        }
        ${
          dashboard &&
          html`
            <${Button} size="sm" variant="danger" onClick=${() => setAsking(true)}>Remove<//>
          `
        }
      </div>
      ${
        moving &&
        html`
          <${MoveKeyDialog} row=${row} secrets=${secrets} onMove=${onMove} onClose=${() => setMoving(false)} />
        `
      }
      ${
        asking &&
        html`
          <${Confirm}
            title=${'Remove ' + row.id + '?'}
            confirm="Remove"
            danger
            onYes=${() => {
              setAsking(false);
              onRemove(row);
            }}
            onNo=${() => setAsking(false)}
          >
            ${row.shadows ? 'The entry in config.toml takes its place again.' : 'Sessions can no longer pick it. A saved key stays where it was saved.'}
          <//>
        `
      }
    </div>
  `;
}

// The key part of the editor: keep the saved reference, paste a key, type a reference, or none.
function KeyFields({values, set, modes, current, secrets}) {
  const forms = secrets.keychain ? ', keychain:service' : '';
  return html`
    <${Field} id="prov-mode" label="Key">
      <${Seg} id="prov-mode" label="Key" options=${modes} value=${values.mode} onChange=${set('mode')} />
    <//>
    ${
      values.mode === 'Keep current' &&
      html`
        <p class="dx-note">
          Keeps${' '}
          <code>${current}</code>
          .
        </p>
      `
    }
    ${
      PASTE_MODES.includes(values.mode) &&
      html`
        <${Field} id="prov-key" label="API key" hint=${pasteHint(values.mode, values.id.trim() || '<id>', secrets)}>
          <${Input}
            id="prov-key"
            type="password"
            autocomplete="off"
            spellcheck="false"
            value=${values.api_key}
            onInput=${set('api_key')}
          />
        <//>
      `
    }
    ${
      values.mode === 'Reference' &&
      html`
        <${Field}
          id="prov-ref"
          label="Key reference"
          hint=${`env:VAR from the gateway's environment (a bare VAR works too), bao:path#field${forms}`}
        >
          <${Input}
            id="prov-ref"
            autocomplete="off"
            spellcheck="false"
            value=${values.ref}
            placeholder="env:OPENROUTER_API_KEY"
            onInput=${set('ref')}
          />
        <//>
      `
    }
    ${
      values.mode === 'No key' &&
      html`
        <p class="dx-note">For a server that takes no key, such as Ollama on your own machine.</p>
      `
    }
  `;
}

// Shown only for a provider whose spend devbox can read.
function LimitFields({values, set}) {
  return html`
    <h4 class="lbl">Spending limit</h4>
    <p class="dx-note">
      Checked when a session starts: from 80% it warns, and at the limit new sessions are refused. A running session is
      not stopped, so also set a limit on the key at the provider.
    </p>
    <${Field}
      id="prov-limit_usd"
      label="Amount (USD)"
      hint="Counts everything the key is used for; empty means no limit"
    >
      <${Input}
        id="prov-limit_usd"
        inputmode="decimal"
        autocomplete="off"
        value=${values.limit_usd}
        placeholder="15"
        onInput=${set('limit_usd')}
      />
    <//>
    <${Field} id="prov-limit_period" label="Period" hint="Resets at 00:00 UTC, a weekly limit on Monday">
      <${Select}
        id="prov-limit_period"
        value=${values.limit_period}
        options=${LIMIT_PERIODS}
        onChange=${set('limit_period')}
      />
    <//>
  `;
}

// How a session gets its model, only for a provider devbox can pick on. The limits also count with a fixed
// model, for a session started with --model auto.
function ChoiceFields({values, set, text}) {
  const limit = (key, label, hint) => html`
    <${Field} id=${'prov-' + key} label=${label} hint=${hint}>
      <${Input}
        id=${'prov-' + key}
        inputmode="decimal"
        autocomplete="off"
        value=${values[key]}
        placeholder=${LIMIT_DEFAULTS[key]}
        onInput=${set(key)}
      />
    <//>
  `;
  return html`
    <h4 class="lbl">Model choice</h4>
    <${Field}
      id="prov-choice"
      label="Sessions start with"
      hint=${isAutomatic(values) ? 'devbox picks a low-cost model within the limits below when a session starts' : ''}
    >
      <${Seg}
        id="prov-choice"
        label="Sessions start with"
        options=${MODEL_CHOICES}
        value=${values.choice}
        onChange=${set('choice')}
      />
    <//>
    ${!isAutomatic(values) && text('model', 'Model', 'The model sessions start with')}
    <p class="dx-note">
      The limits below apply whenever devbox picks: with Automatic here, or for a session started with the model auto.
    </p>
    ${limit('auto_max_cost', 'Highest cost per ticket (USD)', 'An estimate for a typical small ticket, not a cap on what a session spends')}
    ${limit('auto_min_score', 'Lowest score', 'Coding-agent benchmark score')}
    ${limit('auto_min_gain', 'How much better a dearer model must be', 'Points above the cheaper one')}
    <${Field} id="prov-auto_never" label="Never use" hint="Model ids, separated by commas">
      <${Input}
        id="prov-auto_never"
        autocomplete="off"
        spellcheck="false"
        value=${values.auto_never}
        onInput=${set('auto_never')}
      />
    <//>
    <${Field} id="prov-auto_claude" label="Claude models" hint="Your Claude plan already covers them">
      <${Seg}
        id="prov-auto_claude"
        label="Claude models"
        options=${CLAUDE_CHOICES}
        value=${values.auto_claude}
        onChange=${set('auto_claude')}
      />
    <//>
  `;
}

// The add/edit form. ROW is the provider being edited; PRESET is the one Add starts from.
function ProviderEditor({row, preset, listing, onSave, onCancel}) {
  const adding = !row;
  const taken = listing.providers.map((r) => r.id);
  const current = row ? (row.config || {}).key || '' : '';
  const [values, setValues] = useState(() =>
    row
      ? editorValues(row.id, row.config, listing.secrets.available, listing.secrets.keychain)
      : fromPreset(preset, listing.presets, listing.secrets.available, taken, listing.secrets.keychain),
  );
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (key) => (value) => setValues((v) => ({...v, [key]: value}));
  const submit = async (event) => {
    event.preventDefault();
    const why = problem(values, adding, taken);
    if (why) return setStatus({text: why, err: true});
    setBusy(true);
    setStatus(null);
    try {
      await onSave(values.id.trim(), configFrom(values, current, listing.version), adding);
    } catch (e) {
      setStatus({text: e.message, err: true});
      setBusy(false);
    }
  };
  const text = (key, label, hint) => html`
    <${Field} id=${'prov-' + key} label=${label} hint=${hint}>
      <${Input} id=${'prov-' + key} value=${values[key]} onInput=${set(key)} />
    <//>
  `;
  return html`
    <form onSubmit=${submit}>
      <h3>${row ? 'Edit ' + row.id : 'Add ' + (listing.presets[preset] || {}).label}</h3>
      <${Field}
        id="prov-id"
        label="Id"
        hint="Lowercase letters, digits, - and _; environments and sessions name the provider by it"
      >
        <${Input} id="prov-id" value=${values.id} disabled=${!!row} onInput=${set('id')} />
      <//>
      ${text('label', 'Label', 'The name shown when picking a provider')}
      ${text('anthropic_url', 'Claude Code URL', 'Anthropic Messages API base URL; empty if Claude Code cannot use this provider')}
      ${text('responses_url', 'Codex URL', 'OpenAI Responses API base URL; empty if Codex cannot use this provider')}
      <${KeyFields}
        values=${values}
        set=${set}
        modes=${keyModes(listing.secrets.available, current, listing.secrets.keychain)}
        current=${current}
        secrets=${listing.secrets}
      />
      <${Field} id="prov-models" label="Model list">
        <${Select} id="prov-models" value=${values.models} options=${MODEL_SOURCES} onChange=${set('models')} />
      <//>
      ${
        canChoose(values)
          ? html`
              <${ChoiceFields} values=${values} set=${set} text=${text} />
            `
          : text('model', 'Model', 'The model sessions start with')
      }
      ${text('small_model', 'Small model', `For quick background work; empty uses ${isAutomatic(values) ? 'the picked model' : 'Model'}`)}
      ${text('context', 'Context window', 'Tokens; empty leaves it to the agent')}
      ${
        canLimit(values) &&
        html`
          <${LimitFields} values=${values} set=${set} />
        `
      }
      <div class="dx-actions">
        <${Button} variant="primary" type="submit" loading=${busy}>Save<//>
        <${Button} onClick=${onCancel}>Cancel<//>
      </div>
      <${Status} status=${status} />
    </form>
  `;
}

export function ProvidersSection() {
  const [listing, setListing] = useState(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(undefined); // undefined: closed, {preset}: adding, {row}: editing
  const [preset, setPreset] = useState('opencode-go');
  const [status, setStatus] = useState(null);
  const ticket = useRef(0);
  // Loads and writes share one ticket, so an answer that arrives after a newer request is dropped.
  const latest = async (request) => {
    const mine = ++ticket.current;
    const data = await request;
    if (mine === ticket.current) {
      setListing(data);
      setError('');
    }
    return data;
  };
  const load = () => latest(api('/api/providers')).catch((e) => setError(e.message));
  useEffect(() => {
    load();
  }, []);
  // A stale base_version (409) reloads the list, so the next try builds on what is there now.
  const write = async (path, method, body) => {
    try {
      return await latest(api(path, method, body));
    } catch (e) {
      if (e.status !== 409 || !e.data.version) throw e;
      await load();
      throw new Error(RELOADED);
    }
  };
  const save = async (id, body, adding) => {
    await write(`/api/providers/${encodeURIComponent(id)}${adding ? '?create=1' : ''}`, 'PUT', body);
    setEditing(undefined);
    setStatus({text: `Saved ${id}.`});
  };
  const moveKey = async (row, removeOld) => {
    setStatus(null);
    const body = {base_version: listing.version, remove_old: removeOld};
    const {moved} = await write(`/api/providers/${encodeURIComponent(row.id)}/move-key`, 'POST', body);
    setStatus(movedStatus(row.id, moved));
  };
  const remove = (row) =>
    write(`/api/providers/${encodeURIComponent(row.id)}?base_version=${listing.version}`, 'DELETE').then(
      () => setStatus({text: `Removed ${row.id}.`}),
      (e) => setStatus({text: `Remove ${row.id}: ${e.message}`, err: true}),
    );
  if (!listing)
    return error
      ? html`
          <${Empty}
            err
            title=${error}
            action=${html`
              <${Button}
                size="sm"
                onClick=${() => {
                  setError('');
                  load();
                }}
              >
                Retry
              <//>
            `}
          />
        `
      : html`
          <${Empty} title="Loading…" />
        `;
  const options = presetOptions(listing.presets);
  return html`
    <p class="dx-note">
      Model services a session can use instead of your Claude plan or Codex login. devbox stores a reference to each
      key, never the key itself.${pastedKeyNote(listing.secrets)}
    </p>
    ${
      error &&
      html`
        <${Empty}
          err
          title=${error}
          action=${html`
            <${Button} size="sm" onClick=${load}>Retry<//>
          `}
        />
      `
    }
    <${List}>
      <${Row}
        title=${BUILT_IN}
        meta=${html`
          <${Badge} tone="done">Default<//>
          ${' '}
          <${Badge}>built in<//>
        `}
      />
      ${listing.providers.map(
        (row) => html`
          <${ProviderItem}
            key=${row.id}
            row=${row}
            secrets=${listing.secrets}
            onMove=${moveKey}
            onEdit=${(r) => {
              setStatus(null);
              setEditing({row: r});
            }}
            onRemove=${remove}
          />
        `,
      )}
    <//>
    <${Status} status=${status} />
    ${
      editing === undefined
        ? html`
            <div class="dx-actions">
              <${Select}
                id="prov-preset"
                label="Provider to add"
                value=${preset}
                options=${options}
                onChange=${setPreset}
              />
              <${Button}
                onClick=${() => {
                  setStatus(null);
                  setEditing({preset});
                }}
              >
                Add provider
              <//>
              <${Button} size="sm" onClick=${load}>Check keys<//>
            </div>
          `
        : html`
            <${ProviderEditor}
              key=${editing.row ? 'edit:' + editing.row.id : 'add:' + editing.preset}
              row=${editing.row}
              preset=${editing.preset}
              listing=${listing}
              onSave=${save}
              onCancel=${() => setEditing(undefined)}
            />
          `
    }
  `;
}
