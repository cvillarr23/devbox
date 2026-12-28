"""A provider's model list: each source's parser and filters, the ten-minute cache, and billing."""
import asyncio
import sys
import threading
from pathlib import Path

import pytest

from devbox.runtime import provider_models
from devbox.secrets import key_ref
from devbox.store import providers

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'fixtures/provider'))
import mock_models  # noqa: E402


@pytest.fixture
def home(state, monkeypatch):
    """A HOME of its own, so the providers saved here never reach the real ~/.config/devbox."""
    monkeypatch.delenv('DEVBOX_CONFIG', raising=False)
    monkeypatch.setenv('HOME', str(state))
    monkeypatch.setattr(Path, 'home', lambda: state)
    (state / '.config/devbox').mkdir(parents=True)
    monkeypatch.setattr(provider_models, '_cache', {})
    monkeypatch.setattr(provider_models, '_inflight', {})
    return state


@pytest.fixture
def mock(home):
    with mock_models.MockModels() as server:
        for ident, path, source in (('openrouter', '/api', 'openrouter'), ('opencode', '/inference/anthropic', 'opencode'),
                                    ('opencode-go', '/inference/go/anthropic', 'opencode'), ('ollama', '', 'ollama'),
                                    ('generic', '', 'generic'), ('plain', '', '')):
            providers.save(ident, {'anthropic_url': server.url + path, 'key': 'none', 'models': source})
        yield server


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(provider_models, '_now', lambda: now[0])
    return now


def ids(result):
    return [m['id'] for m in result['models']]


@pytest.mark.asyncio
async def test_openrouter_lists_tool_models_on_its_messages_endpoint_priced_per_million(mock):
    result = await provider_models.list_models('openrouter')
    assert ids(result) == ['z-ai/glm-5.3', 'z-ai/glm-5.3:free']
    assert (result['models'][1]['price_in'], result['models'][1]['price_out']) == (0, 0)
    assert result['models'][0] == {'id': 'z-ai/glm-5.3', 'context': 1000000, 'price_in': 1.4, 'price_out': 4.4,
                                   'price_read': 0.14, 'protocol': 'messages', 'score': None, 'expires': None}
    assert (result['billing'], result['source'], result['free_text']) == ('per_token', 'openrouter', False)


@pytest.mark.parametrize('benchmarks,expiry,score,expires', [
    ({'artificial_analysis': {'coding_agent_index': 51.5}}, '2027-01-31', 51.5, '2027-01-31'),
    ({'artificial_analysis': {'coding_agent_index': 40}}, '2027-01-31T10:00:00Z', 40, '2027-01-31'),
    ({'artificial_analysis': None}, None, None, None), ('odd', 5, None, None),
    ({'artificial_analysis': {'coding_agent_index': 'high'}}, '', None, None)])
def test_openrouter_reads_the_coding_score_and_the_last_day(benchmarks, expiry, score, expires):
    from devbox.runtime import model_sources
    entry, = model_sources.openrouter({'data': [mock_models.rated('m', 1, benchmarks=benchmarks, expiration_date=expiry)]})
    assert (entry['score'], entry['expires']) == (score, expires)


@pytest.mark.asyncio
async def test_opencode_drops_non_chat_and_toolless_entries_and_names_the_protocol(mock):
    result = await provider_models.list_models('opencode')
    assert ids(result) == ['glm-5.3', 'gpt-6-sol', 'kimi-k3.1-pro']
    assert {m['id']: m['protocol'] for m in result['models']} == {
        'glm-5.3': 'messages', 'gpt-6-sol': 'responses', 'kimi-k3.1-pro': 'chat-completions'}
    assert result['models'][0]['context'] == 1000000 and result['models'][0]['price_in'] == 1.4
    assert result['billing'] == 'per_token'
    assert ids(provider_models.for_agent(result, 'claude')) == ['glm-5.3', 'kimi-k3.1-pro']
    assert ids(provider_models.for_agent(result, 'codex')) == ['gpt-6-sol']


@pytest.mark.asyncio
async def test_opencode_go_is_a_subscription(mock):
    result = await provider_models.list_models('opencode-go')
    assert ids(result) == ['glm-5.3', 'glm-5.3-flash']
    assert result['billing'] == 'subscription'
    assert '/inference/go/v1/models' in mock.requests


