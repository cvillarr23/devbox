"""/api/providers: the provider registry behind Settings, key checks and pasted keys, here and on a remote login."""
import asyncio
import json
import os
import sys
from pathlib import Path

import aiohttp
import pytest
import pytest_asyncio
import yaml
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'secrets'))
from devbox.gateway import server
from devbox.install import release
from devbox.remote import remote
from devbox.runtime import runtime
from devbox.secrets import keychain
from devbox.store import providers
from devbox.secrets import service_login
from test_key_ref import ENTITY, JWT, KEY, ROLE, TOKEN, FakeKV

AMBIENT = ('BAO_ADDR', 'VAULT_ADDR', 'VAULT_NAMESPACE', 'BAO_NAMESPACE', 'OPENROUTER_API_KEY')
PERSONAL = f'users/{ENTITY}/devbox/providers/openrouter'


@pytest.fixture
def kv():
    fake = FakeKV()
    yield fake
    fake.shutdown()


@pytest.fixture
def home(tmp_path, monkeypatch, kv):
    for key in [k for k in os.environ if k.startswith('DEVBOX_') or k in AMBIENT]:
        monkeypatch.delenv(key)
    home = tmp_path / 'home'
    (home / '.config/devbox').mkdir(parents=True)
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setattr(Path, 'home', lambda: home)
    monkeypatch.setenv('DEVBOX_CONFIG', str(home / '.config/devbox/config.toml'))
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 'ctl.sock'))
    monkeypatch.setenv('DEVBOX_SECRETS_ADDR', kv.url)
    monkeypatch.setenv('DEVBOX_BAO_JWT_FILE', str(tmp_path / 'no-jwt'))
    monkeypatch.setattr(service_login, '_tokens', {})
    (tmp_path / 'environments.yaml').write_text('environments:\n  box:\n    type: ssh\n    host: box\n')
    return home


@pytest_asyncio.fixture
async def dashboard(home):
    app = server.create_app(runtime.Runtime())
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        client.origin = str(client.make_url('')).rstrip('/')
        client.write = {'Origin': client.origin}
        yield client, app


async def listing(client):
    response = await client.get('/api/providers')
    assert response.status == 200
    return await response.json()


async def put(client, ident, body, create=False):
    return await client.put('/api/providers/%s%s' % (ident, '?create=1' if create else ''), json=body, headers=client.write)


def by_id(data):
    return {row['id']: row for row in data['providers']}


@pytest.mark.asyncio
async def test_add_edit_and_remove_from_presets(dashboard, home, monkeypatch):
    client, _ = dashboard
    monkeypatch.setenv('OPENROUTER_API_KEY', KEY)
    data = await listing(client)
    assert data['providers'] == [] and set(data['presets']) == set(providers.PRESETS)
    assert data['secrets'] == {'available': True, 'label': 'OpenBao', 'keychain': keychain.available(), 'provider_path': ''}
    body = {**data['presets']['openrouter'], 'key': 'env:OPENROUTER_API_KEY', 'base_version': data['version']}
    response = await put(client, 'openrouter', body, create=True)
    assert response.status == 200
    data = await response.json()
    row = by_id(data)['openrouter']
    assert row['config']['anthropic_url'] == 'https://openrouter.ai/api' and 'env' not in row['config']
    assert row['key_state'] == {'state': 'found', 'detail': ''}
    response = await put(client, 'ollama', {**data['presets']['ollama'], 'base_version': data['version']}, create=True)
    data = await response.json()
    assert by_id(data)['ollama']['key_state']['state'] == 'none'
    response = await put(client, 'ollama', {'anthropic_url': 'http://gpu-box:11434', 'key': 'none', 'base_version': data['version']})
    data = await response.json()
    assert by_id(data)['ollama']['config'] == {'anthropic_url': 'http://gpu-box:11434', 'key': 'none'}
    response = await client.delete('/api/providers/ollama?base_version=' + data['version'], headers=client.write)
    assert list(by_id(await response.json())) == ['openrouter']
    assert KEY not in (home / '.config/devbox/local.toml').read_text()


