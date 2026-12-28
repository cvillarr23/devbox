"""scripts/provider_check.py: the scenario steps, the Codex flags and the report, against the mock provider.
A scripted fake stands in for the agent, so nothing here runs a real model."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('provider_check', REPO / 'scripts/provider_check.py')
provider_check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(provider_check)

sys.path.insert(0, str(REPO / 'tests/fixtures/provider'))
import mock_anthropic

from devbox.cli import cli
from devbox.messaging import messages
from devbox.store import providers

KEY = 'sk-check-key-0123456789'


@pytest.fixture
def home(state, monkeypatch):
    """A HOME of its own, so the provider saved here never reaches the real ~/.config/devbox."""
    monkeypatch.delenv('DEVBOX_CONFIG', raising=False)
    monkeypatch.setenv('HOME', str(state))
    monkeypatch.setattr(Path, 'home', lambda: state)
    (state / '.config/devbox').mkdir(parents=True)
    monkeypatch.setenv('CHECK_TEST_KEY', KEY)
    return state


def save_provider(url, **extra):
    providers.save('mock', {'anthropic_url': url, 'key': 'env:CHECK_TEST_KEY', 'model': 'mock-org/large-1', 'context': 131072,
                            **extra})


def options(scenario='comms', agent='claude'):
    return provider_check.parse(['--provider', 'mock', '--agent', agent, '--scenario', scenario])


def scripted_agent(monkeypatch, reads=True, replies=True, spawns=True, provider='check-provider'):
    """An agent that does what the prompt asks, through the stub socket, minus the steps switched off."""
    def run(command, env, cwd, timeout):
        monkeypatch.setenv('DEVBOX_SOCKET', env['DEVBOX_SOCKET'])
        monkeypatch.setenv('DEVBOX_STATE_DIR', env['DEVBOX_STATE_DIR'])
        if reads:
            messages.ack(provider_check.SESSION)
        if replies:
            cli.request('/api/sessions/%s/msg-send' % provider_check.SESSION,
                        {'to': 'parent', 'kind': 'update', 'body': 'the code word is ' + provider_check.CODE_WORD})
        if spawns:
            cli.request('/api/sessions/%s/spawn' % provider_check.SESSION,
                        {'name': 'check-child', 'provider': provider, 'model': provider_check.CHILD_MODEL})
        return [{'type': 'result', 'num_turns': 4, 'usage': {'input_tokens': 900, 'output_tokens': 60}}], 12.3, None
    monkeypatch.setattr(provider_check, 'run_agent', run)


def failed(result):
    return [s['step'] for s in result['steps'] if not s['ok']]


def test_comms_passes_against_the_mock(home, monkeypatch):
    scripted_agent(monkeypatch)
    with mock_anthropic.MockProvider() as mock:
        save_provider(mock.url)
        result = provider_check.check(options())
    assert result['ok'] and failed(result) == []
    assert (result['turns'], result['input'], result['output']) == (4, 900, 60)
    assert mock.requests[0]['auth'] == ['bearer']


@pytest.mark.parametrize('switch, step', [('reads', 'reads both messages'), ('replies', 'replies with the code word'),
                                          ('spawns', 'spawns a child on the named provider and model')])
def test_a_skipped_step_fails_only_that_step(home, monkeypatch, switch, step):
    scripted_agent(monkeypatch, **{switch: False})
    with mock_anthropic.MockProvider() as mock:
        save_provider(mock.url)
        result = provider_check.check(options())
    assert not result['ok'] and failed(result) == [step]


def test_a_spawn_on_the_wrong_provider_fails(home, monkeypatch):
    scripted_agent(monkeypatch, provider='plan')
    with mock_anthropic.MockProvider() as mock:
        save_provider(mock.url)
        assert failed(provider_check.check(options())) == ['spawns a child on the named provider and model']


def test_a_broken_provider_fails_the_first_step_and_runs_no_agent(home, monkeypatch):
    monkeypatch.setattr(provider_check, 'run_agent', lambda *a: pytest.fail('the agent ran'))
    with mock_anthropic.MockProvider(fail_status=500) as mock:
        save_provider(mock.url)
        result = provider_check.check(options())
    assert not result['ok'] and failed(result) == ['provider answers']


def test_the_real_state_is_never_used(home, monkeypatch):
    seen = {}

    def run(command, env, cwd, timeout):
        seen.update(env)
        return [], 0.1, None
    monkeypatch.setattr(provider_check, 'run_agent', run)
    monkeypatch.setenv('DEVBOX_SOCKET', '/tmp/real.sock')
    with mock_anthropic.MockProvider() as mock:
        save_provider(mock.url)
        provider_check.check(options())
    assert seen['DEVBOX_SOCKET'] != '/tmp/real.sock'
    for name in ('HOME', 'DEVBOX_STATE_DIR', 'DEVBOX_CONFIG', 'CLAUDE_CONFIG_DIR'):
        assert str(home) not in seen[name] or seen[name].startswith(str(Path(seen['HOME']).parent))
    assert seen['ANTHROPIC_AUTH_TOKEN'] == KEY and seen['ANTHROPIC_BASE_URL'].startswith('http://127.0.0.1')


def test_worker_scenario_checks_the_repo(tmp_path):
    repo = tmp_path / 'repo'
    provider_check.make_repo(repo)
    assert provider_check.worker_steps(repo)[0]['ok'] is False
    (repo / 'calc.py').write_text(provider_check.CALC_GOOD)
    steps = provider_check.worker_steps(repo)
    assert [s['ok'] for s in steps] == [True, True, False]
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=x', '-c', 'user.email=x@x', 'commit', '-qam', 'fix'], check=True)
    assert all(s['ok'] for s in provider_check.worker_steps(repo))


def test_codex_flags_build_the_model_providers_table():
    flags = provider_check.codex_flags('opencode', 'https://x.example/v1', 'MY_KEY', 'kimi-k2')
    assert flags[1::2] == ['model_provider="opencode"', 'model="kimi-k2"', 'model_providers.opencode.name="opencode"',
                           'model_providers.opencode.base_url="https://x.example/v1"',
                           'model_providers.opencode.env_key="MY_KEY"', 'model_providers.opencode.wire_api="responses"']
    assert set(flags[0::2]) == {'-c'}


def test_tally_reads_codex_turns_and_prices_come_from_flags():
    events = [{'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 2}}] * 3
    counts = provider_check.tally(events, 'codex')
    assert counts == {'turns': 3, 'input': 30, 'output': 6, 'cost': None}
    assert provider_check.dollars(counts, 'unknown-model') is None
    assert provider_check.dollars({'input': 2_000_000, 'output': 1_000_000}, 'x', price_in=1.0, price_out=4.0) == 6.0


def test_report_exit_status(monkeypatch, capsys):
    result = {'provider': 'p', 'model': 'm', 'agent': 'claude', 'scenario': 'comms', 'ok': False, 'turns': 1, 'input': 1,
              'output': 1, 'cost': None, 'seconds': 1.0,
              'steps': [{'step': 'a', 'ok': True, 'detail': ''}, {'step': 'b', 'ok': False, 'detail': 'why'}]}
    monkeypatch.setattr(provider_check, 'check', lambda options: result)
    assert provider_check.main(['--provider', 'p', '--agent', 'claude']) == 1
    out = capsys.readouterr().out
    assert 'FAIL  b  (why)' in out and 'RESULT: FAIL' in out
    assert provider_check.main(['--provider', 'p', '--agent', 'claude', '--json']) == 1
    assert json.loads(capsys.readouterr().out)['ok'] is False


def test_codex_uses_responses_url_and_probes_responses(home):
    save_provider('http://claude.invalid', responses_url='http://codex.invalid/v1')
    provider, key = provider_check.resolve_provider('mock', 'codex')
    assert provider['base_url'] == 'http://codex.invalid/v1'
    assert provider_check.resolve_provider('mock', 'claude')[0]['base_url'] == 'http://claude.invalid'
    assert provider_check.probe_request(provider, key, 'codex').full_url == 'http://codex.invalid/v1/responses'
    claude, _ = provider_check.resolve_provider('mock', 'claude')
    assert provider_check.probe_request(claude, key, 'claude').full_url == 'http://claude.invalid/v1/messages'


def test_missing_url_or_model_exits_cleanly(home):
    save_provider('http://claude.invalid')
    with pytest.raises(SystemExit, match='no responses_url'):
        provider_check.resolve_provider('mock', 'codex')
    providers.save('nomodel', {'responses_url': 'http://codex.invalid/v1', 'key': 'env:CHECK_TEST_KEY'})
    with pytest.raises(SystemExit, match='no default model'):
        provider_check.resolve_provider('nomodel', 'codex')
    assert provider_check.resolve_provider('nomodel', 'codex', 'm')[0]['model'] == 'm'
    providers.save('auto', {'anthropic_url': 'http://claude.invalid', 'models': 'openrouter', 'model': 'auto'})
    with pytest.raises(SystemExit, match='no default model'):
        provider_check.resolve_provider('auto', 'claude')
    with pytest.raises(SystemExit, match='no provider'):
        provider_check.resolve_provider('absent', 'claude')


def test_the_agent_env_is_an_allowlist(home, monkeypatch, tmp_path):
    for name, value in (('GH_TOKEN', 'x'), ('BAO_ADDR', 'y'), ('AWS_SECRET_ACCESS_KEY', 'z'), ('ANTHROPIC_API_KEY', 'w'),
                        ('LC_ALL', 'C.UTF-8'), ('LANG', 'C.UTF-8')):
        monkeypatch.setenv(name, value)
    provider = {'provider': 'mock', 'base_url': 'http://x', 'key_ref': '', 'model': 'm', 'small_model': 'm', 'context': None}
    for agent in ('claude', 'codex'):
        env = provider_check.isolated_env(tmp_path, provider, KEY, agent, tmp_path / 's')
        assert not {'GH_TOKEN', 'BAO_ADDR', 'AWS_SECRET_ACCESS_KEY'} & set(env)
        assert env['LC_ALL'] == 'C.UTF-8' and env['LANG'] == 'C.UTF-8' and env['PATH']
    assert env[provider_check.KEY_VAR] == KEY
