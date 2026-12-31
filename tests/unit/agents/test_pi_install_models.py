"""Pi install checks and Pi's own configured providers/models, read without credentials."""
import json
import os
import stat
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import pi_install, pi_models  # noqa: E402


FAKE_PI = '''#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ.get("FAKE_LOG", os.devnull), "a") as log:
    log.write(json.dumps(args) + "\\n")
if args == ["--version"]:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "version.txt")) as f:
        print(f.read().strip())
    sys.exit(0)
if args[:2] == ["auth", "check"]:
    if "--credentials" in args:
        print("cannot read credentials", file=sys.stderr)
        sys.exit(2)
    provider = args[args.index("--provider") + 1]
    ready = provider in [p for p in os.environ.get("FAKE_READY", "").split(",") if p]
    print(json.dumps({{"provider": provider, "status": "ready" if ready else "not_ready"}}))
    sys.exit(0 if ready else 1)
if args == ["--list-models"]:
    print("provider           model                            context  max-out  thinking  images")
    for line in os.environ.get("FAKE_MODELS", "").splitlines():
        print(line)
    sys.exit(0)
sys.exit(2)
'''


class Env:
    """A temporary Pi install, config directory and invocation log. Never the real ~/.pi."""

    def __init__(self, tmp_path, version='1.12.0'):
        self.root = tmp_path
        self.bin = tmp_path / 'bin'
        self.bin.mkdir(parents=True)
        self.agent_dir = tmp_path / 'pi-agent'
        self.agent_dir.mkdir(parents=True)
        self.log = tmp_path / 'pi.log'
        (self.bin / 'version.txt').write_text(version)
        self.exe = self.bin / 'pi'
        self.exe.write_text(FAKE_PI.format(python=sys.executable))
        self.exe.chmod(self.exe.stat().st_mode | stat.S_IXUSR)
        self.version = version
        self.env = {
            'PATH': str(self.bin) + os.pathsep + os.environ.get('PATH', ''),
            'HOME': str(tmp_path / 'home'),
            'PI_CODING_AGENT_DIR': str(self.agent_dir),
            'FAKE_LOG': str(self.log),
        }

    def settings(self, **data):
        (self.agent_dir / 'settings.json').write_text(json.dumps(data))

    def models(self, providers):
        (self.agent_dir / 'models.json').write_text(json.dumps({'providers': providers}))

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line]


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def test_pi_extension_ships_beside_the_install_check():
    path = pi_install.extension_path()
    assert path.name == 'pi_extension.js' and path.is_file()
    assert 'devbox' in path.read_text().lower()


def test_pi_dir_honors_explicit_config_and_home(tmp_path):
    explicit = {'PI_CODING_AGENT_DIR': str(tmp_path / 'moved'), 'HOME': str(tmp_path / 'home')}
    assert pi_install.agent_dir(explicit) == tmp_path / 'moved'
    assert pi_install.agent_dir({'HOME': str(tmp_path / 'home')}) == tmp_path / 'home' / '.pi' / 'agent'
    with mock.patch.object(Path, 'home', return_value=tmp_path / 'real'):
        assert pi_install.agent_dir({}) == tmp_path / 'real' / '.pi' / 'agent'


def test_executable_uses_the_given_path_then_the_pi_install_dir(tmp_path, env):
    assert pi_install.executable(env.env) == str(env.exe)
    empty = {'PATH': '', 'HOME': str(tmp_path / 'home')}
    assert pi_install.executable(empty) is None
    fallback = tmp_path / 'home' / '.pi' / 'agent' / 'bin' / 'pi'
    fallback.parent.mkdir(parents=True)
    fallback.write_text('#!/bin/sh\necho 1.12.0\n')
    fallback.chmod(0o755)
    assert pi_install.executable(empty) == str(fallback)