@pytest.mark.asyncio
async def test_a_provider_autocompact_saves_and_a_bad_value_is_refused(dashboard):
    client, _ = dashboard
    body = {'anthropic_url': 'https://a.example.com', 'autocompact': '500k'}
    response = await put(client, 'p', body, create=True)
    assert response.status == 200
    data = await response.json()
    assert by_id(data)['p']['config']['autocompact'] == '500k'
    response = await put(client, 'p', {**body, 'autocompact': '5k', 'base_version': data['version']})
    assert response.status == 400
    assert 'p: autocompact is off, or a number of tokens from 100000 to 1000000' in (await response.json())['error']
    assert by_id(await listing(client))['p']['config']['autocompact'] == '500k'


@pytest.mark.asyncio
async def test_add_never_replaces_and_a_stale_version_is_refused(dashboard):
    client, _ = dashboard
    version = (await listing(client))['version']
    body = {'anthropic_url': 'https://a.example.com', 'base_version': version}
    assert (await put(client, 'p', body, create=True)).status == 200
    response = await put(client, 'p', body, create=True)
    assert response.status == 409 and 'already exists' in (await response.json())['error']
    response = await put(client, 'p', {**body, 'label': 'Changed'})
    data = await response.json()
    assert response.status == 409 and 'changed since' in data['error'] and by_id(data)['p']['config'].get('label') is None
    response = await client.delete('/api/providers/p?base_version=' + version, headers=client.write)
    assert response.status == 409


@pytest.mark.asyncio
async def test_a_pasted_key_lands_at_the_personal_path_and_only_its_reference_is_kept(dashboard, home, kv, capsys):
    client, _ = dashboard
    (home / '.vault-token').write_text(TOKEN)
    body = {**providers.PRESETS['openrouter'], 'api_key': KEY, 'key': 'env:IGNORED'}
    response = await put(client, 'openrouter', body, create=True)
    text = await response.text()
    assert response.status == 200, text
    assert kv.kv == {PERSONAL: {'api_key': KEY}}
    row = by_id(await response.json())['openrouter']
    assert row['config']['key'] == providers.personal_ref('openrouter')
    assert row['key_state'] == {'state': 'found', 'detail': '', 'login': 'user'}
    stored = (home / '.config/devbox/local.toml').read_text()
    assert 'bao:secret/users/{entity}/devbox/providers/openrouter#api_key' in stored
    for where in (text, stored, capsys.readouterr().out, await (await client.get('/api/providers')).text()):
        assert KEY not in where


@pytest.mark.asyncio
async def test_a_paste_that_cannot_be_stored_saves_nothing(dashboard, home, kv):
    client, _ = dashboard
    response = await put(client, 'openrouter', {**providers.PRESETS['openrouter'], 'api_key': KEY}, create=True)
    error = (await response.json())['error']
    assert response.status == 503 and 'not logged in to OpenBao' in error and KEY not in error
    assert kv.kv == {} and providers.load() == {}
    response = await put(client, 'bad', {'anthropic_url': 'nope', 'api_key': KEY}, create=True)
    assert response.status == 400 and kv.calls == []


@pytest.mark.asyncio
async def test_an_unreachable_openbao_shows_as_an_error_badge(dashboard, home, kv, monkeypatch):
    client, _ = dashboard
    (home / '.vault-token').write_text(TOKEN)
    providers.save('team', {'anthropic_url': 'https://a.example.com', 'key': 'bao:secret/team/llm#api_key'})
    providers.save('nokey', {'anthropic_url': 'https://a.example.com'})
    kv.shutdown()
    kv.server_close()
    data = by_id(await listing(client))
    assert data['team']['key_state']['state'] == 'error' and 'unreachable' in data['team']['key_state']['detail']
    assert data['nokey']['key_state']['state'] == 'missing'


