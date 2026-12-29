"""Which viewers have each session's terminal open, and which of them are showing it.

Zellij sizes a session to its smallest client, so a hidden page's terminal is closed as soon as another
viewer shows that session, and may come back once nobody else has shown it for RECENT seconds. Only
showing counts: two hidden viewers never close each other's terminals.

A viewer is one page or app window. It reports over its own websocket and names itself on its terminals'
URLs. Terminals that come from no known viewer (an older page, a terminal opened as a tab) count as showing
while they are connected. This is plain state with no I/O: the server feeds it, calls `sweep` for what depends
on time, and closes a terminal whose `evicted` event is set.

A terminal that is on screen but unused for IDLE seconds goes view-only when another one of its session was used
later: `view` is then the size to draw the session at, and it no longer counts for the session's size. So the
one used last always stays a normal client. `changed` is set when `view` changes.
"""
import asyncio
import re
import time

RECENT = 300        # seconds after another viewer's last showing before a hidden page may connect again
RESUME = 30         # seconds a viewer whose socket dropped keeps its last report
UNREPORTED = 10     # seconds a terminal waits for its viewer's first report before it counts as showing
IDLE = 300          # seconds without a key, click or scroll after which a shown terminal may go view-only
MAX_TERMINALS = 16  # sessions one viewer may report
MAX_VIEWERS = 128   # open viewer sockets

VIEWER_ID = re.compile(r'[A-Za-z0-9_-]{8,64}', re.ASCII)


def valid_id(viewer_id):
    return isinstance(viewer_id, str) and bool(VIEWER_ID.fullmatch(viewer_id))


def parse_report(message):
    """{session: showing} from a client's message, or ValueError."""
    terminals = message.get('terminals') if isinstance(message, dict) else None
    if not isinstance(terminals, dict) or not all(isinstance(v, bool) for v in terminals.values()):
        raise ValueError('Send {"terminals": {"<session>": true|false}}')
    if len(terminals) > MAX_TERMINALS:
        raise ValueError('At most %d terminals per viewer' % MAX_TERMINALS)
    return terminals


def _smallest(sizes):
    """The size Zellij gives a session with clients of SIZES, or None without any."""
    return (min(c for c, _ in sizes), min(r for _, r in sizes)) if sizes else None


class Terminal:
    """One connected terminal websocket. VIEWER is its viewer's id, or None when it names none."""

    def __init__(self, session, viewer, now, can_watch=False):
        self.session, self.viewer, self.attached_at = session, viewer, now
        self.can_watch = can_watch  # its Zellij has the read-only client
        self.used_at = now
        self.size = None   # the (columns, rows) its page has room for
        self.view = None   # view-only: the (columns, rows) to draw the session at; None for a normal client
        self.changed = asyncio.Event()
        self.evicted = asyncio.Event()


class Link:
    """One viewer's open socket. `wake` is set when there is something to send."""

    def __init__(self, viewer):
        self.viewer = viewer
        self.sent = None
        self.wake = asyncio.Event()
        self.ended = False  # replaced by a newer socket, or the server is stopping


class Viewer:
    def __init__(self, now):
        self.report = None   # {session: showing}, or None before the first report and after RESUME
        self.link = None
        self.lost_at = now   # when it last had no socket; None while it has one
        self.closed = set()  # sessions whose terminal the gateway closed, not told yet


