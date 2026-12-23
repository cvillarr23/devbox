"""Against a real HashiCorp Vault dev server; devbox never ships Vault (BUSL-1.1).

CI runs a `hashicorp/vault` service container and passes VAULT_TEST_ADDR/VAULT_TEST_TOKEN; locally a
`vault` CLI on PATH is started as `vault server -dev`; otherwise the tests skip. The dashboard's OIDC
login needs an identity provider, so userpass stands in for the sign-in: the token it gives is stored
the way the OIDC callback stores it, then the dashboard status and lookup-self read it.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.secrets import bao_elevate
from devbox.runtime import runtime
from devbox.gateway import server
from devbox.secrets import ssh_elevated
from devbox.secrets import vault_token

# Read at import: the tests clear VAULT_* from the environment devbox sees.
EXTERNAL_ADDR = os.environ.get('VAULT_TEST_ADDR', '').rstrip('/')
ROOT_TOKEN = os.environ.get('VAULT_TEST_TOKEN') or 'root'
pytestmark = pytest.mark.skipif(not EXTERNAL_ADDR and not shutil.which('vault'),
                                reason='needs VAULT_TEST_ADDR or the vault CLI on PATH')


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def call(addr, method, path, body=None, token=ROOT_TOKEN, headers=None):
    request = urllib.request.Request(f'{addr}/v1/{path}', method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={**({'X-Vault-Token': token} if token else {}), **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise AssertionError(f'{method} {path}: {exc.code} {exc.read()[:300]}') from None
    return json.loads(raw) if raw else {}


@pytest.fixture(scope='module')
def vault_dev(tmp_path_factory):
    """(address, spawned): the CI service container, else a `vault server -dev` of our own, with userpass set up."""
    if EXTERNAL_ADDR:
        _wait_until_up(EXTERNAL_ADDR)
        _set_up_userpass(EXTERNAL_ADDR)
        yield EXTERNAL_ADDR, False
        return
    addr = f'http://127.0.0.1:{_free_port()}'
    log = tmp_path_factory.mktemp('vault') / 'server.log'
    with open(log, 'w') as out:
        proc = subprocess.Popen(['vault', 'server', '-dev', f'-dev-root-token-id={ROOT_TOKEN}',
                                 f'-dev-listen-address={addr[len("http://"):]}'], stdout=out, stderr=out,
                                env={**os.environ, 'HOME': str(log.parent)})
    try:
        _wait_until_up(addr, proc, log)
        _set_up_userpass(addr)
        yield addr, True
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _set_up_userpass(addr):
    """Idempotent, so a long-lived server can run the tests again."""
    if 'userpass/' not in call(addr, 'GET', 'sys/auth').get('data', {}):
        call(addr, 'POST', 'sys/auth/userpass', {'type': 'userpass'})
    call(addr, 'POST', 'auth/userpass/users/me', {'password': 'pw', 'policies': 'default'})


def _wait_until_up(addr, proc=None, log=None):
    """Fails, never skips: a configured server that doesn't answer must not pass silently."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if proc and proc.poll() is not None:
            raise AssertionError('vault server -dev exited: ' + log.read_text()[-2000:])
        try:
            urllib.request.urlopen(f'{addr}/v1/sys/health', timeout=1).close()
            return
        except OSError:
            time.sleep(0.2)
    raise AssertionError(f'Vault at {addr} did not answer' + (': ' + log.read_text()[-2000:] if log else ''))


@pytest.fixture
def vault_env(tmp_path, monkeypatch, vault_dev):
    for key in [k for k in os.environ if k.startswith(('DEVBOX_', 'VAULT_', 'BAO_'))]:
        monkeypatch.delenv(key)
    home = tmp_path / 'home'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 'ctl.sock'))
    monkeypatch.setenv('DEVBOX_PUBLIC_URL', 'https://devbox.example.com')
    monkeypatch.setenv('DEVBOX_SECRETS_PROVIDER', 'vault')
    monkeypatch.setenv('VAULT_ADDR', vault_dev[0])
    return home, *vault_dev


@pytest.mark.asyncio
async def test_a_stored_login_is_what_the_dashboard_and_vault_see(vault_env):
    home, addr, spawned = vault_env
    token = call(addr, 'POST', 'auth/userpass/login/me', {'password': 'pw'}, token='')['auth']['client_token']
    vault_token.write_token(token)
    app = server.create_app(runtime.Runtime())
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        assert '"baoLabel": "Vault"' in await (await client.get('/page-config.js')).text()
        status = await (await client.get('/api/bao')).json()
    assert status['logged_in'] is True and status['display_name'] == 'userpass-me'
    stored = vault_token.read_token()
    assert stored == token
    assert call(addr, 'GET', 'auth/token/lookup-self', token=stored)['data']['display_name'] == 'userpass-me'
    if spawned:  # the CLI is only on PATH in local runs; CI talks to the service container over HTTP
        lookup = subprocess.run(['vault', 'token', 'lookup', '-format=json'], capture_output=True, text=True,
                                env={**os.environ, 'HOME': str(home)}, timeout=30)
        assert lookup.returncode == 0, lookup.stderr
        assert json.loads(lookup.stdout)['data']['display_name'] == 'userpass-me'


def test_unwrap_and_kv_read_over_http(vault_env):
    home, addr, _ = vault_env
    wrapped = call(addr, 'POST', 'auth/token/create', {'policies': ['default'], 'ttl': '5m'},
                   headers={'X-Vault-Wrap-TTL': '60'})['wrap_info']['token']
    assert bao_elevate.bao_addr() == addr
    assert call(addr, 'GET', 'auth/token/lookup-self', token=bao_elevate.unwrap(addr, wrapped))['data']['ttl'] > 0
    secret = {'id_ed25519': 'KEY', 'known_hosts': 'host ssh-ed25519 AAAA'}
    call(addr, 'POST', 'secret/data/admin/ssh', {'data': secret})
    assert ssh_elevated.read_key(ROOT_TOKEN, 'secret/admin/ssh') == secret
    with pytest.raises(bao_elevate.ElevateError, match='403'):
        ssh_elevated.read_key('hvs.not-a-token', 'secret/admin/ssh')
