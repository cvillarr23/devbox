"""A provider on a remote target's localhost: its helper reads the model list, and the gateway uses that list for
the form, the compaction window and the usage chip. The helper is the real remote.rpc, the provider a mock."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'fixtures/provider'))
import mock_models  # noqa: E402

from devbox.install import release  # noqa: E402
from devbox.remote import remote  # noqa: E402
from devbox.runtime import provider_models, runtime, spawn  # noqa: E402
from devbox.store import providers  # noqa: E402

KEY = 'sk-test-SECRET-0123456789'
IDS = ['local-model', 'other-model']


@pytest.fixture
def mock(monkeypatch):
    for name in ('no_proxy', 'NO_PROXY'):
        monkeypatch.delenv(name, raising=False)
    with mock_models.MockModels() as server:
        yield server


def ask(mock, source, path='', **extra):
    return remote.rpc({'operation': 'provider-models', 'source': source, 'base_url': mock.url + path, **extra})


def test_the_helper_lists_the_tool_capable_models_of_its_own_localhost(mock, monkeypatch):
    monkeypatch.setenv('http_proxy', 'http://127.0.0.1:1')  # a target's proxy settings must not take a localhost read
    reply = ask(mock, 'ollama')
    assert [m['id'] for m in reply['models']] == ['qwen3-coder:30b'] and reply['models'][0]['context'] == 262144


@pytest.mark.parametrize('source,path,listed', [('openrouter', '/api', ['z-ai/glm-5.3', 'z-ai/glm-5.3:free']),
                                                ('opencode', '/inference/go/anthropic', ['glm-5.3', 'glm-5.3-flash']),
                                                ('generic', '', IDS)])
def test_the_helper_reads_each_source_as_the_gateway_does(mock, source, path, listed):
    assert sorted(m['id'] for m in ask(mock, source, path)['models']) == listed


def test_a_list_that_wants_a_key_says_so_and_takes_the_one_sent_or_referenced(mock, monkeypatch):
    mock.key = KEY
    assert ask(mock, 'generic') == {'needs_key': 401}
    assert [m['id'] for m in ask(mock, 'generic', key=KEY)['models']] == IDS
    monkeypatch.setenv('TARGET_LIST_KEY', KEY)
    assert [m['id'] for m in ask(mock, 'generic', key_ref='env:TARGET_LIST_KEY')['models']] == IDS


def test_the_helper_never_puts_the_key_in_an_error(mock):
    mock.fail = True
    for key in (KEY, KEY + '\nbad-header'):
        reply = ask(mock, 'generic', key=key)
        assert reply['error'] and 'SECRET' not in reply['error']


def test_only_a_loopback_url_is_read(mock):
    reply = remote.rpc({'operation': 'provider-models', 'source': 'generic', 'base_url': 'http://models.example.com'})
    assert 'localhost' in reply['error']


def test_a_redirect_is_not_followed_so_the_key_goes_nowhere_else(mock):
    with mock_models.MockModels() as elsewhere:
        mock.redirect = elsewhere.url + '/v1/models'
        assert 'HTTP 302' in ask(mock, 'generic', key=KEY)['error']
        assert elsewhere.requests == []


class Helper:
    """runtime.Remote, answered by the real helper in this process."""
    features = frozenset(release.FEATURES)
    offline = False
    requests = []

    def __init__(self, config):
        self.config = config

    async def connect(self):
        if self.offline:
            raise OSError('no route to host')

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
    """A runtime with a remote environment whose helper reads MOCK as its localhost provider."""
    monkeypatch.delenv('DEVBOX_CONFIG', raising=False)
    monkeypatch.setenv('HOME', str(state))
    monkeypatch.setattr(Path, 'home', lambda: state)
    (state / '.config/devbox').mkdir(parents=True)
    monkeypatch.setattr(provider_models, '_cache', {})
    monkeypatch.setattr(provider_models, '_inflight', {})
    monkeypatch.setattr(runtime, 'Remote', Helper)
    monkeypatch.setattr(Helper, 'requests', [])
    providers.save('ollama', {'anthropic_url': mock.url, 'key': 'none', 'models': 'ollama'})
    providers.save('locked', {'anthropic_url': mock.url, 'key': 'env:GATEWAY_LIST_KEY', 'models': 'generic'})
    rt = runtime.Runtime()
    rt.targets['far'] = {'type': 'ssh', 'host': 'far.example.com'}
    return rt


def target_of(rt, ident, environment='far'):
    return rt.model_target(providers.load()[ident], environment)


async def listed(rt, ident):
    return await provider_models.list_models(ident, target=target_of(rt, ident))


@pytest.mark.asyncio
async def test_only_a_loopback_provider_on_a_remote_environment_has_a_target(far):
    providers.save('cloud', {'anthropic_url': 'https://openrouter.ai/api', 'models': 'openrouter'})
    assert target_of(far, 'ollama') is not None
    assert target_of(far, 'ollama', 'local') is None and target_of(far, 'cloud') is None


@pytest.mark.asyncio
async def test_a_targets_list_is_cached_apart_from_the_gateways_and_from_another_hosts(far, mock):
    assert [m['id'] for m in (await listed(far, 'ollama'))['models']] == ['qwen3-coder:30b']
    config, target = providers.load()['ollama'], target_of(far, 'ollama')
    assert provider_models.cached('ollama', config, 'qwen3-coder:30b', target)['context'] == 262144
    assert provider_models.cached('ollama', config, 'qwen3-coder:30b') is None
    await listed(far, 'ollama')
    assert len(Helper.requests) == 1
    far.targets['far'] = {'type': 'ssh', 'host': 'other.example.com'}
    assert not provider_models.fresh('ollama', config, target_of(far, 'ollama'))


@pytest.mark.asyncio
async def test_the_gateway_reads_the_key_only_when_the_targets_list_wants_it(far, mock, monkeypatch):
    mock.key = KEY
    monkeypatch.setenv('GATEWAY_LIST_KEY', KEY)
    assert [m['id'] for m in (await listed(far, 'locked'))['models']] == IDS
    assert [r.get('key') for r in Helper.requests] == [None, KEY]


@pytest.mark.asyncio
async def test_a_bao_key_whose_login_lives_on_the_target_is_referenced_not_sent(far, mock, monkeypatch):
    mock.key = KEY
    ref = 'bao:secret/team/models#api_key'
    providers.save('vaulted', {'anthropic_url': mock.url, 'key': ref, 'models': 'generic'})
    monkeypatch.setattr(spawn, 'provider_key', lambda spec, bao=None: KEY)  # the helper's read on the target
    result = await provider_models.list_models('vaulted', login_remote='far', target=target_of(far, 'vaulted'))
    assert [m['id'] for m in result['models']] == IDS
    assert Helper.requests[1]['key_ref'] == ref and 'bao' in Helper.requests[1] and 'key' not in Helper.requests[1]


@pytest.mark.asyncio
async def test_a_refused_key_is_free_text_with_the_reason(far, mock, monkeypatch):
    mock.key = KEY
    monkeypatch.setenv('GATEWAY_LIST_KEY', 'sk-wrong-SECRET-42')
    result = await listed(far, 'locked')
    assert result['free_text'] and "HTTP 401 with the provider's key" in result['error']
    assert 'SECRET' not in str(result)


@pytest.mark.asyncio
@pytest.mark.parametrize('broken,says', [({'features': frozenset()}, 'devbox env bootstrap far'),
                                         ({'offline': True}, 'target offline')])
async def test_an_old_or_unreachable_helper_is_free_text_and_asked_again(far, monkeypatch, broken, says):
    with monkeypatch.context() as patched:
        for name, value in broken.items():
            patched.setattr(Helper, name, value)
        result = await listed(far, 'ollama')
    assert result['free_text'] and result['models'] == [] and says in result['error']
    assert (await listed(far, 'ollama'))['models']


@pytest.mark.asyncio
async def test_a_session_whose_environment_was_retargeted_asks_nobody(far):
    recorded = {'type': 'ssh', 'host': 'old.example.com'}
    target = far.model_target(providers.load()['ollama'], 'far', recorded)
    result = await provider_models.list_models('ollama', target=target)
    assert result['free_text'] and Helper.requests == []


@pytest.mark.asyncio
async def test_a_remote_spawns_window_comes_from_the_targets_list(far):
    provider = {'provider': 'ollama', 'context': 1_000_000}
    assert (await far._with_model_context(provider, 'qwen3-coder:30b', 'far'))['context'] == 262144