def test_executable_skips_devbox_s_pi_shim(tmp_path, env):
    shim_dir = tmp_path / 'shim'
    shim_dir.mkdir()
    shim = shim_dir / 'pi'
    shim.write_text('#!/bin/sh\n# devbox-managed-pi-wrapper\nexit 0\n')
    shim.chmod(0o755)
    moved = {**env.env, 'PATH': str(shim_dir) + os.pathsep + env.env['PATH']}
    assert pi_install.executable(moved) == str(env.exe)
    assert pi_install.executable({'PATH': str(shim_dir), 'HOME': str(tmp_path / 'empty')}) is None


def test_version_parsing_and_timeouts(env):
    assert pi_install.version_of(str(env.exe)) == '1.12.0'
    assert pi_install.parse_version('pi 1.12.3') == (1, 12, 3)
    assert pi_install.parse_version('unknown') is None
    assert pi_install.supported('1.12.0') and not pi_install.supported('1.11.9')
    with mock.patch.object(pi_install.subprocess, 'run', side_effect=OSError('missing')):
        assert pi_install.version_of('/missing') == ''
    with mock.patch.object(pi_install.subprocess, 'run', side_effect=pi_install.subprocess.TimeoutExpired('pi', 3)):
        assert pi_install.version_of('/slow') == ''
    with mock.patch.object(pi_install.subprocess, 'run',
                           return_value=mock.Mock(returncode=1, stdout='1.12.0', stderr='')):
        assert pi_install.version_of('/broken') == ''


def test_check_requires_an_installed_supported_pi_and_the_managed_extension(env, monkeypatch):
    state = pi_install.check(env.env)
    assert state == {
        'installed': True, 'executable': str(env.exe), 'version': '1.12.0', 'supported': True,
        'extension': str(pi_install.extension_path()), 'extension_version': pi_install.EXTENSION_VERSION,
        'problem': '',
    }
    monkeypatch.setattr(pi_install, 'extension_path', lambda: env.root / 'missing.js')
    assert 'managed Pi extension is missing' in pi_install.check(env.env)['problem']
    with pytest.raises(ValueError, match='managed Pi extension is missing'):
        pi_install.require(env.env)


def test_check_reports_missing_old_and_unreadable_pi(tmp_path, monkeypatch):
    missing = {'PATH': '', 'HOME': str(tmp_path / 'none')}
    state = pi_install.check(missing)
    assert not state['installed'] and 'not installed' in state['problem']
    with pytest.raises(ValueError, match='not installed'):
        pi_install.require(missing)

    old = Env(tmp_path / 'old', version='1.11.9')
    assert 'older than 1.12.0' in pi_install.check(old.env)['problem']

    broken = Env(tmp_path / 'broken')
    broken.exe.write_text('#!/bin/sh\nexit 1\n')
    broken.exe.chmod(0o755)
    assert 'version could not be read' in pi_install.check(broken.env)['problem']


@pytest.mark.parametrize('provider, config, kind', [
    ('openrouter', {}, 'openrouter'),
    ('my-router', {'name': 'OpenRouter custom', 'baseUrl': 'https://openrouter.ai/api'}, 'openrouter'),
    ('claude-bridge', {'name': 'Claude bridge', 'api': 'anthropic-messages', 'baseUrl': 'https://box.example'}, 'claude_bridge'),
    ('my-claude', {'api': 'anthropic-messages', 'baseUrl': 'https://proxy.example'}, 'claude_bridge'),
    ('anthropic', {'api': 'anthropic-messages', 'baseUrl': 'https://api.anthropic.com'}, 'anthropic'),
    ('claude', {}, 'anthropic'),
    ('openai', {'api': 'openai-responses'}, 'openai'),
    ('local', {'api': 'google-generative-ai', 'baseUrl': 'http://localhost:1234'}, 'other'),
])
def test_provider_kinds_are_closed_and_never_the_raw_id(provider, config, kind):
    got = pi_models.classify_provider(provider, config)
    assert got == kind and got in ('openrouter', 'claude_bridge', 'anthropic', 'openai', 'other')


