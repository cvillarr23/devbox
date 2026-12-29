"""`devbox board` and the board_* MCP tools: a work manager's board, built from the tree and the widget store."""
import io
import json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.cli import cli
from devbox.widgets import board
from devbox.widgets import widgets
from devbox.store import devbox_store as store
from devbox.cli import mcp_server
from devbox.runtime import runtime

TREE = {'wm': None, 'pm-ui': 'wm', 'pm-api': 'wm', 'pm-docs': 'wm', 'ui-369': 'pm-ui', 'ui-368': 'pm-ui',
        'relay': 'ui-369', 'helper': 'relay', 'api-467': 'pm-api', 'scratch': 'wm'}


def node(name, **extra):
    children = sorted(c for c, p in TREE.items() if p == name)
    return {'name': name, 'title': '', 'parent': TREE.get(name) or '', 'children': children, 'kind': 'shell' if name == 'scratch' else '',
            'state': 'working', 'connection': 'connected', 'prompts': [], 'todo': {'done': 0, 'total': 0},
            'blockers': 0, 'needs_open': 0, 'prs': [], **extra}


def nodes(**overrides):
    found = {name: node(name) for name in TREE}
    for name, extra in overrides.items():
        found[name.replace('_', '-')] = {**found[name.replace('_', '-')], **extra}
    return found


@pytest_asyncio.fixture
async def rt(tmp_path, monkeypatch):
    """The TREE as live sessions; `cli.invoke` runs the widget and board operations as the detected session."""
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))  # never the developer's own default environment
    r = runtime.Runtime()
    for name in TREE:
        r.sessions[name] = {'name': name, 'port': 7697, 'connection': 'stopped', 'environment': 'local',
                            'target': {'type': 'local'}, 'cwd': str(tmp_path), 'started_at': 123}
    r.ensure = AsyncMock(side_effect=AssertionError('no terminals here'))
    r.save()
    for name, parent in TREE.items():
        if parent:
            store.set_parent(name, parent + ':0')
    store.update_meta('scratch', {'kind': 'shell'})
    r.tree = nodes()
    monkeypatch.setattr(r.hub, 'subtree', lambda root, depth=2: {n: v for n, v in r.tree.items() if n in _below(root, depth)})
    monkeypatch.setattr(cli, 'invoke', lambda session, op, args: _invoke(r, session, op, args))
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'wm', 'pane': '0'})
    return r


def _below(root, depth):
    found, level = {root}, [root]
    for _ in range(depth):
        level = [c for c, p in TREE.items() if p in level]
        found.update(level)
    return found


def _invoke(r, session, op, args):
    if op == 'board':
        return board.snapshot(session, r.hub.subtree(session, depth=10), list(r.sessions))
    return r.widget_command(session, args)


def run_cli(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, 'argv', ['cli.py', 'devbox', 'board', *argv])
    monkeypatch.setattr(sys, 'stdin', io.StringIO(''))
    cli.main()
    return capsys.readouterr().out


def add_need(session, text, kind='decide', key=None):
    fields = {'text': text, 'kind': kind, **({'key': key} if key else {})}
    return widgets.patch(session, 'needs', [{'op': 'add', 'fields': fields}], widgets.actor(session, '0'))['changes'][0]['after']


def efforts(shown):
    return [e['session'] for e in shown['efforts']]


@pytest.mark.asyncio
async def test_efforts_are_the_children_by_name_until_ordered_and_shells_are_left_out(rt):
    shown = await rt.operation('wm', 'board', {})
    assert efforts(shown) == ['pm-api', 'pm-docs', 'pm-ui']
    assert [e['priority'] for e in shown['efforts']] == [1, 2, 3]
    assert shown['rev'] == 0 and shown['items'] == [] and shown['stale'] == []


