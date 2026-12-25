import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('bump_agents', ROOT / 'scripts/bump_agents.py')
bump_agents = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bump_agents)

DOCKERFILE = '''FROM node:22
ARG CODEX_VERSION=0.160.0
ARG CLAUDE_VERSION=2.1.289
ARG OTHER_VERSION=1.2.3
RUN echo CLAUDE_VERSION=${CLAUDE_VERSION}
'''
KNOWN = ['PreToolUse', 'PostToolUse', 'Stop']


def test_pins_reads_both_arg_lines():
    assert bump_agents.pins(DOCKERFILE) == {'CLAUDE_VERSION': '2.1.289', 'CODEX_VERSION': '0.160.0'}


def test_a_missing_pin_is_an_error():
    with pytest.raises(SystemExit, match='CODEX_VERSION'):
        bump_agents.pins('ARG CLAUDE_VERSION=2.1.289\n')


@pytest.mark.parametrize('candidate,current,newer', [
    ('2.1.358', '2.1.289', True),
    ('2.1.100', '2.1.99', True),   # numeric, not string, order
    ('2.1.289', '2.1.289', False),
    ('2.1.288', '2.1.289', False),
    ('3.0.0', '2.9.9', True),
])
def test_is_newer(candidate, current, newer):
    assert bump_agents.is_newer(candidate, current) is newer


@pytest.mark.parametrize('version', ['2.1', '2.1.358-beta.1', 'latest', ''])
def test_only_plain_releases_compare(version):
    with pytest.raises(ValueError):
        bump_agents.is_newer(version, '2.1.289')


def test_set_pin_changes_only_its_own_arg_line():
    out = bump_agents.set_pin(DOCKERFILE, 'CLAUDE_VERSION', '2.1.358')
    assert out == DOCKERFILE.replace('ARG CLAUDE_VERSION=2.1.289', 'ARG CLAUDE_VERSION=2.1.358')


def test_claude_events_from_the_old_array():
    binary = b'xx["PreToolUse","PostToolUse","Stop"]yy'
    assert bump_agents.hook_events_claude(binary, KNOWN) == KNOWN


def test_claude_events_without_an_array_are_the_known_ones_the_binary_names():
    binary = b'PreToolUse\x00Stop\x00unrelated'
    assert bump_agents.hook_events_claude(binary, KNOWN) == ['PreToolUse', 'Stop']


def test_codex_events_come_from_the_schema_titles():
    binary = b'junk "title": "pre-tool-use.command.input" "title": "stop.command.input" "title": "pre-tool-use.command.input"'
    assert bump_agents.hook_events_codex(binary, KNOWN) == ['PreToolUse', 'Stop']


def test_known_events_are_the_ones_with_a_claude_cell():
    known = bump_agents.known_events(ROOT)
    assert 'PreToolUse' in known and 'PermissionRequest' in known
    assert 'Interrupt' not in known  # Codex only


def test_event_diff():
    assert bump_agents.event_diff(['A', 'B'], ['B', 'C']) == (['C'], ['A'])


def _fake_events(by_version):
    return lambda arg, version, work, known: by_version[version]


def _plan(latest, **kwargs):
    return bump_agents.plan(DOCKERFILE, latest, '.', KNOWN, date=lambda package, version: '2026-12-24', **kwargs)


def test_nothing_newer_plans_nothing():
    latest = {'CLAUDE_VERSION': '2.1.289', 'CODEX_VERSION': '0.160.0'}
    assert _plan(latest, events=_fake_events({})) == []


def test_only_the_pin_that_is_behind_is_planned():
    latest = {'CLAUDE_VERSION': '2.1.358', 'CODEX_VERSION': '0.160.0'}
    events = _fake_events({'2.1.289': ['PreToolUse'], '2.1.358': ['PreToolUse', 'Stop']})
    [change] = _plan(latest, events=events)
    assert (change['name'], change['old'], change['new'], change['date']) == ('Claude Code', '2.1.289', '2.1.358', '2026-12-24')
    assert change['events'] == (['Stop'], [])


def test_unreadable_binaries_leave_the_event_diff_unknown():
    latest = {'CLAUDE_VERSION': '2.1.358', 'CODEX_VERSION': '0.160.0'}
    [change] = _plan(latest, events=_fake_events({'2.1.289': None, '2.1.358': ['Stop']}))
    assert change['events'] is None