@pytest.mark.asyncio
async def test_default_provider_round_trips_and_guards_removal(dashboard, home, tmp_path):
    client, _ = dashboard
    local_file = tmp_path / 'state/environments.local.yaml'
    response = await client.put('/api/environments/box', json={'type': 'ssh', 'host': 'box', 'default_provider': 'ghost'},
                                headers=client.write)
    assert response.status == 400 and 'Unknown provider ghost' in (await response.json())['error']
    providers.save('opencode-go', {'anthropic_url': 'https://opencode.ai/inference/go/anthropic'})
    for name, config in (('box', {'type': 'ssh', 'host': 'box', 'default_provider': 'opencode-go'}),
                         ('local', {'type': 'local', 'default_provider': 'opencode-go'})):
        response = await client.put('/api/environments/' + name, json=config, headers=client.write)
        assert response.status == 200, await response.text()
    saved = yaml.safe_load(local_file.read_text())['environments']
    assert saved == {'box': {'type': 'ssh', 'host': 'box', 'default_provider': 'opencode-go'},
                     'local': {'type': 'local', 'default_provider': 'opencode-go'}}
    listed = {e['name']: e for e in await (await client.get('/api/environments')).json()}
    assert listed['local']['config']['default_provider'] == 'opencode-go'
    response = await client.delete('/api/providers/opencode-go', headers=client.write)
    assert response.status == 400 and 'default provider of box, local' in (await response.json())['error']
    await client.put('/api/environments/local', json={'type': 'local'}, headers=client.write)
    await client.put('/api/environments/box', json={'type': 'ssh', 'host': 'box'}, headers=client.write)
    assert 'local' not in yaml.safe_load(local_file.read_text())['environments']
    assert (await client.delete('/api/providers/opencode-go', headers=client.write)).status == 200


@pytest.fixture
def mac_keychain(monkeypatch):
    """A Mac's Keychain as a dict of service to key."""
    items = {}

    def read(service):
        if service not in items:
            raise keychain.Missing('no item')
        return items[service]
    monkeypatch.setattr(keychain, 'available', lambda: True)
    monkeypatch.setattr(keychain, 'read', read)
    monkeypatch.setattr(keychain, 'write', items.__setitem__)
    return items


IN_KEYCHAIN = {**providers.PRESETS['openrouter'], 'api_key': KEY, 'api_key_store': 'keychain'}


@pytest.mark.asyncio
async def test_a_key_saved_to_the_keychain_leaves_only_its_reference(dashboard, home, kv, mac_keychain, capsys):
    client, _ = dashboard
    response = await put(client, 'openrouter', IN_KEYCHAIN, create=True)
    text = await response.text()
    assert response.status == 200, text
    assert mac_keychain == {'devbox-openrouter': KEY} and kv.calls == []
    data = await response.json()
    assert data['secrets']['keychain'] is True
    row = by_id(data)['openrouter']
    assert row['config']['key'] == 'keychain:devbox-openrouter' and row['key_state']['state'] == 'found'
    stored = (home / '.config/devbox/local.toml').read_text()
    for where in (text, stored, capsys.readouterr().out):
        assert KEY not in where


@pytest.mark.asyncio
async def test_the_keychain_is_this_machines_when_the_openbao_login_is_remote(workers, mac_keychain):
    client, helper = workers
    response = await put(client, 'openrouter', IN_KEYCHAIN, create=True)
    assert response.status == 200, await response.text()
    assert mac_keychain == {'devbox-openrouter': KEY} and helper.requests == []


