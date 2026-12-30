"""devbox spawn: argument checks, worktrees, limits, parent link."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from unittest.mock import AsyncMock
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.store import settings_registry
from devbox.runtime import runtime
from devbox.gateway import server
from devbox.runtime import spawn


def test_plan_defaults_and_validation():
    assert spawn.plan({})['agent'] == 'claude'
    bad = [{'agent': 'vim'}, {'model': 'gpt'}, {'agent': 'codex', 'permission_mode': 'plan'},
           {'permission_mode': 'yolo'}, {'name': 'a b'}, {'cwd': '/x', 'worktree': 'b'},
           {'worktree': '../x'}, {'worktree': '-rf'}, {'prompt': 'a\0b'}]
    for args in bad:
        with pytest.raises(ValueError):
            spawn.plan(args)
    assert spawn.plan({'agent': 'codex', 'model': 'gpt-5.1'})['model'] == 'gpt-5.1'


def test_a_claude_spawn_names_its_permission_mode_and_codex_takes_none():
    assert spawn.plan({})['permission_mode'] == 'auto'
    assert spawn.plan({'permission_mode': 'plan'})['permission_mode'] == 'plan'
    assert spawn.plan({'agent': 'codex'})['permission_mode'] == ''
    assert '--permission-mode auto' in spawn.agent_script('claude', '', spawn.plan({})['permission_mode'], '/p')


def test_suggestion_env_switches_claude_suggestions_off_and_never_overrides():
    off = {'CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION': 'false'}
    assert spawn.suggestion_env({}, {'agent': 'claude'}) == off
    assert spawn.suggestion_env({}, {'agent': 'codex'}) == {}
    assert spawn.suggestion_env({}, {}) == {}
    hand = {'CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION': 'true'}
    assert spawn.suggestion_env(dict(hand), {'agent': 'claude'}) == hand


def test_child_prompt_pr_flow_is_configurable(monkeypatch, tmp_path):
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    assert 'only when it is done from your side' in spawn.child_prompt('x', 'boss:3')
    monkeypatch.setenv('DEVBOX_SPAWN_PR_FLOW', 'ready_when_green')
    text = spawn.child_prompt('x', 'boss:3')
    assert 'checks pass' in text and 'where Copilot review waits for ready PRs' in text
    assert 'Copilot reviews only ready PRs' not in text


def test_child_prompt_does_not_send_the_child_to_the_inbox():
    text = spawn.child_prompt('do it', 'boss:3')
    assert not any(command in text for command in ('msg inbox', 'msg ack', 'msg who', 'devbox-msg inbox', 'devbox-msg ack'))
    assert "Messages for you arrive in your prompt; don't check the inbox." in text


def test_child_prompt_names_parent_and_protocol():
    text = spawn.child_prompt('do it', 'boss:3')
    assert text.startswith('do it\n\n')
    assert text.count('Your parent is `boss`.') == 1
    assert 'gh pr create --draft' in text and 'gh pr ready' in text  # the draft/ready contract
    assert '`devbox wait-ci` and end your turn' in text  # CI waits go to devbox, not a polling loop
    assert spawn.child_prompt('do it', '') == 'do it'
    assert 'devbox watch' not in text


def test_the_prompt_alone_teaches_a_worker_to_ask_report_a_blocker_and_finish_without_a_pr():
    text = spawn.child_prompt('do it', 'boss:3')
    assert 'devbox-msg send parent --kind question "..."' in text
    assert 'If you are blocked: `--kind blocker`' in text
    assert 'devbox-msg send parent --kind done "<one line>"' in text
    assert 'skill' not in text and 'devbox msg send' not in text


def test_a_child_is_told_devbox_reports_its_pr_and_to_send_done_only_without_one(monkeypatch, tmp_path):
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    text = spawn.child_prompt('do it', 'boss:3')
    assert 'devbox tells the parent about your PR and CI itself' in text
    assert 'send no update or done about it' in text
    assert 'With no PR, finish with `devbox-msg send parent --kind done "<one line>"`' in text
    assert 'Finish with' not in text


def test_without_the_wake_filter_every_child_still_finishes_with_done(monkeypatch, tmp_path):
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    (tmp_path / 'local.toml').write_text('[messages]\nwake_filter = false\n')
    text = spawn.child_prompt('do it', 'boss:3')
    assert 'Finish with `devbox-msg send parent --kind done "..."`.' in text
    assert 'devbox tells the parent about your review, checks and merge itself.' in text and 'With no PR' not in text


def test_a_pm_child_is_told_to_watch_and_end_its_turn_instead_of_polling():
    text = spawn.child_prompt('run epic 9', 'boss:3', 'pm')
    assert 'the digest wakes you for decisions' in text and '`devbox watch child|pr|run ...` and end your turn' in text
    assert 'No until/sleep loops' in text


def test_child_name_skips_taken():
    assert spawn.child_name('boss', {'boss-1', 'boss-2'}) == 'boss-3'
    assert spawn.child_name(None, set()) == 'spawn-1'


def test_agent_script_inlines_only_validated_tokens():
    script = spawn.agent_script('claude', 'sonnet', 'plan', "/s/it's/prompt.md")
    assert script.startswith('claude --model sonnet --permission-mode plan -- "$(cat ')
    assert "'/s/it'\\''s/prompt.md'" in script


def test_layout_escapes_kdl_strings():
    text = spawn.layout('/w"x', 'echo "$(a)" \\')
    assert 'cwd="/w\\"x"' in text and 'args "-c" "echo \\"$(a)\\" \\\\"' in text


def git(cwd, *argv):
    subprocess.run(['git', '-C', str(cwd), *argv], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / 'proj'
    path.mkdir()
    git(path, 'init', '-q', '-b', 'main')
    git(path, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'init')
    return path


def test_create_worktree_new_and_existing_branch(repo):
    path = spawn.create_worktree(str(repo / '.'), 'feat/x')
    assert path == str(repo.parent / 'proj-feat-x') and Path(path, '.git').exists()
    git(repo, 'branch', 'older')
    assert Path(spawn.create_worktree(str(repo), 'older')).is_dir()
    with pytest.raises(ValueError):
        spawn.create_worktree(str(repo), 'feat/x')
    with pytest.raises(ValueError):
        spawn.create_worktree(str(repo.parent), 'nope')


def _claude_config(tmp_path, monkeypatch, projects):
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    config = tmp_path / 'home' / '.claude.json'
    config.parent.mkdir()
    config.write_text(json.dumps({'other': 1, 'projects': projects}))
    return config


def test_worktree_inherits_trust_from_trusted_repo(repo, tmp_path, monkeypatch):
    top = str(repo.resolve())
    config = _claude_config(tmp_path, monkeypatch, {top: {'hasTrustDialogAccepted': True, 'x': 1}, '/o': {}})
    path = spawn.create_worktree(top, 'feat/t')
    data = json.loads(config.read_text())
    assert data['projects'][path] == {'hasTrustDialogAccepted': True}
    assert data['projects'][top]['x'] == 1 and data['projects']['/o'] == {} and data['other'] == 1


def test_worktree_inherits_trust_when_spawned_from_another_worktree(repo, tmp_path, monkeypatch):
    config = _claude_config(tmp_path, monkeypatch, {str(repo.resolve()): {'hasTrustDialogAccepted': True}})
    first = spawn.create_worktree(str(repo), 'feat/a')
    second = spawn.create_worktree(first, 'feat/b')
    assert json.loads(config.read_text())['projects'][second] == {'hasTrustDialogAccepted': True}


def test_worktree_does_not_inherit_without_trust(repo, tmp_path, monkeypatch):
    config = _claude_config(tmp_path, monkeypatch, {str(repo.resolve()): {'hasTrustDialogAccepted': False}})
    before = config.read_text()
    spawn.create_worktree(str(repo), 'feat/u')
    assert config.read_text() == before


@pytest.mark.parametrize('kind', ['missing', 'invalid', 'symlink'])
def test_worktree_trust_skips_unusable_config(repo, tmp_path, monkeypatch, kind):
    config = _claude_config(tmp_path, monkeypatch, {str(repo.resolve()): {'hasTrustDialogAccepted': True}})
    if kind == 'missing':
        config.unlink()
    elif kind == 'invalid':
        config.write_text('{nope')
    else:
        real = tmp_path / 'real.json'
        real.write_text(config.read_text())
        config.unlink()
        config.symlink_to(real)
        config = real
    before = config.read_text() if config.exists() else None
    assert Path(spawn.create_worktree(str(repo), 'feat/v')).is_dir()
    assert (config.read_text() if config.exists() else None) == before


@pytest_asyncio.fixture
async def gateway(tmp_path, monkeypatch, repo):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_WORKSPACE', str(repo))
    started = []
    monkeypatch.setattr(spawn, 'start_agent', lambda name, cwd, spec, prompt, key=None: started.append((name, cwd, spec, prompt)))
    rt = runtime.Runtime()

    async def fake_ensure(name, target='local', cwd='', **_):
        rt.sessions[name] = {'name': name, 'port': 7700 + len(rt.sessions), 'connection': 'connected',
                             'environment': target, 'target': {'type': 'local'}, 'cwd': cwd or str(repo),
                             'started_at': 1}
        return rt.sessions[name]
    rt.ensure = fake_ensure
    await fake_ensure('boss')
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        yield client, rt, started, repo


@pytest.mark.asyncio
async def test_spawn_records_parent_and_starts_agent(gateway):
    client, rt, started, repo = gateway
    response = await client.post('/api/sessions/boss/spawn', json={
        'prompt': 'go', 'model': 'sonnet', 'worktree': 'feat/a', 'origin_cwd': str(repo), 'pane': '4'})
    body = await response.json()
    assert response.status == 200, body
    assert body['name'] == 'boss-1' and body['parent'] == 'boss:4'
    assert body['url'].endswith('/view/boss-1') and body['cwd'] == str(repo.parent / 'proj-feat-a')
    assert store.read_meta('boss-1')['parent'] == 'boss:4'
    (name, cwd, spec, prompt), = started
    assert cwd == body['cwd'] and spec['model'] == 'sonnet' and prompt.startswith('go\n\n')
    listing = await (await client.get('/api/sessions')).json()
    assert {s['name']: s['parent'] for s in listing}['boss-1'] == 'boss:4'


@pytest.mark.asyncio
async def test_codex_spawn_warns_when_codex_reports_no_login_but_still_spawns(gateway, monkeypatch):
    client, rt, started, _ = gateway
    login = {'checked': True, 'logged_in': False, 'detail': 'Not logged in'}
    monkeypatch.setattr(runtime.diagnostics, 'codex_login', lambda: login)
    body = await (await client.post('/api/sessions/boss/spawn', json={'agent': 'codex'})).json()
    assert body['name'] == 'boss-1' and 'no login (Not logged in)' in body['warning'] and len(started) == 1
    login.update(logged_in=True)
    assert 'warning' not in await (await client.post('/api/sessions/boss/spawn', json={'agent': 'codex'})).json()
    login.update(checked=False, logged_in=False)  # could not tell: say nothing
    assert 'warning' not in await (await client.post('/api/sessions/boss/spawn', json={'agent': 'codex'})).json()


@pytest.mark.asyncio
async def test_claude_and_remote_spawns_never_run_the_codex_check(gateway, monkeypatch):
    client, rt, started, _ = gateway
    monkeypatch.setattr(runtime.diagnostics, 'codex_login', lambda: (_ for _ in ()).throw(AssertionError('checked')))
    assert 'warning' not in await (await client.post('/api/sessions/boss/spawn', json={})).json()
    local = rt.ensure

    async def remote_ensure(name, target='local', cwd=''):
        entry = await local(name, target, cwd)
        entry['target'] = {'type': 'ssh'}
        return entry
    rt.ensure = remote_ensure
    assert 'warning' not in await (await client.post('/api/sessions/boss/spawn', json={'agent': 'codex'})).json()


@pytest.mark.asyncio
async def test_spawn_refuses_beyond_limit(gateway, monkeypatch):
    client, rt, started, _ = gateway
    monkeypatch.setenv('DEVBOX_SPAWN_LIMIT', '2')
    for _ in range(2):
        assert (await client.post('/api/sessions/boss/spawn', json={})).status == 200
    response = await client.post('/api/sessions/boss/spawn', json={})
    assert response.status == 400 and 'DEVBOX_SPAWN_LIMIT' in (await response.json())['error']
    assert len(started) == 2


@pytest.mark.asyncio
async def test_top_level_spawn_has_no_parent_or_limit(gateway, monkeypatch):
    client, rt, started, _ = gateway
    monkeypatch.setenv('DEVBOX_SPAWN_LIMIT', '1')
    for _ in range(2):
        body = await (await client.post('/api/spawn', json={})).json()
        assert body['parent'] == ''
    assert store.read_meta(body['name'])['parent'] == ''


@pytest.mark.asyncio
async def test_failed_start_discards_session_and_worktree(gateway, monkeypatch):
    client, rt, started, repo = gateway

    def boom(*args):
        raise RuntimeError('zellij failed')
    monkeypatch.setattr(spawn, 'start_agent', boom)
    killed_by = []
    async def fake_kill(name, by=None, end_zellij=True):
        killed_by.append(by)
        rt.sessions.pop(name)
    rt.kill = fake_kill
    response = await client.post('/api/sessions/boss/spawn', json={'worktree': 'feat/z', 'origin_cwd': str(repo)})
    assert response.status == 503
    assert killed_by == ['boss']  # the PM's own rollback is not an ending to wake it for
    assert 'boss-1' not in rt.sessions and not (repo.parent / 'proj-feat-z').exists()


@pytest.mark.asyncio
async def test_a_spawn_refused_for_a_taken_name_leaves_that_zellij_session_alone(gateway, monkeypatch):
    client, rt, started, repo = gateway
    monkeypatch.setattr(spawn, 'live_sessions', lambda env=None, timeout=None: ['boss-1'])
    monkeypatch.setattr(spawn, 'start_agent',
                        lambda name, cwd, *a: spawn._create_detached(name, cwd, 'layout.kdl', {}))
    zellij = AsyncMock()
    monkeypatch.setattr(runtime.environments, 'run', zellij)
    response = await client.post('/api/sessions/boss/spawn', json={'worktree': 'feat/t', 'origin_cwd': str(repo)})
    assert response.status == 503 and 'zellij delete-session -f boss-1' in (await response.json())['error']
    zellij.assert_not_called()
    assert 'boss-1' not in rt.sessions and not (repo.parent / 'proj-feat-t').exists()


@pytest.mark.asyncio
async def test_a_helpers_refusal_leaves_the_targets_zellij_session_alone(gateway, monkeypatch):
    client, rt, *_ = gateway

    async def refused(*args):
        raise ValueError('A Zellij session named boss-1 is already running; ' + spawn.ZELLIJ_LEFT_ALONE)
    monkeypatch.setattr(rt, '_start_agent', refused)
    zellij = AsyncMock()
    monkeypatch.setattr(runtime.environments, 'run', zellij)
    assert (await client.post('/api/sessions/boss/spawn', json={})).status != 200
    zellij.assert_not_called()
    assert 'boss-1' not in rt.sessions


@pytest.mark.asyncio
async def test_worktree_rejected_across_environments(gateway):
    client, *_ = gateway
    response = await client.post('/api/sessions/boss/spawn', json={'worktree': 'b', 'environment': 'other'})
    assert response.status == 400


def test_remote_rpc_spawn_and_worktree(monkeypatch, repo):
    from devbox.remote import remote
    calls = []
    monkeypatch.setattr(spawn, 'start_agent', lambda *a: calls.append(a))
    assert remote.rpc({'operation': 'spawn', 'session': 's', 'cwd': '/', 'spec': {}, 'prompt': 'p'}) == {'ok': True}
    assert calls == [('s', '/', {}, 'p', None)]
    assert Path(remote.rpc({'operation': 'worktree', 'cwd': str(repo), 'branch': 'r'})['path']).is_dir()


def test_bootstrap_ships_spawn_module():
    import base64, io, tarfile
    from devbox.install import bootstrap
    names = tarfile.open(fileobj=io.BytesIO(base64.b64decode(bootstrap.archive())), mode='r:gz').getnames()
    assert 'devbox/runtime/spawn.py' in names and 'plugins/devbox/skills/devbox-spawn/SKILL.md' in names


def test_color_env_defaults_and_respects_operator():
    assert spawn.color_env({}) == {'TERM': 'xterm-256color', 'COLORTERM': 'truecolor'}
    assert spawn.color_env({'TERM': '', 'COLORTERM': ''})['TERM'] == 'xterm-256color'
    assert spawn.color_env({'TERM': 'screen', 'COLORTERM': '24bit'}) == {'TERM': 'screen', 'COLORTERM': '24bit'}


def test_start_agent_launches_zellij_with_color_env(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.delenv('TERM', raising=False)
    monkeypatch.delenv('COLORTERM', raising=False)
    monkeypatch.setattr(spawn.store, 'session_dir', lambda name: str(tmp_path / name))
    monkeypatch.setattr(spawn, '_create_detached', lambda name, cwd, layout_file, env: seen.update(env))
    watched = []
    monkeypatch.setattr(spawn, 'watch_trust', lambda name, cwd: watched.append((name, cwd)))
    spawn.start_agent('s', str(tmp_path), {'agent': 'claude', 'model': 'opus', 'permission_mode': 'auto'}, 'p')
    assert seen['TERM'] == 'xterm-256color' and seen['COLORTERM'] == 'truecolor'
    assert watched == [('s', str(tmp_path))]


UUID = '0b7f3c52-8a1e-4d2b-9c61-5e4f7a8b9c10'


@pytest.mark.parametrize('agent,levels,flag', [
    ('claude', ('low', 'medium', 'high', 'xhigh', 'max'), '--effort %s'),
    ('codex', ('minimal', 'low', 'medium', 'high', 'xhigh'), '-c model_reasoning_effort=%s')])
def test_effort_builds_flag_per_agent(agent, levels, flag):
    for level in levels:
        assert spawn.plan({'agent': agent, 'effort': level})['effort'] == level
        script = spawn.agent_script(agent, '', '', '/p.md', level)
        assert script.startswith('%s %s -- ' % (agent, flag % level))


def test_effort_unset_changes_nothing():
    assert spawn.plan({})['effort'] == ''
    assert spawn.agent_script('claude', 'sonnet', 'plan', '/p.md') == spawn.agent_script(
        'claude', 'sonnet', 'plan', '/p.md', '')
    assert '--effort' not in spawn.agent_script('claude', '', '', '/p.md', '')
    assert 'reasoning' not in spawn.agent_script('codex', '', '', '/p.md', '')


@pytest.mark.parametrize('agent,level', [('claude', 'minimal'), ('codex', 'max'), ('claude', 'high; rm -rf /'),
                                         ('codex', 'low $(x)')])
def test_invalid_effort_rejected(agent, level):
    with pytest.raises(ValueError, match='effort must be one of'):
        spawn.plan({'agent': agent, 'effort': level})
    assert spawn.agent_script(agent, '', '', '/p.md', level).startswith(agent + ' -- ')


def test_effort_carried_into_resume(monkeypatch, tmp_path):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    agent_state.write_spawn('s', {'agent': 'claude', 'effort': 'high'})
    assert json.loads((tmp_path / 'sessions/s/spawn.json').read_text())['effort'] == 'high'
    event = {'hook_event_name': 'Stop', 'session_id': UUID, 'cwd': '/w', 'permission_mode': 'default'}
    agent_state.record_agent_event('s', '1', 'claude', event, 1)
    resume = agent_state.read_resume('s')
    assert resume['effort'] == 'high'
    assert '--effort high' in spawn.resume_script(resume)
    codex = spawn.resume_script({'agent': 'codex', 'session_id': UUID, 'effort': 'low'})
    assert codex == 'codex resume -c model_reasoning_effort=low %s || echo %s; exec "${SHELL:-sh}"' % (
        UUID, spawn._sh_quote(spawn.RESUME_HINT % 'codex resume'))
    assert '--effort' not in spawn.resume_script({**resume, 'effort': 'bogus'})
    assert '--effort' not in spawn.resume_script({**resume, 'effort': ''})


def _roots_setup(tmp_path, monkeypatch, projects=None):
    root = tmp_path / 'ws'
    (root / 'a' / 'b').mkdir(parents=True)
    (tmp_path / 'outside').mkdir()
    config = _claude_config(tmp_path, monkeypatch, projects or {})
    return root.resolve(), config


def test_trusted_roots_marks_cwd_under_root(tmp_path, monkeypatch):
    root, config = _roots_setup(tmp_path, monkeypatch, {'/o': {'k': 1}})
    spawn.trust_under_roots(str(root / 'a' / 'b'), [str(root)])
    spawn.trust_under_roots(str(root), [str(root)])
    data = json.loads(config.read_text())['projects']
    assert data[str(root / 'a' / 'b')] == {'hasTrustDialogAccepted': True}
    assert data[str(root)] == {'hasTrustDialogAccepted': True} and data['/o'] == {'k': 1}


def test_trusted_roots_ignores_outside_and_prefix_sibling(tmp_path, monkeypatch):
    root, config = _roots_setup(tmp_path, monkeypatch)
    sibling = tmp_path / 'ws-other'
    sibling.mkdir()
    before = config.read_text()
    spawn.trust_under_roots(str(tmp_path / 'outside'), [str(root)])
    spawn.trust_under_roots(str(sibling), [str(root)])
    assert config.read_text() == before


def test_trusted_roots_resolves_traversal_and_symlinks(tmp_path, monkeypatch):
    root, config = _roots_setup(tmp_path, monkeypatch)
    (root / 'link').symlink_to(tmp_path / 'outside')
    before = config.read_text()
    spawn.trust_under_roots(str(root / 'a' / '..' / '..' / 'outside'), [str(root)])
    spawn.trust_under_roots(str(root / 'link'), [str(root)])
    assert config.read_text() == before


@pytest.mark.parametrize('kind', ['missing', 'invalid', 'symlink'])
def test_trusted_roots_skips_unusable_config(tmp_path, monkeypatch, kind):
    root, config = _roots_setup(tmp_path, monkeypatch)
    if kind == 'missing':
        config.unlink()
    elif kind == 'invalid':
        config.write_text('{nope')
    else:
        real = tmp_path / 'real.json'
        real.write_text(config.read_text())
        config.unlink()
        config.symlink_to(real)
    before = (config.read_text() if config.exists() else None)
    spawn.trust_under_roots(str(root / 'a'), [str(root)])
    assert (config.read_text() if config.exists() else None) == before
    if kind == 'symlink':
        assert json.loads(real.read_text())['projects'] == {}


def test_trusted_roots_defaults(tmp_path, monkeypatch):
    root = str((tmp_path).resolve())
    assert spawn.trusted_roots({}) == []
    assert spawn.trusted_roots({'DEVBOX_WORKSPACE': root}) == []
    assert spawn.trusted_roots({'KUBERNETES_SERVICE_HOST': '1', 'DEVBOX_WORKSPACE': root}) == [root]
    assert spawn.trusted_roots({'KUBERNETES_SERVICE_HOST': '1', 'DEVBOX_TRUSTED_ROOTS': ''}) == []
    assert spawn.trusted_roots({'DEVBOX_TRUSTED_ROOTS': root + ':rel'}) == [root]


def test_trusted_roots_unset_changes_nothing(tmp_path, monkeypatch):
    root, config = _roots_setup(tmp_path, monkeypatch)
    for key in ('DEVBOX_TRUSTED_ROOTS', 'KUBERNETES_SERVICE_HOST'):
        monkeypatch.delenv(key, raising=False)
    before = config.read_text()
    spawn.trust_under_roots(str(root / 'a'))
    assert config.read_text() == before
    monkeypatch.setenv('DEVBOX_TRUSTED_ROOTS', str(root))
    spawn.trust_under_roots(str(root / 'a'))
    assert json.loads(config.read_text())['projects'][str(root / 'a')] == {'hasTrustDialogAccepted': True}


@pytest.mark.asyncio
async def test_default_environment_applies_to_dashboard_and_top_level_spawn(gateway, tmp_path):
    client, rt, started, _ = gateway
    (tmp_path / 'environments.yaml').write_text('environments:\n  box: {type: ssh, host: box}\n')
    rt.targets = runtime.environments.load()
    rt.default_environment = 'box'
    assert (await (await client.post('/api/spawn', json={})).json())['environment'] == 'box'
    assert (await (await client.post('/api/spawn', json={'environment': 'local'})).json())['environment'] == 'local'
    created = await (await client.post('/api/sessions', json={'name': 'dash'})).json()
    assert created['environment'] == 'box'
    rt.sessions['boss']['environment'] = 'local'
    assert (await (await client.post('/api/sessions/boss/spawn', json={})).json())['environment'] == 'local'
    listing = await (await client.get('/api/environments')).json()
    assert {e['name']: e['default'] for e in listing} == {'local': False, 'box': True}


def test_default_environment_must_exist(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_DEFAULT_ENVIRONMENT', 'nope')
    with pytest.raises(ValueError, match='default environment nope'):
        runtime.Runtime()
    monkeypatch.setenv('DEVBOX_DEFAULT_ENVIRONMENT', 'local')
    assert runtime.Runtime().default_environment == 'local'


def test_chrome_device_env(monkeypatch, tmp_path):
    config = tmp_path / 'config.toml'
    monkeypatch.setenv('DEVBOX_CONFIG', str(config))
    assert spawn.chrome_device_env({}) == {}
    config.write_text('[browser]\nremote_device = "r1"\nlocal_device = "l1"\n')
    assert spawn.chrome_device_env({'DEVBOX_OPEN_TARGET': 'remote'})['CLAUDE_CHROME_PAIRED_DEVICE_ID'] == 'r1'
    assert spawn.chrome_device_env({'DEVBOX_OPEN_TARGET': 'local'})['CLAUDE_CHROME_PAIRED_DEVICE_ID'] == 'l1'
    assert 'CLAUDE_CHROME_PAIRED_DEVICE_ID' not in spawn.chrome_device_env({'DEVBOX_OPEN_TARGET': 'auto'})
    config.write_text('[browser]\npaired_device = "p1"\nremote_device = "r1"\n')
    assert spawn.chrome_device_env({'DEVBOX_OPEN_TARGET': 'remote'})['CLAUDE_CHROME_PAIRED_DEVICE_ID'] == 'p1'
    assert spawn.chrome_device_env({'DEVBOX_CHROME_DEVICE': ' e1 '})['CLAUDE_CHROME_PAIRED_DEVICE_ID'] == 'e1'
    assert spawn.chrome_device_env({'CLAUDE_CHROME_PAIRED_DEVICE_ID': 'hand'})['CLAUDE_CHROME_PAIRED_DEVICE_ID'] == 'hand'


def test_a_client_that_ignores_sigterm_does_not_hang_the_spawn(monkeypatch):
    """Homebrew's Zellij 0.46 client kept running after SIGTERM, and spawn waited on it forever."""
    stubborn = []

    def client(argv, cwd=None, env=None):
        stubborn.append(subprocess.Popen(['sh', '-c', 'trap "" TERM; echo ready; while :; do sleep 1; done'],
                                         stdout=subprocess.PIPE, text=True))
        stubborn[0].stdout.readline()  # the trap is in place
        return stubborn[0]
    monkeypatch.setattr(spawn.pane_input, 'pty_client', client)
    monkeypatch.setattr(spawn, '_wait_for_session', lambda name, env: None)
    monkeypatch.setattr(spawn, 'live_sessions', lambda env=None, timeout=None: [])
    try:
        spawn._create_detached('s', '/', 'layout.kdl', {})
        assert stubborn[0].wait(timeout=2) is not None
    finally:
        stubborn[0].kill()