@pytest.mark.asyncio
async def test_an_effort_carries_its_pm_s_model_for_its_card(rt):
    model = {'id': 'claude-opus-5-5', 'via': 'Claude plan'}
    rt.tree = nodes(pm_ui={'model': model})
    shown = await rt.operation('wm', 'board', {})
    assert [e['model'] for e in shown['efforts']] == [None, None, model]


@pytest.mark.asyncio
async def test_order_puts_the_named_efforts_first_and_survives_a_new_runtime(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'order', 'pm-ui', 'pm-api')
    run_cli(monkeypatch, capsys, 'order', 'pm-docs')
    shown = json.loads(run_cli(monkeypatch, capsys, 'show', '--json'))
    assert efforts(shown) == ['pm-docs', 'pm-ui', 'pm-api']
    stored = widgets.read('wm', 'board')['items']
    assert [(i['kind'], i['effort'], i['uid']) for i in stored] == [
        ('effort', name, store.ensure_uid(name)) for name in ('pm-docs', 'pm-ui', 'pm-api')]
    # The records are files in the work manager's folder: a new gateway process reads the same order.
    again = runtime.Runtime()
    again.sessions = rt.sessions
    assert efforts(board.snapshot('wm', rt.tree, list(again.sessions))) == ['pm-docs', 'pm-ui', 'pm-api']


@pytest.mark.asyncio
async def test_a_reused_pm_name_does_not_inherit_the_old_pm_s_place(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'order', 'pm-ui')
    run_cli(monkeypatch, capsys, 'dep', 'add', 'pm-api', '--on', 'pm-ui', '--note', 'Needs-me keys')
    store.update_meta('pm-ui', {'uid': 'a-later-session'})  # pm-ui ended and a new session took the name
    shown = await rt.operation('wm', 'board', {})
    assert efforts(shown) == ['pm-api', 'pm-docs', 'pm-ui']
    assert shown['efforts'][0]['waits_on'] == []
    assert {i['kind'] for i in shown['stale']} == {'effort', 'dep'}
    assert shown['ended'] == ['pm-ui']  # the dep's waiting end, pm-api, is still live
    assert 'Ended: pm-ui (their board entries are dropped by the next board order or dep)' in board.lines(shown)
    run_cli(monkeypatch, capsys, 'order', 'pm-docs')
    assert [i['effort'] for i in widgets.read('wm', 'board')['items']] == ['pm-docs']


@pytest.mark.asyncio
async def test_deps_add_renote_and_remove(rt, monkeypatch, capsys):
    out = run_cli(monkeypatch, capsys, 'dep', 'add', 'pm-api', '--on', 'pm-ui', '--note', 'Needs-me keys (#369)')
    assert '   waits on pm-ui: Needs-me keys (#369)' in out.splitlines()
    run_cli(monkeypatch, capsys, 'dep', 'add', 'pm-api', '--on', 'pm-ui', '--note', 'keys')
    deps = [i for i in widgets.read('wm', 'board')['items'] if i['kind'] == 'dep']
    assert [(d['effort'], d['on'], d['note']) for d in deps] == [('pm-api', 'pm-ui', 'keys')]
    shown = await rt.operation('wm', 'board', {})
    assert shown['efforts'][0]['waits_on'] == [{'id': deps[0]['id'], 'session': 'pm-ui', 'title': '', 'note': 'keys'}]
    run_cli(monkeypatch, capsys, 'dep', 'rm', 'pm-api', '--on', 'pm-ui')
    assert widgets.read('wm', 'board')['items'] == []
    with pytest.raises(ValueError, match='pm-api does not wait on pm-ui'):
        board.dep(cli.board_request, cli.widget_request, 'remove', 'pm-api', 'pm-ui')
    with pytest.raises(ValueError, match='cannot wait on itself'):
        board.dep(cli.board_request, cli.widget_request, 'add', 'pm-ui', 'pm-ui')


