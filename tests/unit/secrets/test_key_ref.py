"""Provider key references resolved against a fake OpenBao or Vault KV v2, and a pasted key saved to the personal path."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.secrets import key_ref
from devbox.store import providers, settings_registry

TOKEN = 'hvs.USER-token'
ENTITY = 'c0ffee-entity'
KEY = 'sk-or-v1-PROVIDERKEY0123456789'
ROLE, JWT = 'devbox', 'sa-jwt'


class FakeKV(ThreadingHTTPServer):
    """lookup-self, the mounts probe and KV v2 read and write under `secret/`. The token may touch
    only its own users/<entity>/ subtree and `team/`, like the templated policy in the docs. A Kubernetes login
    with ROLE and JWT gives a service token for the paths starting with `service_may`."""
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), KVHandler)
        self.kv, self.calls, self.entity = {}, [], ENTITY
        self.versions, self.may_delete = {}, True
        self.lease, self.service_may, self.service_tokens, self.sent_tokens = 3600, ('team/', 'devbox/'), [], []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def logins(self):
        return sum(path == '/v1/auth/kubernetes/login' for _, path, _, _ in self.calls)

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server_address[1]}'


class KVHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body=None):
        raw = json.dumps(body or {}).encode()
        self.send_response(code)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def login(self, body):
        if body != {'role': ROLE, 'jwt': JWT}:
            return self.reply(403, {'errors': ['service account name not authorized']})
        self.server.service_tokens.append('hvs.SERVICE-%d' % (len(self.server.service_tokens) + 1))
        self.reply(200, {'auth': {'client_token': self.server.service_tokens[-1], 'lease_duration': self.server.lease}})

    def allowed(self, path):
        if self.headers.get('X-Vault-Token') != TOKEN:
            return path.startswith(self.server.service_may)
        return path.startswith(f'users/{self.server.entity}/') or path.startswith('team/')

    def handle_any(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        self.server.calls.append((self.command, self.path, self.headers.get('X-Vault-Namespace'), body))
        if self.path == '/v1/auth/kubernetes/login':
            return self.login(body)
        self.server.sent_tokens.append(self.headers.get('X-Vault-Token'))
        if self.headers.get('X-Vault-Token') not in (TOKEN, *self.server.service_tokens[-1:]):  # one live service token
            return self.reply(403, {'errors': ['permission denied']})
        if self.path == '/v1/auth/token/lookup-self':
            return self.reply(200, {'data': {'entity_id': self.server.entity, 'display_name': 'oidc-me'}})
        if self.path.startswith('/v1/sys/internal/ui/mounts/secret/'):
            return self.reply(200, {'data': {'path': 'secret/', 'type': 'kv', 'options': {'version': '2'}}})
        if self.path.startswith('/v1/sys/internal/ui/mounts/'):
            return self.reply(200, {'data': {'path': 'kv1/', 'type': 'kv', 'options': {'version': '1'}}})
        if self.command == 'DELETE':
            return self.delete(self.path[len('/v1/secret/metadata/'):])
        path = self.path[len('/v1/secret/data/'):]
        if not self.path.startswith('/v1/secret/data/') or not self.allowed(path):
            return self.reply(403, {'errors': ['permission denied']})
        if self.command == 'POST':
            return self.write(path, body)
        data, version = self.server.kv.get(path), self.server.versions.get(path, 0)
        if data is None and not version:
            return self.reply(404, {'errors': []})
        self.reply(200 if data is not None else 404, {'data': {'data': data, 'metadata': {'version': version}}})

    def write(self, path, body):
        version = self.server.versions.get(path, int(path in self.server.kv))
        if body.get('options', {}).get('cas', version) != version:
            return self.reply(400, {'errors': ['check-and-set parameter did not match the current version']})
        self.server.kv[path], self.server.versions[path] = body['data'], version + 1
        self.reply(200, {'data': {'version': version + 1}})

    def delete(self, path):
        if not self.server.may_delete or not self.allowed(path):
            return self.reply(403, {'errors': ['permission denied']})
        self.server.kv.pop(path, None)
        self.server.versions.pop(path, None)
        self.send_response(204)
        self.end_headers()

    do_GET = do_POST = do_DELETE = handle_any


def give_identity(monkeypatch, folder, role=ROLE, jwt=JWT):
    """The pod's own identity: a Kubernetes role and a projected token file."""
    (folder / 'jwt').write_text(jwt)
    monkeypatch.setenv('DEVBOX_BAO_JWT_FILE', str(folder / 'jwt'))
    monkeypatch.setenv('DEVBOX_BAO_K8S_ROLE', role)