class StartingZellij:
    """A Zellij that lists a new session at once and shows its first client only after CHECKS looks."""

    def __init__(self, monkeypatch, checks):
        self.checks, self.calls = checks, []
        monkeypatch.setattr(spawn, 'live_sessions', lambda env=None, timeout=None: [])
        monkeypatch.setattr(spawn.subprocess, 'run', self.run)
        monkeypatch.setattr(spawn.time, 'sleep', lambda seconds: None)
        monkeypatch.setattr(spawn.pane_input, 'pty_client', lambda *a, **k: object())
        monkeypatch.setattr(spawn.pane_input, '_detach', lambda client: self.calls.append('detach'))

    def run(self, argv, **kwargs):
        out = ''
        if 'list-sessions' in argv:
            out = 's\n'
        elif 'list-clients' in argv:
            self.checks -= 1
            out = 'CLIENT_ID ZELLIJ_PANE_ID RUNNING_COMMAND\n1 terminal_0 sh\n' if self.checks < 0 else ''
            self.calls.append('attached' if self.checks < 0 else 'starting')
        elif 'delete-session' in argv:
            self.calls.append('delete ' + argv[-1])
        return subprocess.CompletedProcess(argv, 0, out, '')


def test_the_creating_client_stays_until_the_session_has_started(monkeypatch):
    """Zellij lists a session before it has started. Without its client then, it never does: no agent runs, and
    every later attach is refused."""
    zellij = StartingZellij(monkeypatch, checks=3)
    spawn._create_detached('s', '/', 'layout.kdl', {})
    assert zellij.calls == ['starting', 'starting', 'starting', 'attached', 'detach']