@pytest.mark.asyncio
async def test_saving_to_the_keychain_is_refused_off_macos(dashboard, monkeypatch):
    client, _ = dashboard
    monkeypatch.setattr(keychain, 'available', lambda: False)
    monkeypatch.setattr(keychain, 'write', lambda *a: pytest.fail('wrote to the Keychain'))
    assert (await listing(client))['secrets']['keychain'] is False
    for store, words in (('keychain', 'native macOS'), ('elsewhere', 'api_key_store')):
        response = await put(client, 'openrouter', {**IN_KEYCHAIN, 'api_key_store': store}, create=True)
        assert response.status == 400 and words in (await response.json())['error']
    assert providers.load() == {}


@pytest.mark.asyncio
async def test_a_keychain_that_refuses_saves_nothing(dashboard, mac_keychain, monkeypatch):
    client, _ = dashboard

    def write(service, key):
        raise keychain.Failed('the Keychain is locked')
    monkeypatch.setattr(keychain, 'write', write)
    response = await put(client, 'openrouter', IN_KEYCHAIN, create=True)
    error = (await response.json())['error']
    assert response.status == 503 and 'locked' in error and KEY not in error
    assert providers.load() == {}


@pytest.mark.asyncio
async def test_agents_cannot_list_or_edit(dashboard):
    client, app = dashboard
    assert (await client.put('/api/providers/p', json={'anthropic_url': 'https://a.example.com'})).status == 403
    site = web.UnixSite(client.server.runner, app['socket'])
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=app['socket'])) as unix:
            async with unix.get('http://devbox/api/providers') as r:
                assert r.status == 403
            async with unix.put('http://devbox/api/providers/p', json={'anthropic_url': 'https://a.example.com'},
                                headers={'Origin': 'http://devbox'}) as r:
                assert r.status == 403
    finally:
        await site.stop()
    assert providers.load() == {}


class WorkersHelper:
    """A remote environment's helper: the real rpc, run with that environment's home."""

    def __init__(self, home, features=None):
        from devbox.install import release
        self.home, self.requests, self.env = home, [], {}
        self.features = frozenset(release.FEATURES if features is None else features)

    def _rpc(self, request):
        from devbox.remote import remote
        old = dict(os.environ)
        os.environ.update({'HOME': str(self.home), **self.env})
        try:
            return remote.rpc(request)
        finally:
            os.environ.clear()
            os.environ.update(old)

    async def call(self, request, timeout=15):
        self.requests.append(request)
        return await asyncio.to_thread(self._rpc, request)


@pytest.fixture
def workers(dashboard, tmp_path, monkeypatch):
    """The two-pod layout: the dashboard's OpenBao login lives in a remote environment's home."""
    client, app = dashboard
    rt = app['runtime']
    rt.targets = {'workers': {'type': 'kubernetes'}}
    rt.default_environment = 'workers'
    rt.sessions['child'] = {'name': 'child', 'environment': 'workers', 'connection': 'connected',
                            'target': {'type': 'kubernetes'}}
    workers_home = tmp_path / 'workers-home'
    workers_home.mkdir()
    (workers_home / '.vault-token').write_text(TOKEN)
    helper = WorkersHelper(workers_home)
    rt.remotes['child'] = helper
    monkeypatch.setattr(Path, 'home', lambda: Path(os.environ['HOME']))
    return client, helper


@pytest.mark.asyncio
async def test_a_remote_login_checks_and_saves_keys_through_the_helper(workers, home, kv):
    client, helper = workers
    response = await put(client, 'openrouter', {**providers.PRESETS['openrouter'], 'api_key': KEY}, create=True)
    assert response.status == 200, await response.text()
    assert kv.kv == {PERSONAL: {'api_key': KEY}}
    assert by_id(await response.json())['openrouter']['key_state']['state'] == 'found'
    assert [r['action'] for r in helper.requests] == ['write', 'check']
    assert {r['addr'] for r in helper.requests} == {kv.url}
    assert not (home / '.vault-token').exists()