@pytest.fixture
def kv(tmp_path, monkeypatch):
    role = settings_registry.BY_KEY['secrets.k8s_role']
    for variable in (role.env, *role.aliases):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv('DEVBOX_BAO_JWT_FILE', str(tmp_path / 'no-jwt'))
    monkeypatch.setattr(key_ref.service_login, '_tokens', {})
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    (tmp_path / '.vault-token').write_text(TOKEN)
    fake = FakeKV()
    yield fake, key_ref.Bao(fake.url, 'team-ns', 'OpenBao')
    fake.shutdown()


def test_env_and_none_resolve(monkeypatch):
    monkeypatch.setenv('OPENROUTER_API_KEY', KEY)
    assert key_ref.resolve('env:OPENROUTER_API_KEY') == KEY
    assert key_ref.resolve('none') == key_ref.NO_KEY


def test_a_missing_variable_names_the_reference_and_the_fix(monkeypatch):
    monkeypatch.delenv('NOPE_KEY', raising=False)
    with pytest.raises(key_ref.KeyMissing) as exc:
        key_ref.resolve('env:NOPE_KEY')
    assert str(exc.value).startswith('env:NOPE_KEY: ') and 'set it' in str(exc.value)
    with pytest.raises(key_ref.KeyMissing, match='no key yet'):
        key_ref.resolve('')


def test_a_team_path_resolves_with_the_namespace(kv):
    fake, bao = kv
    fake.kv['team/llm'] = {'api_key': KEY}
    assert key_ref.resolve('bao:secret/team/llm#api_key', bao) == KEY
    assert {call[2] for call in fake.calls} == {'team-ns'}


def test_a_pasted_key_lands_at_the_personal_path_and_its_reference_resolves(kv, capsys):
    fake, bao = kv
    ref = key_ref.write_personal('openrouter', f'  {KEY}\n', bao)
    assert ref == 'bao:secret/users/{entity}/devbox/providers/openrouter#api_key'
    assert fake.kv == {f'users/{ENTITY}/devbox/providers/openrouter': {'api_key': KEY}}
    assert key_ref.resolve(ref, key_ref.Bao(fake.url)) == KEY
    assert key_ref.check([ref], key_ref.Bao(fake.url)) == {ref: {'state': 'found', 'detail': '', 'login': 'user'}}
    assert KEY not in capsys.readouterr().out


def test_another_users_entity_cannot_read_it(kv):
    fake, bao = kv
    key_ref.write_personal('openrouter', KEY, bao)
    fake.entity = 'someone-else'
    with pytest.raises(key_ref.KeyMissing, match='users/someone-else/'):
        key_ref.resolve(providers.personal_ref('openrouter'), key_ref.Bao(fake.url))


@pytest.mark.parametrize("setup,ref,state,detail", [
    (None, 'bao:secret/team/none#api_key', 'missing', 'nothing is stored at secret/team/none'),
    ({'team/llm': {'other': 'x'}}, 'bao:secret/team/llm#api_key', 'missing', 'has no api_key field'),
    (None, 'bao:secret/admin/llm#api_key', 'error', 'permission denied'),
    (None, 'bao:kv1/llm#api_key', 'error', 'not in a KV v2 mount'),
    (None, 'none', 'none', 'No key needed'),
    (None, 'not-a-ref', 'error', 'bao:<path>#<field>'),
])
def test_check_states(kv, setup, ref, state, detail):
    fake, bao = kv
    fake.kv.update(setup or {})
    result = key_ref.check([ref], bao)[ref]
    assert result['state'] == state and detail in result['detail']


def test_no_login_and_no_server_are_errors_that_say_what_to_do(kv, tmp_path):
    fake, bao = kv
    (tmp_path / '.vault-token').unlink()
    ref = 'bao:secret/team/llm#api_key'
    with pytest.raises(key_ref.KeyRefError, match='bao:secret/team/llm#api_key: not logged in to OpenBao'):
        key_ref.resolve(ref, bao)
    assert 'not configured' in key_ref.check([ref], key_ref.Bao(''))[ref]['detail']
    (tmp_path / '.vault-token').write_text('hvs.stale')
    assert 'login has expired' in key_ref.check([providers.personal_ref('x')], bao)[providers.personal_ref('x')]['detail']
    fake.shutdown()
    fake.server_close()
    assert 'unreachable' in key_ref.check([ref], bao)[ref]['detail']