def test_models_json_parser_drops_credentials_and_accepts_both_shapes(tmp_path):
    raw = {'providers': {
        'bridge': {'name': 'Claude bridge', 'api': 'anthropic-messages', 'baseUrl': 'https://x.example',
                   'apiKey': 'SECRET-KEY', 'headers': {'Authorization': 'Bearer SECRET-HEADER'}},
        'plain': {'base_url': 'https://p.example', 'token': 'SECRET-TOKEN'},
    }}
    docs = [json.loads(json.dumps(raw)), {**raw['providers']}]
    for doc in docs:
        meta = pi_models._providers_json(doc)
        assert meta['bridge'] == {'name': 'Claude bridge', 'api': 'anthropic-messages', 'baseUrl': 'https://x.example'}
        assert 'apiKey' not in meta['bridge'] and 'headers' not in meta['bridge']
        assert 'SECRET' not in json.dumps(meta)
        assert set(meta['plain']) == {'base_url'}


def test_auth_ready_asks_pi_without_credentials(env):
    env.env['FAKE_READY'] = 'openrouter'
    assert pi_models.auth_ready('openrouter', env.env) is True
    assert pi_models.auth_ready('claude-bridge', env.env) is False
    calls = env.calls()
    assert all('--credentials' not in call for call in calls)
    assert all(call[:2] == ['auth', 'check'] and '--json' in call and '--no-refresh' in call for call in calls)
    assert env.log.read_text().count('claude-bridge') == 1


def test_auth_ready_rejects_timeouts_bad_json_and_invalid_codes(env, monkeypatch):
    env.env['FAKE_READY'] = 'openrouter'
    with mock.patch.object(pi_models.subprocess, 'run', side_effect=pi_models.subprocess.TimeoutExpired('pi', 4)):
        assert pi_models.auth_ready('openrouter', env.env) is False
    with mock.patch.object(pi_models.subprocess, 'run',
                           return_value=mock.Mock(returncode=0, stdout='not json')):
        assert pi_models.auth_ready('openrouter', env.env) is False
    with mock.patch.object(pi_models.subprocess, 'run',
                           return_value=mock.Mock(returncode=3, stdout='{"status":"ready"}', stderr='')):
        assert pi_models.auth_ready('openrouter', env.env) is False


def test_configured_lists_only_ready_messaging_providers_with_no_secrets(env):
    env.settings(defaultProvider='openrouter')
    env.models({
        'openrouter': {'api': 'openai-completions', 'apiKey': 'SECRET-OPENROUTER'},
        'claude-bridge': {'name': 'Claude bridge', 'api': 'anthropic-messages', 'baseUrl': 'https://box.example',
                          'apiKey': 'SECRET-BRIDGE'},
        'anthropic': {'api': 'anthropic-messages', 'apiKey': 'SECRET-ANTHROPIC'},
        'local': {'api': 'openai-completions'},
    })
    env.env['FAKE_READY'] = 'openrouter,claude-bridge,anthropic,local'
    found = pi_models.configured(env.env)
    assert found == [
        {'id': 'claude-bridge', 'kind': 'claude_bridge', 'label': 'Claude bridge'},
        {'id': 'openrouter', 'kind': 'openrouter', 'label': 'OpenRouter'},
    ]
    assert 'SECRET' not in json.dumps(found)
    env.env['FAKE_READY'] = 'openrouter'
    assert [p['id'] for p in pi_models.configured(env.env)] == ['openrouter']
    env.env['PATH'] = ''
    env.env['HOME'] = str(env.root / 'no-home')
    assert pi_models.configured(env.env) == []


