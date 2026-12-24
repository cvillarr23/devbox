"""Attention events and push notifications: one per entry into Needs you, delivered to a fake ntfy
server and the event stream, driven by a fake clock."""
import datetime
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.runtime import notify


class Clock:
    def __init__(self):
        self.now = datetime.datetime(2026, 1, 5, 12, 0).timestamp()

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds

    def set(self, hour, minute=0):
        self.now = datetime.datetime(2026, 1, 5, hour, minute).timestamp()


def node(level='ontrack', reason='working', ref=None, prompts=()):
    found = {'level': level, 'reason': reason}
    if ref:
        found['ref'] = ref
    return {'attention': found, 'prompts': list(prompts)}


WORKING = node()
DONE = node('check', 'done')
PR_READY = node('needs', 'pr_ready', 'acme/x#1')


def asked(ident, kind):
    reason = {'question': 'question', 'plan': 'plan'}.get(kind, 'prompt')
    return node('needs', reason, ident, [{'id': ident, 'type': kind}])


@pytest_asyncio.fixture
async def ntfy():
    received = []

    async def handle(request):
        received.append({'path': request.path, 'headers': dict(request.headers), 'body': await request.text()})
        return web.Response(text='{}')

    app = web.Application()
    app.router.add_post('/{topic}', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    yield f'http://127.0.0.1:{port}', received
    await runner.cleanup()


def make(url, clock, **env):
    cfg = notify.Config({'DEVBOX_NTFY_URL': url, 'DEVBOX_NTFY_TOPIC': 'secret-topic', **env})
    return notify.Notifier(cfg, clock=clock)


def listening(clock, **env):
    """A notifier with ntfy unset (unless ENV sets it) that records attention events and pushes."""
    events, pushes = [], []

    async def send(*args):
        pushes.append(args)
    n = notify.Notifier(notify.Config(env), clock=clock, send=send, on_attention=events.append)
    return n, events, pushes


async def feed(n, clock, name, *steps):
    """Observe NAME at each (node, seconds later) step."""
    for state, seconds in steps:
        clock.advance(seconds)
        await n.observe(name, state)


def test_off_without_url():
    assert not notify.Notifier(notify.Config({})).enabled
    assert not notify.Notifier(notify.Config({'DEVBOX_NTFY_URL': 'http://x'})).enabled


def test_parsing():
    assert notify.parse_quiet_hours('23:00-07:00') == (1380, 420)
    assert notify.parse_quiet_hours('25:00-07:00') is None and notify.parse_quiet_hours('x') is None


@pytest.mark.asyncio
async def test_entering_needs_notifies_once_with_link_and_token(ntfy, monkeypatch):
    url, received = ntfy
    monkeypatch.setenv('DEVBOX_PUBLIC_URL', 'https://devbox.example/')
    clock = Clock()
    n = make(url, clock, DEVBOX_NTFY_TOKEN='tok123')
    await feed(n, clock, 's1', (WORKING, 0), (PR_READY, 1))
    assert received == []                       # not held long enough yet
    await feed(n, clock, 's1', (PR_READY, 6), (PR_READY, 100))
    assert len(received) == 1
    msg = received[0]
    assert msg['path'] == '/secret-topic' and msg['body'] == 'Needs you'
    assert msg['headers']['Title'] == 's1: PR ready for review'
    assert msg['headers']['Click'] == 'https://devbox.example/view/s1'
    assert msg['headers']['Authorization'] == 'Bearer tok123'


@pytest.mark.asyncio
async def test_a_blip_shorter_than_hold_is_ignored(ntfy):
    url, received = ntfy
    clock = Clock()
    n = make(url, clock)
    await feed(n, clock, 's1', (WORKING, 0), (PR_READY, 1), (WORKING, 2), (WORKING, 10))
    assert received == []


@pytest.mark.asyncio
async def test_done_and_other_check_soon_reasons_never_notify():
    clock = Clock()
    n, events, pushes = listening(clock, DEVBOX_NTFY_URL='http://x', DEVBOX_NTFY_TOPIC='t')
    await feed(n, clock, 's1', (WORKING, 0), (DONE, 1), (DONE, 60), (node('check', 'stalled'), 1),
               (node('check', 'stalled'), 60))
    assert events == [] and pushes == []


@pytest.mark.asyncio
async def test_one_event_per_entry_into_needs_and_a_new_cause_inside_needs_is_not_an_entry():
    clock = Clock()
    n, events, _ = listening(clock)
    await feed(n, clock, 's1', (WORKING, 0), (asked('p1', 'permission'), 1), (asked('p1', 'permission'), 6),
               (asked('p2', 'question'), 1), (asked('p2', 'question'), 10))
    assert [e['reason'] for e in events] == ['prompt']
    await feed(n, clock, 's1', (WORKING, 1), (PR_READY, 1), (PR_READY, 6))
    assert [e['reason'] for e in events] == ['prompt', 'pr_ready']
    assert events[1] == {'session': 's1', 'level': 'needs', 'reason': 'pr_ready', 'ref': 'acme/x#1', 'at': clock()}


@pytest.mark.asyncio
async def test_a_snooze_running_out_back_into_needs_is_an_entry():
    clock = Clock()
    n, events, _ = listening(clock)
    snoozed = node('idle', 'idle')
    await feed(n, clock, 's1', (snoozed, 0), (snoozed, 3600), (PR_READY, 1), (PR_READY, 6))
    assert [e['reason'] for e in events] == ['pr_ready']


@pytest.mark.asyncio
async def test_already_at_needs_at_startup_is_not_announced(ntfy):
    url, received = ntfy
    clock = Clock()
    n = make(url, clock)
    await feed(n, clock, 's1', (PR_READY, 0), (PR_READY, 10), (PR_READY, 10))
    assert received == []


@pytest.mark.asyncio
async def test_quiet_hours_drop_the_push_but_not_the_event(ntfy):
    url, received = ntfy
    clock = Clock()
    events = []
    n = notify.Notifier(notify.Config({'DEVBOX_NTFY_URL': url, 'DEVBOX_NTFY_TOPIC': 't',
                                       'DEVBOX_NOTIFY_QUIET_HOURS': '23:00-07:00'}),
                        clock=clock, on_attention=events.append)
    clock.set(23, 30)
    await feed(n, clock, 's1', (WORKING, 0), (PR_READY, 1), (PR_READY, 10))
    assert [e['reason'] for e in events] == ['pr_ready'] and received == []
    clock.set(7, 0)                                             # quiet hours are over
    await feed(n, clock, 's1', (WORKING, 0), (PR_READY, 1), (PR_READY, 10))
    assert len(received) == 1


def test_quiet_window_edges():
    clock = Clock()
    n = notify.Notifier(notify.Config({'DEVBOX_NOTIFY_QUIET_HOURS': '23:00-07:00'}), clock=clock)
    for hour, quiet in ((22, False), (23, True), (3, True), (6, True), (7, False), (12, False)):
        clock.set(hour, 59 if hour == 22 else 0)
        assert n.quiet_now() is quiet


@pytest.mark.asyncio
async def test_failure_never_logs_token(capsys):
    clock = Clock()
    n = make('http://127.0.0.1:1', clock, DEVBOX_NTFY_TOKEN='supersecret')
    await n._send_ntfy('s1', {'session': 's1', 'level': 'needs', 'reason': 'pr_ready', 'at': 0})
    out = capsys.readouterr().out
    assert 'supersecret' not in out and 'failed' in out


@pytest.mark.asyncio
async def test_a_childs_prompt_links_to_its_pm_page_without_the_prompt_text(ntfy, monkeypatch):
    url, received = ntfy
    monkeypatch.setenv('DEVBOX_PUBLIC_URL', 'https://devbox.example')
    monkeypatch.setattr(notify, 'pm_of', lambda name: 'pm')
    clock = Clock()
    events = []
    n = make(url, clock)
    n.on_attention = events.append
    plan = asked('p1', 'plan')
    plan['prompts'][0]['plan'] = {'text': 'PLAN-BODY-7731'}
    await feed(n, clock, 'c1', (WORKING, 0), (plan, 1), (plan, 6))
    assert [m['headers']['Title'] for m in received] == ['c1 needs a plan approval']
    assert received[0]['headers']['Click'] == 'https://devbox.example/view/pm?child=c1&prompt=p1'
    assert events == [{'session': 'c1', 'level': 'needs', 'reason': 'plan', 'ref': 'p1', 'at': clock(),
                       'prompt_id': 'p1', 'prompt_type': 'plan', 'pm': 'pm'}]
    assert 'PLAN-BODY-7731' not in repr(received) + repr(events)


@pytest.mark.asyncio
async def test_sessions_that_never_need_you_never_read_meta(monkeypatch):
    """The notifier runs on every gateway: a session with nothing pending costs no file read."""
    def refuse(name):
        raise AssertionError('read meta for ' + name)
    monkeypatch.setattr(notify, 'pm_of', refuse)
    clock = Clock()
    n, _, _ = listening(clock)
    await feed(n, clock, 's1', (WORKING, 0), (DONE, 1), (DONE, 10), (PR_READY, 1), (PR_READY, 10))


@pytest.mark.asyncio
async def test_cycle_reads_the_hubs_nodes_and_forgets_ended_sessions():
    clock = Clock()
    n, events, _ = listening(clock)

    class Hub:
        nodes = {'s1': WORKING}
        fresh = True

    class Runtime:
        sessions = {'s1': {'connection': 'connected'}, 'gone': {'connection': 'stopped'}}
        hub = Hub()

    rt = Runtime()
    await n.cycle(rt)
    rt.hub.nodes = {'s1': PR_READY}
    clock.advance(1)
    await n.cycle(rt)
    clock.advance(6)
    await n.cycle(rt)
    assert [e['session'] for e in events] == ['s1']
    rt.hub.fresh = False
    rt.hub.nodes = {'s1': WORKING}
    await n.cycle(rt)                            # a failing hub judges nothing: no change is seen
    assert n.sessions['s1']['needs'] is True
    rt.sessions['s1']['connection'] = 'stopped'
    await n.cycle(rt)
    assert 's1' not in n.sessions