def give_workers_an_identity(helper):
    """The workers pod's own role and token file, which the gateway knows nothing of; no user login."""
    (helper.home / '.vault-token').unlink()
    (helper.home / 'jwt').write_text(JWT)
    helper.env = {'DEVBOX_BAO_K8S_ROLE': ROLE, 'DEVBOX_BAO_JWT_FILE': str(helper.home / 'jwt')}


@pytest.mark.asyncio
async def test_the_workers_service_account_reads_a_shared_key_without_a_login(workers, kv):
    client, helper = workers
    give_workers_an_identity(helper)
    kv.kv['team/llm'] = {'api_key': KEY}
    providers.save('team', {'anthropic_url': 'https://a.example.com', 'key': 'bao:secret/team/llm#api_key'})
    providers.save('mine', {'anthropic_url': 'https://a.example.com', 'key': providers.personal_ref('mine')})
    rows = by_id(await listing(client))
    assert rows['team']['key_state'] == {'state': 'found', 'detail': '', 'login': 'service'}
    assert rows['mine']['key_state']['login'] == 'user' and 'not logged in' in rows['mine']['key_state']['detail']
    assert helper.requests[0]['role'] == '' and kv.logins == 1


OWN, OWN_REF = 'devbox/keys/openrouter', 'bao:secret/devbox/keys/openrouter#api_key'
MINE_REF = providers.personal_ref('openrouter')


@pytest.fixture
def own_path(workers, monkeypatch):
    """The workers have devbox's own path and a user login, and a provider whose key is at the user's path."""
    client, helper = workers
    give_workers_an_identity(helper)
    (helper.home / '.vault-token').write_text(TOKEN)
    monkeypatch.setenv('DEVBOX_SECRETS_PROVIDER_PATH', 'secret/devbox/keys')
    providers.save('openrouter', {**providers.PRESETS['openrouter'], 'key': MINE_REF})
    return client, helper


async def move(client, body=None):
    response = await client.post('/api/providers/openrouter/move-key', json=body or {}, headers=client.write)
    return response, await response.json()


@pytest.mark.asyncio
async def test_a_key_moves_to_devboxs_own_path(own_path, kv, home, capsys):
    client, helper = own_path
    kv.kv[PERSONAL] = {'api_key': KEY}
    before = await listing(client)
    assert by_id(before)['openrouter']['movable'] is True
    response, data = await move(client, {'base_version': before['version']})
    assert response.status == 200 and data['moved'] == {'ref': OWN_REF, 'old_copy': 'kept', 'detail': ''}
    row = by_id(data)['openrouter']
    assert row['config'] == {**before['providers'][0]['config'], 'key': OWN_REF} and row['movable'] is False
    assert row['key_state'] == {'state': 'found', 'detail': '', 'login': 'service'}
    assert kv.kv == {PERSONAL: {'api_key': KEY}, OWN: {'api_key': KEY}}
    shown = json.dumps([data, helper.requests]) + capsys.readouterr().out + (home / '.config/devbox/local.toml').read_text()
    assert KEY not in shown


@pytest.mark.asyncio
async def test_the_old_copy_goes_only_when_asked_and_unused(own_path, kv):
    client, _ = own_path
    kv.kv[PERSONAL] = {'api_key': KEY}
    providers.save('second', {**providers.PRESETS['openrouter'], 'key': MINE_REF})
    _, data = await move(client, {'remove_old': True})
    assert data['moved'] == {'ref': OWN_REF, 'old_copy': 'kept', 'detail': 'second still uses it'}
    providers.remove('second')
    providers.save('openrouter', {**providers.PRESETS['openrouter'], 'key': MINE_REF})
    kv.may_delete = False
    response, data = await move(client, {'remove_old': True})
    assert response.status == 200 and data['moved']['old_copy'] == 'kept' and 'permission denied' in data['moved']['detail']
    providers.save('openrouter', {**providers.PRESETS['openrouter'], 'key': MINE_REF})
    kv.may_delete = True
    _, data = await move(client, {'remove_old': True})
    assert data['moved']['old_copy'] == 'removed' and kv.kv == {OWN: {'api_key': KEY}}


