"""`devbox journal`, `devbox handoff` and their MCP tools, run against a real runtime's widget operation."""
import io
import json
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.cli import cli
from devbox.store import devbox_store as store
from devbox.messaging import journal
from devbox.cli import mcp_server
from devbox.runtime import runtime
from devbox.messaging import widgets


@pytest_asyncio.fixture
async def rt(tmp_path, monkeypatch):
    """pm with children worker and core; `cli.invoke` runs the widget operation as the detected session."""
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    r = runtime.Runtime()
    for name in ('pm', 'worker', 'core'):
        r.sessions[name] = {'name': name, 'port': 7697, 'connection': 'stopped', 'environment': 'local',
                            'target': {'type': 'local'}, 'cwd': str(tmp_path), 'started_at': 123}
    r.ensure = AsyncMock(side_effect=AssertionError('no terminals here'))
    r.save()
    store.set_parent('worker', 'pm:0')
    store.set_parent('core', 'pm:0')
    monkeypatch.setattr(cli, 'invoke', lambda session, op, args: r.widget_command(session, args))
    monkeypatch.setattr(cli, '_origin_url', lambda: 'git@github.com:acme/widgets.git')
    as_session(monkeypatch, 'worker')
    return r


def as_session(monkeypatch, name, pane='0'):
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': name, 'pane': pane})


def run_cli(monkeypatch, capsys, *argv, stdin=''):
    monkeypatch.setattr(sys, 'argv', ['cli.py', 'devbox', *argv])
    monkeypatch.setattr(sys, 'stdin', io.StringIO(stdin))
    cli.main()
    return capsys.readouterr().out


def listed(monkeypatch, capsys, *argv):
    return json.loads(run_cli(monkeypatch, capsys, 'journal', 'list', '--json', *argv))


@pytest.mark.asyncio
async def test_each_type_added_from_the_cli_keeps_its_fields(rt, monkeypatch, capsys):
    adds = [
        ('note', ['Started on the store']),
        ('command', ['--command', 'node --test app/tests', '--output', '-']),
        ('link', ['Spike design', '--link', 'https://claude.ai/artifact/x']),
        ('pr', ['Journal store', '--pr', '412']),
        ('fix', ['Item-level PATCH', '--problem', 'Ticks raced the add', '--pr', 'o/r#9']),
        ('decision', ['Append-only edits', '--why', 'one writer per line', '--tags', 'store,journal']),
        ('release', ['v0.6.0 is live']),
        ('plan', ['Store, CLI, widget']), ('progress', ['Store done']), ('blocker', ['Relay has no op']),
        ('question', ['Rewrite or append?']), ('handoff', ['Done for today']),
    ]
    for kind, args in adds:
        out = run_cli(monkeypatch, capsys, 'journal', 'add', '--type', kind, *args, stdin='14 passing\n')
        assert out.startswith('added j') and out.endswith('(%s)\n' % kind)
    found = {e['type']: e for e in listed(monkeypatch, capsys)}
    assert set(found) == set(widgets.JOURNAL_TYPES)
    assert found['command']['command'] == 'node --test app/tests' and found['command']['output'] == '14 passing'
    assert found['pr']['pr'] == 'acme/widgets#412'
    assert (found['fix']['problem'], found['fix']['pr']) == ('Ticks raced the add', 'o/r#9')
    assert (found['decision']['why'], found['decision']['tags']) == ('one writer per line', 'store,journal')
    assert found['note']['added_by'] == {'session': 'worker', 'pane': '0', 'uid': store.ensure_uid('worker')}
    text = run_cli(monkeypatch, capsys, 'journal', 'list', '--type', 'fix')
    assert 'fix       worker:0       Item-level PATCH' in text and '    problem: Ticks raced the add' in text


