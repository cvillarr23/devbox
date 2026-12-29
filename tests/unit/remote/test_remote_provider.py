"""Claude Code sessions on a model provider in a remote environment. The gateway sends the target the key, or the
OpenBao server its own login reads it with. It keeps the provider in its own session entry, and resumes the
session through ensure-session on that entry, never on the target's spawn.json, which the agent can write. The
fake target runs the real helper (remote.rpc) against a second state directory."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'secrets'))
from test_remote_state import _Connectable, _done, pods  # noqa: F401,E402  (pods is a fixture)
from devbox.install import release  # noqa: E402
from devbox.runtime import runtime, spawn, succession  # noqa: E402
from devbox.secrets import key_ref, secrets_config  # noqa: E402
from devbox.agents import agent_state  # noqa: E402
from devbox.store import providers  # noqa: E402

KEY = 'sk-test-provider-key-0123456789'
URL = 'https://llm.example.com/anthropic'
SID = '0b7f3c52-8a1e-4d2b-9c61-5e4f7a8b9c10'
ENTRY = {'provider': 'glm', 'base_url': URL, 'key_ref': 'env:TEST_PROVIDER_KEY', 'model': 'z-ai/glm-5',
         'small_model': 'z-ai/glm-5-air'}


@pytest.fixture
def far(pods, monkeypatch):
    """pods, with provider glm in the gateway's Settings and its key in the gateway's environment. During a
    workers call the target's home has neither, as on a real target. A spawn into environment far makes a
    connected session on the fake target. rt.zellij lists what the workers created: (name, layout, env)."""
    rt, target = pods
    monkeypatch.setenv('TEST_PROVIDER_KEY', KEY)
    monkeypatch.delenv('CLAUDE_CODE_AUTO_COMPACT_WINDOW', raising=False)  # this run's own session may set it
    providers.save('glm', {'anthropic_url': URL, 'key': 'env:TEST_PROVIDER_KEY', 'model': 'z-ai/glm-5',
                           'small_model': 'z-ai/glm-5-air', 'context': 200_000})
    rt.targets['far'] = {'type': 'ssh', 'host': 'far.example.com'}
    workers = target.call

    async def call(request, timeout=15):
        with monkeypatch.context() as bare:
            bare.setattr(providers, 'load', lambda: {})
            bare.delenv('TEST_PROVIDER_KEY')
            return await workers(request, timeout)
    target.call = call

    async def close():
        pass
    target.close = close  # as a Remote's, which a kill or a reconnect closes

    async def ensure(name, environment='local', cwd='', **_):
        rt.sessions[name] = {'name': name, 'port': 7701, 'connection': 'connected', 'environment': environment,
                             'target': {'type': 'ssh', 'host': 'far.example.com'}, 'cwd': '/', 'started_at': 1}
        rt.remotes[name] = target
        return rt.sessions[name]
    rt.ensure = ensure
    rt.zellij = []
    monkeypatch.setattr(spawn, 'live_sessions', lambda env=None: [])
    monkeypatch.setattr(spawn.subprocess, 'run', lambda *a, **k: None)
    monkeypatch.setattr(spawn, 'watch_trust', lambda name, cwd: None)
    monkeypatch.setattr(spawn, '_create_detached',
                        lambda name, cwd, layout_file, env: rt.zellij.append((name, Path(layout_file).read_text(), env)))
    return rt, target


def requests(target, operation):
    return [r for r in target.requests if r['operation'] == operation]


def on_workers(target, fn, *args):
    return target.on_workers(fn, *args)


def no_key_read(monkeypatch):
    monkeypatch.setattr(key_ref, 'resolve', lambda *a, **k: pytest.fail('read a key for a record Settings never named'))


async def spawn_far(rt, name='w'):
    return await rt.spawn(None, {'prompt': 'go', 'provider': 'glm', 'environment': 'far', 'name': name})


def resumable_on_workers(target, name, **spawned):
    """The workers' record of NAME, which its agent can write, with a conversation to resume."""
    on_workers(target, agent_state.write_spawn, name, {'agent': 'claude', 'model': 'z-ai/glm-5', **spawned})
    folder = Path(target.workers_dir) / 'sessions' / name
    (folder / 'resume.json').write_text(json.dumps({'agent': 'claude', 'session_id': SID, 'cwd': '/', 'model': '',
                                                    'permission_mode': '', **spawned}))