@pytest.mark.asyncio
async def test_a_failed_move_leaves_the_provider_as_it_was(own_path, kv, monkeypatch):
    client, helper = own_path
    response, data = await move(client)
    assert response.status == 503 and 'nothing is stored' in data['error']
    kv.kv[PERSONAL] = {'api_key': KEY}
    response, _ = await move(client, {'base_version': 'stale'})
    assert response.status == 409 and OWN not in kv.kv

    def refuse(*args):
        raise providers.Conflict()
    with monkeypatch.context() as patched:
        patched.setattr(providers, 'save', refuse)
        response, data = await move(client, {'remove_old': True})
    assert response.status == 503 and 'was copied to' in data['error'] and 'still uses your copy' in data['error']
    assert providers.get('openrouter')['key'] == MINE_REF and kv.kv[PERSONAL] == {'api_key': KEY}
    assert (await move(client))[0].status == 200


@pytest.mark.asyncio
async def test_only_a_key_at_the_personal_path_of_a_dashboard_provider_moves(own_path, monkeypatch):
    client, helper = own_path
    providers.save('openrouter', {**providers.PRESETS['openrouter'], 'key': 'env:SOME_KEY'})
    assert by_id(await listing(client))['openrouter']['movable'] is False
    assert (await move(client))[0].status == 400
    providers.save('openrouter', {**providers.PRESETS['openrouter'], 'key': MINE_REF})
    monkeypatch.delenv('DEVBOX_SECRETS_PROVIDER_PATH')
    assert by_id(await listing(client))['openrouter']['movable'] is False
    assert (await move(client))[0].status == 400
    response = await client.post('/api/providers/openrouter/move-key', json={})
    assert response.status == 403
    assert not any(r['action'] == 'move' for r in helper.requests)


@pytest.mark.asyncio
async def test_a_pasted_key_is_saved_to_devboxs_own_path(own_path, kv):
    client, helper = own_path
    (helper.home / '.vault-token').unlink()
    response = await put(client, 'openrouter', {**providers.PRESETS['openrouter'], 'api_key': KEY})
    assert response.status == 200 and kv.kv == {OWN: {'api_key': KEY}}
    assert by_id(await response.json())['openrouter']['config']['key'] == OWN_REF


@pytest.mark.asyncio
async def test_a_helper_from_before_the_own_path_fails_only_what_needs_it(own_path, kv):
    client, helper = own_path
    helper.features = frozenset(release.FEATURES) - {'provider-own-path'}
    kv.kv[PERSONAL] = {'api_key': KEY}
    providers.save('owned', {'anthropic_url': 'https://a.example.com', 'key': 'bao:secret/devbox/keys/owned#api_key'})
    rows = by_id(await listing(client))
    assert rows['openrouter']['key_state']['state'] == 'found'
    assert 'update the target helper' in rows['owned']['key_state']['detail']
    response, data = await move(client)
    assert response.status == 503 and 'update the target helper' in data['error']
    response = await put(client, 'openrouter', {**providers.PRESETS['openrouter'], 'api_key': KEY})
    assert response.status == 503 and kv.kv == {PERSONAL: {'api_key': KEY}}


@pytest.mark.asyncio
async def test_an_old_helper_says_to_update_it(workers):
    client, helper = workers
    helper.features = frozenset({'prompts'})
    providers.save('team', {'anthropic_url': 'https://a.example.com', 'key': 'bao:secret/team/llm#api_key'})
    state = by_id(await listing(client))['team']['key_state']
    assert state['state'] == 'error' and 'update the target helper' in state['detail']
    response = await put(client, 'openrouter', {**providers.PRESETS['openrouter'], 'api_key': KEY}, create=True)
    assert response.status == 503 and 'update the target helper' in (await response.json())['error']