@pytest.mark.asyncio
async def test_a_name_that_is_not_an_effort_is_refused_before_anything_is_written(rt):
    with pytest.raises(ValueError, match=r"not an effort on wm's board: ui-369, scratch \(efforts: pm-api, pm-docs, pm-ui\)"):
        board.order(cli.board_request, cli.widget_request, ['pm-ui', 'ui-369', 'scratch'])
    with pytest.raises(ValueError, match='name each effort once'):
        board.order(cli.board_request, cli.widget_request, ['pm-ui', 'pm-ui'])
    assert widgets.read('wm', 'board')['rev'] == 0


@pytest.mark.asyncio
async def test_a_board_that_changed_since_the_read_is_not_overwritten(rt, monkeypatch):
    stale = cli.board_request()
    board.order(cli.board_request, cli.widget_request, ['pm-docs'])
    with pytest.raises(ValueError, match='the board changed meanwhile'):
        board.order(lambda: stale, cli.widget_request, ['pm-ui'])
    assert [i['effort'] for i in widgets.read('wm', 'board')['items']] == ['pm-docs']


@pytest.mark.asyncio
async def test_other_write_errors_are_not_reported_as_a_conflict(rt):
    def broken(*args, **kwargs):
        raise RuntimeError('Cannot reach devbox')
    with pytest.raises(RuntimeError, match='Cannot reach devbox'):
        board.order(cli.board_request, broken, ['pm-ui'])


@pytest.mark.asyncio
async def test_roll_ups_status_workers_and_prs(rt):
    widgets.set_items('pm-ui', 'status', [{'id': 'status', 'goal': 'Ship the store', 'state': 'Store (#13) in progress'}],
                      widgets.actor('pm-ui', '0'))
    add_need('ui-369', 'Check the phone tab', kind='check')
    add_need('relay', 'Pick a relay port')
    add_need('pm-api', 'Not counted on pm-ui')
    rt.tree = nodes(ui_369={'title': 'Needs me', 'state': 'waiting', 'todo': {'done': 3, 'total': 7}, 'needs_open': 1,
                            'prompts': [{'id': '0-4', 'type': 'permission'}],
                            'prs': [{'ref': 'acme/web#412', 'lifecycle': 'draft', 'url': 'https://github.com/acme/web/pull/412',
                                     'checks': 'PENDING'}]},
                    relay={'blockers': 1, 'todo': {'done': 0, 'total': 2}}, pm_ui={'title': 'devbox UI'})
    effort = next(e for e in (await rt.operation('wm', 'board', {}))['efforts'] if e['session'] == 'pm-ui')
    assert (effort['title'], effort['needs_open'], effort['prompts']) == ('devbox UI', 2, 1)
    assert effort['status']['state'] == 'Store (#13) in progress' and effort['status']['goal'] == 'Ship the store'
    assert [(w['session'], w['depth']) for w in effort['workers']] == [('ui-368', 1), ('ui-369', 1), ('relay', 2)]
    assert effort['workers'][1]['prs'] == [{'ref': 'acme/web#412', 'lifecycle': 'draft', 'url': 'https://github.com/acme/web/pull/412',
                                            'checks': 'PENDING'}]
    text = board.lines(await rt.operation('wm', 'board', {}), now=effort['status']['updated_at'] or 0)
    start = text.index('P3 devbox UI (pm-ui)  working  needs 3')
    assert text[start + 2:start + 5] == ['   - ui-368  working', '   - ui-369  waiting  todo 3/7  needs 2  acme/web#412 draft',
                                         '     - relay  working  todo 0/2  1 blocked']


