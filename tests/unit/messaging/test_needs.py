"""`devbox needs` and the needs_* MCP tools, run against a real runtime's widget operation."""
import asyncio
import io
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.cli import cli
from devbox.store import devbox_store as store
from devbox.cli import mcp_server
from devbox.messaging import needs
from devbox.messaging import widgets
from devbox.messaging import messages
from devbox.runtime import runtime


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
    as_session(monkeypatch, 'worker')
    return r


def as_session(monkeypatch, name, pane='0'):
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': name, 'pane': pane})


def run_cli(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, 'argv', ['cli.py', 'devbox', 'needs', *argv])
    monkeypatch.setattr(sys, 'stdin', io.StringIO(''))
    cli.main()
    return capsys.readouterr().out


async def inbox(rt, name):
    await asyncio.gather(*rt._notice_tasks)
    return [(m['from']['session'], m['kind'], m['body']) for m in messages.inbox(name)]


@pytest.mark.asyncio
async def test_an_agent_adds_the_user_ticks_the_agent_hears_and_list_shows_it_done(rt, monkeypatch, capsys):
    out = run_cli(monkeypatch, capsys, 'add', 'Check the tab at phone width', '--kind', 'check',
                  '--link', 'https://devbox.local/ws/pm', '--command', 'devbox upgrade')
    assert out == 'added n1 (check)\n'
    listed = run_cli(monkeypatch, capsys, 'list')
    assert 'n1             [ ] check  Check the tab at phone width' in listed and 'command: devbox upgrade' in listed
    as_session(monkeypatch, 'pm')
    assert run_cli(monkeypatch, capsys, 'done', 'worker/n1', '--note', 'looks fine') == 'done: worker/n1\n'
    assert await inbox(rt, 'worker') == [('pm', 'update', 'needs n1 on worker: "Check the tab at phone width" '
                                                          'was changed (state: done, note: looks fine) by pm:0')]
    as_session(monkeypatch, 'worker')
    assert run_cli(monkeypatch, capsys, 'list') == 'Nothing needs the user.\n'
    done = json.loads(run_cli(monkeypatch, capsys, 'list', '--all', '--json'))
    assert done[0]['state'] == 'done' and done[0]['done_at']


@pytest.mark.asyncio
async def test_a_subtree_list_names_items_by_session_and_one_done_closes_a_key(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'add', 'Put the ESPN key in OpenBao', '--key', 'bao:espn')
    as_session(monkeypatch, 'core')
    run_cli(monkeypatch, capsys, 'add', 'ESPN key, please', '--key', 'bao:espn')
    run_cli(monkeypatch, capsys, 'add', 'Unrelated')
    as_session(monkeypatch, 'pm')
    found = json.loads(run_cli(monkeypatch, capsys, 'list', '--scope', 'subtree', '--json'))
    assert sorted((i['session'], i['id']) for i in found) == [('core', 'n1'), ('core', 'n2'), ('worker', 'n1')]
    assert run_cli(monkeypatch, capsys, 'done', 'core/n1') == 'done: core/n1, worker/n1\n'
    left = json.loads(run_cli(monkeypatch, capsys, 'list', '--scope', 'subtree', '--json'))
    assert [(i['session'], i['text']) for i in left] == [('core', 'Unrelated')]
    assert len(await inbox(rt, 'worker')) == 1 and len(await inbox(rt, 'core')) == 1


@pytest.mark.asyncio
async def test_merge_shares_a_key_and_dismiss_closes_the_group(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'add', 'Approve the plan')
    as_session(monkeypatch, 'core')
    run_cli(monkeypatch, capsys, 'add', 'Approve the store plan')
    as_session(monkeypatch, 'pm')
    assert run_cli(monkeypatch, capsys, 'merge', 'worker/n1', 'core/n1') == 'merged under key merge:worker/n1\n'
    assert run_cli(monkeypatch, capsys, 'dismiss', 'worker/n1') == 'dismissed: worker/n1, core/n1\n'


