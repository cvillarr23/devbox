"""Who shows a session's terminal, on a fake clock: when a hidden one is closed and when it may come back."""
import pytest

from devbox.gateway import viewers

DESKTOP, PHONE = 'desktop-1', 'phone-001'


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class Page:
    """A client that follows the protocol: it drops what the gateway closes and connects again when `free`."""

    def __init__(self, registry, viewer_id):
        self.registry, self.id = registry, viewer_id
        self.link = registry.connect(viewer_id)
        self.terminal, self.showing, self.closes, self.state = None, False, 0, None

    def show(self):
        self.showing = True
        self.report()
        if not self.terminal:
            self.terminal = self.registry.attach('one', self.id)

    def hide(self):
        self.showing = False
        self.report()

    def report(self):
        self.registry.report(self.link, {'one': self.showing})

    def read(self):
        message = self.registry.take(self.link)
        if not message:
            return
        self.state = message['terminals']['one']
        if 'one' in message['closed']:
            assert self.terminal.evicted.is_set()
            self.terminal, self.closes = None, self.closes + 1
        if self.state == 'free' and not self.terminal:
            self.terminal = self.registry.attach('one', self.id)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def registry(clock):
    return viewers.TerminalViewers(clock)


def advance(registry, clock, seconds, pages=(), step=5):
    for _ in range(int(seconds / step)):
        clock.now += step
        registry.sweep()
        for page in pages:
            page.read()


def test_one_viewer_hiding_and_showing_keeps_its_terminal(registry, clock):
    page = Page(registry, DESKTOP)
    page.show()
    terminal = page.terminal
    page.hide()
    advance(registry, clock, 1200, [page])
    page.show()
    assert page.terminal is terminal and not terminal.evicted.is_set()


def test_another_viewer_showing_closes_the_hidden_terminal_at_once(registry, clock):
    desktop, phone = Page(registry, DESKTOP), Page(registry, PHONE)
    desktop.show()
    desktop.hide()
    terminal = desktop.terminal
    phone.show()
    assert terminal.evicted.is_set() and not phone.terminal.evicted.is_set()
    desktop.read()
    assert (desktop.terminal, desktop.state) == (None, 'shown')


def test_the_hidden_terminal_may_return_five_minutes_after_the_last_showing(registry, clock):
    desktop, phone = Page(registry, DESKTOP), Page(registry, PHONE)
    desktop.show()
    desktop.hide()
    phone.show()
    advance(registry, clock, 900, [desktop])
    assert desktop.state == 'shown'
    phone.hide()
    advance(registry, clock, 295, [desktop])
    assert (desktop.state, desktop.terminal) == ('recent', None)
    advance(registry, clock, 5, [desktop])
    assert desktop.state == 'free' and desktop.terminal
    assert not phone.terminal.evicted.is_set()


def test_two_hidden_viewers_stay_stable(registry, clock):
    desktop, phone = Page(registry, DESKTOP), Page(registry, PHONE)
    desktop.show()
    desktop.hide()
    phone.show()
    phone.hide()
    advance(registry, clock, 3600, [desktop, phone])
    assert (desktop.closes, phone.closes) == (1, 0)
    assert desktop.terminal and phone.terminal


def test_two_viewers_showing_it_both_keep_it(registry):
    desktop, phone = Page(registry, DESKTOP), Page(registry, PHONE)
    desktop.show()
    phone.show()
    assert not desktop.terminal.evicted.is_set() and not phone.terminal.evicted.is_set()


def test_a_terminal_hidden_just_after_another_viewer_left_stays_connected(registry):
    desktop, phone = Page(registry, DESKTOP), Page(registry, PHONE)
    desktop.show()
    phone.show()
    phone.hide()
    desktop.hide()
    desktop.read()
    assert desktop.state == 'recent' and not desktop.terminal.evicted.is_set()


def test_a_viewers_own_showing_is_not_another_viewers(registry):
    page = Page(registry, DESKTOP)
    page.show()
    page.hide()
    assert registry.state(DESKTOP, 'one') == 'free' and registry.state(PHONE, 'one') == 'recent'