@pytest.mark.asyncio
async def test_the_decision_list_groups_by_effort_priority_and_shared_key(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'order', 'pm-ui', 'pm-api')
    add_need('ui-369', 'Journal edits: append-only or rewrite?')
    add_need('pm-api', 'Ship the v2 API?', key='api-v2')
    add_need('api-467', 'Ship the v2 API?', key='api-v2')
    add_need('api-467', 'Not a decision', kind='do')
    add_need('wm', 'Kill pm-docs?')
    add_need('wm', 'Ship the v2 API?', key='api-v2')  # the same decision asked across efforts: one row, under pm-api
    rt.tree = nodes(relay={'prompts': [{'id': '0-2', 'type': 'plan'}]}, wm={'prompts': [{'id': '0-9', 'type': 'input'}]},
                    scratch={'prompts': [{'id': '0-1', 'type': 'permission'}]}, helper={'prompts': [{'id': '0-3', 'type': 'plan'}]})
    shown = await rt.operation('wm', 'board', {})
    groups = [(g['session'], [r['text'] for r in g['rows']], [p['session'] for p in g['prompts']]) for g in shown['decisions']]
    assert groups == [('pm-ui', ['Journal edits: append-only or rewrite?'], ['helper', 'relay']),
                      ('pm-api', ['Ship the v2 API?'], []),
                      (None, ['Kill pm-docs?'], ['wm'])]
    assert sorted(i['session'] for i in shown['decisions'][1]['rows'][0]['items']) == ['api-467', 'pm-api', 'wm']
    text = board.lines(shown)
    assert text[text.index('Decisions for you: 6'):] == [
        'Decisions for you: 6', '  pm-ui', '    ui-369/n1 Journal edits: append-only or rewrite?  [ui-369]',
        '    prompt: helper (plan)', '    prompt: relay (plan)',
        '  pm-api', '    pm-api/n1 Ship the v2 API? x3  [api-467, pm-api, wm]', '  across efforts', '    n1 Kill pm-docs?  [wm]',
        '    prompt: wm (input)']


@pytest.mark.asyncio
async def test_a_session_without_children_has_an_empty_board(rt, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'ui-368', 'pane': '0'})
    assert run_cli(monkeypatch, capsys, 'show') == 'ui-368 has no efforts yet: its children (PMs) show here once it has some.\n'


@pytest.mark.asyncio
async def test_the_mcp_tools(rt):
    shown = mcp_server.board_order({'sessions': ['pm-ui']})
    assert efforts(shown)[0] == 'pm-ui'
    shown = mcp_server.board_dep({'session': 'pm-ui', 'on': 'pm-api', 'note': 'API'})
    assert shown['efforts'][0]['waits_on'][0]['note'] == 'API'
    shown = mcp_server.board_dep({'action': 'remove', 'session': 'pm-ui', 'on': 'pm-api'})
    assert shown['efforts'][0]['waits_on'] == []
    assert efforts(mcp_server.board_show({})) == ['pm-ui', 'pm-api', 'pm-docs']
    with pytest.raises(ValueError, match='sessions must be a non-empty list'):
        mcp_server.board_order({'sessions': 'pm-ui'})
    names = [t[0] for t in mcp_server._tools()]
    assert {'board_show', 'board_order', 'board_dep'} <= set(names)


def test_board_ships_to_remote_targets():
    from devbox.install import bootstrap
    assert 'devbox/widgets/board.py' in bootstrap.BUNDLE_APP_FILES


@pytest.mark.asyncio
async def test_counts_cover_the_whole_subtree_while_worker_lines_stop_two_levels_down(rt):
    add_need('helper', 'Pick a port')
    rt.tree = nodes(helper={'prompts': [{'id': '0-1', 'type': 'plan'}]})
    effort = next(e for e in (await rt.operation('wm', 'board', {}))['efforts'] if e['session'] == 'pm-ui')
    assert (effort['needs_open'], effort['prompts']) == (1, 1)
    assert 'helper' not in [w['session'] for w in effort['workers']]


