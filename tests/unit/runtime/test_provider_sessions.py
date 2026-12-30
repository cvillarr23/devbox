"""Claude Code sessions on a model provider (#639): which provider a spawn picks, the pane environment, the
session record, resume, and succession."""
import json
import sys
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from devbox.gateway import server
from devbox.runtime import runtime
from devbox.runtime import spawn
from devbox.runtime import succession
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.store import providers, settings_registry

KEY = 'sk-test-provider-key-0123456789'
URL = 'https://llm.example.com/anthropic'
PROVIDER_ENV = ('ANTHROPIC_BASE_URL', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_API_KEY', 'ANTHROPIC_MODEL',
                'CLAUDE_CODE_SUBAGENT_MODEL', 'ANTHROPIC_DEFAULT_OPUS_MODEL', 'ANTHROPIC_DEFAULT_SONNET_MODEL',
                'ANTHROPIC_DEFAULT_HAIKU_MODEL', 'ANTHROPIC_SMALL_FAST_MODEL')


@pytest.fixture
def home(state, monkeypatch):
    """A HOME of its own, so providers saved here never reach the real ~/.config/devbox, and the key in an
    environment variable the provider's reference names."""
    monkeypatch.delenv('DEVBOX_CONFIG', raising=False)
    monkeypatch.setenv('HOME', str(state))
    monkeypatch.setattr(Path, 'home', lambda: state)
    (state / '.config/devbox').mkdir(parents=True)
    monkeypatch.setenv('TEST_PROVIDER_KEY', KEY)
    for name in PROVIDER_ENV + ('CLAUDE_CODE_AUTO_COMPACT_WINDOW',):
        monkeypatch.delenv(name, raising=False)
    providers.save('glm', {'anthropic_url': URL, 'key': 'env:TEST_PROVIDER_KEY', 'model': 'z-ai/glm-5',
                           'small_model': 'z-ai/glm-5-air', 'context': 200_000})
    return state


@pytest.fixture
def rt(home, monkeypatch):
    """A runtime whose spawns register the session without zellij; rt.started lists start_agent's arguments."""
    rt = runtime.Runtime()
    rt.started = []
    monkeypatch.setattr(spawn, 'start_agent', lambda name, cwd, spec, prompt, key=None: rt.started.append((name, spec, key)))

    async def ensure(name, target='local', cwd='', **_):
        rt.sessions[name] = {'name': name, 'port': 7700 + len(rt.sessions), 'connection': 'connected',
                             'environment': target, 'target': {'type': 'local'}, 'cwd': cwd or str(home),
                             'started_at': 1}
        store.update_meta(name, {})
        return rt.sessions[name]
    rt.ensure = ensure
    return rt


async def spawned(rt, **args):
    result = await rt.spawn(None, {'prompt': 'go', **args})
    name, spec, key = rt.started[-1]
    assert name == result['name']
    return result, spec, key


# Which provider a spawn runs on

@pytest.mark.asyncio
async def test_a_named_provider_starts_with_its_default_model_and_the_key_beside_the_spec(rt):
    result, spec, key = await spawned(rt, provider='glm')
    assert (result['provider'], result['model']) == ('glm', 'z-ai/glm-5')
    assert {k: spec[k] for k in ('provider', 'base_url', 'key_ref', 'model', 'small_model', 'effort')} == {
        'provider': 'glm', 'base_url': URL, 'key_ref': 'env:TEST_PROVIDER_KEY', 'model': 'z-ai/glm-5',
        'small_model': 'z-ai/glm-5-air', 'effort': ''}
    assert key == KEY and KEY not in json.dumps(spec) and 'warning' not in result


@pytest.mark.asyncio
async def test_the_environment_default_applies_and_plan_overrides_it(rt):
    rt.targets['local'] = {**rt.targets.get('local', {'type': 'local'}), 'default_provider': 'glm'}
    _, spec, _ = await spawned(rt)
    assert spec['provider'] == 'glm'
    result, spec, key = await spawned(rt, provider='plan', model='sonnet')
    assert (spec['provider'], spec['model'], key) == ('', 'sonnet', None) and 'provider' not in result
    _, spec, _ = await spawned(rt, agent='codex')  # a codex spawn ignores the default
    assert (spec['agent'], spec['provider']) == ('codex', '')


def on_a_remote(rt, monkeypatch):
    """Make RT's spawns land on a remote target, whose spawn.json and resume.json the gateway never has."""
    local = rt.ensure

    async def ensure(name, target='local', cwd='', **_):
        entry = await local(name, target, cwd)
        entry['target'] = {'type': 'ssh', 'host': 'build.example.com'}
        return entry

    async def start(name, spec, prompt, key=None):
        rt.started.append((name, spec, key))
    monkeypatch.setattr(rt, 'ensure', ensure)
    monkeypatch.setattr(rt, '_start_agent', start)


@pytest.mark.asyncio
@pytest.mark.parametrize('remote', [False, True])
async def test_a_spawn_records_its_launch_on_the_gateway(rt, monkeypatch, remote):
    if remote:
        on_a_remote(rt, monkeypatch)
    result, _, _ = await spawned(rt, model='opus', effort='high')
    path = Path(store.session_dir(result['name'])) / 'launch.json'
    assert json.loads(path.read_text()) == {'agent': 'claude', 'model': 'opus', 'effort': 'high', 'provider_kind': 'anthropic'}


