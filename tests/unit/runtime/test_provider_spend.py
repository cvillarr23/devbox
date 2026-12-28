"""A provider's spending limit: the UTC windows, the levels, the cache, and what a spawn says."""
import asyncio
import calendar
import copy
import sys
from pathlib import Path

import pytest

from devbox.install import release
from devbox.remote import remote
from devbox.runtime import provider_spend, runtime, spawn, spend_sources
from devbox.store import providers

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'fixtures/provider'))
import mock_models  # noqa: E402

KEY = 'sk-test-SECRET-0123456789'


def at(*when):
    return calendar.timegm((*when, *[0] * (6 - len(when))))


@pytest.fixture
def mock(state, monkeypatch):
    monkeypatch.setattr(provider_spend, '_cache', {})
    monkeypatch.setattr(provider_spend, '_inflight', {})
    monkeypatch.setenv('TEST_SPEND_KEY', KEY)
    monkeypatch.setitem(mock_models.ROUTES, '/api/v1/key', copy.deepcopy(mock_models.KEY))
    with mock_models.MockModels() as server:
        server.key = KEY
        yield server


def config(mock, limit=15, period='monthly'):
    return providers.validate('openrouter', {'anthropic_url': mock.url + '/api', 'key': 'env:TEST_SPEND_KEY',
                                             'models': 'openrouter', 'limit_usd': limit, 'limit_period': period})


@pytest.mark.parametrize('period,now,start,end', [
    ('daily', at(2026, 12, 31, 23, 59), at(2026, 12, 31), at(2027, 1, 1)),
    ('weekly', at(2026, 12, 28), at(2026, 12, 28), at(2027, 1, 4)),
    ('weekly', at(2027, 1, 3, 23), at(2026, 12, 28), at(2027, 1, 4)),
    ('monthly', at(2026, 12, 28), at(2026, 12, 1), at(2027, 1, 1)),
    ('monthly', at(2027, 2, 1), at(2027, 2, 1), at(2027, 3, 1)),
])
def test_windows_are_utc_and_weeks_start_on_monday(period, now, start, end):
    assert spend_sources.window(period, now) == (start, end)


@pytest.mark.asyncio
@pytest.mark.parametrize('period,limit,level,spent', [
    ('daily', 15, 'ok', 1.5), ('weekly', 7.5, 'warn', 6), ('monthly', 15, 'warn', 12.4), ('monthly', 12.4, 'reached', 12.4)])
async def test_each_period_is_measured_by_its_own_usage(mock, period, limit, level, spent):
    status = await provider_spend.status('openrouter', config(mock, limit, period))
    assert (status['level'], status['spent']) == (level, spent)


@pytest.mark.asyncio
async def test_an_unreadable_spend_says_why_without_the_key(mock):
    mock.fail = True
    entry = config(mock)
    status = await provider_spend.status('openrouter', entry)
    assert status['level'] == 'unknown' and 'HTTP 500' in status['error']
    assert KEY not in provider_spend.message('openrouter', entry, status)


@pytest.mark.asyncio
async def test_a_reading_is_cached_a_minute_but_never_past_its_window(mock, monkeypatch):
    now = [at(2026, 12, 31, 23, 59, 30)]
    monkeypatch.setattr(provider_spend, '_now', lambda: now[0])
    await provider_spend.status('openrouter', config(mock))
    raised = await provider_spend.status('openrouter', config(mock, 100))
    assert raised['level'] == 'ok' and len(mock.requests) == 1
    now[0] += 40
    await provider_spend.status('openrouter', config(mock))
    assert len(mock.requests) == 2


@pytest.mark.parametrize('extra', [{'limit_usd': 15}, {'limit_period': 'daily'}, {'limit_usd': 0, 'limit_period': 'daily'},
                                   {'limit_usd': 5, 'limit_period': 'yearly'},
                                   {'limit_usd': 5, 'limit_period': 'daily', 'models': 'ollama'}])
def test_a_limit_is_an_amount_and_a_period_on_a_readable_provider(extra):
    with pytest.raises(ValueError, match='limit'):
        providers.validate('x', {'anthropic_url': 'https://a.example.com', 'models': 'openrouter', **extra})