def test_the_pr_body_has_the_versions_the_event_diff_and_the_checklist():
    change = {'arg': 'CLAUDE_VERSION', 'name': 'Claude Code', 'old': '2.1.289', 'new': '2.1.358', 'date': '2026-12-24',
              'events': (['NewEvent'], ['OldEvent'])}
    body = bump_agents.pr_body([change])
    assert '## Claude Code 2.1.289 → 2.1.358 (released 2026-12-24)' in body
    assert '- added `NewEvent`' in body and '- removed `OldEvent`' in body
    assert 'Re-record the hook fixtures' in body and 'No auto-merge' in body


def test_the_pr_body_says_when_the_events_were_not_compared():
    change = {'arg': 'CODEX_VERSION', 'name': 'Codex', 'old': '0.160.0', 'new': '0.180.0', 'date': '', 'events': None}
    body = bump_agents.pr_body([change])
    assert 'not compared' in body and 'released' not in body


def test_branch_and_title_name_what_moved():
    changes = [{'name': 'Claude Code', 'new': '2.1.358'}, {'name': 'Codex', 'new': '0.180.0'}]
    assert bump_agents.branch_name(changes) == 'bump/agents-claude-2.1.358-codex-0.180.0'
    assert bump_agents.title(changes) == 'Bump Claude Code to 2.1.358 and Codex to 0.180.0'


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / 'Dockerfile').write_text(DOCKERFILE)
    (tmp_path / 'docs/reference').mkdir(parents=True)
    (tmp_path / 'docs/reference/hooks.md').write_text((ROOT / 'docs/reference/hooks.md').read_text())
    monkeypatch.setattr(bump_agents, 'binary_events', lambda *a: ['Stop'])
    monkeypatch.setattr(bump_agents, 'npm_release_date', lambda *a: '2026-12-24')
    return tmp_path


def _run(repo, monkeypatch, latest, capsys, *argv):
    monkeypatch.setattr(bump_agents, 'npm_latest', lambda package: latest[package])
    bump_agents.main([str(repo), *argv])
    return capsys.readouterr().out


LATEST_NEW = {'@anthropic-ai/claude-code': '2.1.358', '@openai/codex': '0.160.0'}


def test_main_rewrites_the_dockerfile_and_prints_the_outputs(repo, monkeypatch, capsys):
    out = _run(repo, monkeypatch, LATEST_NEW, capsys, '--body-file', str(repo / 'body.md'))
    assert out.splitlines() == ['bumped=true', 'branch=bump/agents-claude-2.1.358', 'title=Bump Claude Code to 2.1.358']
    assert (repo / 'Dockerfile').read_text() == DOCKERFILE.replace('2.1.289', '2.1.358')
    assert 'Claude Code 2.1.289 → 2.1.358' in (repo / 'body.md').read_text()


def test_main_dry_run_leaves_the_dockerfile(repo, monkeypatch, capsys):
    out = _run(repo, monkeypatch, LATEST_NEW, capsys, '--dry-run')
    assert out.startswith('bumped=true')
    assert (repo / 'Dockerfile').read_text() == DOCKERFILE


def test_main_is_quiet_when_current(repo, monkeypatch, capsys):
    latest = {'@anthropic-ai/claude-code': '2.1.289', '@openai/codex': '0.160.0'}
    assert _run(repo, monkeypatch, latest, capsys, '--body-file', str(repo / 'body.md')) == 'bumped=false\n'
    assert (repo / 'Dockerfile').read_text() == DOCKERFILE and not (repo / 'body.md').exists()


@pytest.fixture(scope='module')
def workflow():
    return yaml.safe_load((ROOT / '.github/workflows/bump-agents.yaml').read_text())


def test_the_workflow_runs_weekly_and_by_hand(workflow):
    triggers = workflow[True]  # PyYAML reads the bare key `on` as True
    assert triggers['schedule'][0]['cron'] and 'workflow_dispatch' in triggers


def test_the_workflow_opens_a_draft_with_the_pat_and_never_merges(workflow):
    text = (ROOT / '.github/workflows/bump-agents.yaml').read_text()
    assert workflow['permissions'] == {'contents': 'read'}
    assert workflow['jobs']['bump']['env']['GH_TOKEN'] == '${{ secrets.BUMP_PR_TOKEN }}'
    assert 'gh pr create --draft' in text
    assert 'merge' not in text.replace('--base main', '')
