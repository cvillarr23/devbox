"""Pi launch, resume, bridge environment and remote helper capability checks."""
import contextlib
import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import agent_state, pi_install  # noqa: E402
from devbox.runtime import runtime, spawn  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    (tmp_path / 'home').mkdir()
    monkeypatch.setenv('PI_CODING_AGENT_DIR', str(tmp_path / 'pi-agent'))
    (tmp_path / 'pi-agent').mkdir()
    return tmp_path


def test_pi_plan_accepts_its_thinking_model_and_rejects_claude_only_controls(isolated):
    planned = spawn.plan({'agent': 'pi', 'model': 'openrouter/anthropic/claude-sonnet-4', 'effort': 'off'})
    assert (planned['agent'], planned['model'], planned['effort'], planned['permission_mode']) == (
        'pi', 'openrouter/anthropic/claude-sonnet-4', 'off', '')
    assert spawn.plan({'agent': 'pi', 'effort': 'xhigh'})['effort'] == 'xhigh'
    with pytest.raises(ValueError, match='permission-mode'):
        spawn.plan({'agent': 'pi', 'permission_mode': 'auto'})
    with pytest.raises(ValueError, match='effort'):
        spawn.plan({'agent': 'pi', 'effort': 'turbo'})
    with pytest.raises(ValueError, match='invalid pi model'):
        spawn.plan({'agent': 'pi', 'model': 'bad model'})
    provider = {'provider': 'glm', 'base_url': 'https://x', 'key_ref': '', 'model': 'm', 'small_model': ''}
    with pytest.raises(ValueError, match='Pi uses its own configured providers'):
        spawn.plan({'agent': 'pi'}, provider=provider)


def test_pi_provider_kind_is_closed_and_uses_pi_config_for_custom_prefixes(isolated):
    assert spawn.provider_kind('claude', 'opus', None) == 'anthropic'
    assert spawn.provider_kind('codex', 'gpt', None) == 'openai'
    assert spawn.provider_kind('pi', 'openrouter/anthropic/claude', None) == 'openrouter'
    assert spawn.provider_kind('pi', 'anthropic/claude', None) == 'anthropic'
    assert spawn.provider_kind('pi', 'claude-bridge/opus', None) == 'claude_bridge'
    assert spawn.provider_kind('pi', '', None) == 'other'
    assert spawn.provider_kind('pi', 'mystery/model', None) == 'other'
    (isolated / 'pi-agent/models.json').write_text(json.dumps({'providers': {
        'router': {'name': 'Team OpenRouter', 'apiKey': 'SECRET'}}}))
    assert spawn.provider_kind('pi', 'router/model', None) == 'openrouter'
    assert spawn.provider_kind('pi', 'openai/gpt', None) == 'other'
    assert spawn.provider_kind('claude', 'x', {'base_url': 'https://openrouter.ai/api'}) == 'openrouter'
    assert spawn.provider_kind('claude', 'x', {'base_url': 'https://api.anthropic.com'}) == 'anthropic'
    assert spawn.provider_kind('claude', 'x', {'base_url': 'https://proxy.example'}) == 'claude_bridge'
    assert 'SECRET' not in json.dumps(planned_launch_kinds(isolated))


def planned_launch_kinds(path):
    return [spawn.provider_kind('pi', model, None) for model in ('router/model', 'unknown/model')]


def test_pi_agent_script_uses_the_managed_extension_and_no_claude_flags(isolated):
    extension = spawn.pi_extension_path()
    assert Path(extension).name == 'pi_extension.js' and Path(extension).is_file()
    session_id = str(uuid.uuid4())
    script = spawn.agent_script('pi', 'openrouter/anthropic/claude-sonnet-4', '', '/tmp/prompt.md',
                                level='high', session_id=session_id)
    assert script.startswith("pi --extension '%s' --session-id %s --model openrouter/anthropic/claude-sonnet-4 "
                             "--thinking high -- \"$(cat '/tmp/prompt.md')\"" % (extension, session_id))
    assert '--permission-mode' not in script and '--effort' not in script and '--model' in script
    no_session = spawn.agent_script('pi', '', '', '/tmp/prompt.md')
    assert '--session-id' not in no_session and "'--'" not in no_session
    injection = spawn.agent_script('pi', '', '', '/tmp/prompt.md', session_id='../bad')
    assert '--session-id' not in injection