@pytest.mark.asyncio
async def test_calls_made_together_share_one_request_and_a_failure_is_not_cached(mock):
    entry = config(mock)
    await asyncio.gather(*[provider_spend.status('openrouter', entry) for _ in range(5)])
    assert len(mock.requests) == 1
    provider_spend._cache.clear()
    mock.fail = True
    assert (await provider_spend.status('openrouter', entry))['level'] == 'unknown'
    mock.fail = False
    assert (await provider_spend.status('openrouter', entry))['level'] == 'warn'


@pytest.mark.asyncio
async def test_the_keys_own_limit_comes_with_the_spend(mock):
    mock_models.ROUTES['/api/v1/key']['data'].update(limit=20, limit_reset='monthly', limit_remaining=7.6)
    status = await provider_spend.status('openrouter', config(mock))
    assert status['key_limit'] == {'limit': 20, 'remaining': 7.6, 'reset': 'monthly'}


@pytest.mark.parametrize('reply', [None, [], {}, {'data': {'usage_daily': 1, 'usage_weekly': 1}},
                                   {'data': {'usage_daily': 1, 'usage_weekly': 1, 'usage_monthly': '12'}}])
def test_a_reply_without_the_figures_is_an_error_not_zero(reply):
    with pytest.raises(ValueError):
        spend_sources.parse(reply)


@pytest.mark.asyncio
@pytest.mark.parametrize('key', [KEY, KEY + '\nbad-header'])
async def test_a_redirect_is_not_followed_and_no_error_shows_the_key(mock, monkeypatch, key):
    monkeypatch.setenv('TEST_SPEND_KEY', key)
    with mock_models.MockModels() as elsewhere:
        mock.redirect = elsewhere.url + '/api/v1/key'
        status = await provider_spend.status('openrouter', config(mock))
        helper = spend_sources.fetch(mock.url + '/api', key)
        assert elsewhere.requests == []
    assert status['level'] == 'unknown' and helper['error'] and 'SECRET' not in str(status) + str(helper)


# A bao: key whose login lives on a remote environment

class Helper:
    """runtime.Remote, answered by the real helper in this process."""
    features = frozenset(release.FEATURES)
    requests = []

    def __init__(self, config):
        pass

    async def connect(self):
        pass

    async def call(self, request, timeout=15):
        self.requests.append(request)
        reply = remote.rpc(request)
        if 'error' in reply:
            raise ValueError(reply['error'])
        return reply

    async def close(self):
        pass


@pytest.fixture
def far(mock, state, monkeypatch):
    monkeypatch.setattr(runtime, 'Remote', Helper)
    monkeypatch.setattr(Helper, 'requests', [])
    monkeypatch.setattr(spawn, 'provider_key', lambda spec, bao=None: KEY)  # the helper's read on the target
    monkeypatch.setattr(runtime.Runtime, 'login_remote', lambda self: 'far')
    rt = runtime.Runtime()
    rt.targets['far'] = {'type': 'ssh', 'host': 'far.example.com'}
    return rt


@pytest.mark.asyncio
async def test_the_helper_with_the_login_reads_the_spend_from_a_reference(far, mock):
    entry = {**config(mock), 'key': 'bao:secret/team/llm#api_key'}
    status = await far.provider_spend('openrouter', entry, 'local')
    assert (status['level'], status['spent']) == ('warn', 12.4)
    request, = Helper.requests
    assert request['key_ref'] == entry['key'] and 'bao' in request and KEY not in str(request)


@pytest.mark.asyncio
async def test_an_old_helper_is_an_unreadable_spend_with_the_fix(far, mock, monkeypatch):
    monkeypatch.setattr(Helper, 'features', frozenset())
    status = await far.provider_spend('openrouter', {**config(mock), 'key': 'bao:secret/team/llm#api_key'}, 'local')
    assert status['level'] == 'unknown' and 'devbox env bootstrap far' in status['error'] and Helper.requests == []


@pytest.mark.asyncio
async def test_a_remote_environments_localhost_never_gets_asked_from_the_gateway(far, mock):
    status = await far.provider_spend('openrouter', config(mock), 'far')
    assert status['level'] == 'unknown' and "far's localhost" in status['error']
    assert mock.requests == [] and Helper.requests == []