def test_only_the_shown_session_of_a_page_counts(registry):
    link = registry.connect(DESKTOP)
    registry.report(link, {'one': True, 'two': False})
    assert registry.state(PHONE, 'one') == 'shown' and registry.state(PHONE, 'two') == 'free'


def test_a_terminal_with_no_viewer_counts_as_showing_and_is_never_closed(registry, clock):
    page = Page(registry, DESKTOP)
    page.show()
    page.hide()
    old = registry.attach('one')
    page.read()
    assert page.state == 'shown' and page.terminal is None
    Page(registry, PHONE).show()
    assert not old.evicted.is_set()
    registry.detach(old)


def test_a_terminal_waits_for_its_viewers_first_report(registry, clock):
    page = Page(registry, DESKTOP)
    page.show()
    page.hide()
    other = registry.attach('one', PHONE)
    advance(registry, clock, 5)
    assert registry.state(DESKTOP, 'one') == 'free'
    advance(registry, clock, 5)
    assert registry.state(DESKTOP, 'one') == 'shown' and page.terminal.evicted.is_set()
    assert not other.evicted.is_set()


def test_a_viewer_that_reconnects_in_time_keeps_its_hidden_terminal(registry, clock):
    page = Page(registry, DESKTOP)
    page.show()
    page.hide()
    registry.disconnect(page.link)
    advance(registry, clock, 25)
    page.link = registry.connect(DESKTOP)
    page.report()
    advance(registry, clock, 60)
    assert not page.terminal.evicted.is_set()


def test_a_viewer_gone_for_good_loses_hidden_terminals_but_keeps_shown_ones(registry, clock):
    link = registry.connect(DESKTOP)
    shown, hidden = registry.attach('one', DESKTOP), registry.attach('two', DESKTOP)
    registry.report(link, {'one': True, 'two': False})
    registry.disconnect(link)
    advance(registry, clock, 30)
    assert hidden.evicted.is_set() and not shown.evicted.is_set()
    assert registry.state(PHONE, 'one') == 'shown'
    registry.detach(shown)
    advance(registry, clock, 5)
    assert registry.viewers == {} and registry.state(PHONE, 'one') == 'recent'


def test_a_page_that_goes_away_while_showing_stops_counting(registry, clock):
    page = Page(registry, PHONE)
    page.show()
    registry.detach(page.terminal)
    registry.disconnect(page.link)
    advance(registry, clock, 30)
    assert registry.state(DESKTOP, 'one') == 'recent'
    advance(registry, clock, 300)
    assert registry.state(DESKTOP, 'one') == 'free' and registry._last_shown == {}


def test_a_newer_socket_replaces_the_old_one(registry):
    old, new = registry.connect(DESKTOP), registry.connect(DESKTOP)
    assert old.ended and old.wake.is_set()
    registry.report(new, {'one': True})
    registry.disconnect(old)  # the old socket's end must not touch the new one
    registry.report(old, {})
    assert registry.state(PHONE, 'one') == 'shown'


def test_a_hidden_open_is_blocked_only_while_someone_shows_it(registry):
    desktop, phone = Page(registry, DESKTOP), Page(registry, PHONE)
    desktop.hide()
    assert not registry.blocked('one', DESKTOP)
    phone.show()
    assert registry.blocked('one', DESKTOP) and not registry.blocked('one', PHONE)
    assert not registry.blocked('one', 'never-seen')
    desktop.showing = True
    desktop.report()
    assert not registry.blocked('one', DESKTOP)


@pytest.mark.parametrize('message', [None, [], {}, {'terminals': []}, {'terminals': {'one': 1}},
                                     {'terminals': {'s%d' % i: False for i in range(17)}}])
def test_a_bad_report_is_refused(message):
    with pytest.raises(ValueError):
        viewers.parse_report(message)


def test_viewer_ids():
    assert viewers.valid_id('0b9f3c1e-aaaa')
    assert not any(viewers.valid_id(v) for v in (None, '', 'short', 'x' * 65, 'has space', 'new\nline-1'))
