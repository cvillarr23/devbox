"""Running sessions and their PMs are told once per window that a provider's spending limit is reached."""
import json
from pathlib import Path

import pytest

from devbox.messaging import message_router
from devbox.runtime import provider_spend, runtime, spend_watch
from devbox.store import devbox_store as store
from devbox.store import providers

URL = 'https://openrouter.ai/api'
RECORD = {'provider': 'or', 'base_url': URL, 'key_ref': 'env:TEST_KEY', 'model': 'm', 'small_model': 'm'}


def limit(amount=15):
    providers.save('or', {'label': 'OpenRouter', 'anthropic_url': URL, 'key': 'env:TEST_KEY', 'models': 'openrouter',
                          'limit_usd': amount, 'limit_period': 'monthly'})


def session(rt, name, parent='', on_provider=True):
    rt.sessions[name] = {'name': name, 'port': 7700 + len(rt.sessions), 'connection': 'connected', 'environment': 'local',
                         'target': {'type': 'local'}, 'cwd': '/', 'started_at': 1, **({'provider': RECORD} if on_provider else {})}
    store.ensure_uid(name, create=True)
    if parent:
        store.set_parent(name, parent)


@pytest.fixture
def rt(state, monkeypatch):
    """A runtime with a PM on the plan and two workers on the provider; rt.spent is the provider's spend, and
    rt.sent lists (recipient, urgency, body)."""
    monkeypatch.delenv('DEVBOX_CONFIG', raising=False)
    monkeypatch.setenv('HOME', str(state))
    monkeypatch.setattr(Path, 'home', lambda: state)
    (state / '.config/devbox').mkdir(parents=True)
    limit()
    rt = runtime.Runtime()
    rt.spent, rt.resets, rt.sent, rt.broken = 15.2, 1798761600, [], False

    async def status(ident, config, helper=None):
        level = 'unknown' if rt.spent is None else provider_spend._level(rt.spent, config['limit_usd'])
        return {'limit': config['limit_usd'], 'period': 'monthly', 'resets_at': rt.resets, 'level': level,
                'spent': rt.spent, 'key_limit': None}

    async def route(rt_, sender, name, pane, kind, body, urgency=None):
        if rt.broken:
            raise OSError('disk full')
        rt.sent.append((name, urgency, body))
    monkeypatch.setattr(provider_spend, 'status', status)
    monkeypatch.setattr(message_router, '_route', route)
    session(rt, 'pm', on_provider=False)
    session(rt, 'a', 'pm')
    session(rt, 'b', 'pm')
    return rt


async def told(rt):
    rt.sent.clear()
    await spend_watch.cycle(rt)
    return sorted((name, urgency) for name, urgency, _ in rt.sent)


ALL = [('a', 'quiet'), ('b', 'quiet'), ('pm', 'urgent')]


@pytest.mark.asyncio
async def test_the_sessions_are_told_quietly_and_the_pm_urgently_with_their_names(rt):
    assert await told(rt) == ALL
    bodies = {name: body for name, _, body in rt.sent}
    assert '$15.20 of $15.00 spent' in bodies['pm'] and 'a, b' in bodies['pm']
    assert 'This session runs on it' in bodies['a'] and 'This session runs on it' not in bodies['pm']


@pytest.mark.asyncio
async def test_a_pm_on_the_same_provider_is_told_quietly_once(rt):
    rt.sessions['pm']['provider'] = RECORD
    assert await told(rt) == [('a', 'quiet'), ('b', 'quiet'), ('pm', 'quiet')]


@pytest.mark.asyncio
async def test_nobody_is_told_twice_in_a_window_even_after_a_restart(rt):
    await told(rt)
    assert await told(rt) == []
    rt.sessions = json.loads(rt.path.read_text())
    assert await told(rt) == []


@pytest.mark.asyncio
async def test_a_new_window_or_a_raised_limit_reached_again_is_told_again(rt):
    await told(rt)
    rt.resets += 31 * 86400
    assert await told(rt) == ALL
    limit(20)
    assert await told(rt) == []
    rt.spent = 21
    assert await told(rt) == ALL


@pytest.mark.asyncio
async def test_a_failed_send_is_tried_again(rt):
    rt.broken = True
    assert await told(rt) == []
    rt.broken = False
    assert await told(rt) == ALL


@pytest.mark.asyncio
@pytest.mark.parametrize('spent', [14.9, None])
async def test_nobody_is_told_below_the_limit_or_when_it_cannot_be_read(rt, spent):
    rt.spent = spent
    assert await told(rt) == []


@pytest.mark.asyncio
async def test_a_session_on_another_key_than_the_settings_name_now_is_left_out(rt):
    rt.sessions['a']['provider'] = {**RECORD, 'key_ref': 'env:OLD_KEY'}
    assert await told(rt) == [('b', 'quiet'), ('pm', 'urgent')]
    assert 'a, b' not in rt.sent[-1][2]


@pytest.mark.asyncio
async def test_no_spend_is_read_without_a_live_session_on_the_provider(rt, monkeypatch):
    async def status(*args):
        raise AssertionError('asked for the spend')
    monkeypatch.setattr(provider_spend, 'status', status)
    del rt.sessions['a'], rt.sessions['b']
    assert await told(rt) == []


@pytest.mark.asyncio
async def test_a_reconnect_keeps_what_the_session_was_told(rt, state, monkeypatch):
    class Terminal:
        returncode = None

    class Writer:
        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def process(*command, **kwargs):
        return Terminal()

    async def connect(host, port):
        return None, Writer()
    monkeypatch.setattr(runtime.asyncio, 'create_subprocess_exec', process)
    monkeypatch.setattr(runtime.asyncio, 'open_connection', connect)
    await told(rt)
    before = rt.sessions['a']
    await rt.ensure('a', 'local', str(state))
    assert rt.sessions['a'] is not before
    assert await told(rt) == []