@pytest.mark.asyncio
async def test_ollama_reads_each_model_and_keeps_those_with_tools(mock):
    result = await provider_models.list_models('ollama')
    assert result['models'] == [{'id': 'qwen3-coder:30b', 'context': 262144, 'price_in': None, 'price_out': None,
                                 'price_read': None, 'protocol': 'messages', 'score': None, 'expires': None}]
    assert result['billing'] == 'none'
    assert sorted(r for r in mock.requests if r.startswith('/api/show')) == ['/api/show llava:7b', '/api/show qwen3-coder:30b']


@pytest.mark.asyncio
async def test_a_generic_url_lists_ids_and_no_source_is_free_text(mock):
    result = await provider_models.list_models('generic')
    assert ids(result) == ['local-model', 'other-model'] and result['models'][0]['context'] is None
    plain = await provider_models.list_models('plain')
    assert (plain['models'], plain['free_text']) == ([], True)
    with pytest.raises(KeyError):
        await provider_models.list_models('nope')


@pytest.mark.asyncio
async def test_the_list_is_cached_for_ten_minutes_and_an_edit_fetches_again(mock, clock):
    await provider_models.list_models('openrouter')
    clock[0] += provider_models.TTL - 1
    await provider_models.list_models('openrouter')
    assert mock.requests.count('/api/v1/models') == 1
    assert provider_models.cached('openrouter', providers.load()['openrouter'], 'z-ai/glm-5.3')['billing'] == 'per_token'
    clock[0] += 2
    assert provider_models.cached('openrouter', providers.load()['openrouter'], 'z-ai/glm-5.3') is None
    await provider_models.list_models('openrouter')
    assert mock.requests.count('/api/v1/models') == 2
    providers.save('openrouter', {'anthropic_url': mock.url + '/api', 'key': 'none', 'models': 'generic'})
    await provider_models.list_models('openrouter')  # the same URL read as a generic list: every id, no filter
    assert mock.requests.count('/api/v1/models') == 3


@pytest.mark.asyncio
async def test_a_failure_is_answered_but_not_cached(mock):
    mock.fail = True
    result = await provider_models.list_models('openrouter')
    assert result['free_text'] is True and 'HTTP 500' in result['error'] and result['models'] == []
    mock.fail = False
    assert ids(await provider_models.list_models('openrouter')) == ['z-ai/glm-5.3', 'z-ai/glm-5.3:free']


@pytest.mark.asyncio
async def test_concurrent_asks_share_one_fetch(mock):
    first, second = await asyncio.gather(provider_models.list_models('opencode'), provider_models.list_models('opencode'))
    assert first == second and mock.requests.count('/inference/v1/models') == 1


@pytest.mark.asyncio
async def test_context_of_gives_the_listed_context_or_none(mock):
    assert await provider_models.context_of('ollama', 'qwen3-coder:30b', 5) == 262144
    assert await provider_models.context_of('ollama', 'unlisted', 5) is None
    assert await provider_models.context_of('nope', 'x', 5) is None


def test_loopback_urls_and_billing():
    assert provider_models.loopback({'anthropic_url': 'http://localhost:11434'})
    assert provider_models.loopback({'anthropic_url': 'http://127.0.0.1:8080'})
    assert provider_models.loopback({'responses_url': 'http://[::1]:8080/v1'})
    assert not provider_models.loopback({'anthropic_url': 'https://openrouter.ai/api'})
    assert provider_models.billing({'models': 'opencode', 'anthropic_url': 'https://opencode.ai/inference/go/anthropic'}) == 'subscription'
    assert provider_models.billing({'models': 'opencode', 'anthropic_url': 'https://opencode.ai/inference/anthropic'}) == 'per_token'
    assert provider_models.billing({'models': 'ollama'}) == 'none'
    assert provider_models.billing({}) == 'none'


@pytest.mark.asyncio
async def test_an_unreachable_url_says_so_plainly(home):
    providers.save('dead', {'anthropic_url': 'http://127.0.0.1:1/api', 'key': 'none', 'models': 'openrouter'})
    result = await provider_models.list_models('dead')
    assert result['error'] == 'Could not read the model list: could not connect to 127.0.0.1:1'


# A generic list that needs the provider's key

KEY = 'sk-test-SECRET-0123456789'


@pytest.fixture
def locked(mock, monkeypatch):
    """The generic provider on a mock whose /v1/models requires the key its `env:` reference names."""
    monkeypatch.setenv('TEST_MODELS_KEY', KEY)
    mock.key = KEY
    use_key(mock, 'env:TEST_MODELS_KEY')
    return mock