def test_pi_thinking_levels_and_extension_env(isolated):
    assert spawn.effort_args('pi', 'off') == ['--thinking', 'off']
    assert spawn.effort_args('pi', 'high') == ['--thinking', 'high']
    assert spawn.effort_args('pi', 'unknown') == []
    assert spawn.effort_args('claude', 'high') == ['--effort', 'high']
    env = {}
    assert spawn.pi_bridge_env(env) is env
    command = json.loads(env['DEVBOX_PI_BRIDGE'])
    assert command == spawn.pi_bridge_command()
    assert command[0] == sys.executable and Path(command[1]).name == 'devbox-status'
    given = {'DEVBOX_PI_BRIDGE': '["keep"]'}
    assert spawn.pi_bridge_env(given)['DEVBOX_PI_BRIDGE'] == '["keep"]'


def test_pi_resume_script_accepts_pi_session_ids_and_rejects_unsafe_ones(isolated):
    extension = spawn.pi_extension_path()
    script = spawn.resume_script({'agent': 'pi', 'session_id': 'abc-123', 'model': 'openrouter/a/b',
                                  'effort': 'xhigh', 'permission_mode': 'plan'})
    command = script.split(' || echo ', 1)[0]
    assert command == "pi --extension '%s' --session abc-123 --model openrouter/a/b --thinking xhigh" % extension
    assert 'Could not resume' in script and 'pi --session' in script
    assert '--permission-mode' not in script and "'plan'" not in script
    assert spawn.resume_script({'agent': 'pi', 'session_id': '../escape'}) is None
    assert spawn.resume_script({'agent': 'pi', 'session_id': ''}) is None
    assert spawn.resume_script({'agent': 'pi', 'session_id': 'abc-123', 'model': 'bad model'}).count('--model') == 0
    claude = spawn.resume_script({'agent': 'claude', 'session_id': str(uuid.uuid4()), 'permission_mode': 'plan'})
    assert claude.startswith('claude --resume ') and '--permission-mode plan' in claude and '--extension' not in claude


def test_recreate_env_adds_the_bridge_only_for_pi_sessions(isolated):
    agent_state.write_spawn('pi-one', {'agent': 'pi', 'model': 'openrouter/x', 'effort': 'high'})
    env = {}
    assert spawn.recreate_env(env, 'pi-one') is None
    assert json.loads(env['DEVBOX_PI_BRIDGE']) == spawn.pi_bridge_command()
    agent_state.write_spawn('claude-one', {'agent': 'claude'})
    claude_env = {}
    assert spawn.recreate_env(claude_env, 'claude-one') is None
    assert 'DEVBOX_PI_BRIDGE' not in claude_env


def test_start_agent_refuses_when_pi_is_unusable_and_starts_with_the_managed_extension(isolated, monkeypatch):
    spec = spawn.plan({'agent': 'pi', 'model': 'openrouter/x', 'effort': 'high', 'prompt': 'go'})
    monkeypatch.setattr(pi_install, 'require', lambda env=None: (_ for _ in ()).throw(ValueError('old pi')))
    with pytest.raises(ValueError, match='old pi'):
        spawn.start_agent('pi-refused', str(isolated), spec, 'go')
    assert not (Path(store.session_dir('pi-refused')) / 'spawn.json').exists()

    monkeypatch.setattr(pi_install, 'require', lambda env=None: {'supported': True})
    captured = {}
    monkeypatch.setattr(spawn, '_create_detached',
                        lambda name, cwd, layout_file, env: captured.update(
                            name=name, layout=Path(layout_file).read_text(), env=env))
    spawn.start_agent('pi-one', str(isolated), spec, 'go')
    assert captured['name'] == 'pi-one'
    assert '--extension' in captured['layout'] and 'pi_extension.js' in captured['layout']
    assert '--thinking high' in captured['layout'] and '--permission-mode' not in captured['layout']
    session_id = json.loads(Path(store.session_dir('pi-one'), 'spawn.json').read_text())
    assert session_id['agent'] == 'pi' and session_id['model'] == 'openrouter/x'
    assert '--session-id' in captured['layout']
    assert json.loads(captured['env']['DEVBOX_PI_BRIDGE']) == spawn.pi_bridge_command()
    assert 'ANTHROPIC_AUTH_TOKEN' not in captured['env'] and 'OPENROUTER_API_KEY' not in captured['env']


def test_pi_bridge_versions_match_the_shipped_files():
    assert pi_install.EXTENSION_VERSION == 1
    assert pi_install.BRIDGE_VERSION == 1
    source = Path(spawn.pi_extension_path()).read_text()
    assert 'EXTENSION_VERSION = %d' % pi_install.EXTENSION_VERSION in source