@pytest.mark.asyncio
async def test_list_filters_by_type_author_and_time(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'progress', 'Store done')
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'decision', 'Append-only')
    widgets.patch('worker', 'journal', [{'op': 'add', 'fields': {'type': 'note', 'text': 'from the dashboard'}}],
                  widgets.actor(widgets.USER))
    journal.sync_pr('worker', 'o/r#5', 'https://github.com/o/r/pull/5', 'T', 'draft')
    assert [e['type'] for e in listed(monkeypatch, capsys, '--type', 'agent')] == ['progress']
    assert [e['text'] for e in listed(monkeypatch, capsys, '--author', 'user')] == ['from the dashboard']
    assert [e['type'] for e in listed(monkeypatch, capsys, '--author', 'auto')] == ['pr']
    assert [e['type'] for e in listed(monkeypatch, capsys, '--author', 'agent')] == ['progress', 'decision']
    assert len(listed(monkeypatch, capsys, '--since', '1h')) == 4
    assert listed(monkeypatch, capsys, '--since', '2999-01-01') == []
    assert [e['type'] for e in listed(monkeypatch, capsys, '--limit', '1')] == ['pr']
    with pytest.raises(ValueError, match='unknown journal type: nope'):
        run_cli(monkeypatch, capsys, 'journal', 'list', '--type', 'nope')


@pytest.mark.asyncio
async def test_an_ancestor_sees_its_subtree_curated_unless_it_asks_for_everything(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'progress', 'Store done')
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'fix', 'Item-level PATCH')
    as_session(monkeypatch, 'core')
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'blocker', 'Relay has no op')
    as_session(monkeypatch, 'pm')
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'note', 'PM scratch')
    curated = listed(monkeypatch, capsys, '--scope', 'curated')
    assert sorted((e['session'] or '', e['type']) for e in curated) == [('', 'note'), ('core', 'blocker'), ('worker', 'fix')]
    everything = listed(monkeypatch, capsys, '--scope', 'subtree')
    assert ('worker', 'progress') in [(e['session'], e['type']) for e in everything]
    assert 'worker/j2' in run_cli(monkeypatch, capsys, 'journal', 'list', '--scope', 'curated')


@pytest.mark.asyncio
async def test_a_handoff_replaces_the_status_block_and_show_reads_it_back(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'needs', 'add', 'Approve the release notes')
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'decision', 'Append-only edits')
    run_cli(monkeypatch, capsys, 'handoff', 'write', '--goal', 'Ship the journal', '--state', 'old')
    out = run_cli(monkeypatch, capsys, 'handoff', 'write', '--goal', 'Ship the journal', '--state', '-',
                  '--next', 'Widget', stdin='Store and CLI done\n')
    assert out == 'status written; journal entry j3\n'
    [status] = widgets.read('worker', 'status')['items']
    assert (status['id'], status['state'], status['next'], status['v']) == ('status', 'Store and CLI done', 'Widget', 2)
    entry = listed(monkeypatch, capsys, '--type', 'handoff')[-1]
    assert entry['text'] == ('**Goal:** Ship the journal\n\n**State:** Store and CLI done\n\n**Next:** Widget'
                             '\n\n1 open Needs-me item.')
    shown = run_cli(monkeypatch, capsys, 'handoff', 'show')
    assert '**State:** Store and CLI done' in shown and 'Approve the release notes' in shown
    assert 'decision  worker:0       Append-only edits' in shown
    with pytest.raises(ValueError, match='needs a goal'):
        run_cli(monkeypatch, capsys, 'handoff', 'write')


@pytest.mark.asyncio
async def test_a_status_block_too_long_for_its_journal_entry_is_refused_whole(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'handoff', 'write', '--goal', 'g' * 1000, '--state', 's' * 3000, '--next', 'n' * 3000)
    with pytest.raises(ValueError, match='state is longer than 3000'):
        run_cli(monkeypatch, capsys, 'handoff', 'write', '--state', 's' * 3001)
    [status] = widgets.read('worker', 'status')['items']
    assert status['v'] == 1 and len(listed(monkeypatch, capsys, '--type', 'handoff')) == 1


