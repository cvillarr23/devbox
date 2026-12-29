// The Activity feed: journal entries and, behind the System chip, event-log rows, grouped by day
// (activity-model.js builds the rows). Presentational: the widget owns loading and the filter
// state, so the catalog renders every state from fixtures.
import {useState} from 'preact/hooks';
import {html} from '../../base/html.js';
import {Icon} from '../../base/icons.js';
import {Badge, Kind, Time} from '../../base/badge.js';
import {Chip, FilterBar} from '../../base/chip.js';
import {List, ListGroup, Row} from '../../containers/list.js';
import {Input, Select, Seg} from '../../base/fields.js';
import {ago as since} from '../../session/workspace-model.js';
import {Button} from '../../base/button.js';
import {Cmd} from '../../base/cmd.js';
import {Markdown} from '../../base/markdown.js';
import {Empty, ErrorRetry, Loading} from '../../base/states.js';
import {safeUrl} from '../../base/safe-url.js';
import * as registry from '../registry.js';
import {
  AUTHORS,
  AUTHOR_LABELS,
  SCOPES,
  SCOPE_LABELS,
  TYPE_LABELS,
  USER_TYPES,
  dayGroups,
  hasDetail,
  statusParts,
  when,
} from './activity-model.js';

function OpenLink({href, label = 'Open link'}) {
  return html`
    <a
      class="dx-ibtn"
      href=${safeUrl(href)}
      target="_blank"
      rel="noopener noreferrer"
      aria-label=${label}
      title=${label}
    >
      <${Icon} n="ext" />
    </a>
  `;
}

// The PR badge (the overridable pr-badge), opening the PR when devbox knows its URL.
function PrLink({pr}) {
  const PrBadge = registry.get('pr-badge');
  const badge = html`
    <${PrBadge} pr=${pr} />
  `;
  return pr.url
    ? html`
        <a class="dx-plain" href=${safeUrl(pr.url)} target="_blank" rel="noopener noreferrer">${badge}</a>
      `
    : badge;
}

function rowMeta(row) {
  return html`
    <${Kind} k=${row.kind}>${row.label}<//>
    <span>${row.who}</span>
    ${
      row.session &&
      html`
        <span class="dx-src">${row.session}</span>
      `
    }
    ${
      row.pr &&
      html`
        <${PrLink} pr=${row.pr} />
      `
    }
    ${
      row.stage &&
      html`
        <${Badge} tone=${row.stage.tone}>${row.stage.text}<//>
      `
    }
    ${
      row.command &&
      html`
        <${Cmd} text=${row.command} />
      `
    }
    ${
      row.link &&
      html`
        <${OpenLink} href=${row.link} />
      `
    }
  `;
}

// The expanded body: a fix's problem, the text, why, command output and tags.
function EntryDetail({entry}) {
  const tags = String(entry.tags || '')
    .split(',')
    .map((t) => t.trim())
    .filter(Boolean);
  return html`
    ${
      entry.problem &&
      html`
        <span class="lbl">Problem</span>
        <${Markdown} src=${entry.problem} />
      `
    }
    ${
      entry.text &&
      html`
        ${
          entry.problem &&
          html`
            <span class="lbl">Fix</span>
          `
        }
        <${Markdown} src=${entry.text} />
      `
    }
    ${
      entry.why &&
      html`
        <span class="lbl">Why</span>
        <${Markdown} src=${entry.why} />
      `
    }
    ${
      entry.output &&
      html`
        <pre>${entry.output}</pre>
      `
    }
    ${
      tags.length > 0 &&
      html`
        <div class="tags">
          ${tags.map(
            (t) => html`
              <${Badge} key=${t}>${t}<//>
            `,
          )}
        </div>
      `
    }
  `;
}

function ActivityRow({row, open, onToggle}) {
  const lead = html`
    <span class=${'k-' + row.kind}><${Icon} n=${row.icon} /></span>
  `;
  const trail = html`
    <${Time} t=${when(row.at)} />
  `;
  if (row.source !== 'journal' || !hasDetail(row.entry))
    return html`
      <${Row} lead=${lead} title=${row.title} meta=${rowMeta(row)} trail=${trail} />
    `;
  // The title is the disclosure button rather than the whole row: the row holds links and a copy
  // button, which can't sit inside a button.
  const title = html`
    <button type="button" class="dx-disclose" aria-expanded=${String(!!open)} onClick=${() => onToggle(row.key)}>
      ${row.title}
    </button>
  `;
  return html`
    <${Row}
      lead=${lead}
      title=${title}
      meta=${rowMeta(row)}
      trail=${trail}
      detail=${
        open &&
        html`
          <${EntryDetail} entry=${row.entry} />
        `
      }
    />
  `;
}

function Filters({chips, view, onView, system, onSystem, author, onAuthor, query, onQuery}) {
  const options = [
    {value: 'curated', label: 'Curated'},
    {value: 'all', label: 'All'},
    ...chips.map((t) => ({value: t, label: TYPE_LABELS[t] || t})),
  ];
  const byLabel = Object.fromEntries(AUTHORS.map((a) => [AUTHOR_LABELS[a], a]));
  // System sits on the second row, which wraps: at the end of the chip row it would scroll out of
  // a sidebar once a session has a few entry types.
  return html`
    <${FilterBar} label="Activity filter" value=${view} onChange=${onView} options=${options} />
    <div class="dx-filter wrap">
      <${Seg}
        size="sm"
        label="Author"
        options=${AUTHORS.map((a) => AUTHOR_LABELS[a])}
        value=${AUTHOR_LABELS[author]}
        onChange=${(l) => onAuthor(byLabel[l])}
      />
      <${Chip} icon="pulse" pressed=${system} onClick=${() => onSystem(!system)}>System<//>
      <${Input} type="search" label="Search activity" placeholder="Search…" value=${query} onInput=${onQuery} />
    </div>
  `;
}