def test_a_session_that_never_starts_is_removed(monkeypatch):
    """Left listed, it would pass for a live one, and no restore would recreate it."""
    zellij = StartingZellij(monkeypatch, checks=10**9)
    clock = iter(range(1000))
    monkeypatch.setattr(spawn.time, 'monotonic', lambda: next(clock))
    with pytest.raises(RuntimeError, match='did not start'):
        spawn._create_detached('s', '/', 'layout.kdl', {})
    assert zellij.calls[-2:] == ['detach', 'delete s']


def test_a_spawn_never_adopts_a_zellij_session_left_running(monkeypatch):
    """A kill that could not delete its Zellij session frees the name; the next spawn must not report the old
    session as its own."""
    monkeypatch.setattr(spawn, 'live_sessions', lambda env=None, timeout=None: ['s'])
    monkeypatch.setattr(spawn.pane_input, 'pty_client', lambda *a, **k: pytest.fail('started a client'))
    with pytest.raises(RuntimeError, match='zellij delete-session -f s') as refused:
        spawn._create_detached('s', '/', 'layout.kdl', {})
    assert spawn.left_zellij_alone(refused.value)


def test_a_hung_zellij_does_not_hang_the_name_check(monkeypatch):
    def hang(argv, timeout=None, **kwargs):
        raise subprocess.TimeoutExpired(argv, timeout)
    monkeypatch.setattr(spawn.subprocess, 'run', hang)
    monkeypatch.setattr(spawn.pane_input, 'pty_client', lambda *a, **k: pytest.fail('started a client'))
    with pytest.raises(RuntimeError, match='did not list its sessions') as refused:
        spawn._create_detached('s', '/', 'layout.kdl', {})
    assert spawn.left_zellij_alone(refused.value)