def use_key(mock, ref, source='generic', path=''):
    providers.save('generic', {'anthropic_url': mock.url + path, 'key': ref, 'models': source})


@pytest.mark.asyncio
@pytest.mark.parametrize('refusal', [401, 403])
async def test_a_refused_generic_list_is_read_again_with_the_key(locked, refusal):
    locked.refusal = refusal
    result = await provider_models.list_models('generic')
    assert ids(result) == ['local-model', 'other-model'] and result['free_text'] is False
    assert locked.bearers == [None, 'Bearer ' + KEY]
    await provider_models.list_models('generic')
    assert len(locked.requests) == 2  # cached
    assert KEY not in repr((result, provider_models._cache, provider_models._inflight))


@pytest.mark.asyncio
async def test_an_open_generic_list_is_never_sent_the_key(locked):
    locked.key = None
    assert ids(await provider_models.list_models('generic')) == ['local-model', 'other-model']
    assert locked.bearers == [None]


@pytest.mark.asyncio
async def test_a_server_error_is_not_retried_with_the_key(locked):
    locked.fail = True
    assert 'HTTP 500' in (await provider_models.list_models('generic'))['error']
    assert locked.bearers == [None]


@pytest.mark.asyncio
@pytest.mark.parametrize('ref,source,path', [('none', 'generic', ''), ('', 'generic', ''),
                                             ('env:TEST_MODELS_KEY', 'openrouter', '/api')])
async def test_no_retry_without_a_key_or_for_another_source(locked, ref, source, path):
    use_key(locked, ref, source, path)
    result = await provider_models.list_models('generic')
    assert result['error'] == 'Could not read the model list: HTTP 401'
    assert locked.bearers == [None]


@pytest.mark.asyncio
async def test_a_wrong_key_is_an_error_and_is_not_cached(locked, monkeypatch):
    monkeypatch.setenv('TEST_MODELS_KEY', 'sk-wrong-SECRET')
    result = await provider_models.list_models('generic')
    assert (result['models'], result['free_text']) == ([], True)
    assert result['error'] == "Could not read the model list: HTTP 401 with the provider's key"
    monkeypatch.setenv('TEST_MODELS_KEY', KEY)
    assert ids(await provider_models.list_models('generic')) == ['local-model', 'other-model']


@pytest.mark.asyncio
async def test_a_key_that_does_not_resolve_names_the_reference(locked, monkeypatch):
    monkeypatch.delenv('TEST_MODELS_KEY')
    result = await provider_models.list_models('generic')
    assert result['free_text'] is True
    assert result['error'].startswith('Could not read the model list: HTTP 401, and env:TEST_MODELS_KEY: ')
    assert locked.bearers == [None]


@pytest.mark.asyncio
async def test_a_key_that_cannot_go_in_a_header_is_not_quoted(locked, monkeypatch):
    monkeypatch.setenv('TEST_MODELS_KEY', KEY + '\nX-Injected: 1')
    result = await provider_models.list_models('generic')
    assert result['free_text'] is True and KEY not in result['error'] and 'Injected' not in result['error']


@pytest.mark.asyncio
async def test_a_bao_key_whose_login_is_remote_is_not_read(locked, monkeypatch):
    def resolve(*_args):
        raise AssertionError('the gateway must not read this key')
    monkeypatch.setattr(key_ref, 'resolve', resolve)
    use_key(locked, 'bao:secret/team/models#api_key')
    result = await provider_models.list_models('generic', login_remote='workers')
    assert result['free_text'] is True and 'workers' in result['error']
    assert locked.bearers == [None]


@pytest.mark.asyncio
async def test_a_remote_login_still_reads_the_gateways_own_env_key(locked):
    assert ids(await provider_models.list_models('generic', login_remote='workers')) == ['local-model', 'other-model']


@pytest.mark.asyncio
async def test_changing_the_key_reference_reads_the_list_again(locked, monkeypatch):
    await provider_models.list_models('generic')
    monkeypatch.setenv('OTHER_MODELS_KEY', KEY)
    use_key(locked, 'env:OTHER_MODELS_KEY')
    await provider_models.list_models('generic')
    assert len(locked.requests) == 4


@pytest.mark.asyncio
async def test_a_key_read_that_hangs_ends_with_the_fetch_timeout(locked, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(key_ref, 'resolve', lambda *_args: release.wait(5) and KEY)
    result = await provider_models.list_models('generic', timeout=0.5)
    release.set()
    assert result['error'] == 'Could not read the model list: timed out'