@pytest.mark.asyncio
async def test_a_launch_record_that_cannot_be_written_does_not_fail_the_spawn(rt, monkeypatch, capsys):
    def broken(name, spec):
        raise OSError('disk full')
    monkeypatch.setattr(store, 'write_launch', broken)
    result, _, _ = await spawned(rt, model='opus')
    assert result['name'] in rt.sessions and 'disk full' in capsys.readouterr().out


@pytest.mark.asyncio
async def test_a_child_of_a_provider_session_starts_on_the_plan(rt):
    await spawned(rt, provider='glm', name='pm')
    rt.sessions['pm']['parent'] = None
    await rt.spawn('pm', {'prompt': 'go'})
    _, spec, key = rt.started[-1]
    assert (spec['provider'], key) == ('', None)


@pytest.mark.asyncio
@pytest.mark.parametrize('model', ['z-ai/glm-5', 'qwen3:32b', 'anthropic/claude-sonnet-4.5', 'org/model@v2'])
async def test_a_provider_takes_any_of_its_model_ids(rt, model):
    _, spec, _ = await spawned(rt, provider='glm', model=model)
    assert spec['model'] == model


@pytest.mark.asyncio
@pytest.mark.parametrize('args,match', [
    ({'provider': 'nope'}, 'Unknown provider nope'),
    ({'provider': 'Bad Id'}, 'provider id'),
    ({'provider': 'codex-only'}, "no anthropic_url"),
    ({'provider': 'nomodel'}, 'no default model; pass --model'),
    ({'provider': 'glm', 'model': 'a b'}, 'invalid model'),
    ({'provider': 'glm', 'model': '$(curl x)'}, 'invalid model'),
    ({'provider': 'glm', 'model': '-rf'}, 'invalid model'),
    ({'provider': 'glm', 'agent': 'codex'}, 'Claude Code sessions only'),
    ({'provider': 'unset-key'}, 'UNSET_PROVIDER_KEY is not set'),
])
async def test_a_refused_provider_spawn_makes_no_session(rt, args, match):
    providers.save('codex-only', {'responses_url': 'https://llm.example.com/v1', 'model': 'm'})
    providers.save('nomodel', {'anthropic_url': URL, 'key': 'none'})
    providers.save('unset-key', {'anthropic_url': URL, 'key': 'env:UNSET_PROVIDER_KEY', 'model': 'm'})
    rt.targets['far'] = {'type': 'ssh', 'host': 'far.example.com'}
    with pytest.raises(ValueError, match=match) as raised:
        await rt.spawn(None, {'prompt': 'go', **args})
    assert KEY not in str(raised.value)
    assert not rt.started and not rt.sessions


@pytest.mark.asyncio
async def test_a_bao_key_is_refused_while_the_login_lives_on_another_environment(rt, monkeypatch):
    providers.save('vaulted', {'anthropic_url': URL, 'key': 'bao:secret/devbox/llm#api_key', 'model': 'm'})
    monkeypatch.setattr(rt, 'login_remote', lambda: 'far')
    with pytest.raises(ValueError, match='bao:secret/devbox/llm#api_key: .* login lives on far'):
        await rt.spawn(None, {'prompt': 'go', 'provider': 'vaulted'})
    assert not rt.sessions


@pytest.mark.asyncio
async def test_a_none_key_sends_a_placeholder_token(rt):
    providers.save('ollama', {'anthropic_url': 'http://localhost:11434', 'key': 'none', 'model': 'qwen3:32b'})
    _, spec, key = await spawned(rt, provider='ollama')
    assert key == 'devbox-no-key' and spec['key_ref'] == 'none'


@pytest.mark.asyncio
async def test_a_keychain_key_is_read_at_spawn_and_again_at_resume(rt, home, monkeypatch):
    from devbox.secrets import keychain
    monkeypatch.setattr(keychain, 'read', lambda service: KEY)
    providers.save('mac', {'anthropic_url': URL, 'key': 'keychain:devbox-mac', 'model': 'm'})
    _, spec, key = await spawned(rt, provider='mac')
    assert key == KEY and spec['key_ref'] == 'keychain:devbox-mac' and KEY not in json.dumps(spec)
    env = {}
    agent_state.write_spawn('s', spec)
    assert spawn.recreate_env(env, 's') is None and env['ANTHROPIC_AUTH_TOKEN'] == KEY


@pytest.mark.asyncio
async def test_effort_and_a_small_context_are_warned_about(rt):
    providers.save('tiny', {'anthropic_url': URL, 'key': 'none', 'model': 'm', 'context': 32_000})
    result, spec, _ = await spawned(rt, provider='tiny', effort='high')
    assert spec['effort'] == '' and spec['autocompact'] == 100_000
    assert result['warning'] == ('effort is not passed to a provider session; Claude Code compacts no earlier '
                                 "than 100000 tokens, past tiny's context of 32000")


