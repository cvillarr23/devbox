"""Which models a provider's account can use: the request with the saved key, the cache, and the helper's read."""
import sys
from pathlib import Path

import pytest

from devbox.install import release
from devbox.remote import remote
from devbox.runtime import account_models, model_sources, runtime, spawn

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'fixtures/provider'))
import mock_models  # noqa: E402

KEY = 'sk-SECRET-account'
PATH = '/api/v1/models/user'


@pytest.fixture
def mock(state, monkeypatch):
    monkeypatch.setenv('HOME', str(state))
    monkeypatch.setattr(Path, 'home', lambda: state)
    monkeypatch.setenv('TEST_ACCOUNT_KEY', KEY)
    monkeypatch.setattr(account_models, '_cache', {})
    monkeypatch.setattr(account_models, '_inflight', {})
    with mock_models.MockModels() as server:
        server.account = ['z-ai/glm-5.3']
        yield server


def config(mock, key='env:TEST_ACCOUNT_KEY'):
    return {'anthropic_url': mock.url + '/api', 'key': key, 'models': 'openrouter'}


@pytest.mark.asyncio
async def test_the_account_is_asked_with_the_saved_key_once_in_ten_minutes(mock, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(account_models, '_now', lambda: now[0])
    assert await account_models.usable('or', config(mock)) == {'ids': ['z-ai/glm-5.3']}
    await account_models.usable('or', config(mock))
    assert (mock.requests, mock.bearers) == ([PATH], ['Bearer ' + KEY])
    assert KEY not in repr((account_models._cache, account_models._inflight))
    now[0] += account_models.TTL
    await account_models.usable('or', config(mock))
    assert mock.requests == [PATH] * 2


@pytest.mark.asyncio
@pytest.mark.parametrize('broken,key,reason', [
    ({'fail': True}, 'env:TEST_ACCOUNT_KEY', 'HTTP 500'), ({'key': 'another'}, 'env:TEST_ACCOUNT_KEY', 'HTTP 401'),
    ({}, 'env:TEST_NOT_SET', 'TEST_NOT_SET'), ({}, 'none', 'no key')])
async def test_a_failure_says_why_without_the_key_and_is_not_cached(mock, broken, key, reason):
    for name, value in broken.items():
        setattr(mock, name, value)
    answer = await account_models.usable('or', config(mock, key))
    assert reason in answer['error'] and 'SECRET' not in str(answer) and account_models._cache == {}


@pytest.mark.asyncio
async def test_the_key_follows_no_redirect(mock):
    with mock_models.MockModels() as elsewhere:
        mock.redirect = elsewhere.url + PATH
        answer = await account_models.usable('or', config(mock))
        helper = model_sources.fetch_account(mock.url + '/api', KEY)
        assert 'error' in answer and 'error' in helper and elsewhere.requests == []
        assert 'SECRET' not in str((answer, helper))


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
def far(mock, monkeypatch):
    monkeypatch.setattr(runtime, 'Remote', Helper)
    monkeypatch.setattr(Helper, 'requests', [])
    monkeypatch.setattr(spawn, 'provider_key', lambda spec, bao=None: KEY)  # the helper's read on the target
    monkeypatch.setattr(runtime.Runtime, 'login_remote', lambda self: 'far')
    rt = runtime.Runtime()
    rt.targets['far'] = {'type': 'ssh', 'host': 'far.example.com'}
    return rt


@pytest.mark.asyncio
async def test_the_helper_with_the_login_asks_with_a_reference(far, mock):
    entry = config(mock, 'bao:secret/team/llm#api_key')
    assert await far._account_models('or', entry, 'local') == {'ids': ['z-ai/glm-5.3']}
    request, = Helper.requests
    assert request['key_ref'] == entry['key'] and 'bao' in request and KEY not in str(request)
    assert mock.bearers == ['Bearer ' + KEY]


@pytest.mark.asyncio
async def test_an_old_helper_and_a_remote_localhost_say_so_and_ask_nothing(far, mock, monkeypatch):
    assert "far's localhost" in (await far._account_models('or', config(mock), 'far'))['error']
    monkeypatch.setattr(Helper, 'features', frozenset())
    answer = await far._account_models('or', config(mock, 'bao:secret/team/llm#api_key'), 'local')
    assert 'devbox env bootstrap far' in answer['error'] and mock.requests == [] and Helper.requests == []
