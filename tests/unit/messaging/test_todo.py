"""`devbox todo` and the todo_* MCP tools, run against a real runtime's widget operation."""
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
from devbox.messaging import todo
from devbox.messaging import widgets
from devbox.messaging import messages
from devbox.runtime import runtime


@pytest_asyncio.fixture
async def rt(tmp_path, monkeypatch):
    """pm with children worker and core; `cli.invoke` runs the widget operation as the detected session."""
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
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
    monkeypatch.setattr(sys, 'argv', ['cli.py', 'devbox', 'todo', *argv])
    monkeypatch.setattr(sys, 'stdin', io.StringIO(''))
    cli.main()
    return capsys.readouterr().out


def states(rt, session='worker'):
    return {i['id']: i['state'] for i in widgets.read(session, 'todo')['items']}


@pytest.mark.asyncio
async def test_plan_progress_and_one_step_in_progress(rt, monkeypatch, capsys):
    assert run_cli(monkeypatch, capsys, 'add', 'Write the store') == 'added t1 (pending)\n'
    run_cli(monkeypatch, capsys, 'add', 'Wire the CLI')
    run_cli(monkeypatch, capsys, 'add', 'Ship it', '--start')
    assert states(rt) == {'t1': 'pending', 't2': 'pending', 't3': 'in_progress'}
    assert run_cli(monkeypatch, capsys, 'start', 't1') == 't1: in_progress\n'
    assert states(rt) == {'t1': 'in_progress', 't2': 'pending', 't3': 'pending'}  # t3 was parked
    run_cli(monkeypatch, capsys, 'done', '1')  # by position
    assert states(rt)['t1'] == 'done'
    out = run_cli(monkeypatch, capsys, 'list')
    assert out.splitlines()[0] == '1/3 done' and '[x] Write the store' in out
    assert widgets.counters('worker')['todo'] == {'done': 1, 'total': 3}


@pytest.mark.asyncio
async def test_block_keeps_the_reason_and_complete_leaves_blockers(rt, monkeypatch, capsys):
    for text in ('a', 'b', 'c'):
        run_cli(monkeypatch, capsys, 'add', text)
    run_cli(monkeypatch, capsys, 'block', 't2', '--reason', 'needs the API key')
    assert 'blocked: needs the API key' in run_cli(monkeypatch, capsys, 'list')
    assert run_cli(monkeypatch, capsys, 'complete') == 'completed 2; still blocked: t2\n'
    assert states(rt) == {'t1': 'done', 't2': 'blocked', 't3': 'done'}
    assert widgets.counters('worker')['blockers'] == 1


@pytest.mark.asyncio
async def test_a_step_the_user_changed_since_the_read_is_not_overwritten(rt, monkeypatch):
    todo.add(cli.widget_request, 'a')
    real_items = todo.items

    def stale(call):
        found = real_items(call)
        widgets.patch('worker', 'todo', [{'op': 'update', 'id': 't1', 'fields': {'state': 'done'}}], widgets.actor('user'))
        return found

    monkeypatch.setattr(todo, 'items', stale)
    with pytest.raises(ValueError, match='changed meanwhile'):
        todo.block(cli.widget_request, 't1', 'x')
    assert states(rt)['t1'] == 'done'


@pytest.mark.asyncio
async def test_an_unknown_step_names_how_to_refer_to_one(rt, monkeypatch):
    with pytest.raises(ValueError, match='no todo item t9'):
        todo.done(cli.widget_request, 't9')


@pytest.mark.asyncio
async def test_mcp_tools_share_the_logic(rt):
    item = mcp_server.todo_add({'text': 'plan', 'start': True})
    assert item['state'] == 'in_progress'
    assert mcp_server.todo_block({'id': item['id'], 'reason': 'stuck'})['note'] == 'stuck'
    assert mcp_server.todo_complete({}) == {'completed': [], 'still_blocked': [item['id']]}
    assert [i['id'] for i in mcp_server.todo_list({})] == [item['id']]


@pytest.mark.asyncio
async def test_two_starts_from_one_snapshot_leave_one_step_in_progress(rt, monkeypatch):
    for text in ('a', 'b'):
        todo.add(cli.widget_request, text)
    real_items = todo.items

    def raced(call):
        found = real_items(call)
        monkeypatch.setattr(todo, 'items', real_items)
        todo.start(call, 't2')  # another session starts t2 after this one read the list
        return found

    monkeypatch.setattr(todo, 'items', raced)
    with pytest.raises(ValueError, match='changed meanwhile'):
        todo.start(cli.widget_request, 't1')
    assert states(rt) == {'t1': 'pending', 't2': 'in_progress'}


@pytest.mark.asyncio
async def test_add_start_on_a_full_list_parks_nothing(rt, monkeypatch):
    todo.add(cli.widget_request, 'a', start=True)
    monkeypatch.setattr(widgets, 'MAX_ITEMS', 1)
    with pytest.raises(Exception):
        todo.add(cli.widget_request, 'b', start=True)
    assert states(rt) == {'t1': 'in_progress'}


@pytest.mark.asyncio
async def test_complete_reports_a_conflict_and_other_failures_pass_through(rt, monkeypatch):
    todo.add(cli.widget_request, 'a')
    real_items = todo.items

    def stale(call):
        found = real_items(call)
        widgets.patch('worker', 'todo', [{'op': 'update', 'id': 't1', 'fields': {'text': 'b'}}], widgets.actor('user'))
        return found

    monkeypatch.setattr(todo, 'items', stale)
    with pytest.raises(ValueError, match='changed meanwhile'):
        todo.complete(cli.widget_request)
    monkeypatch.setattr(todo, 'items', real_items)
    monkeypatch.setattr(widgets, 'MAX_ITEMS', 1)
    with pytest.raises(ValueError, match='^at most 1 items'):
        todo.add(cli.widget_request, 'c')