@pytest.mark.asyncio
async def test_agents_cannot_queue_a_provider_key_write(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    from devbox.remote import remote
    queue = tmp_path / 'requests'
    queue.mkdir()
    ident = 'b' * 32
    (queue / (ident + '.json')).write_text('{"operation": "provider-key", "action": "check", "refs": []}')
    remote.snapshot([], {})
    assert 'Only the user' in (queue / (ident + '.response')).read_text()


# The model list behind the New session and New child forms

@pytest.fixture
def models(home, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'fixtures/provider'))
    import mock_models
    from devbox.runtime import provider_models
    monkeypatch.setattr(provider_models, '_cache', {})
    monkeypatch.setattr(provider_models, '_inflight', {})
    with mock_models.MockModels() as mock:
        providers.save('opencode', {'anthropic_url': mock.url + '/inference/anthropic', 'key': 'none', 'models': 'opencode'})
        yield mock


@pytest.mark.asyncio
async def test_the_model_list_is_filtered_by_agent(dashboard, models):
    client, _ = dashboard
    response = await client.get('/api/providers/opencode/models?agent=claude&environment=local')
    data = await response.json()
    assert response.status == 200 and [m['id'] for m in data['models']] == ['glm-5.3', 'kimi-k3.1-pro']
    assert data['billing'] == 'per_token' and data['free_text'] is False
    data = await (await client.get('/api/providers/opencode/models?agent=codex')).json()
    assert [m['id'] for m in data['models']] == ['gpt-6-sol']
    assert models.requests.count('/inference/v1/models') == 1
    assert (await client.get('/api/providers/nope/models')).status == 404


@pytest.mark.asyncio
async def test_a_loopback_provider_on_a_remote_environment_is_listed_by_its_helper(dashboard, models, monkeypatch):
    client, _ = dashboard
    asked = []

    class Helper:
        features = frozenset(release.FEATURES)

        def __init__(self, config):
            pass

        async def connect(self):
            pass

        async def call(self, request, timeout=15):
            asked.append(request['operation'])
            return remote.rpc(request)

        async def close(self):
            pass

    monkeypatch.setattr(runtime, 'Remote', Helper)
    data = await (await client.get('/api/providers/opencode/models?environment=box')).json()
    assert [m['id'] for m in data['models']] == ['glm-5.3', 'kimi-k3.1-pro'] and data['free_text'] is False
    assert asked == ['provider-models']


@pytest.mark.asyncio
async def test_an_unreadable_list_answers_with_the_error_and_free_text(dashboard, models):
    client, _ = dashboard
    models.fail = True
    response = await client.get('/api/providers/opencode/models')
    data = await response.json()
    assert response.status == 200 and data['free_text'] is True and 'HTTP 500' in data['error']


@pytest.mark.asyncio
async def test_the_light_listing_skips_key_checks(dashboard, monkeypatch):
    client, _ = dashboard
    assert (await put(client, 'p', {'anthropic_url': 'https://a.example.com', 'key': 'env:NOT_SET'}, create=True)).status == 200
    data = await (await client.get('/api/providers?keys=0')).json()
    assert by_id(data)['p']['key_state'] is None
    assert by_id(await listing(client))['p']['key_state']['state'] == 'missing'


# A generic list that needs the provider's key

LIST_KEY = 'sk-test-SECRET-0123456789'


@pytest.mark.asyncio
@pytest.mark.parametrize('sent,listed', [(LIST_KEY, ['local-model', 'other-model']), ('sk-wrong-SECRET-42', [])])
async def test_a_generic_list_behind_a_key_shows_the_key_nowhere(dashboard, models, monkeypatch, capfd, caplog,
                                                                 sent, listed):
    client, _ = dashboard
    caplog.set_level('DEBUG')
    monkeypatch.setenv('TEST_MODELS_KEY', sent)
    models.key = LIST_KEY
    providers.save('locked', {'anthropic_url': models.url, 'key': 'env:TEST_MODELS_KEY', 'models': 'generic'})
    response = await client.get('/api/providers/locked/models')
    text = await response.text()
    data = await response.json()
    assert response.status == 200 and [m['id'] for m in data['models']] == listed
    assert data['free_text'] is (not listed) and ('error' in data) is (not listed)
    assert models.bearers == [None, 'Bearer ' + sent]
    output = capfd.readouterr()
    assert 'SECRET' not in text + output.out + output.err + caplog.text


