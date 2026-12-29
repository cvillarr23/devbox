"""Paces a watcher's output to one drawing a second, without losing anything that is visible.

`zellij watch` draws the whole screen again for every change. With TERM=alacritty it puts each drawing between
synchronized-output markers (`attach.run_watcher`). A drawing that writes every row of the held ones again makes
them unnecessary; any other one is kept beside them. Output without markers, as from a target with an older
helper, passes as it comes.
"""
import re
import time

BEGIN, END = b'\x1bP=1s\x1b', b'\x1bP=2s\x1b'
INTERVAL = 1          # seconds between two drawings
EAGER = 0.5           # seconds after a resize in which drawings pass at once
MAX_HELD = 1 << 20    # bytes held back at most

_POSITION = re.compile(rb'\x1b\[(\d+);(\d+)H')
_SEQUENCE = re.compile(rb'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)', re.S)
_ERASE_LINE = re.compile(rb'\x1b\[[02]?K')


class WatchPacer:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._unparsed = b''   # the start of a drawing, or of a marker
        self._held = []        # (rows a drawing writes, its bytes); rows are None for output outside a drawing
        self._sent_at = self._eager_until = float('-inf')

    def feed(self, data):
        self._unparsed += data
        while self._parse_one():
            pass

    def delay(self):
        """Seconds until take() is due: 0 for now, None while there is nothing to take."""
        if not self._held:
            return None
        if not self._holds_drawing() or sum(len(data) for _, data in self._held) > MAX_HELD:
            return 0
        now = self.clock()
        return 0 if now < self._eager_until else max(0, self._sent_at + INTERVAL - now)

    def take(self):
        """The held output, in order."""
        if self._holds_drawing():
            self._sent_at = self.clock()
        data = b''.join(data for _, data in self._held)
        self._held = []
        return data

    def drain(self):
        """Everything, an unfinished drawing too: nothing more will come."""
        data, self._unparsed = self.take() + self._unparsed.removeprefix(BEGIN), b''
        return data

    def hurry(self):
        """The terminal was resized: the page must not wait for its drawing at the new size."""
        self._eager_until = self.clock() + EAGER

    def _covers_held(self, rewritten):
        """Whether a drawing that writes the rows REWRITTEN again leaves nothing of the held drawings to see."""
        return bool(rewritten) and all(rows is None or rows <= rewritten for rows, _ in self._held)

    def _holds_drawing(self):
        return any(rows is not None for rows, _ in self._held)

    def _parse_one(self):
        """Move one whole drawing, or the output up to the next one, from the unparsed bytes to the held ones."""
        if self._unparsed.startswith(BEGIN):
            return self._parse_drawing()
        start = self._unparsed.find(BEGIN)
        if start < 0:
            start = len(self._unparsed) - _marker_start_length(self._unparsed)
        if not start:
            return False
        self._held.append((None, self._unparsed[:start]))
        self._unparsed = self._unparsed[start:]
        return True

    def _parse_drawing(self):
        end = self._unparsed.find(END, len(BEGIN))
        if end < 0:
            if len(self._unparsed) > MAX_HELD:   # no end in sight: let it through
                self._held.append((None, self._unparsed.removeprefix(BEGIN)))
                self._unparsed = b''
            return False
        self._hold_drawing(self._unparsed[len(BEGIN):end])
        self._unparsed = self._unparsed[end + len(END):]
        return True

    def _hold_drawing(self, drawing):
        touched, rewritten = _rows(drawing)
        if self._covers_held(rewritten):
            self._held = [(rows, data) for rows, data in self._held if rows is None]
        self._held.append((touched, drawing))


def _marker_start_length(data):
    """How many bytes at the end of DATA may be the start of a marker."""
    return next((n for n in range(len(BEGIN) - 1, 0, -1) if data.endswith(BEGIN[:n])), 0)


def _rows(drawing):
    """(the rows DRAWING writes to, those it writes from the first column). Zellij writes such a row to its end."""
    touched, rewritten = set(), set()
    parts = _POSITION.split(drawing)
    for row, column, after in zip(parts[1::3], parts[2::3], parts[3::3]):
        if _ERASE_LINE.search(after) or _SEQUENCE.sub(b'', after):
            touched.add(int(row))
            if int(column) == 1:
                rewritten.add(int(row))
    return touched, rewritten