@pytest.mark.asyncio
async def test_an_item_outside_the_subtree_or_a_bad_name_is_refused(rt, monkeypatch, capsys):
    as_session(monkeypatch, 'pm')
    run_cli(monkeypatch, capsys, 'add', "the PM's own")
    as_session(monkeypatch, 'worker')
    with pytest.raises(ValueError, match='no needs item pm/n1'):
        run_cli(monkeypatch, capsys, 'done', 'pm/n1')
    with pytest.raises(ValueError, match='SESSION/ID'):
        run_cli(monkeypatch, capsys, 'done', 'worker/bad id')


@pytest.mark.asyncio
async def test_the_mcp_tools_add_list_and_close(rt):
    tools = mcp_server.tool_table()
    item = tools['needs_add']['handler']({'text': 'Run it on the Mac', 'command': 'make install'})
    assert (item['id'], item['kind'], item['command']) == ('n1', 'do', 'make install')
    assert [i['id'] for i in tools['needs_list']['handler']({})] == ['n1']
    closed = tools['needs_done']['handler']({'id': 'n1', 'state': 'dismissed'})
    assert closed[0]['state'] == 'dismissed'
    assert tools['needs_list']['handler']({}) == []
    assert tools['needs_list']['handler']({'all': True})[0]['state'] == 'dismissed'


@pytest.mark.asyncio
async def test_done_reports_the_items_as_stored_and_a_stale_group_conflicts(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'add', 'Approve', '--key', 'k')
    as_session(monkeypatch, 'core')
    run_cli(monkeypatch, capsys, 'add', 'Approve too', '--key', 'k')
    as_session(monkeypatch, 'pm')

    def call(action, session=None, **args):
        return rt.widget_command('pm', {'action': action, 'session': session or 'pm', 'pane': '0', **args})

    # Someone rekeys core/n1 after the subtree read the close is built from.
    real_items = needs.items

    def stale_items(call_, **kw):
        found = real_items(call_, **kw)
        rt.widget_command('core', {'action': 'patch', 'session': 'core', 'widget': 'needs', 'pane': '0',
                                   'ops': [{'op': 'update', 'id': 'n1', 'fields': {'key': 'other'}}]})
        return found

    monkeypatch.setattr(needs, 'items', stale_items)
    with pytest.raises(ValueError, match=r'core/n1 in core.*Already updated: worker/n1'):
        needs.close(call, 'pm', 'worker/n1')
    monkeypatch.setattr(needs, 'items', real_items)
    closed = needs.close(call, 'pm', 'worker/n1')
    assert [(i['session'], i['v'], 'done_at' in i) for i in closed] == [('worker', 2, True)]


@pytest.mark.asyncio
async def test_merge_names_each_item_once_and_a_member_rekeyed_since_the_read_conflicts(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'add', 'A', '--key', 'k')
    as_session(monkeypatch, 'core')
    run_cli(monkeypatch, capsys, 'add', 'B')
    as_session(monkeypatch, 'pm')

    def call(action, session=None, **args):
        return rt.widget_command('pm', {'action': action, 'session': session or 'pm', 'pane': '0', **args})

    assert needs.merge(call, 'pm', ['worker/n1', 'core/n1', 'core/n1'], key='k') == 'k'
    real_items = needs.items

    def stale_items(call_, **kw):
        found = real_items(call_, **kw)
        rt.widget_command('worker', {'action': 'patch', 'session': 'worker', 'widget': 'needs', 'pane': '0',
                                     'ops': [{'op': 'update', 'id': 'n1', 'fields': {'key': 'other'}}]})
        return found

    monkeypatch.setattr(needs, 'items', stale_items)
    with pytest.raises(ValueError, match=r'worker/n1 in worker.*Already updated: none'):
        needs.merge(call, 'pm', ['worker/n1', 'core/n1'], key='k')


def test_a_conflict_decoded_by_the_transport_still_names_the_session_and_the_committed_updates():
    calls = []

    def call(action, session=None, **args):
        if action == 'get':
            return {'items': [{'id': 'n1', 'v': 1, 'state': 'open', 'session': s} for s in ('a', 'b')]}
        calls.append(session)
        if session == 'b':
            raise RuntimeError('needs item n1 changed')
        return {'items': [{'id': 'n1', 'v': 2, 'state': 'done'}]}

    with pytest.raises(ValueError, match=r'in b \(needs item n1 changed\).*Already updated: a/n1'):
        needs.merge(call, 'pm', ['a/n1', 'b/n1'], key='k')
