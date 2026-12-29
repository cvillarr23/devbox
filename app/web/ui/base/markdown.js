// Markdown for untrusted agent and user text: parseMarkdown's token tree (markdown-model.js)
// mapped to vnodes. No raw HTML ever passes through and only http(s) links survive, so
// dangerouslySetInnerHTML is never needed.
import {html} from './html.js';
import {Check} from '../containers/list.js';
import {Button} from './button.js';
import {useState} from 'preact/hooks';
import {safeUrl} from './safe-url.js';
import {parseMarkdown} from './markdown-model.js';

function span(tok, i) {
  if (tok.t === 'code')
    return html`
      <code key=${i}>${tok.text}</code>
    `;
  if (tok.t === 'strong')
    return html`
      <strong key=${i}>${tok.text}</strong>
    `;
  if (tok.t === 'em')
    return html`
      <em key=${i}>${tok.text}</em>
    `;
  if (tok.t === 'link')
    return html`
      <a key=${i} href=${safeUrl(tok.href)} target="_blank" rel="noopener noreferrer">${tok.text}</a>
    `;
  return tok.text;
}

const inline = (toks) => (toks || []).map(span);

// A list item; a task gets a checkbox, live only when the caller can save the tick.
function item(toks, task, i, onToggleTask) {
  if (!task)
    return html`
      <li key=${i}>${inline(toks)}</li>
    `;
  return html`
    <li key=${i} class="task">
      <${Check}
        checked=${task.checked}
        label=${task.label}
        disabled=${!onToggleTask}
        onChange=${(v) => onToggleTask(task, v)}
      />
      <span>${inline(toks)}</span>
    </li>
  `;
}

function table(b, i) {
  return html`
    <table key=${i}>
      <thead>
        <tr>
          ${b.head.map(
            (c, j) => html`
              <th key=${j}>${inline(c)}</th>
            `,
          )}
        </tr>
      </thead>
      <tbody>
        ${b.rows.map(
          (r, j) => html`
            <tr key=${j}>
              ${r.map(
                (c, k) => html`
                  <td key=${k}>${inline(c)}</td>
                `,
              )}
            </tr>
          `,
        )}
      </tbody>
    </table>
  `;
}

// Clipboard write with the execCommand fallback for pages without the async API.
function copyText(text) {
  const fallback = () => {
    const t = document.createElement('textarea');
    t.value = text;
    document.body.append(t);
    t.select();
    try {
      return document.execCommand('copy');
    } finally {
      t.remove();
    }
  };
  if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text).catch(fallback);
  return Promise.resolve(fallback());
}

function CodeBlock({text}) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await copyText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return html`
    <div class="dx-code">
      <${Button} size="sm" onClick=${copy}>${copied ? 'Copied' : 'Copy'}<//>
      <pre><code>${text}</code></pre>
    </div>
  `;
}

// A level-2 heading and the blocks under it, folded by a stored title list.
function Fold({head, folds, onFold, children}) {
  const open = !folds.includes(head.text);
  return html`
    <details class="dx-fold" open=${open} onToggle=${(e) => e.target.open !== open && onFold(head.text, e.target.open)}>
      <summary><span>${inline(head.inline)}</span></summary>
      ${children}
    </details>
  `;
}

function block(b, i, opts) {
  const {onToggleTask, copyable} = opts;
  if (b.t === 'h') {
    const H = 'h' + Math.min(b.level + 2, 6);
    return html`
      <${H} key=${i}>${inline(b.inline)}<//>
    `;
  }
  if (b.t === 'pre')
    return copyable
      ? html`
          <${CodeBlock} key=${i} text=${b.text} />
        `
      : html`
          <pre key=${i}><code>${b.text}</code></pre>
        `;
  if (b.t === 'hr')
    return html`
      <hr key=${i} />
    `;
  if (b.t === 'table') return table(b, i);
  if (b.t === 'list') {
    const items = b.items.map((toks, j) => item(toks, b.tasks[j], j, opts.onToggleTask));
    return b.ordered
      ? html`
          <ol key=${i}>
            ${items}
          </ol>
        `
      : html`
          <ul key=${i}>
            ${items}
          </ul>
        `;
  }
  return html`
    <p key=${i}>${inline(b.inline)}</p>
  `;
}

// Blocks grouped so each level-2 heading folds everything up to the next heading of level 1 or 2.
function folded(blocks, opts) {
  const out = [];
  let fold = null;
  blocks.forEach((b, i) => {
    if (b.t === 'h' && b.level <= 2) fold = null;
    if (b.t === 'h' && b.level === 2) {
      fold = {head: b, key: i, kids: []};
      out.push(fold);
      return;
    }
    (fold ? fold.kids : out).push(block(b, i, opts));
  });
  return out.map((n) =>
    n.head
      ? html`
          <${Fold} key=${n.key} head=${n.head} folds=${opts.folds} onFold=${opts.onFold}>${n.kids}<//>
        `
      : n,
  );
}

// onToggleTask(task, checked), where task is {checked, line, label} for setTask(). With onFold
// (and folds, the folded level-2 titles) each level-2 section folds; copyable adds a Copy button
// to code blocks.
export function Markdown({src, onToggleTask, folds = [], onFold, copyable}) {
  const blocks = parseMarkdown(src || '');
  const opts = {onToggleTask, copyable, folds, onFold};
  return html`
    <div class="dx-md">${onFold ? folded(blocks, opts) : blocks.map((b, i) => block(b, i, opts))}</div>
  `;
}
