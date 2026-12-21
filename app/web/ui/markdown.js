// Markdown for untrusted agent and user text: parseMarkdown's token tree (workspace-model.js)
// mapped to vnodes. No raw HTML ever passes through and only http(s) links survive, so
// dangerouslySetInnerHTML is never needed. workspace-model.js is a classic script, so a page
// loads it before its modules; node tests require() it onto globalThis.
import {html} from './html.js';
import {Check} from './list.js';

const model = () => globalThis.devboxWorkspaceModel;

function span(tok, i) {
  if (tok.t === 'code') return html`<code key=${i}>${tok.text}</code>`;
  if (tok.t === 'strong') return html`<strong key=${i}>${tok.text}</strong>`;
  if (tok.t === 'em') return html`<em key=${i}>${tok.text}</em>`;
  if (tok.t === 'link') return html`<a key=${i} href=${model().safeUrl(tok.href)} target="_blank" rel="noopener noreferrer">${tok.text}</a>`;
  return tok.text;
}

const inline = (toks) => (toks || []).map(span);

// A list item; a task gets a checkbox, live only when the caller can save the tick.
function item(toks, task, i, onToggleTask) {
  if (!task) return html`<li key=${i}>${inline(toks)}</li>`;
  return html`<li key=${i} class="task"><${Check} checked=${task.checked} label=${task.label} disabled=${!onToggleTask}
    onChange=${(v) => onToggleTask(task, v)}/><span>${inline(toks)}</span></li>`;
}

function table(b, i) {
  return html`<table key=${i}><thead><tr>${b.head.map((c, j) => html`<th key=${j}>${inline(c)}</th>`)}</tr></thead>
    <tbody>${b.rows.map((r, j) => html`<tr key=${j}>${r.map((c, k) => html`<td key=${k}>${inline(c)}</td>`)}</tr>`)}</tbody></table>`;
}

function block(b, i, onToggleTask) {
  if (b.t === 'h') return html`<h4 key=${i}>${inline(b.inline)}</h4>`;
  if (b.t === 'pre') return html`<pre key=${i}><code>${b.text}</code></pre>`;
  if (b.t === 'hr') return html`<hr key=${i}/>`;
  if (b.t === 'table') return table(b, i);
  if (b.t === 'list') {
    const items = b.items.map((toks, j) => item(toks, b.tasks[j], j, onToggleTask));
    return b.ordered ? html`<ol key=${i}>${items}</ol>` : html`<ul key=${i}>${items}</ul>`;
  }
  return html`<p key=${i}>${inline(b.inline)}</p>`;
}

// onToggleTask(task, checked), where task is {checked, line, label} for setTask().
export function Markdown({src, onToggleTask}) {
  return html`<div class="dx-md">${model().parseMarkdown(src || '').map((b, i) => block(b, i, onToggleTask))}</div>`;
}
