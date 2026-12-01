"""Push notifications: ntfy delivery against a fake server, driven by a fake clock."""
import datetime
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import notify
import status_hub


class Clock:
    def __init__(self):
        self.now = datetime.datetime(2026, 1, 5, 12, 0).timestamp()

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds

    def set(self, hour, minute=0):
        self.now = datetime.datetime(2026, 1, 5, hour, minute).timestamp()


def status(state, since=0, acked=False):
    return {'state': 'idle' if acked else state, 'agents': [{'state': state, 'since': since, 'acked': acked}]}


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


class HubRuntime:
    """Just enough runtime for a StatusHub: remote sessions, whose status is their snapshot."""

    def __init__(self):
        self.sessions, self.remote_states = {}, {}
        self.hub = status_hub.StatusHub(self)

    async def feed(self, name, st):
        self.sessions.setdefault(name, {'target': {'type': 'remote'}, 'connection': 'connected',
                                        'environment': 'workers', 'cwd': '/'})
        self.remote_states[name] = st
        await self.hub.tick()
        return self.hub.status(name)


@pytest.fixture(params=['direct', 'hub'])
def step(request, tmp_path, monkeypatch):
    """Feed a status to the notifier as it was before the hub, and again through a real StatusHub:
    every scenario must notify the same either way."""
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    rt = HubRuntime()

    async def step(n, clock, name, st, seconds=0):
        clock.advance(seconds)
        await n.observe(name, await rt.feed(name, st) if request.param == 'hub' else st)
    return step


def test_off_without_url():
    assert not notify.Notifier(notify.Config({})).enabled
    assert not notify.Notifier(notify.Config({'DEVBOX_NTFY_URL': 'http://x'})).enabled


def test_parsing():
    assert notify.parse_duration('5m') == 300 and notify.parse_duration('90') == 90
    assert notify.parse_duration('bogus') == 120 and notify.parse_duration('') == 120
    assert notify.parse_quiet_hours('23:00-07:00') == (1380, 420)
    assert notify.parse_quiet_hours('25:00-07:00') is None and notify.parse_quiet_hours('x') is None


@pytest.mark.asyncio
async def test_waiting_notifies_once_with_link_and_token(ntfy, step, monkeypatch):
    url, received = ntfy
    monkeypatch.setenv('DEVBOX_PUBLIC_URL', 'https://devbox.example/')
    clock = Clock()
    n = make(url, clock, DEVBOX_NTFY_TOKEN='tok123')
    await step(n, clock, 's1', status('working'))
    await step(n, clock, 's1', status('waiting', 1), 1)
    assert received == []                       # not held long enough yet
    await step(n, clock, 's1', status('waiting', 1), 6)
    await step(n, clock, 's1', status('waiting', 1), 100)
    assert len(received) == 1
    msg = received[0]
    assert msg['path'] == '/secret-topic'
    assert msg['headers']['Title'] == 's1: waiting'
    assert msg['headers']['Click'] == 'https://devbox.example/view/s1'
    assert msg['headers']['Authorization'] == 'Bearer tok123'


@pytest.mark.asyncio
async def test_blip_shorter_than_hold_is_ignored(ntfy, step):
    url, received = ntfy
    clock = Clock()
    n = make(url, clock)
    await step(n, clock, 's1', status('working'))
    await step(n, clock, 's1', status('waiting', 1), 1)
    await step(n, clock, 's1', status('working'), 2)
    await step(n, clock, 's1', status('working'), 10)
    assert received == []


@pytest.mark.asyncio
async def test_done_only_after_threshold(ntfy, step):
    url, received = ntfy
    clock = Clock()
    n = make(url, clock, DEVBOX_NOTIFY_DONE_AFTER='2m')
    await step(n, clock, 'quick', status('working'))
    await step(n, clock, 'quick', status('done', 1), 30)
    await step(n, clock, 'quick', status('done', 1), 10)
    assert received == []
    await step(n, clock, 'slow', status('working'))
    await step(n, clock, 'slow', status('working'), 200)
    await step(n, clock, 'slow', status('done', 2), 1)
    await step(n, clock, 'slow', status('done', 2), 6)
    assert [m['headers']['Title'] for m in received] == ['slow: done']


@pytest.mark.asyncio
async def test_ack_before_hold_suppresses_done(ntfy, step):
    url, received = ntfy
    clock = Clock()
    n = make(url, clock, DEVBOX_NOTIFY_DONE_AFTER='10')
    await step(n, clock, 's1', status('working'))
    await step(n, clock, 's1', status('done', 1), 60)
    await step(n, clock, 's1', status('done', 1, acked=True), 2)
    await step(n, clock, 's1', status('done', 1, acked=True), 30)
    assert received == []


@pytest.mark.asyncio
async def test_debounce_between_transitions(ntfy, step):
    url, received = ntfy
    clock = Clock()
    n = make(url, clock)
    await step(n, clock, 's1', status('working'))
    await step(n, clock, 's1', status('waiting', 1), 1)
    await step(n, clock, 's1', status('waiting', 1), 6)        # sent
    await step(n, clock, 's1', status('working'), 1)
    await step(n, clock, 's1', status('waiting', 2), 1)        # new prompt, 8s after the last push
    await step(n, clock, 's1', status('waiting', 2), 6)
    assert len(received) == 1
    await step(n, clock, 's1', status('waiting', 2), 30)       # gap elapsed, still waiting
    assert len(received) == 2


@pytest.mark.asyncio
async def test_already_waiting_at_startup_is_not_announced(ntfy, step):
    url, received = ntfy
    clock = Clock()
    n = make(url, clock)
    await step(n, clock, 's1', status('waiting', 1))
    await step(n, clock, 's1', status('waiting', 1), 60)
    assert received == []


@pytest.mark.asyncio
async def test_quiet_hours_drop_notifications(ntfy, step):
    url, received = ntfy
    clock = Clock()
    n = make(url, clock, DEVBOX_NOTIFY_QUIET_HOURS='23:00-07:00')
    clock.set(23, 30)
    await step(n, clock, 's1', status('working'))
    await step(n, clock, 's1', status('waiting', 1), 1)
    await step(n, clock, 's1', status('waiting', 1), 10)
    assert received == []
    clock.set(7, 0)                                             # quiet hours are over
    await step(n, clock, 's1', status('working'))
    await step(n, clock, 's1', status('waiting', 9), 1)
    await step(n, clock, 's1', status('waiting', 9), 10)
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
    await n._send_ntfy('s1', 'waiting')
    out = capsys.readouterr().out
    assert 'supersecret' not in out and 'failed' in out


@pytest.mark.asyncio
async def test_cycle_reads_runtime_status_and_forgets_ended_sessions(ntfy):
    url, received = ntfy
    clock = Clock()
    n = make(url, clock)

    class Hub:
        state = status('working')
        fresh = True

        def status(self, name):
            return self.state

    class Runtime:
        sessions = {'s1': {'connection': 'connected'}, 'gone': {'connection': 'stopped'}}
        hub = Hub()

    rt = Runtime()
    await n.cycle(rt)
    rt.hub.state = status('waiting', 1)
    clock.advance(1)
    await n.cycle(rt)
    clock.advance(6)
    await n.cycle(rt)
    assert [m['headers']['Title'] for m in received] == ['s1: waiting']
    rt.sessions['s1']['connection'] = 'stopped'
    await n.cycle(rt)
    assert 's1' not in n.sessions