def test_write_refuses_a_paste_that_is_not_one_key(kv):
    fake, bao = kv
    for bad in ('', '   ', 'two words', 'x' * (key_ref.MAX_KEY + 1)):
        with pytest.raises(ValueError, match='on its own'):
            key_ref.write_personal('openrouter', bad, bao)
    assert fake.kv == {}


def test_the_operation_never_echoes_the_key(kv):
    fake, _ = kv
    result = key_ref.operation({'action': 'write', 'provider': 'p', 'key': KEY, 'addr': fake.url, 'label': 'Vault'})
    assert result == {'ref': providers.personal_ref('p')}
    checked = key_ref.operation({'action': 'check', 'refs': [result['ref']], 'addr': fake.url})
    assert checked == {'keys': {result['ref']: {'state': 'found', 'detail': '', 'login': 'user'}}}
    assert KEY not in json.dumps(checked)
    with pytest.raises(ValueError):
        key_ref.operation({'action': 'read', 'addr': fake.url})


def test_a_keychain_reference_resolves_on_macos(monkeypatch):
    monkeypatch.setattr(key_ref.keychain, 'read', lambda service: KEY if service == 'devbox-glm' else pytest.fail(service))
    assert key_ref.resolve('keychain:devbox-glm') == KEY
    assert key_ref.check(['keychain:devbox-glm']) == {'keychain:devbox-glm': {'state': 'found', 'detail': ''}}


@pytest.mark.parametrize('error,raised,state', [('Missing', 'KeyMissing', 'missing'), ('Failed', 'KeyRefError', 'error')])
def test_a_keychain_failure_names_the_reference(monkeypatch, error, raised, state):
    def read(service):
        raise getattr(key_ref.keychain, error)('why')
    monkeypatch.setattr(key_ref.keychain, 'read', read)
    with pytest.raises(getattr(key_ref, raised), match='keychain:devbox-glm: why'):
        key_ref.resolve('keychain:devbox-glm')
    assert key_ref.check(['keychain:devbox-glm'])['keychain:devbox-glm']['state'] == state


def test_a_keychain_reference_is_unavailable_off_macos(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux')
    with pytest.raises(key_ref.KeyRefError, match='keychain:devbox-glm: .*native macOS'):
        key_ref.resolve('keychain:devbox-glm')


def test_a_key_saved_to_the_keychain_gives_its_reference(monkeypatch):
    written = []
    monkeypatch.setattr(key_ref.keychain, 'write', lambda *args: written.append(args))
    assert key_ref.write_keychain('glm', f' {KEY}\n') == 'keychain:devbox-glm'
    assert written == [('devbox-glm', KEY)]
    with pytest.raises(ValueError):
        key_ref.write_keychain('glm', 'two words')


def test_resolver_is_bundled_and_announced():
    from devbox.install import bootstrap, release
    assert {'provider-key', 'keychain-ref', 'provider-service-login', 'provider-own-path'} <= set(release.FEATURES)
    assert {'devbox/secrets/keychain.py', 'devbox/secrets/service_login.py'} <= set(bootstrap.BUNDLE_APP_FILES)
    assert {'devbox/secrets/key_ref.py', 'devbox/store/providers.py'} <= set(bootstrap.BUNDLE_APP_FILES)


def test_the_helper_bundle_alone_runs_the_operation(kv, tmp_path):
    """The helper runs `provider-key` from the bundle, so key_ref and what it imports must all be in it."""
    import shutil
    import subprocess
    from devbox.install import bootstrap
    fake, _ = kv
    fake.kv['team/llm'] = {'api_key': KEY}
    app = tmp_path / 'bundle'
    for name in bootstrap.BUNDLE_APP_FILES:
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(bootstrap.ROOT / name, app / name)
    request = {'operation': 'provider-key', 'action': 'check', 'refs': ['bao:secret/team/llm#api_key'], 'addr': fake.url}
    done = subprocess.run([sys.executable, '-I', str(app / 'remote.py'), 'rpc'], input=json.dumps(request) + '\n',
                          env={'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path), 'DEVBOX_STATE_DIR': str(tmp_path / 'state')},
                          capture_output=True, text=True, cwd=tmp_path, timeout=60)
    assert json.loads(done.stdout) == {'keys': {'bao:secret/team/llm#api_key': {'state': 'found', 'detail': '', 'login': 'user'}}}, done.stderr
    assert KEY not in done.stdout + done.stderr
