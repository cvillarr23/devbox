"""Against a real HashiCorp Vault dev server (`vault server -dev`), when the `vault` CLI is on PATH.

Skipped without it; devbox never ships it (BUSL-1.1). The dashboard's
OIDC login needs an identity provider, so userpass stands in for the sign-in: the token it gives is
stored the way the OIDC callback stores it, then the dashboard status and `vault token lookup` read it.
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bao_elevate
import runtime
import server
import ssh_elevated
import vault_token

pytestmark = pytest.mark.skipif(not shutil.which('vault'), reason='needs the vault CLI on PATH')
ROOT_TOKEN = 'root'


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
    addr = f'http://127.0.0.1:{_free_port()}'
    log = tmp_path_factory.mktemp('vault') / 'server.log'
    with open(log, 'w') as out:
        proc = subprocess.Popen(['vault', 'server', '-dev', f'-dev-root-token-id={ROOT_TOKEN}',
                                 f'-dev-listen-address={addr[len("http://"):]}'], stdout=out, stderr=out,
                                env={**os.environ, 'HOME': str(log.parent)})
    try:
        _wait_until_up(addr, proc, log)
        call(addr, 'POST', 'sys/auth/userpass', {'type': 'userpass'})
        call(addr, 'POST', 'auth/userpass/users/me', {'password': 'pw', 'policies': 'default'})
        yield addr
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _wait_until_up(addr, proc, log):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError('vault server -dev exited: ' + log.read_text()[-2000:])
        try:
            urllib.request.urlopen(f'{addr}/v1/sys/health', timeout=1).close()
            return
        except OSError:
            time.sleep(0.2)
    raise AssertionError('vault server -dev did not start: ' + log.read_text()[-2000:])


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
    monkeypatch.setenv('VAULT_ADDR', vault_dev)
    return home, vault_dev


@pytest.mark.asyncio
async def test_a_stored_login_is_what_the_dashboard_and_the_vault_cli_see(vault_env):
    home, addr = vault_env
    token = call(addr, 'POST', 'auth/userpass/login/me', {'password': 'pw'}, token='')['auth']['client_token']
    vault_token.write_token(token)
    app = server.create_app(runtime.Runtime())
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        assert '"baoLabel": "Vault"' in await (await client.get('/')).text()
        status = await (await client.get('/api/bao')).json()
    assert status['logged_in'] is True and status['display_name'] == 'userpass-me'
    lookup = subprocess.run(['vault', 'token', 'lookup', '-format=json'], capture_output=True, text=True,
                            env={**os.environ, 'HOME': str(home)}, timeout=30)
    assert lookup.returncode == 0, lookup.stderr
    assert json.loads(lookup.stdout)['data']['display_name'] == 'userpass-me'


def test_unwrap_and_kv_read_over_http(vault_env):
    home, addr = vault_env
    wrapped = call(addr, 'POST', 'auth/token/create', {'policies': ['default'], 'ttl': '5m'},
                   headers={'X-Vault-Wrap-TTL': '60'})['wrap_info']['token']
    assert bao_elevate.bao_addr() == addr
    assert call(addr, 'GET', 'auth/token/lookup-self', token=bao_elevate.unwrap(addr, wrapped))['data']['ttl'] > 0
    secret = {'id_ed25519': 'KEY', 'known_hosts': 'host ssh-ed25519 AAAA'}
    call(addr, 'POST', 'secret/data/admin/ssh', {'data': secret})
    assert ssh_elevated.read_key(ROOT_TOKEN, 'secret/admin/ssh') == secret
    with pytest.raises(bao_elevate.ElevateError, match='403'):
        ssh_elevated.read_key('hvs.not-a-token', 'secret/admin/ssh')
