// xterm.js joins rows it marked as wrapped, but Zellij redraws a wrapped line as separate screen rows
// without that mark. Its panes have vertical frame borders, so a line that reaches the border (or the
// terminal's last column without frames) is a soft wrap and stays one line when copied.
const VERTICAL_BORDERS = new Set(['│', '┃', '║']);

function isVerticalBorder(line, x) {
  const cell = line.getCell(x);
  return !!cell && VERTICAL_BORDERS.has(cell.getChars());
}

function paneBounds(line, x, cols) {
  let content = Math.min(Math.max(x, 0), cols - 1);
  if (isVerticalBorder(line, content)) {
    if (content + 1 < cols && !isVerticalBorder(line, content + 1)) content++;
    else content--;
  }
  let left = 0;
  for (let column = content - 1; column >= 0; column--)
    if (isVerticalBorder(line, column)) {
      left = column + 1;
      break;
    }
  let right = cols - 1;
  for (let column = content + 1; column < cols; column++)
    if (isVerticalBorder(line, column)) {
      right = column - 1;
      break;
    }
  return {left, right};
}

function reachesPaneEdge(line, edge) {
  for (let x = edge; x >= 0; x--) {
    const cell = line.getCell(x);
    if (!cell) return false;
    const chars = cell.getChars();
    if (chars !== '' && chars !== ' ') return x + (cell.getWidth() || 1) - 1 >= edge;
  }
  return false;
}

function joinsNextRow(term, y, edge) {
  const next = term.buffer.active.getLine(y);
  if (next && next.isWrapped) return true;
  const previous = term.buffer.active.getLine(y - 1);
  return !!previous && reachesPaneEdge(previous, edge);
}

/** The terminal's selected text, with soft-wrapped rows joined and hard newlines kept. */
export function selectedText(term) {
  const raw = term.getSelection();
  if (!raw) return raw;
  const position = term.getSelectionPosition && term.getSelectionPosition();
  if (!position || !term.buffer || !term.buffer.active) return raw;
  if (position.start.y === position.end.y) return raw;
  const first = term.buffer.active.getLine(position.start.y);
  if (!first) return raw;
  const cols = term.cols;
  const {left, right} = paneBounds(first, position.start.x, cols);
  let text = '';
  for (let y = position.start.y; y <= position.end.y; y++) {
    const line = term.buffer.active.getLine(y);
    if (!line) continue;
    const start = y === position.start.y ? Math.max(position.start.x, left) : left;
    const end = y === position.end.y ? Math.min(position.end.x, right + 1) : right + 1;
    if (y > position.start.y && !joinsNextRow(term, y, right)) text += '\n';
    text += line.translateToString(true, start, end);
  }
  return text;
}