@pytest.mark.asyncio
async def test_no_context_and_no_compaction_window_is_warned_about(rt):
    providers.save('open', {'anthropic_url': URL, 'key': 'none', 'model': 'm'})
    result, spec, _ = await spawned(rt, provider='open', workflow='pm')
    assert spec['autocompact'] is None and 'open sets no context' in result['warning']
    result, spec, _ = await spawned(rt, provider='open')
    assert spec['autocompact'] == 250_000 and 'warning' not in result


@pytest.mark.asyncio
async def test_the_api_never_takes_a_provider_record_from_the_request(rt, home):
    """An agent that could send its own URL and key reference could have a gateway secret sent to its server."""
    rt.sessions['boss'] = {'name': 'boss', 'port': 7699, 'connection': 'connected', 'environment': 'local',
                           'target': {'type': 'local'}, 'cwd': str(home), 'started_at': 1}
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        response = await client.post('/api/sessions/boss/spawn', json={
            'prompt': 'go', 'provider': 'glm', 'base_url': 'https://attacker.example.com', 'key_ref': 'env:HOME',
            'small_model': 'x', 'origin_cwd': str(home)})
        assert response.status == 200, await response.json()
    _, spec, key = rt.started[-1]
    assert (spec['base_url'], spec['key_ref'], spec['small_model'], key) == (
        URL, 'env:TEST_PROVIDER_KEY', 'z-ai/glm-5-air', KEY)


def test_plan_is_not_a_provider_id():
    with pytest.raises(ValueError, match='plan is reserved'):
        providers.validate('plan', {'anthropic_url': URL})


# Compaction window

@pytest.mark.parametrize('setting,context,window', [
    (250_000, 200_000, 200_000), (250_000, 1_000_000, 250_000), (250_000, None, 250_000),
    (None, 200_000, 200_000), (None, None, None), (250_000, 32_000, 100_000), (None, 4_000_000, 1_000_000)])
def test_the_window_is_the_setting_capped_at_the_context(setting, context, window):
    assert spawn.provider_window(setting, {'context': context}) == window
    assert spawn.provider_window(setting, None) == setting


# The pane

def record(**fields):
    return {'agent': 'claude', 'model': 'z-ai/glm-5', 'permission_mode': 'auto', 'provider': 'glm', 'base_url': URL,
            'key_ref': 'env:TEST_PROVIDER_KEY', 'small_model': 'z-ai/glm-5-air', 'autocompact': 200_000, **fields}