@pytest.mark.asyncio
async def test_a_live_pm_briefly_off_the_tree_keeps_its_place(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'order', 'pm-ui', 'pm-api')
    run_cli(monkeypatch, capsys, 'dep', 'add', 'pm-api', '--on', 'pm-ui')
    rt.tree = nodes(wm={'children': ['pm-api', 'pm-docs', 'scratch']})  # pm-ui detached; the hub has not seen it come back
    shown = await rt.operation('wm', 'board', {})
    assert shown['stale'] == [] and shown['ended'] == []
    run_cli(monkeypatch, capsys, 'order', 'pm-docs')
    stored = widgets.read('wm', 'board')['items']
    assert [(i['kind'], i['effort']) for i in stored] == [('effort', 'pm-docs'), ('effort', 'pm-ui'), ('effort', 'pm-api'), ('dep', 'pm-api')]


@pytest.mark.asyncio
async def test_a_board_read_never_recreates_an_ending_pm_s_folder(rt):
    import shutil
    shutil.rmtree(store.session_dir('pm-docs'))  # killed and archived; the hub and the runtime have not caught up
    shown = await rt.operation('wm', 'board', {})
    assert not os.path.exists(store.session_dir('pm-docs'))
    assert next(e for e in shown['efforts'] if e['session'] == 'pm-docs')['uid'] == ''
    with pytest.raises(ValueError, match='pm-docs has no session uid'):
        board.order(cli.board_request, cli.widget_request, ['pm-docs'])
    assert not os.path.exists(store.session_dir('pm-docs'))


@pytest.mark.asyncio
async def test_a_board_with_no_efforts_still_shows_its_decisions(rt, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'ui-368', 'pane': '0'})
    add_need('ui-368', 'Handed-up question')
    out = run_cli(monkeypatch, capsys, 'show')
    assert 'Decisions for you: 1' in out and 'Handed-up question' in out


@pytest.mark.asyncio
async def test_a_subtree_read_of_the_board_keeps_each_entry_s_effort(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'dep', 'add', 'pm-api', '--on', 'pm-ui')
    doc = await rt.operation('wm', 'widget', {'action': 'get', 'widget': 'board', 'scope': 'subtree'})
    assert [(i['session'], i['effort'], i['on']) for i in doc['items']] == [('wm', 'pm-api', 'pm-ui')]


@pytest.mark.asyncio
async def test_scratch_shells_stay_off_the_board_as_they_stay_out_of_devbox_needs(rt):
    add_need('scratch', 'Asked from a shell')
    rt.tree = nodes(scratch={'prompts': [{'id': '0-1', 'type': 'permission'}]})
    shown = await rt.operation('wm', 'board', {})
    assert shown['decisions'] == []
    assert all(i['session'] != 'scratch' for i in cli.widget_request('get', widget='needs', scope='subtree')['items'])


@pytest.mark.asyncio
async def test_a_board_read_never_recreates_the_work_manager_s_folder(rt):
    import shutil
    shutil.rmtree(store.session_dir('wm'))  # the work manager itself was just archived
    board.snapshot('wm', rt.tree, list(rt.sessions))
    assert not os.path.exists(store.session_dir('wm'))


@pytest.mark.asyncio
async def test_a_do_item_sharing_a_decision_s_key_joins_its_row(rt):
    add_need('pm-api', 'Pick the v2 date?', key='api-v2')
    add_need('api-467', 'Tell us the v2 date', kind='do', key='api-v2')
    add_need('api-467', 'Unrelated do', kind='do')
    shown = await rt.operation('wm', 'board', {})
    [group] = shown['decisions']
    assert [(i['session'], i['kind']) for i in group['rows'][0]['items']] == [('pm-api', 'decide'), ('api-467', 'do')]


@pytest.mark.asyncio
async def test_a_joined_do_item_of_a_higher_priority_effort_moves_the_row_up(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'order', 'pm-ui', 'pm-api')
    add_need('pm-api', 'Ship the v2 API?', key='api-v2')
    add_need('ui-369', 'Tell us the v2 date', kind='do', key='api-v2')
    shown = await rt.operation('wm', 'board', {})
    assert [(g['session'], [r['text'] for r in g['rows']]) for g in shown['decisions']] == [('pm-ui', ['Ship the v2 API?'])]