def test_sessions_are_created_with_an_explicit_config_dir(monkeypatch):
    """Zellij 0.46 ignores the layout in a home with no zellij config unless --config-dir is given."""
    seen = []
    monkeypatch.setattr(spawn.pane_input, 'pty_client', lambda argv, cwd=None, env=None: seen.append(argv) or object())
    monkeypatch.setattr(spawn.pane_input, '_detach', lambda client: None)
    monkeypatch.setattr(spawn, '_wait_for_session', lambda name, env: None)
    monkeypatch.setattr(spawn, 'live_sessions', lambda env=None, timeout=None: [])
    monkeypatch.setattr(spawn.subprocess, 'run', lambda *a, **k: None)
    monkeypatch.delenv('ZELLIJ_CONFIG_DIR', raising=False)
    monkeypatch.setenv('HOME', '/home/u')
    spawn._create_detached('s', '/', 'layout.kdl', {})
    assert seen[0][:5] == ['zellij', '--config', spawn.zellij_config(), '--config-dir', '/home/u/.config/zellij']
    assert seen[0][5:] == ['--new-session-with-layout', 'layout.kdl', '--session', 's']
    monkeypatch.setenv('ZELLIJ_CONFIG_DIR', '/etc/zj')
    assert spawn.terminal_command('s', '/layout.kdl')[3:5] == ['--config-dir', '/etc/zj']