def test_pi_helper_problem_names_missing_feature_and_version_mismatch():
    good = SimpleNamespace(features=frozenset({'pi'}), pi_extension=pi_install.EXTENSION_VERSION,
                           pi_bridge=pi_install.BRIDGE_VERSION)
    assert runtime.pi_helper_problem(good, 'box', 'start Pi') == ''
    old = SimpleNamespace(features=frozenset(), pi_extension=None, pi_bridge=None)
    assert 'cannot start Pi' in runtime.pi_helper_problem(old, 'box', 'start Pi')
    assert 'box' in runtime.pi_helper_problem(old, 'box', 'start Pi')
    mismatch = SimpleNamespace(features=frozenset({'pi'}), pi_extension=pi_install.EXTENSION_VERSION + 1,
                               pi_bridge=pi_install.BRIDGE_VERSION)
    assert 'older Pi bridge' in runtime.pi_helper_problem(mismatch, 'box', 'list Pi models')
    missing = SimpleNamespace(features=frozenset({'pi'}))
    assert 'older Pi bridge' in runtime.pi_helper_problem(missing, 'box', 'start Pi')


@pytest.mark.asyncio
async def test_list_pi_models_local_reads_pi_without_a_helper(isolated, monkeypatch):
    rt = runtime.Runtime()
    rt.targets['local'] = {'type': 'local'}
    called = []

    def local_list(env=None):
        called.append('local')
        return {'models': [{'id': 'openrouter/x'}], 'billing': 'per_token', 'source': 'pi'}
    from devbox.agents import pi_models
    monkeypatch.setattr(pi_models, 'list_models', local_list)
    assert await rt.list_pi_models('local') == {
        'models': [{'id': 'openrouter/x'}], 'billing': 'per_token', 'source': 'pi'}
    assert called == ['local']


def fake_remote(features=('pi',), extension=pi_install.EXTENSION_VERSION, bridge=pi_install.BRIDGE_VERSION):
    remote = SimpleNamespace(features=frozenset(features), pi_extension=extension, pi_bridge=bridge, requests=[])

    async def call(request, timeout=15):
        remote.requests.append(request)
        return {'models': [], 'billing': 'per_token', 'source': 'pi'}
    remote.call = call
    return remote


@pytest.mark.asyncio
async def test_list_pi_models_remote_checks_helper_capabilities_and_calls_pi_models(isolated):
    rt = runtime.Runtime()
    rt.targets['far'] = {'type': 'ssh', 'host': 'far'}
    for remote, fragment in ((fake_remote(features=()), 'cannot list Pi models'),
                             (fake_remote(extension=2), 'older Pi bridge')):
        @contextlib.asynccontextmanager
        async def helper(environment, shared=True, remote=remote):
            yield remote
        rt._target_helper = helper
        with pytest.raises(runtime.HelperTooOld, match=fragment):
            await rt.list_pi_models('far')
        assert remote.requests == []

    good = fake_remote()
    @contextlib.asynccontextmanager
    async def helper(environment, shared=True):
        yield good
    rt._target_helper = helper
    answer = await rt.list_pi_models('far')
    assert answer['source'] == 'pi' and good.requests == [{'operation': 'pi-models'}]


@pytest.mark.asyncio
async def test_remote_pi_start_is_refused_for_an_old_helper(isolated):
    rt = runtime.Runtime()
    rt.sessions['pi-child'] = {'name': 'pi-child', 'target': {'type': 'ssh'}, 'cwd': '/repo', 'environment': 'far'}
    spec = spawn.plan({'agent': 'pi', 'environment': 'far'})
    old = fake_remote(features=())
    rt.remotes['pi-child'] = old
    with pytest.raises(runtime.HelperTooOld, match='far'):
        await rt._start_agent('pi-child', spec, 'go')
    assert old.requests == []

    good = fake_remote()
    rt.remotes['pi-child'] = good
    await rt._start_agent('pi-child', spec, 'go')
    assert good.requests[0]['operation'] == 'spawn' and good.requests[0]['spec']['agent'] == 'pi'

    claude_spec = spawn.plan({'agent': 'claude', 'environment': 'far'})
    rt.remotes['pi-child'] = old
    await rt._start_agent('pi-child', claude_spec, 'go')
    assert old.requests[0]['operation'] == 'spawn'