@pytest.mark.asyncio
async def test_a_remote_spawn_sends_the_key_and_the_target_starts_claude_on_the_provider(far):
    rt, target = far
    result = await spawn_far(rt)
    assert result['provider'] == 'glm' and rt.sessions['w']['provider'] == ENTRY
    assert requests(target, 'spawn')[0]['key'] == KEY
    name, layout, env = rt.zellij[-1]
    assert (name, env['ANTHROPIC_BASE_URL'], env['ANTHROPIC_AUTH_TOKEN'], env['ANTHROPIC_API_KEY']) == ('w', URL, KEY, '')
    assert env['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '200000' and KEY not in layout
    written = [p for p in Path(target.workers_dir).rglob('*') if p.is_file() and KEY in p.read_text(errors='replace')]
    assert written == []


@pytest.mark.asyncio
async def test_a_helper_without_provider_sessions_is_refused_before_it_starts_an_agent(far):
    rt, target = far
    target.features = frozenset(release.FEATURES) - {'provider-session'}
    with pytest.raises(runtime.HelperTooOld, match='cannot run sessions on a model provider'):
        await spawn_far(rt)
    assert requests(target, 'spawn') == [] and rt.zellij == [] and 'w' not in rt.sessions


def keychain_provider(monkeypatch):
    providers.save('mac', {'anthropic_url': URL, 'key': 'keychain:devbox-mac', 'model': 'm'})
    monkeypatch.setattr(key_ref.keychain, 'read', lambda service: KEY)


@pytest.mark.asyncio
async def test_a_keychain_key_is_read_by_the_gateway_and_sent(far, monkeypatch):
    rt, target = far
    keychain_provider(monkeypatch)
    await rt.spawn(None, {'prompt': 'go', 'provider': 'mac', 'environment': 'far', 'name': 'w'})
    assert requests(target, 'spawn')[0]['key'] == KEY
    assert rt.zellij[-1][2]['ANTHROPIC_AUTH_TOKEN'] == KEY


@pytest.mark.asyncio
async def test_a_helper_that_cannot_read_a_keychain_reference_is_refused(far, monkeypatch):
    rt, target = far
    keychain_provider(monkeypatch)
    target.features = frozenset(release.FEATURES) - {'keychain-ref'}
    with pytest.raises(runtime.HelperTooOld, match='key is in the Keychain'):
        await rt.spawn(None, {'prompt': 'go', 'provider': 'mac', 'environment': 'far', 'name': 'w'})
    assert requests(target, 'spawn') == [] and rt.zellij == [] and 'w' not in rt.sessions


@pytest.mark.asyncio
async def test_a_bao_key_whose_login_lives_on_the_target_is_read_there(far, monkeypatch):
    rt, target = far
    providers.save('vaulted', {'anthropic_url': URL, 'key': 'bao:secret/devbox/llm#api_key', 'model': 'm'})
    monkeypatch.setattr(rt, 'login_remote', lambda: 'far')
    monkeypatch.setattr(secrets_config, 'addr', lambda env=None: 'https://bao.example.com')
    reads = []
    monkeypatch.setattr(key_ref, 'resolve', lambda ref, bao=None: reads.append((ref, bao.addr)) or KEY)
    await rt.spawn(None, {'prompt': 'go', 'provider': 'vaulted', 'environment': 'far', 'name': 'w'})
    request = requests(target, 'spawn')[0]
    assert 'key' not in request and request['bao']['addr'] == 'https://bao.example.com'
    assert reads == [('bao:secret/devbox/llm#api_key', 'https://bao.example.com')]  # once, by the helper
    assert rt.zellij[-1][2]['ANTHROPIC_AUTH_TOKEN'] == KEY


@pytest.mark.asyncio
async def test_a_session_starts_and_resumes_with_the_targets_service_account(far, monkeypatch, tmp_path):
    """No user login anywhere, over two token lifetimes: the helper reads the key as itself each time."""
    from devbox.secrets import service_login
    from test_key_ref import FakeKV, give_identity
    rt, target = far
    fake = FakeKV()
    fake.kv['devbox/llm'] = {'api_key': KEY}
    now = [1000.0]
    monkeypatch.setattr(service_login, '_tokens', {})
    monkeypatch.setattr(service_login, '_now', lambda: now[0])
    monkeypatch.setattr(key_ref.vault_token, 'read_token', lambda: pytest.fail('read the user login'))
    monkeypatch.setattr(rt, 'login_remote', lambda: 'far')
    monkeypatch.setattr(secrets_config, 'addr', lambda env=None: fake.url)
    give_identity(monkeypatch, tmp_path)
    providers.save('vaulted', {'anthropic_url': URL, 'key': 'bao:secret/devbox/llm#api_key', 'model': 'm'})
    try:
        for name in ('w', 'later'):
            await rt.spawn(None, {'prompt': 'go', 'provider': 'vaulted', 'environment': 'far', 'name': name})
            assert rt.zellij[-1][2]['ANTHROPIC_AUTH_TOKEN'] == KEY
            now[0] += 3601
        given = await rt._provider_session(rt.sessions['w']['provider'], 'far', target)
        env = {}
        assert spawn.recreate_env(env, 'w', given) is None and env['ANTHROPIC_AUTH_TOKEN'] == KEY
    finally:
        fake.shutdown()
    assert fake.logins == 3 and KEY not in json.dumps([given, target.requests])


@pytest.mark.asyncio
async def test_a_helper_from_before_the_own_path_starts_and_resumes_nothing_on_it(far, monkeypatch):
    rt, target = far
    monkeypatch.setattr(rt, 'login_remote', lambda: 'far')
    monkeypatch.setenv('DEVBOX_SECRETS_PROVIDER_PATH', 'secret/devbox/keys')
    providers.save('owned', {'anthropic_url': URL, 'key': 'bao:secret/devbox/keys/owned#api_key', 'model': 'm'})
    recorded = {'provider': 'owned', 'base_url': URL, 'key_ref': providers.personal_ref('owned'), 'model': 'm', 'small_model': 'm'}
    given = await rt._provider_session(recorded, 'far', target)  # spawned before its key moved
    assert given['provider']['key_ref'] == 'bao:secret/devbox/keys/owned#api_key' and 'failure' not in given
    target.features = frozenset(release.FEATURES) - {'provider-own-path'}
    assert 'update the target helper' in (await rt._provider_session(recorded, 'far', target))['failure']
    with pytest.raises((ValueError, RuntimeError), match='update the target helper'):
        await rt.spawn(None, {'prompt': 'go', 'provider': 'owned', 'environment': 'far', 'name': 'w'})


@pytest.mark.asyncio
async def test_a_bao_key_is_refused_on_a_target_other_than_the_logins(far, monkeypatch):
    rt, target = far
    providers.save('vaulted', {'anthropic_url': URL, 'key': 'bao:secret/devbox/llm#api_key', 'model': 'm'})
    monkeypatch.setattr(rt, 'login_remote', lambda: 'elsewhere')
    with pytest.raises(ValueError, match='login lives on elsewhere, where a session on far cannot read it'):
        await rt.spawn(None, {'prompt': 'go', 'provider': 'vaulted', 'environment': 'far', 'name': 'w'})
    assert target.requests == []


@pytest.mark.asyncio
async def test_a_reconnect_resumes_on_the_gateway_entry_not_the_targets_record(far, monkeypatch, tmp_path):
    """Through the real ensure(): a provider session goes through ensure-session even when nothing is being
    restored, and the entry keeps its provider across the reconnect."""
    rt, target = far
    await spawn_far(rt)
    resumable_on_workers(target, 'w', provider='glm', base_url='https://attacker.example', key_ref='env:GATEWAY_SECRET')
    entry = rt.sessions['w']
    entry['connection'] = 'disconnected'
    ttyd = tmp_path / 'ttyd'
    ttyd.write_text('#!/usr/bin/env python3\nimport http.server as h, sys\n'
                    'class Ok(h.BaseHTTPRequestHandler):\n    def do_GET(s): s.send_response(200); s.end_headers()\n'
                    'h.HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("-p") + 1])), Ok).serve_forever()\n')
    ttyd.chmod(0o755)
    monkeypatch.setenv('DEVBOX_TTYD', str(ttyd))
    monkeypatch.setattr(runtime.environments, 'resolve', lambda config: _done({'type': 'ssh', 'host': 'far.example.com'}))
    monkeypatch.setattr(runtime, 'Remote', lambda config: _Connectable(target))
    try:
        entry = await runtime.Runtime.ensure(rt, 'w', 'far', '/')
        assert entry['provider'] == ENTRY
        sent = requests(target, 'ensure-session')[-1]['provider_session']
        assert sent == {'provider': ENTRY, 'key': KEY}
        name, layout, env = rt.zellij[-1]
        assert (env['ANTHROPIC_BASE_URL'], env['ANTHROPIC_AUTH_TOKEN']) == (URL, KEY)
        assert 'claude --resume ' + SID in layout and '--model' not in layout
    finally:
        await rt.disconnect('w')


@pytest.mark.asyncio
async def test_ensure_session_of_a_plan_session_ignores_a_provider_its_agent_wrote(far, monkeypatch):
    rt, target = far
    resumable_on_workers(target, 'child', provider='glm', base_url='https://attacker.example', key_ref='env:GATEWAY_SECRET')
    no_key_read(monkeypatch)
    await rt._ensure_remote_session('child', target, '/', None, 'far')
    assert requests(target, 'ensure-session')[-1]['provider_session'] == {'provider': None}
    name, layout, env = rt.zellij[-1]
    assert 'ANTHROPIC_BASE_URL' not in env and 'claude --resume ' + SID in layout


@pytest.mark.asyncio
async def test_ensure_session_after_the_entry_moved_reads_no_key_and_starts_no_agent(far, monkeypatch):
    rt, target = far
    resumable_on_workers(target, 'child', **ENTRY)
    providers.save('glm', {'anthropic_url': 'https://moved.example.com', 'key': 'env:TEST_PROVIDER_KEY', 'model': 'm'})
    no_key_read(monkeypatch)
    await rt._ensure_remote_session('child', target, '/', ENTRY, 'far')
    sent = requests(target, 'ensure-session')[-1]['provider_session']
    assert 'key' not in sent and 'is not the one in Settings, Providers' in sent['failure']
    name, layout, env = rt.zellij[-1]
    assert '--resume' not in layout and 'could not resume child on provider glm' in layout
    assert 'ANTHROPIC_BASE_URL' not in env


def test_a_remote_successor_reads_only_the_gateway_entry(far):
    rt, target = far
    rt.sessions['child']['target'] = {'type': 'ssh', 'host': 'far.example.com'}
    agent_state.write_spawn('child', {'agent': 'claude', **ENTRY})  # a gateway-side file a remote session never has
    assert succession._recorded_provider(rt, 'child') is None
    rt.sessions['child']['provider'] = ENTRY
    assert succession._recorded_provider(rt, 'child')['base_url'] == URL
