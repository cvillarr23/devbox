// Markdown for plans and notes, parsed to a small token tree that markdown.js renders as text. Pure, so
// node tests cover it. No raw HTML ever passes through: `<b>` is just text. Links keep only http(s) targets.
import {safeUrl} from './safe-url.js';

function inline(text) {
  const out = [];
  const re = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\*[^*\s][^*]*\*)|(\[([^\]]+)\]\(([^)\s]+)\))/g;
  let last = 0,
    m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push({t: 'text', text: text.slice(last, m.index)});
    if (m[1]) out.push({t: 'code', text: m[1].slice(1, -1)});
    else if (m[2]) out.push({t: 'strong', text: m[2].slice(2, -2)});
    else if (m[3]) out.push({t: 'em', text: m[3].slice(1, -1)});
    else {
      const href = safeUrl(m[6]);
      out.push(href ? {t: 'link', text: m[5], href} : {t: 'text', text: m[5]});
    }
    last = re.lastIndex;
  }
  if (last < text.length) out.push({t: 'text', text: text.slice(last)});
  return out;
}

const TASK_ITEM = /^(\s*(?:[-*]|\d+[.)])\s+)\[( |x|X)\](?:\s+(.*))?$/;
const TABLE_RULE = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

function tableCells(line) {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((c) => c.trim());
}

// A table needs a header row and a rule row of dashes under it.
function startsTable(line, next) {
  return line.includes('|') && next !== undefined && next.includes('-') && TABLE_RULE.test(next);
}

// Blocks: h, p, pre, hr, list (items are inline arrays; tasks[i] is null or {checked, line, label}) and table.
// `line` is the 0-based source line of a task, so a view can tick it against the file.
function parseMarkdown(src) {
  const blocks = [];
  const lines = String(src).replace(/\r\n?/g, '\n').split('\n');
  let para = [],
    list = null,
    fence = null;
  const flush = () => {
    if (para.length) blocks.push({t: 'p', inline: inline(para.join(' '))});
    para = [];
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (fence) {
      if (/^```/.test(line)) {
        blocks.push({t: 'pre', text: fence.join('\n')});
        fence = null;
      } else fence.push(line);
      continue;
    }
    let m;
    if (/^```/.test(line)) {
      flush();
      list = null;
      fence = [];
      continue;
    }
    if ((m = /^(#{1,6})\s+(.*)$/.exec(line))) {
      flush();
      list = null;
      blocks.push({t: 'h', level: m[1].length, text: m[2].trim(), inline: inline(m[2])});
      continue;
    }
    if (!para.length && /^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) {
      list = null;
      blocks.push({t: 'hr'});
      continue;
    }
    if (startsTable(line, lines[i + 1])) {
      flush();
      list = null;
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].includes('|') && lines[i].trim())
        rows.push(tableCells(lines[i++]).map(inline));
      i--;
      blocks.push({t: 'table', head: tableCells(line).map(inline), rows});
      continue;
    }
    if ((m = /^\s*([-*]|\d+[.)])\s+(.*)$/.exec(line))) {
      flush();
      const ordered = /\d/.test(m[1]);
      if (!list || list.ordered !== ordered) {
        list = {t: 'list', ordered, items: [], tasks: []};
        blocks.push(list);
      }
      const task = TASK_ITEM.exec(line);
      list.items.push(inline(task ? task[3] || '' : m[2]));
      list.tasks.push(task ? {checked: task[2] !== ' ', line: i, label: task[3] || ''} : null);
      continue;
    }
    if (!line.trim()) {
      flush();
      list = null;
      continue;
    }
    list = null;
    para.push(line.trim());
  }
  if (fence) blocks.push({t: 'pre', text: fence.join('\n')});
  flush();
  return blocks;
}

// The 0-based line of the task LABEL, or -1: LINE when it still holds that task, else the nearest line that does.
// Only tasks parseMarkdown lists count, so a task-looking line in a code block is never ticked.
function locateTask(src, line, label) {
  const lines = parseMarkdown(src)
    .filter((b) => b.t === 'list')
    .flatMap((b) => b.tasks.filter((t) => t && t.label === label).map((t) => t.line));
  return lines.reduce((best, i) => (best < 0 || Math.abs(i - line) < Math.abs(best - line) ? i : best), -1);
}

// SRC with the task LABEL (near LINE) set to CHECKED, touching nothing else; null when the task is gone.
function setTask(src, line, label, checked) {
  const at = locateTask(src, line, label);
  if (at < 0) return null;
  const ends = [...String(src).matchAll(/\r\n|\r|\n/g)];
  const start = at === 0 ? 0 : ends[at - 1].index + ends[at - 1][0].length;
  const stop = at < ends.length ? ends[at].index : src.length;
  const fixed = src.slice(start, stop).replace(/\[( |x|X)\]/, checked ? '[x]' : '[ ]');
  return src.slice(0, start) + fixed + src.slice(stop);
}

export {parseMarkdown, locateTask, setTask};