@pytest.mark.asyncio
async def test_an_agent_pr_entry_after_devbox_s_one_updates_it_instead_of_adding_a_second(rt, monkeypatch, capsys):
    journal.sync_pr('worker', 'acme/widgets#412', 'https://github.com/acme/widgets/pull/412', 'T', 'ready')
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'pr', 'The journal store', '--pr', '412')
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'fix', 'A fix in it', '--pr', '412')
    [pr] = listed(monkeypatch, capsys, '--type', 'pr')
    assert (pr['text'], pr['state'], pr['v']) == ('The journal store', 'ready', 2)
    assert len(listed(monkeypatch, capsys, '--type', 'fix')) == 1


@pytest.mark.asyncio
async def test_handoff_show_says_when_nothing_was_written(rt, monkeypatch, capsys):
    shown = run_cli(monkeypatch, capsys, 'handoff', 'show')
    assert 'No hand-off written yet' in shown and 'Nothing needs the user.' in shown and 'No journal entries.' in shown


@pytest.mark.asyncio
async def test_the_mcp_tools_add_list_and_hand_off(rt, monkeypatch):
    tools = mcp_server.tool_table()
    entry = tools['journal_add']['handler']({'type': 'fix', 'text': 'Fixed it', 'pr': '7', 'problem': 'Broke'})
    assert (entry['type'], entry['pr'], entry['problem']) == ('fix', 'acme/widgets#7', 'Broke')
    assert [e['id'] for e in tools['journal_list']['handler']({'type': 'fix'})] == [entry['id']]
    written = tools['handoff_write']['handler']({'goal': 'Ship', 'next': 'Widget'})
    assert written['status']['goal'] == 'Ship' and written['entry']['type'] == 'handoff'
    assert tools['handoff_show']['handler']({})['status']['next'] == 'Widget'


def test_sync_pr_adds_once_then_updates_the_newest_entry_for_the_ref(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    agent = widgets.actor('worker', '0')
    widgets.patch('worker', 'journal', [{'op': 'add', 'fields': {'type': 'fix', 'text': 'x', 'pr': 'o/r#5'}},
                                        {'op': 'add', 'fields': {'type': 'pr', 'text': 'My PR', 'pr': 'o/r#5'}}], agent)
    assert journal.sync_pr('worker', 'o/r#5', 'https://github.com/o/r/pull/5', 'T', 'ready')
    assert journal.sync_pr('worker', 'o/r#5', 'https://github.com/o/r/pull/5', 'T', 'ready') is None
    journal.sync_pr('worker', 'o/r#6', 'https://github.com/o/r/pull/6', 'Other', 'draft')
    fix, mine, other = widgets.read('worker', 'journal')['items']
    assert 'state' not in fix and (mine['text'], mine['state']) == ('My PR', 'ready')
    assert mine['updated_by'] == {'session': widgets.AUTO}
    assert (other['pr'], other['state'], other['added_by']) == ('o/r#6', 'draft', {'session': widgets.AUTO})


def test_sync_release_adds_one_entry_per_release_link(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    url = 'https://github.com/o/r/releases/tag/v1.0.0'
    assert journal.sync_release('worker', 'o/r#5', 'v1.0.0', url)
    assert journal.sync_release('worker', 'o/r#6', 'v1.0.0', url) is None
    [entry] = widgets.read('worker', 'journal')['items']
    assert (entry['type'], entry['text'], entry['pr'], entry['link']) == ('release', 'v1.0.0', 'o/r#5', url)


@pytest.mark.parametrize('value, origin, expected', [
    ('12', 'https://github.com/o/r.git', 'o/r#12'),
    ('#12', 'git@github.com:o/r.git', 'o/r#12'),
    ('12', None, '#12'),
    ('x/y#3', 'https://github.com/o/r', 'x/y#3'),
])
def test_pr_ref(value, origin, expected):
    assert journal.pr_ref(value, origin) == expected


def test_parse_since():
    now = 1_000_000
    assert journal.parse_since('90m', now) == now - 5400
    assert journal.parse_since('1w', now) == now - 7 * 86400
    assert journal.parse_since('2026-12-20', now) == time.mktime((2026, 12, 20, 0, 0, 0, 0, 0, -1))
    with pytest.raises(ValueError, match='--since takes'):
        journal.parse_since('yesterday', now)