def test_bootstrap_ships_the_widget_and_needs_modules_and_the_needs_skill():
    import base64, io, tarfile
    from devbox.install import bootstrap
    names = tarfile.open(fileobj=io.BytesIO(base64.b64decode(bootstrap.archive())), mode='r:gz').getnames()
    assert {'devbox/widgets/widgets.py', 'devbox/widgets/needs.py', 'plugins/devbox/skills/devbox-needs/SKILL.md'} <= set(names)
    assert 'devbox-needs' in bootstrap.SKILLS


def test_bootstrap_ships_the_journal_module_and_skill():
    import base64, io, tarfile
    from devbox.install import bootstrap
    names = tarfile.open(fileobj=io.BytesIO(base64.b64decode(bootstrap.archive())), mode='r:gz').getnames()
    assert {'devbox/widgets/journal.py', 'plugins/devbox/skills/devbox-journal/SKILL.md'} <= set(names)
    assert 'devbox-journal' in bootstrap.SKILLS


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A HOME of its own, so settings written by a test never reach the real ~/.config/devbox."""
    monkeypatch.delenv('DEVBOX_CONFIG', raising=False)
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    (tmp_path / '.config/devbox').mkdir(parents=True)
    return tmp_path


def test_autocompact_for_follows_the_role_and_the_setting(home):
    assert spawn.autocompact_for('ticket') == 250_000 and spawn.autocompact_for(None) == 250_000
    assert spawn.autocompact_for('pm') is None  # a PM hands off instead
    settings_registry.update({'sessions.autocompact': 'off', 'sessions.autocompact_pm': '400k'})
    assert spawn.autocompact_for('ticket') is None and spawn.autocompact_for('pm') == 400_000


def test_a_providers_autocompact_replaces_the_role_setting_when_set(home):
    settings_registry.update({'sessions.autocompact': '250k', 'sessions.autocompact_pm': 'off'})
    provider = {'autocompact': '500k'}
    assert spawn.autocompact_for('ticket', provider) == 500_000
    assert spawn.autocompact_for('pm', provider) == 500_000  # even a PM gets the provider's value
    assert spawn.autocompact_for('ticket', {'autocompact': 'off'}) is None
    assert spawn.autocompact_for('ticket', {'autocompact': None}) == 250_000
    assert spawn.autocompact_for('ticket', {}) == 250_000


def test_autocompact_env_sets_claude_only_and_never_overrides():
    assert spawn.autocompact_env({}, {'agent': 'claude', 'autocompact': 250_000}) == {'CLAUDE_CODE_AUTO_COMPACT_WINDOW': '250000'}
    assert spawn.autocompact_env({}, {'autocompact': 250_000}) == {'CLAUDE_CODE_AUTO_COMPACT_WINDOW': '250000'}
    assert spawn.autocompact_env({}, {'agent': 'claude', 'autocompact': None}) == {}
    assert spawn.autocompact_env({}, {'agent': 'codex', 'autocompact': 250_000}) == {}
    assert spawn.autocompact_env({}, {}) == {}
    hand = {'CLAUDE_CODE_AUTO_COMPACT_WINDOW': '123456'}
    assert spawn.autocompact_env(dict(hand), {'agent': 'claude', 'autocompact': 250_000}) == hand


def test_codex_gets_its_compaction_limit_as_a_flag():
    script = spawn.agent_script('codex', '', '', '/p.md', '', 250_000)
    assert script.startswith('codex -c model_auto_compact_token_limit=250000 -- ')
    assert 'auto_compact' not in spawn.agent_script('claude', '', '', '/p.md', '', 250_000)
    for bad in (None, 5, 2_000_000, '250000; rm -rf /', True):
        assert 'auto_compact' not in spawn.agent_script('codex', '', '', '/p.md', '', bad)
    assert 'model_auto_compact_token_limit=250000' in spawn.resume_script({'agent': 'codex', 'session_id': UUID, 'autocompact': 250_000})
    assert 'auto_compact' not in spawn.resume_script({'agent': 'claude', 'session_id': UUID, 'autocompact': 250_000})


def test_start_agent_gives_claude_its_compaction_window_and_records_it(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.delenv('CLAUDE_CODE_AUTO_COMPACT_WINDOW', raising=False)
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    monkeypatch.setattr(spawn, '_create_detached', lambda name, cwd, layout_file, env: seen.update(env))
    monkeypatch.setattr(spawn, 'watch_trust', lambda name, cwd: None)
    spec = {'agent': 'claude', 'model': 'opus', 'permission_mode': 'auto', 'autocompact': 250_000}
    spawn.start_agent('s', str(tmp_path), spec, 'p')
    assert seen['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '250000'
    assert agent_state.read_spawn('s')['autocompact'] == 250_000
    seen.clear()
    spawn.start_agent('t', str(tmp_path), {**spec, 'autocompact': None}, 'p')
    assert 'CLAUDE_CODE_AUTO_COMPACT_WINDOW' not in seen


def test_restore_session_keeps_the_compaction_window(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.delenv('CLAUDE_CODE_AUTO_COMPACT_WINDOW', raising=False)
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    agent_state.write_spawn('s', {'agent': 'claude', 'autocompact': 250_000})
    monkeypatch.setattr(spawn, 'live_sessions', lambda: [])
    monkeypatch.setattr(spawn.subprocess, 'run', lambda *a, **k: None)
    monkeypatch.setattr(spawn, '_create_detached', lambda name, cwd, layout_file, env: seen.update(env))
    spawn.restore_session('s', str(tmp_path))
    assert seen['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '250000'
    seen.clear()
    spawn.restore_session('never-spawned', str(tmp_path))
    assert 'CLAUDE_CODE_AUTO_COMPACT_WINDOW' not in seen


def test_resume_json_carries_the_compaction_limit_for_codex(monkeypatch, tmp_path):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    agent_state.write_spawn('s', {'agent': 'codex', 'autocompact': 250_000})
    agent_state.record_agent_event('s', '1', 'codex', {'hook_event_name': 'Stop', 'session_id': UUID, 'cwd': '/w'}, 1)
    assert agent_state.read_resume('s')['autocompact'] == 250_000


@pytest.mark.asyncio
async def test_spawn_resolves_the_compaction_count_per_role_when_it_spawns(gateway, home):
    client, rt, started, repo = gateway
    for body in ({'prompt': 'a'}, {'prompt': 'b', 'workflow': 'pm'}):
        assert (await client.post('/api/sessions/boss/spawn', json=body)).status == 200
    settings_registry.update({'sessions.autocompact': '300k'})
    assert (await client.post('/api/sessions/boss/spawn', json={'prompt': 'c'})).status == 200
    assert [spec['autocompact'] for _, _, spec, _ in started] == [250_000, None, 300_000]


@pytest.mark.asyncio
async def test_doctor_shows_the_compaction_size_new_sessions_get(gateway, home):
    client, *_ = gateway
    assert (await (await client.get('/api/doctor')).json())['autocompact'] == {'worker': 250_000, 'pm': None}
    settings_registry.update({'sessions.autocompact': 'off', 'sessions.autocompact_pm': '1m'})
    assert (await (await client.get('/api/doctor')).json())['autocompact'] == {'worker': None, 'pm': 1_000_000}


def test_no_session_env_helper_adds_telemetry_settings(monkeypatch):
    """A session never gets a telemetry key from devbox. (A DEVBOX_TELEMETRY the gateway itself inherited is
    stripped by gateway_env; test_telemetry_pusher covers that.)"""
    for key in ('DEVBOX_TELEMETRY', 'DO_NOT_TRACK'):
        monkeypatch.delenv(key, raising=False)
    env = {}
    spawn.color_env(env)
    spawn.open_target_env(env)
    spawn.secrets_env(env)
    spawn.chrome_device_env(env)
    spawn.autocompact_env(env, {})
    assert not [k for k in env if k.startswith('DEVBOX_TELEMETRY') or k == 'DO_NOT_TRACK']