function Rows({rows, total, now, expanded, toggle}) {
  if (!rows.length && !total)
    return html`
      <${Empty} big title="No activity yet." hint="Decisions, fixes and PRs from this session show up here." />
    `;
  if (!rows.length)
    return html`
      <${Empty} title="Nothing matches these filters." />
    `;
  return html`
    <${List}>
      ${dayGroups(rows, now).map(
        (g) => html`
          <${ListGroup} key=${g.label} label=${g.label}>
            ${g.rows.map(
              (r) => html`
                <${ActivityRow} key=${r.key} row=${r} open=${expanded.has(r.key)} onToggle=${toggle} />
              `,
            )}
          <//>
        `,
      )}
    <//>
  `;
}

// A failed reload keeps the rows already shown under its retry line.
function Body({rows, error, onRetry, ...rest}) {
  const retry =
    error &&
    html`
      <${ErrorRetry} text=${error} onRetry=${onRetry} />
    `;
  if (!rows)
    return (
      retry ||
      html`
        <${Loading} />
      `
    );
  return html`
    ${retry}
    <${Rows} rows=${rows} ...${rest} />
  `;
}

// The hand-off status block: goal, state and next steps, from `devbox handoff write`.
function StatusBlock({status, now}) {
  const parts = statusParts(status);
  if (!parts.length) return null;
  const ago = status.updated_at ? since(status.updated_at, now === undefined ? Date.now() / 1000 : now) : '';
  return html`
    <div class="dx-status" role="group" aria-label="Status">
      <span class="hd">
        Status${
          ago &&
          html`
            ${' '}· hand-off ${ago === 'just now' ? ago : ago + ' ago'}
          `
        }
      </span>
      ${parts.map(
        ([label, src]) => html`
          <span class="lbl" key=${label}>${label}</span>
          <${Markdown} src=${src} />
        `,
      )}
    </div>
  `;
}

// This session, its subtree's curated outcomes, or every entry below it.
function ScopeBar({scope, onScope}) {
  const byLabel = Object.fromEntries(SCOPES.map((s) => [SCOPE_LABELS[s], s]));
  return html`
    <div class="dx-filter wrap">
      <${Seg}
        size="sm"
        label="Scope"
        options=${SCOPES.map((s) => SCOPE_LABELS[s])}
        value=${SCOPE_LABELS[scope]}
        onChange=${(l) => onScope(byLabel[l])}
      />
    </div>
  `;
}

// The user's own entry: onAdd(type, text) resolves to an error message, or null once saved. The
// draft stays until it is saved, so a failed add loses nothing, and is read-only while saving, so
// clearing it never drops text typed after the submit.
function AddEntry({onAdd}) {
  const [type, setType] = useState('note');
  const [text, setText] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    if (!text.trim() || busy) return;
    setBusy(true);
    const failed = await onAdd(type, text);
    setBusy(false);
    setError(failed);
    if (!failed) setText('');
  };
  return html`
    <form class="dx-add" onSubmit=${submit}>
      <${Select}
        label="Entry type"
        value=${type}
        options=${USER_TYPES.map((t) => ({value: t, label: t}))}
        onChange=${setType}
      />
      <${Input}
        label="New entry"
        placeholder="Add a note, decision, link…"
        value=${text}
        onInput=${setText}
        disabled=${busy}
      />
      <${Button} type="submit" size="sm" loading=${busy} disabled=${!text.trim()}>Add<//>
      ${
        error &&
        html`
          <span class="err" role="alert">${error}</span>
        `
      }
    </form>
  `;
}

// rows: activityRows(...) or null while loading. total: journal entries before filtering, so an
// empty journal reads "No activity yet." rather than "Nothing matches". chips: the type chips.
// expanded: keys open at first (the catalog uses it). now: for day labels (unix seconds).
// status: the hand-off block, if any. scope with onScope shows the scope switch (a session with
// children). onAdd(type, text) shows the add form.
export function ActivityFeed({
  rows,
  total = 0,
  error,
  onRetry,
  chips = [],
  view = 'curated',
  onView,
  system = false,
  onSystem,
  author = 'all',
  onAuthor,
  query = '',
  onQuery,
  now,
  expanded: initial = [],
  status,
  scope,
  onScope,
  onAdd,
}) {
  const [expanded, setExpanded] = useState(() => new Set(initial));
  const toggle = (key) =>
    setExpanded((s) => {
      const next = new Set(s);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  const noop = () => {};
  return html`
    <${StatusBlock} status=${status} now=${now} />
    ${
      scope &&
      onScope &&
      html`
        <${ScopeBar} scope=${scope} onScope=${onScope} />
      `
    }
    <${Filters}
      chips=${chips}
      view=${view}
      onView=${onView || noop}
      system=${system}
      onSystem=${onSystem || noop}
      author=${author}
      onAuthor=${onAuthor || noop}
      query=${query}
      onQuery=${onQuery || noop}
    />
    <${Body}
      rows=${rows}
      total=${total}
      error=${error}
      onRetry=${onRetry}
      now=${now}
      expanded=${expanded}
      toggle=${toggle}
    />
    ${
      onAdd &&
      html`
        <${AddEntry} onAdd=${onAdd} />
      `
    }
  `;
}
