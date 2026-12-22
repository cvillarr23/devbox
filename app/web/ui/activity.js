// The Activity feed: journal entries and, behind the System chip, event-log rows, grouped by day
// (activity-model.js builds the rows). Presentational: the widget owns loading and the filter
// state, so the catalog renders every state from fixtures.
import {useState} from 'preact/hooks';
import {html} from './html.js';
import {Icon} from './icons.js';
import {Badge, Kind, Time} from './badge.js';
import {Chip, FilterBar} from './chip.js';
import {List, ListGroup, Row} from './list.js';
import {Input, Seg} from './fields.js';
import {Cmd} from './cmd.js';
import {Markdown} from './markdown.js';
import {Empty, ErrorRetry, Loading} from './states.js';
import {safeUrl} from './safe-url.js';
import * as registry from './registry.js';
import {AUTHORS, AUTHOR_LABELS, TYPE_LABELS, dayGroups, hasDetail, when} from './activity-model.js';

// A click on a control, a link or the expanded text itself leaves the row as it is.
const fromControl = (e) => !!(e.target.closest && e.target.closest('a, button, input, select, textarea, pre, .dt'));

function OpenLink({href, label = 'Open link'}) {
  return html`<a class="dx-ibtn" href=${safeUrl(href)} target="_blank" rel="noopener noreferrer" aria-label=${label} title=${label}><${Icon} n="ext"/></a>`;
}

// The PR badge (the overridable pr-badge), opening the PR when devbox knows its URL.
function PrLink({pr}) {
  const PrBadge = registry.get('pr-badge');
  const badge = html`<${PrBadge} pr=${pr}/>`;
  return pr.url ? html`<a class="dx-plain" href=${safeUrl(pr.url)} target="_blank" rel="noopener noreferrer">${badge}</a>` : badge;
}

function rowMeta(row) {
  return html`<${Kind} k=${row.kind}>${row.label}<//><span>${row.who}</span>
    ${row.session && html`<span class="dx-src">${row.session}</span>`}
    ${row.pr && html`<${PrLink} pr=${row.pr}/>`}
    ${row.stage && html`<${Badge} tone=${row.stage.tone}>${row.stage.text}<//>`}
    ${row.command && html`<${Cmd} text=${row.command}/>`}
    ${row.link && html`<${OpenLink} href=${row.link}/>`}`;
}

// The expanded body: a fix's problem, the text, why, command output and tags.
function EntryDetail({entry}) {
  const tags = String(entry.tags || '').split(',').map((t) => t.trim()).filter(Boolean);
  return html`
    ${entry.problem && html`<span class="lbl">Problem</span><${Markdown} src=${entry.problem}/>`}
    ${entry.text && html`${entry.problem && html`<span class="lbl">Fix</span>`}<${Markdown} src=${entry.text}/>`}
    ${entry.why && html`<span class="lbl">Why</span><${Markdown} src=${entry.why}/>`}
    ${entry.output && html`<pre>${entry.output}</pre>`}
    ${tags.length > 0 && html`<div class="tags">${tags.map((t) => html`<${Badge} key=${t}>${t}<//>`)}</div>`}`;
}

function ActivityRow({row, open, onToggle}) {
  const lead = html`<span class=${'k-' + row.kind}><${Icon} n=${row.icon}/></span>`;
  const trail = html`<${Time} t=${when(row.at)}/>`;
  if (row.source !== 'journal' || !hasDetail(row.entry)) return html`<${Row} lead=${lead} title=${row.title} meta=${rowMeta(row)} trail=${trail}/>`;
  const toggle = (e) => { if (!fromControl(e)) onToggle(row.key); };
  return html`<${Row} lead=${lead} title=${row.title} meta=${rowMeta(row)} trail=${trail} onClick=${toggle} expanded=${open}
    detail=${open && html`<${EntryDetail} entry=${row.entry}/>`}/>`;
}

function Filters({chips, view, onView, system, onSystem, author, onAuthor, query, onQuery}) {
  const options = [{value: 'curated', label: 'Curated'}, {value: 'all', label: 'All'}, ...chips.map((t) => ({value: t, label: TYPE_LABELS[t] || t}))];
  const byLabel = Object.fromEntries(AUTHORS.map((a) => [AUTHOR_LABELS[a], a]));
  // System sits on the second row, which wraps: at the end of the chip row it would scroll out of
  // a sidebar once a session has a few entry types.
  return html`<${FilterBar} label="Activity filter" value=${view} onChange=${onView} options=${options}/>
    <div class="dx-filter wrap">
      <${Seg} size="sm" label="Author" options=${AUTHORS.map((a) => AUTHOR_LABELS[a])} value=${AUTHOR_LABELS[author]} onChange=${(l) => onAuthor(byLabel[l])}/>
      <${Chip} icon="pulse" pressed=${system} onClick=${() => onSystem(!system)}>System<//>
      <${Input} type="search" label="Search activity" placeholder="Search…" value=${query} onInput=${onQuery}/></div>`;
}

function Rows({rows, total, now, expanded, toggle}) {
  if (!rows.length && !total) return html`<${Empty} big title="No activity yet." hint="Decisions, fixes and PRs from this session show up here."/>`;
  if (!rows.length) return html`<${Empty} title="Nothing matches these filters."/>`;
  return html`<${List}>${dayGroups(rows, now).map((g) => html`<${ListGroup} key=${g.label} label=${g.label}>
    ${g.rows.map((r) => html`<${ActivityRow} key=${r.key} row=${r} open=${expanded.has(r.key)} onToggle=${toggle}/>`)}<//>`)}<//>`;
}

// A failed reload keeps the rows already shown under its retry line.
function Body({rows, error, onRetry, ...rest}) {
  const retry = error && html`<${ErrorRetry} text=${error} onRetry=${onRetry}/>`;
  if (!rows) return retry || html`<${Loading}/>`;
  return html`${retry}<${Rows} rows=${rows} ...${rest}/>`;
}

// rows: activityRows(...) or null while loading. total: journal entries before filtering, so an
// empty journal reads "No activity yet." rather than "Nothing matches". chips: the type chips.
// expanded: keys open at first (the catalog uses it). now: for day labels (unix seconds).
export function ActivityFeed({rows, total = 0, error, onRetry, chips = [], view = 'curated', onView, system = false, onSystem,
  author = 'all', onAuthor, query = '', onQuery, now, expanded: initial = []}) {
  const [expanded, setExpanded] = useState(() => new Set(initial));
  const toggle = (key) => setExpanded((s) => {
    const next = new Set(s);
    if (!next.delete(key)) next.add(key);
    return next;
  });
  const noop = () => {};
  return html`<${Filters} chips=${chips} view=${view} onView=${onView || noop} system=${system} onSystem=${onSystem || noop}
      author=${author} onAuthor=${onAuthor || noop} query=${query} onQuery=${onQuery || noop}/>
    <${Body} rows=${rows} total=${total} error=${error} onRetry=${onRetry} now=${now} expanded=${expanded} toggle=${toggle}/>`;
}
