"""Push notifications: ntfy delivery against a fake server, driven by a fake clock."""
import datetime
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.runtime import notify
from devbox.runtime import status_hub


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


def pm_status(*prompts, state='waiting'):
    return {'state': state, 'agents': [{'state': state, 'since': 1, 'prompt': {'id': i, 'type': t}} for i, t in prompts]}


@pytest.mark.asyncio
async def test_pm_child_notifies_once_per_prompt_id_with_deep_link(ntfy, monkeypatch):
    url, received = ntfy
    monkeypatch.setenv('DEVBOX_PUBLIC_URL', 'https://devbox.example')
    monkeypatch.setattr(notify, 'pm_of', lambda name: 'pm')
    clock = Clock()
    n = make(url, clock)
    await n.observe('c1', status('working'))
    clock.advance(1)
    await n.observe('c1', pm_status(('p1', 'plan')))
    clock.advance(6)
    for _ in range(3):
        await n.observe('c1', pm_status(('p1', 'plan')))
        clock.advance(1)
    await n.observe('c1', status('working'))   # the prompt is answered, then asked again under a new id
    clock.advance(1)
    await n.observe('c1', pm_status(('p2', 'permission')))
    clock.advance(6)
    await n.observe('c1', pm_status(('p2', 'permission')))
    assert [m['headers']['Title'] for m in received] == ['c1 needs a plan approval', 'c1 needs a permission']
    assert received[0]['headers']['Click'] == 'https://devbox.example/view/pm?child=c1&prompt=p1'
    assert received[0]['body'] == 'Needs your input'


@pytest.mark.asyncio
async def test_pm_child_prompt_at_startup_and_quiet_hours_are_silent(ntfy, monkeypatch):
    url, received = ntfy
    monkeypatch.setattr(notify, 'pm_of', lambda name: 'pm')
    clock = Clock()
    n = make(url, clock, DEVBOX_NOTIFY_QUIET_HOURS='22:00-07:00')
    await n.observe('c1', pm_status(('p0', 'input')))
    clock.advance(10)
    await n.observe('c1', pm_status(('p0', 'input')))
    clock.set(23)
    await n.observe('c1', pm_status(('p1', 'input')))
    clock.advance(10)
    await n.observe('c1', pm_status(('p1', 'input')))
    clock.set(9)
    await n.observe('c1', pm_status(('p1', 'input')))
    assert received == []


def listening(clock, **env):
    """A notifier with ntfy unset (unless ENV sets it) that records attention events and pushes."""
    events, pushes = [], []

    async def send(*args):
        pushes.append(args)
    n = notify.Notifier(notify.Config(env), clock=clock, send=send, on_attention=events.append)
    return n, events, pushes


@pytest.mark.asyncio
async def test_attention_without_ntfy_follows_the_hold_gap_and_done_rules():
    clock = Clock()
    n, events, pushes = listening(clock, DEVBOX_NOTIFY_DONE_AFTER='2m')
    await n.observe('s1', status('working'))
    clock.advance(1)
    await n.observe('s1', status('waiting', 1))
    clock.advance(2)
    await n.observe('s1', status('waiting', 1))
    assert events == []                                         # not held long enough yet
    clock.advance(4)
    await n.observe('s1', status('waiting', 1))
    await n.observe('s1', status('waiting', 1))
    assert events == [{'session': 's1', 'kind': 'waiting', 'at': clock()}]
    clock.advance(1)
    await n.observe('s1', status('working'))
    clock.advance(1)
    await n.observe('s1', status('done', 2))
    clock.advance(6)
    await n.observe('s1', status('done', 2))
    assert len(events) == 1                                     # a short run is not announced as done
    await n.observe('quick', status('working'))
    clock.advance(1)
    await n.observe('quick', status('waiting', 3))
    clock.advance(6)
    await n.observe('quick', status('waiting', 3))
    assert [e['session'] for e in events] == ['s1', 'quick']    # the gap is per session
    assert pushes == []


@pytest.mark.asyncio
async def test_attention_ignores_quiet_hours_but_the_push_does_not(ntfy):
    url, received = ntfy
    clock = Clock()
    events = []
    n = notify.Notifier(notify.Config({'DEVBOX_NTFY_URL': url, 'DEVBOX_NTFY_TOPIC': 't',
                                       'DEVBOX_NOTIFY_QUIET_HOURS': '23:00-07:00'}),
                        clock=clock, on_attention=events.append)
    clock.set(23, 30)
    await n.observe('s1', status('working'))
    clock.advance(1)
    await n.observe('s1', status('waiting', 1))
    clock.advance(10)
    await n.observe('s1', status('waiting', 1))
    assert [e['kind'] for e in events] == ['waiting'] and received == []


@pytest.mark.asyncio
async def test_pm_child_prompt_gives_one_attention_per_prompt_id_without_ntfy(monkeypatch):
    monkeypatch.setattr(notify, 'pm_of', lambda name: 'pm')
    clock = Clock()
    n, events, pushes = listening(clock)
    await n.observe('c1', status('working'))
    clock.advance(1)
    await n.observe('c1', pm_status(('p1', 'plan')))
    clock.advance(6)
    for _ in range(3):
        await n.observe('c1', pm_status(('p1', 'plan')))
        clock.advance(1)
    assert events == [{'session': 'c1', 'kind': 'waiting', 'at': clock() - 3,
                       'prompt_id': 'p1', 'prompt_type': 'plan', 'pm': 'pm'}]
    assert pushes == []


@pytest.mark.asyncio
async def test_sessions_without_prompts_never_read_meta(monkeypatch):
    """The notifier now runs on every gateway: a session with nothing pending costs no file read."""
    def refuse(name):
        raise AssertionError('read meta for ' + name)
    monkeypatch.setattr(notify, 'pm_of', refuse)
    n, _, _ = listening(Clock())
    await n.observe('s1', status('working'))
    await n.observe('s1', status('waiting', 1))