def test_list_models_filters_to_configured_providers_and_parses_context(env):
    env.settings(defaultProvider='openrouter')
    env.models({'claude-bridge': {'name': 'Claude bridge', 'api': 'anthropic-messages',
                                   'baseUrl': 'https://box.example'}})
    env.env['FAKE_READY'] = 'openrouter,claude-bridge'
    env.env['FAKE_MODELS'] = '\n'.join([
        'provider        model                         context  max-out  thinking  images',
        'openrouter      anthropic/claude-sonnet-4     200K     64K      yes       yes',
        'openrouter      vendor/other-model            1.5M     64K      yes       no',
        'claude-bridge   claude-opus-5                 1m       32K      yes       no',
        'anthropic       claude-hidden                  200K     64K      yes       yes',
        'bad             short',
        'broken          no-context                     lots     64K      yes       yes',
    ])
    result = pi_models.list_models(env.env)
    assert (result['billing'], result['source'], result.get('free_text')) == ('per_token', 'pi', None)
    assert result['models'] == [
        {'id': 'openrouter/anthropic/claude-sonnet-4', 'context': 200_000, 'price_in': None, 'price_out': None,
         'price_read': None, 'protocol': 'pi', 'provider': 'openrouter'},
        {'id': 'openrouter/vendor/other-model', 'context': 1_500_000, 'price_in': None, 'price_out': None,
         'price_read': None, 'protocol': 'pi', 'provider': 'openrouter'},
        {'id': 'claude-bridge/claude-opus-5', 'context': 1_000_000, 'price_in': None, 'price_out': None,
         'price_read': None, 'protocol': 'pi', 'provider': 'claude-bridge'},
    ]


def test_a_missing_bridge_leaves_openrouter_selectable(env):
    env.models({'claude-bridge': {'name': 'Claude bridge', 'api': 'anthropic-messages'}})
    env.env['FAKE_READY'] = 'openrouter'
    env.env['FAKE_MODELS'] = 'openrouter good 200K 64K yes yes\nclaude-bridge hidden 200K 64K yes yes'
    assert [m['id'] for m in pi_models.list_models(env.env)['models']] == ['openrouter/good']


def test_list_models_says_why_when_pi_or_configuration_is_unusable(env, tmp_path):
    missing = {'PATH': '', 'HOME': str(tmp_path / 'empty-home')}
    answer = pi_models.list_models(missing)
    assert answer['free_text'] and answer['models'] == [] and 'not installed' in answer['error']
    assert answer['reason'] == answer['error']

    old = Env(tmp_path / 'old', version='1.11.0')
    answer = pi_models.list_models(old.env)
    assert answer['free_text'] and 'older than 1.12.0' in answer['error']

    env.env['FAKE_READY'] = ''
    answer = pi_models.list_models(env.env)
    assert answer['free_text'] and 'Configure OpenRouter' in answer['reason']

    env.env['FAKE_READY'] = 'openrouter'
    env.env['FAKE_MODELS'] = 'anthropic/hidden 200K 64K yes yes'
    answer = pi_models.list_models(env.env)
    assert answer['free_text'] and 'no OpenRouter or Claude bridge models' in answer['reason']


def test_kind_of_reads_the_sanitized_models_json(env):
    env.models({'team-router': {'name': 'Team OpenRouter', 'apiKey': 'SECRET'}})
    env.env['PATH'] = ''
    assert pi_models.kind_of('team-router', env.env) == 'openrouter'
    assert pi_models.kind_of('unknown-provider', env.env) == 'other'


def test_providers_report_is_only_kinds_and_booleans(env):
    env.models({'claude-bridge': {'name': 'Claude bridge', 'api': 'anthropic-messages'}})
    env.env['FAKE_READY'] = 'openrouter'
    report = pi_models.providers_report(env.env)
    assert report == [
        {'kind': 'openrouter', 'configured': True},
        {'kind': 'claude_bridge', 'configured': False},
    ]
    assert 'openrouter' in json.dumps(report) and 'SECRET' not in json.dumps(report)