@pytest.mark.asyncio
async def test_the_model_list_never_reads_a_key_whose_login_is_remote(workers, models):
    client, _ = workers
    models.key = LIST_KEY
    providers.save('locked', {'anthropic_url': models.url, 'key': 'bao:secret/team/models#api_key', 'models': 'generic'})
    data = await (await client.get('/api/providers/locked/models')).json()
    assert data['free_text'] is True and 'its login is on workers' in data['error']
    assert models.bearers == [None]


@pytest.mark.asyncio
async def test_the_model_list_says_what_auto_picks_for_claude_on_openrouter_only(dashboard, models, monkeypatch):
    import mock_models
    monkeypatch.setitem(mock_models.ROUTES, '/api/v1/models', mock_models.OPENROUTER_RATED)
    client, _ = dashboard
    monkeypatch.setenv('TEST_MODELS_KEY', LIST_KEY)
    body = {'anthropic_url': models.url + '/api', 'key': 'env:TEST_MODELS_KEY', 'models': 'openrouter', 'auto_max_cost': 0.15}
    assert (await put(client, 'or', body, create=True)).status == 200
    data = await (await client.get('/api/providers/or/models')).json()
    assert 'SECRET' not in str(data)
    assert data['auto']['pick'] == 'acme/small' and [c['id'] for c in data['auto']['candidates']] == ['acme/small', 'acme/same']
    assert 'auto' not in await (await client.get('/api/providers/or/models?agent=codex')).json()
    assert 'auto' not in await (await client.get('/api/providers/opencode/models')).json()
    models.fail = True
    assert (await put(client, 'or', {**body, 'key': 'env:OTHER'})).status == 200
    data = await (await client.get('/api/providers/or/models')).json()
    assert data['auto']['pick'] is None and 'HTTP 500' in data['auto']['reason']


# The spending limit

@pytest.mark.asyncio
async def test_the_spend_view_answers_with_the_level_and_message_and_never_the_key(dashboard, models, monkeypatch, capfd, caplog):
    from devbox.runtime import provider_spend
    monkeypatch.setattr(provider_spend, '_cache', {})
    client, _ = dashboard
    caplog.set_level('DEBUG')
    monkeypatch.setenv('TEST_MODELS_KEY', LIST_KEY)
    models.key = LIST_KEY
    body = {'anthropic_url': models.url + '/api', 'key': 'env:TEST_MODELS_KEY', 'models': 'openrouter'}
    assert (await put(client, 'or', body, create=True)).status == 200
    assert await (await client.get('/api/providers/or/spend')).json() == {'limit': None}
    assert models.requests == []
    assert (await put(client, 'or', {**body, 'limit_usd': 15, 'limit_period': 'monthly'})).status == 200
    data = await (await client.get('/api/providers/or/spend')).json()
    assert (data['level'], data['spent'], data['limit']) == ('warn', 12.4, 15) and '$12.40 of $15.00' in data['message']
    provider_spend._cache.clear()
    models.fail = True
    response = await client.get('/api/providers/or/spend')
    text = await response.text()
    assert response.status == 200 and (await response.json())['level'] == 'unknown'
    output = capfd.readouterr()
    assert 'SECRET' not in text + str(data) + output.out + output.err + caplog.text
    assert (await client.get('/api/providers/nope/spend')).status == 404
    assert (await put(client, 'or', {**body, 'limit_usd': 15})).status == 400