class TerminalViewers:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.viewers = {}      # id -> Viewer
        self.terminals = set()
        self._shown = {}       # session -> who shows it: viewer ids, and Terminals with no viewer id
        self._last_shown = {}  # session -> {who: when it stopped showing it}

    # --- viewers -----------------------------------------------------------

    @property
    def links(self):
        return [v.link for v in self.viewers.values() if v.link]

    def connect(self, viewer_id):
        viewer = self._viewer(viewer_id)
        if viewer.link:
            self._end(viewer.link)
        viewer.link, viewer.lost_at = Link(viewer_id), None
        return viewer.link

    def disconnect(self, link):
        """LINK's socket ended. Its viewer keeps its report for RESUME seconds, in case it reconnects."""
        viewer = self.viewers.get(link.viewer)
        if viewer and viewer.link is link:
            viewer.link, viewer.lost_at = None, self.clock()
            self._settle()

    def report(self, link, terminals):
        viewer = self.viewers.get(link.viewer)
        if viewer and viewer.link is link:
            self._note_newly_shown(link.viewer, viewer.report, terminals)
            viewer.report = dict(terminals)
            self._settle()

    def take(self, link):
        """The message LINK's client has not seen yet, or None."""
        link.wake.clear()
        viewer = self.viewers.get(link.viewer)
        if not viewer or viewer.link is not link or viewer.report is None:
            return None
        states = {session: self.state(link.viewer, session) for session in viewer.report}
        if states == link.sent and not viewer.closed:
            return None
        closed, viewer.closed, link.sent = sorted(viewer.closed), set(), states
        return {'terminals': states, 'closed': closed}

    def close(self):
        """End every viewer socket, so a stopping server does not wait on them."""
        for link in self.links:
            self._end(link)

    # --- terminals ---------------------------------------------------------

    def attach(self, session, viewer_id=None, can_watch=False):
        terminal = Terminal(session, viewer_id, self.clock(), can_watch)
        if viewer_id is not None:
            self._viewer(viewer_id)
        self.terminals.add(terminal)
        self._settle()
        return terminal

    def detach(self, terminal):
        self.terminals.discard(terminal)
        self._settle()

    def used(self, terminal):
        """The user typed, clicked or scrolled in TERMINAL. What that means for the others can wait for the sweep."""
        terminal.used_at = self.clock()
        if terminal.view:
            self._settle()

    def resized(self, terminal, size):
        terminal.size = size
        self._settle()

    def cannot_watch(self, terminal):
        """The read-only client did not start, so TERMINAL stays a normal one."""
        terminal.can_watch = False
        self._settle()

    def blocked(self, session, viewer_id):
        """Whether a terminal this viewer opens now would be closed at once: hidden there, shown elsewhere."""
        viewer = self.viewers.get(viewer_id)
        return bool(viewer and viewer.report is not None and self._must_go(viewer_id, session))

    def refused(self, session, viewer_id):
        """Tell the viewer that a terminal it opened was closed before it was attached."""
        viewer = self.viewers.get(viewer_id)
        if viewer:
            viewer.closed.add(session)
            self._notify()

    # --- state -------------------------------------------------------------

    def state(self, viewer_id, session):
        """What the others do with SESSION: `shown` now, shown in the `recent` past, or `free`."""
        if self._shown.get(session, set()) - {viewer_id}:
            return 'shown'
        cutoff = self.clock() - RECENT
        last = self._last_shown.get(session, {})
        return 'recent' if any(at > cutoff for who, at in last.items() if who != viewer_id) else 'free'

    def sweep(self):
        """Apply what only the passing of time changes."""
        self._expire_lost()
        self._forget_old_showings()
        self._settle()

    def _viewer(self, viewer_id):
        return self.viewers.setdefault(viewer_id, Viewer(self.clock()))

    def _end(self, link):
        link.ended = True
        link.wake.set()

    def _settle(self):
        """After any change: note who stopped showing what, close what must go, tell the viewers."""
        self._update_shown()
        for terminal in list(self.terminals):
            if self._terminal_must_go(terminal):
                self._evict(terminal)
        self._update_views()
        self._notify()

    def _note_newly_shown(self, viewer_id, before, now_shown):
        """Bringing a terminal on screen is using it. A viewer's first report, or its first after it was lost, tells
        nothing new."""
        if before is None:
            return
        for terminal in self.terminals:
            if terminal.viewer == viewer_id and now_shown.get(terminal.session) and not before.get(terminal.session):
                terminal.used_at = self.clock()

    def _update_views(self):
        sessions = {}
        for terminal in self.terminals:
            sessions.setdefault(terminal.session, []).append(terminal)
        for terminals in sessions.values():
            idle = self._idle_beside_another(terminals)
            size = _smallest([t.size for t in terminals if t not in idle and t.size])
            for terminal in terminals:
                view = (size or terminal.size) if terminal in idle else None
                if view != terminal.view:
                    terminal.view = view
                    terminal.changed.set()

    def _idle_beside_another(self, terminals):
        """Those of one session's TERMINALS that go view-only: shown, unused for IDLE, and not the last one used."""
        shown = [t for t in terminals if self._on_screen(t)]
        last = max(shown, key=lambda t: t.used_at, default=None)
        return {t for t in shown if t is not last and t.can_watch and self.clock() - t.used_at >= IDLE}

    def _on_screen(self, terminal):
        if terminal.viewer is None or self._unreported(terminal):
            return True
        return bool(self.viewers[terminal.viewer].report.get(terminal.session))

    def _update_shown(self):
        before, self._shown, now = self._shown, self._who_shows(), self.clock()
        for session, showing in before.items():
            for who in showing - self._shown.get(session, set()):
                self._last_shown.setdefault(session, {})[who] = now

    def _who_shows(self):
        shown = {}
        for viewer_id, viewer in self.viewers.items():
            for session, showing in (viewer.report or {}).items():
                if showing:
                    shown.setdefault(session, set()).add(viewer_id)
        for terminal in self.terminals:
            if self._shows_unreported(terminal):
                shown.setdefault(terminal.session, set()).add(terminal.viewer or terminal)
        return shown

    def _shows_unreported(self, terminal):
        if terminal.viewer is None:
            return True
        return self._unreported(terminal) and self.clock() - terminal.attached_at >= UNREPORTED

    def _unreported(self, terminal):
        return self.viewers[terminal.viewer].report is None

    def _must_go(self, viewer_id, session):
        shown = self._shown.get(session, set())
        return bool(shown) and viewer_id not in shown

    def _terminal_must_go(self, terminal):
        return (terminal.viewer is not None and not self._unreported(terminal)
                and self._must_go(terminal.viewer, terminal.session))

    def _evict(self, terminal):
        self.terminals.discard(terminal)
        terminal.evicted.set()
        self.viewers[terminal.viewer].closed.add(terminal.session)

    def _notify(self):
        for link in self.links:
            viewer = self.viewers[link.viewer]
            if viewer.report is not None and (viewer.closed or self._states_changed(link, viewer)):
                link.wake.set()

    def _states_changed(self, link, viewer):
        return link.sent != {session: self.state(link.viewer, session) for session in viewer.report}

    def _expire_lost(self):
        """A viewer gone for RESUME seconds loses its report and the terminals it had hidden. What it still has
        connected is then unreported, so it counts as showing until it ends."""
        now = self.clock()
        for viewer_id, viewer in list(self.viewers.items()):
            if viewer.lost_at is None or now - viewer.lost_at < RESUME:
                continue
            mine = [t for t in self.terminals if t.viewer == viewer_id]
            for terminal in mine:
                if self._hidden_when_lost(terminal, viewer):
                    self._evict(terminal)
            viewer.report = None
            if not any(t in self.terminals for t in mine):
                del self.viewers[viewer_id]

    def _hidden_when_lost(self, terminal, viewer):
        """One attached after the socket was lost is not covered by the report, so it is left alone."""
        return (viewer.report is not None and not viewer.report.get(terminal.session)
                and terminal.attached_at <= viewer.lost_at)

    def _forget_old_showings(self):
        cutoff = self.clock() - RECENT
        for session, last in list(self._last_shown.items()):
            kept = {who: at for who, at in last.items() if at > cutoff}
            if kept:
                self._last_shown[session] = kept
            else:
                del self._last_shown[session]