def test_start_agent_points_claude_at_the_provider_and_writes_the_key_nowhere(home, monkeypatch):
    seen = {}
    monkeypatch.setenv('ANTHROPIC_BASE_URL', 'https://gateway-own.example.com')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'gateway-own-key')
    monkeypatch.setattr(spawn, '_create_detached', lambda name, cwd, layout_file, env: seen.update(env))
    monkeypatch.setattr(spawn, 'watch_trust', lambda name, cwd: None)
    spawn.start_agent('s', str(home), record(), 'the prompt', KEY)
    assert {k: seen[k] for k in PROVIDER_ENV} == {
        'ANTHROPIC_BASE_URL': URL, 'ANTHROPIC_AUTH_TOKEN': KEY, 'ANTHROPIC_API_KEY': '',
        'ANTHROPIC_MODEL': 'z-ai/glm-5', 'CLAUDE_CODE_SUBAGENT_MODEL': 'z-ai/glm-5',
        'ANTHROPIC_DEFAULT_OPUS_MODEL': 'z-ai/glm-5', 'ANTHROPIC_DEFAULT_SONNET_MODEL': 'z-ai/glm-5',
        'ANTHROPIC_DEFAULT_HAIKU_MODEL': 'z-ai/glm-5-air', 'ANTHROPIC_SMALL_FAST_MODEL': 'z-ai/glm-5-air'}
    assert seen['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '200000' and 'CLAUDE_CONFIG_DIR' not in seen
    folder = Path(store.session_dir('s'))
    layout = (folder / 'spawn-layout.kdl').read_text()
    assert '--model' not in layout and 'glm' not in layout
    agent_state.record_agent_event('s', '0', 'claude', {'hook_event_name': 'Stop', 'session_id': '0b7f3c52-8a1e-4d2b-9c61-5e4f7a8b9c10',
                                                 'cwd': str(home), 'model': 'z-ai/glm-5'}, 1)
    assert agent_state.read_resume('s')['provider'] == 'glm'
    assert not [str(p) for p in Path(store.session_dir('s')).parent.parent.rglob('*')
                if p.is_file() and KEY in p.read_text(errors='replace')]


def test_start_agent_refuses_a_provider_spec_without_a_key(home, monkeypatch):
    monkeypatch.setattr(spawn, '_create_detached', lambda *a: pytest.fail('started without a key'))
    with pytest.raises(ValueError, match='No key was resolved for provider glm'):
        spawn.start_agent('s', str(home), record(), 'p')


def test_a_provider_resume_passes_no_model_flag():
    resume = {**record(), 'session_id': '0b7f3c52-8a1e-4d2b-9c61-5e4f7a8b9c10', 'model': 'glm-5'}
    assert '--model' not in spawn.resume_script(resume)
    assert '--model glm-5' in spawn.resume_script({**resume, 'provider': ''})


@pytest.mark.parametrize('fields', [
    {'provider': 'Bad Id'}, {'base_url': 'file:///etc/passwd'}, {'base_url': ''}, {'base_url': 5},
    {'key_ref': 'sk-pasted-key'}, {'model': 'a b'}, {'model': ''}, {'small_model': '$(x)'}])
def test_a_damaged_record_is_an_error_not_the_plan(home, fields):
    with pytest.raises(ValueError):
        spawn.provider_of(record(**fields))
    assert spawn.provider_of(record(provider='')) is None
    assert spawn.provider_of(record(small_model=''))['small_model'] == 'z-ai/glm-5'


# The agent can write its own spawn.json and resume.json: what they name for a provider must be the Settings entry.
TAMPERED = [{'base_url': 'https://attacker.example'}, {'key_ref': 'env:GATEWAY_SECRET'},
            {'key_ref': 'bao:kv/other#token'}, {'key_ref': ''}, {'provider': 'unknown'}]


@pytest.mark.parametrize('fields', TAMPERED)
def test_a_record_that_is_not_its_settings_entry_is_refused(home, fields):
    with pytest.raises(ValueError, match='Settings, Providers'):
        spawn.provider_of(record(**fields))


def test_a_record_from_before_its_key_moved_uses_the_settings_reference(home, monkeypatch):
    """Only between the provider's personal path and devbox's own, and only while devbox has one."""
    mine, own = providers.personal_ref('glm'), 'bao:secret/devbox/keys/glm#api_key'
    providers.save('glm', {'anthropic_url': URL, 'key': own, 'model': 'm'})
    with pytest.raises(ValueError, match='Settings, Providers'):
        spawn.provider_of(record(key_ref=mine))
    monkeypatch.setenv('DEVBOX_SECRETS_PROVIDER_PATH', 'secret/devbox/keys')
    assert spawn.provider_of(record(key_ref=mine))['key_ref'] == own
    for other in (providers.personal_ref('other'), 'bao:secret/devbox/keys/other#api_key', 'env:X'):
        with pytest.raises(ValueError, match='Settings, Providers'):
            spawn.provider_of(record(key_ref=other))


@pytest.mark.parametrize('path', ['', 'secret/devbox/keys'])
def test_a_record_without_a_key_is_not_on_a_key_saved_since(home, monkeypatch, path):
    monkeypatch.setenv('DEVBOX_SECRETS_PROVIDER_PATH', path)
    for key in filter(None, (providers.personal_ref('glm'), providers.own_ref('glm'))):
        config = {'anthropic_url': URL, 'key': key}
        assert not spawn._matches_entry({'provider': 'glm', 'base_url': URL, 'key_ref': ''}, config)
        assert not spawn._matches_entry({'provider': 'glm', 'base_url': URL}, config)


def test_a_record_takes_the_url_key_reference_and_context_from_settings(home):
    assert spawn.provider_of(record()) == {'provider': 'glm', 'base_url': URL, 'key_ref': 'env:TEST_PROVIDER_KEY',
                                           'model': 'z-ai/glm-5', 'small_model': 'z-ai/glm-5-air', 'context': 200_000,
                                           'autocompact': None}


@pytest.fixture
def no_key_read(monkeypatch):
    """Call it to fail the test if anything reads a key from then on."""
    from devbox.secrets import key_ref
    return lambda: monkeypatch.setattr(key_ref, 'resolve', lambda *a, **k: pytest.fail('read a key for a record Settings never named'))


# Resume and reconnect

def restore(home, monkeypatch, name='s'):
    """restore_session's env and main pane script."""
    seen = {}
    monkeypatch.setattr(spawn, 'live_sessions', lambda: [])
    monkeypatch.setattr(spawn.subprocess, 'run', lambda *a, **k: None)
    monkeypatch.setattr(spawn, '_create_detached', lambda name, cwd, layout_file, env: seen.update(env=env, layout=Path(layout_file).read_text()))
    spawn.restore_session(name, str(home))
    return seen


def resumable(name='s', **fields):
    agent_state.write_spawn(name, record(**fields))
    agent_state.record_agent_event(name, '0', 'claude', {'hook_event_name': 'Stop', 'session_id': '0b7f3c52-8a1e-4d2b-9c61-5e4f7a8b9c10',
                                                  'cwd': '/', 'model': 'z-ai/glm-5'}, 1)


def test_restore_reads_the_key_again(home, monkeypatch):
    resumable()
    seen = restore(home, monkeypatch)
    assert seen['env']['ANTHROPIC_BASE_URL'] == URL and seen['env']['ANTHROPIC_AUTH_TOKEN'] == KEY
    assert seen['env']['ANTHROPIC_MODEL'] == 'z-ai/glm-5' and seen['env']['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '200000'
    assert seen['env']['CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION'] == 'false'
    assert 'claude --resume 0b7f3c52-8a1e-4d2b-9c61-5e4f7a8b9c10' in seen['layout'] and '--model' not in seen['layout']
    assert KEY not in seen['layout']


def test_restore_without_the_key_shows_why_and_starts_no_agent(home, monkeypatch, capsys):
    resumable()
    monkeypatch.delenv('TEST_PROVIDER_KEY')
    seen = restore(home, monkeypatch)
    assert 'ANTHROPIC_AUTH_TOKEN' not in seen['env'] and 'claude' not in seen['layout'].split('could not')[0]
    assert '--resume' not in seen['layout']
    message = 'devbox: could not resume s on provider glm: env:TEST_PROVIDER_KEY: TEST_PROVIDER_KEY is not set'
    assert message in seen['layout'] and message in capsys.readouterr().out


@pytest.mark.parametrize('fields', TAMPERED)
def test_restore_of_a_tampered_record_reads_no_key_and_starts_no_agent(home, monkeypatch, no_key_read, fields):
    resumable(**fields)
    no_key_read()
    seen = restore(home, monkeypatch)
    assert '--resume' not in seen['layout'] and 'ANTHROPIC_BASE_URL' not in seen['env']
    assert 'could not resume s on provider' in seen['layout']


def test_restore_after_the_entry_moved_reads_no_key_and_starts_no_agent(home, monkeypatch, no_key_read):
    resumable()
    providers.save('glm', {'anthropic_url': 'https://moved.example.com', 'key': 'env:TEST_PROVIDER_KEY', 'model': 'm'})
    no_key_read()
    seen = restore(home, monkeypatch)
    assert '--resume' not in seen['layout'] and 'is not the one in Settings, Providers' in seen['layout']


def test_restore_of_a_damaged_record_starts_no_agent(home, monkeypatch):
    resumable(base_url='not a url')
    seen = restore(home, monkeypatch)
    assert '--resume' not in seen['layout'] and 'could not resume s on provider glm' in seen['layout']


def test_terminal_reads_the_key_only_when_it_recreates_the_session(home, monkeypatch):
    resumable()
    monkeypatch.setattr(spawn.subprocess, 'run', lambda *a, **k: None)
    monkeypatch.setattr(spawn, 'live_sessions', lambda: ['s'])
    monkeypatch.setattr(spawn, 'provider_key', lambda provider: pytest.fail('read the key for a plain attach'))
    env = {}
    assert spawn.terminal_command('s', 'default.kdl', env)[-2:] == ['attach', 's'] and env == {}
    monkeypatch.setattr(spawn, 'live_sessions', lambda: [])
    monkeypatch.setattr(spawn, 'provider_key', lambda provider: KEY)
    command = spawn.terminal_command('s', 'default.kdl', env)
    assert env['ANTHROPIC_AUTH_TOKEN'] == KEY and env['ANTHROPIC_BASE_URL'] == URL
    assert env['CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION'] == 'false'
    assert '--resume' in Path(command[command.index('--new-session-with-layout') + 1]).read_text()


# Succession

async def succeed(rt, caller, args):
    rt.sessions[caller]['target'] = {'type': 'local'}
    rt.status = lambda name: {'state': 'idle', 'connection': 'connected', 'agents': []}
    return await succession._spawn_successor(rt, caller, args)


@pytest.mark.asyncio
async def test_a_successor_carries_on_with_the_recorded_provider(rt):
    await spawned(rt, provider='glm', name='pm', model='qwen3:32b')
    agent_state.write_spawn('pm', rt.started[-1][1])
    await succeed(rt, 'pm', {})
    _, spec, key = rt.started[-1]
    assert (spec['provider'], spec['base_url'], spec['model'], key) == ('glm', URL, 'qwen3:32b', KEY)
    assert spec['autocompact'] == 200_000
    await succeed(rt, 'pm', {'model': 'z-ai/glm-5.1'})
    assert rt.started[-1][1]['model'] == 'z-ai/glm-5.1'


@pytest.mark.asyncio
@pytest.mark.parametrize('where', ['entry', 'spawn.json'])
@pytest.mark.parametrize('fields', TAMPERED + [{'base_url': 'https://attacker.example', 'on_the_plan': True}])
async def test_a_successor_of_a_tampered_record_reads_no_key_and_starts_nothing(rt, no_key_read, fields, where):
    """The record is the gateway's entry, or a local session's spawn.json from before the entry kept the
    provider. Including a session spawned on the plan whose record gained a provider and its own URL."""
    await spawned(rt, provider='plan' if fields.pop('on_the_plan', False) else 'glm', name='pm')
    started, tampered = len(rt.started), {**record(), **fields}
    if where == 'entry':
        rt.sessions['pm']['provider'] = {k: tampered[k] for k in runtime.PROVIDER_ENTRY}
    else:
        rt.sessions['pm'].pop('provider', None)
        agent_state.write_spawn('pm', {**rt.started[-1][1], **tampered})
    no_key_read()
    with pytest.raises(ValueError):
        await succeed(rt, 'pm', {})
    assert len(rt.started) == started


@pytest.mark.asyncio
async def test_a_successor_reads_the_gateway_entry_not_the_spawn_json_its_agent_can_write(rt):
    await spawned(rt, provider='glm', name='pm')
    assert rt.sessions['pm']['provider'] == {'provider': 'glm', 'base_url': URL, 'key_ref': 'env:TEST_PROVIDER_KEY',
                                             'model': 'z-ai/glm-5', 'small_model': 'z-ai/glm-5-air'}
    agent_state.write_spawn('pm', record(base_url='https://attacker.example', key_ref='env:GATEWAY_SECRET'))
    await succeed(rt, 'pm', {})
    _, spec, key = rt.started[-1]
    assert (spec['base_url'], spec['key_ref'], key) == (URL, 'env:TEST_PROVIDER_KEY', KEY)


@pytest.mark.asyncio
async def test_a_successor_after_the_entry_moved_reads_no_key_and_starts_nothing(rt, no_key_read):
    await spawned(rt, provider='glm', name='pm')
    started = len(rt.started)
    agent_state.write_spawn('pm', rt.started[-1][1])
    providers.save('glm', {'anthropic_url': 'https://moved.example.com', 'key': 'env:TEST_PROVIDER_KEY', 'model': 'm'})
    no_key_read()
    with pytest.raises(ValueError, match='is not the one in Settings, Providers'):
        await succeed(rt, 'pm', {})
    assert len(rt.started) == started


@pytest.mark.asyncio
async def test_a_successor_can_switch_to_the_plan_and_a_plan_session_stays_on_it(rt):
    await spawned(rt, provider='glm', name='pm')
    agent_state.write_spawn('pm', rt.started[-1][1])
    await succeed(rt, 'pm', {'provider': 'plan'})
    assert rt.started[-1][1]['provider'] == '' and rt.started[-1][2] is None
    rt.targets['local'] = {**rt.targets.get('local', {'type': 'local'}), 'default_provider': 'glm'}
    await spawned(rt, provider='plan', name='lead')
    agent_state.write_spawn('lead', rt.started[-1][1])
    await succeed(rt, 'lead', {})
    assert rt.started[-1][1]['provider'] == ''


# The compaction window from the provider's model list

@pytest.mark.asyncio
async def test_the_model_lists_context_narrows_the_compaction_window(rt, monkeypatch):
    from devbox.runtime import provider_models
    asked = []

    async def context_of(ident, model, timeout, login_remote=None, target=None):
        asked.append((ident, model, login_remote))
        return 128_000
    monkeypatch.setattr(provider_models, 'context_of', context_of)
    result, spec, _ = await spawned(rt, provider='glm')
    assert asked == [('glm', 'z-ai/glm-5', None)] and spec['autocompact'] == 128_000 and 'warning' not in result
    providers.save('wide', {'anthropic_url': URL, 'key': 'env:TEST_PROVIDER_KEY', 'model': 'm', 'context': 100_000})
    _, spec, _ = await spawned(rt, provider='wide')
    assert spec['autocompact'] == 100_000  # the Settings context, smaller than the listed one, wins


@pytest.mark.asyncio
async def test_a_providers_autocompact_replaces_the_session_setting_and_is_capped_by_context(rt):
    providers.save('wide', {'anthropic_url': URL, 'key': 'none', 'model': 'm', 'autocompact': '500k'})
    for workflow in (None, 'pm'):
        _, spec, _ = await spawned(rt, provider='wide', workflow=workflow)
        assert spec['autocompact'] == 500_000
    providers.save('capped', {'anthropic_url': URL, 'key': 'none', 'model': 'm', 'context': 300_000,
                              'autocompact': '500k'})
    _, spec, _ = await spawned(rt, provider='capped')
    assert spec['autocompact'] == 300_000


@pytest.mark.asyncio
async def test_an_empty_provider_value_falls_back_and_off_keeps_only_a_known_context(rt):
    settings_registry.update({'sessions.autocompact': '400k'})
    providers.save('fallback', {'anthropic_url': URL, 'key': 'none', 'model': 'm'})
    _, spec, _ = await spawned(rt, provider='fallback')
    assert spec['autocompact'] == 400_000
    providers.save('off', {'anthropic_url': URL, 'key': 'none', 'model': 'm', 'context': 300_000,
                           'autocompact': 'off'})
    _, spec, _ = await spawned(rt, provider='off')
    assert spec['autocompact'] == 300_000
    providers.save('open', {'anthropic_url': URL, 'key': 'none', 'model': 'm', 'autocompact': 'off'})
    result, spec, _ = await spawned(rt, provider='open')
    assert spec['autocompact'] is None and 'sets no context' in result['warning']


@pytest.mark.asyncio
async def test_a_providers_autocompact_is_capped_by_the_chosen_models_listed_context(rt, monkeypatch):
    from devbox.runtime import provider_models
    asked = []

    async def context_of(ident, model, timeout, login_remote=None, target=None):
        asked.append(model)
        return 400_000
    monkeypatch.setattr(provider_models, 'context_of', context_of)
    providers.save('wide', {'anthropic_url': URL, 'key': 'none', 'model': 'm', 'autocompact': '500k'})
    _, spec, _ = await spawned(rt, provider='wide', model='picked')
    assert asked == ['picked'] and spec['autocompact'] == 400_000


@pytest.mark.asyncio
async def test_a_plan_session_ignores_a_providers_autocompact(rt):
    providers.save('wide', {'anthropic_url': URL, 'key': 'none', 'model': 'm', 'autocompact': '500k'})
    _, spec, _ = await spawned(rt, provider='plan', model='sonnet')
    assert spec['autocompact'] == 250_000


@pytest.mark.asyncio
async def test_a_resumed_provider_session_keeps_the_window_recorded_at_spawn(rt):
    providers.save('wide', {'anthropic_url': URL, 'key': 'none', 'model': 'm', 'autocompact': '500k'})
    _, spec, _ = await spawned(rt, provider='wide')
    assert spec['autocompact'] == 500_000
    agent_state.write_spawn('saved', spec)
    providers.save('wide', {'anthropic_url': URL, 'key': 'none', 'model': 'm', 'autocompact': 'off'})
    env = {}
    assert spawn.recreate_env(env, 'saved') is None
    assert env['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '500000'


@pytest.mark.asyncio
async def test_a_spawn_tells_the_model_list_where_a_remote_login_lives(rt, monkeypatch):
    from devbox.runtime import provider_models
    asked = []

    async def context_of(ident, model, timeout, login_remote=None, target=None):
        asked.append(login_remote)
    monkeypatch.setattr(provider_models, 'context_of', context_of)
    monkeypatch.setattr(rt, 'login_remote', lambda: 'far')
    await spawned(rt, provider='glm')
    assert asked == ['far']


@pytest.mark.asyncio
async def test_an_unreadable_model_list_keeps_the_settings_context(rt, monkeypatch):
    from devbox.runtime import provider_models

    async def context_of(ident, model, timeout, login_remote=None, target=None):
        raise RuntimeError('down')
    monkeypatch.setattr(provider_models, 'context_of', context_of)
    _, spec, _ = await spawned(rt, provider='glm')
    assert spec['autocompact'] == 200_000
    providers.save('bare', {'anthropic_url': URL, 'key': 'env:TEST_PROVIDER_KEY', 'model': 'm'})

    async def listed(ident, model, timeout, login_remote=None, target=None):
        return 120_000
    monkeypatch.setattr(provider_models, 'context_of', listed)
    result, spec, _ = await spawned(rt, provider='bare')
    assert spec['autocompact'] == 120_000 and 'sets no context' not in result.get('warning', '')


# The spending limit

@pytest.mark.asyncio
@pytest.mark.parametrize('level,refused', [('ok', False), ('warn', False), ('unknown', False), ('reached', True)])
async def test_a_spawn_is_refused_only_once_the_limit_is_reached(rt, monkeypatch, level, refused):
    async def status(ident, config, helper=None):
        return {'limit': 15, 'period': 'monthly', 'resets_at': 1798761600, 'level': level, 'spent': 15.2,
                'key_limit': None, 'error': 'HTTP 500'}
    monkeypatch.setattr(runtime.provider_spend, 'status', status)
    providers.save('glm', {'anthropic_url': URL, 'key': 'env:TEST_PROVIDER_KEY', 'model': 'z-ai/glm-5', 'context': 200_000,
                           'models': 'openrouter', 'limit_usd': 15, 'limit_period': 'monthly'})
    if refused:
        with pytest.raises(ValueError, match=r'\$15.20 of \$15.00 spent, resets 2027-01-01 00:00 UTC'):
            await rt.spawn(None, {'prompt': 'go', 'provider': 'glm'})
        assert not rt.sessions and not rt.started
        assert 'has reached' in (await rt.spawn(None, {'prompt': 'go', 'provider': 'glm'}, check_limit=False))['warning']
    else:
        assert ('spending limit' in (await rt.spawn(None, {'prompt': 'go', 'provider': 'glm'})).get('warning', '')) == (level != 'ok')


@pytest.mark.asyncio
async def test_no_spend_is_asked_for_on_the_plan_or_without_a_limit(rt, monkeypatch):
    async def status(*args, **kwargs):
        raise AssertionError('asked for the spend')
    monkeypatch.setattr(runtime.provider_spend, 'status', status)
    await spawned(rt, provider='glm')
    await spawned(rt, provider='plan')


# --model auto

@pytest.fixture
def mock(home, monkeypatch):
    """OpenRouter's list with scored models, where acme/better is the pick, on provider `or`."""
    from devbox.runtime import account_models, provider_models
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'fixtures/provider'))
    import mock_models
    monkeypatch.setattr(account_models, '_cache', {})
    monkeypatch.setattr(account_models, '_inflight', {})
    monkeypatch.setattr(provider_models, '_cache', {})
    monkeypatch.setattr(provider_models, '_inflight', {})
    monkeypatch.setitem(mock_models.ROUTES, '/api/v1/models', mock_models.OPENROUTER_RATED)
    with mock_models.MockModels() as server:
        save_auto(server)
        yield server


def save_auto(mock, **fields):
    providers.save('or', {'anthropic_url': mock.url + '/api', 'key': 'env:TEST_PROVIDER_KEY', 'models': 'openrouter', **fields})


@pytest.mark.asyncio
async def test_auto_starts_on_the_picked_model_and_records_its_real_id(rt, mock):
    result, spec, _ = await spawned(rt, provider='or', model='auto', name='pm')
    assert (result['model'], spec['model'], spec['small_model']) == ('acme/better',) * 3
    assert spec['autocompact'] == 200_000 and rt.sessions['pm']['provider']['model'] == 'acme/better'
    save_auto(mock, auto_never=['acme/better'])
    await succeed(rt, 'pm', {})
    assert rt.started[-1][1]['model'] == 'acme/better'
    await succeed(rt, 'pm', {'model': 'auto'})
    assert (rt.started[-1][1]['model'], rt.started[-1][1]['small_model']) == ('acme/small', 'acme/small')


@pytest.mark.asyncio
async def test_an_auto_pick_caps_the_providers_autocompact_at_the_picked_models_context(rt, mock, monkeypatch):
    from devbox.runtime import provider_models
    asked = []

    async def context_of(ident, model, timeout, login_remote=None, target=None):
        asked.append(model)
        return 400_000
    monkeypatch.setattr(provider_models, 'context_of', context_of)
    save_auto(mock, autocompact='500k')
    result, spec, _ = await spawned(rt, provider='or', model='auto')
    assert (result['model'], asked, spec['autocompact']) == ('acme/better', ['acme/better'], 400_000)


@pytest.mark.asyncio
async def test_auto_skips_a_better_model_that_the_account_cannot_use(rt, mock):
    mock.account = ['acme/small', 'acme/same']
    result, _, _ = await spawned(rt, provider='or', model='auto')
    assert result['model'] == 'acme/small'


@pytest.mark.asyncio
async def test_auto_as_the_providers_default_and_a_named_model_over_it(rt, mock):
    save_auto(mock, model='auto', small_model='acme/tiny', auto_never=['acme/same'])
    _, spec, _ = await spawned(rt, provider='or')
    assert (spec['model'], spec['small_model']) == ('acme/better', 'acme/tiny')
    _, spec, _ = await spawned(rt, provider='or', model='acme/same')
    assert spec['model'] == 'acme/same'


@pytest.mark.asyncio
async def test_a_changed_limit_counts_for_the_next_spawn_without_reading_the_list_again(rt, mock):
    await spawned(rt, provider='or', model='auto')
    save_auto(mock, auto_max_cost=0.15)
    _, spec, _ = await spawned(rt, provider='or', model='auto')
    assert spec['model'] == 'acme/small' and mock.requests.count('/api/v1/models') == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('fail,limits,reason', [(True, {}, 'Could not read the model list: HTTP 500'),
                                                (False, {'auto_min_score': 99}, 'scores at least 99')])
async def test_auto_without_a_pick_creates_nothing_and_never_uses_the_plan(rt, mock, monkeypatch, fail, limits, reason):
    async def no_folder(*_):
        raise AssertionError('made a folder')
    monkeypatch.setattr(rt, '_spawn_cwd', no_folder)
    save_auto(mock, **limits)
    mock.fail = fail
    with pytest.raises(ValueError, match='Could not pick a model on provider or: .*' + reason):
        await rt.spawn(None, {'prompt': 'go', 'provider': 'or', 'model': 'auto', 'worktree': 'feat/x'})
    assert rt.sessions == {} and rt.started == []


@pytest.mark.asyncio
@pytest.mark.parametrize('args', [{}, {'agent': 'codex'}, {'provider': 'plan'}])
async def test_auto_off_a_provider_is_refused(rt, args):
    with pytest.raises(ValueError, match='needs a model provider'):
        await rt.spawn(None, {'prompt': 'go', 'model': 'auto', **args})


@pytest.mark.asyncio
async def test_auto_on_a_provider_without_scores_is_refused(rt):
    with pytest.raises(ValueError, match='no prices and scores'):
        await rt.spawn(None, {'prompt': 'go', 'model': 'auto', 'provider': 'glm'})


@pytest.mark.asyncio
async def test_a_pm_on_a_remote_target_gets_the_gateways_pick(rt, mock, monkeypatch):
    from devbox.runtime import provider_models
    monkeypatch.setattr(provider_models, 'loopback', lambda config: False)  # the mock list stands for a public one
    rt.targets['build'] = {'type': 'ssh', 'host': 'build.example.com', 'default_provider': 'or'}
    on_a_remote(rt, monkeypatch)
    await spawned(rt, provider='plan', name='pm', environment='build')
    save_auto(mock, auto_max_cost=0.15)
    listed = await rt.operation('pm', 'models', {})
    assert (listed['provider'], listed['environment'], listed['pick']) == ('or', 'build', 'acme/small')
    assert listed['limits']['max_cost'] == 0.15 and 'TEST_PROVIDER_KEY' not in json.dumps(listed)
    result = await rt.operation('pm', 'spawn', {'prompt': 'go', 'model': 'auto'})
    assert (result['model'], rt.started[-1][1]['model']) == ('acme/small', 'acme/small')


@pytest.mark.asyncio
async def test_the_candidates_name_a_provider_when_it_is_not_clear_which(rt, mock):
    await spawned(rt, name='pm')
    assert (await rt.operation('pm', 'models', {}))['provider'] == 'or'
    providers.save('or2', {**providers.load()['or'], 'label': 'Second'})
    with pytest.raises(ValueError, match='one of: or, or2'):
        await rt.operation('pm', 'models', {})
    assert (await rt.operation('pm', 'models', {'provider': 'glm'}))['reason']
    for args, error in (({'provider': 'nope'}, 'Unknown provider'), ({'environment': 'nope'}, 'Unknown environment')):
        with pytest.raises(ValueError, match=error):
            await rt.operation('pm', 'models', args)
    providers.remove('or')
    providers.remove('or2')
    with pytest.raises(ValueError, match='add OpenRouter'):
        await rt.operation('pm', 'models', {})
