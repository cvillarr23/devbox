"""Claude Code's TodoWrite, mirrored into the todo widget by the PostToolUse status hook."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.cli import devbox_status
from devbox.messaging import todo, widgets


@pytest.fixture(autouse=True)
def state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))


def call(action, **args):
    """The widget operation as the session's agent: what cli.widget_request reaches through the gateway."""
    if action == 'get':
        return widgets.read('s', args['widget'])
    try:
        return widgets.patch('s', args['widget'], args['ops'], 'agent', args.get('base_rev'))
    except (widgets.ItemConflict, widgets.RevConflict) as exc:
        raise RuntimeError(str(exc))


def mirror(todos):
    return todo.mirror_claude(call, todos)


def plan(*pairs):
    return [{'content': c, 'status': s, 'activeForm': c} for c, s in pairs]


def by_text(session='s'):
    return {i['text']: i for i in widgets.read(session, 'todo')['items']}


def tick(item, state):
    widgets.patch('s', 'todo', [{'op': 'update', 'id': item['id'], 'base_v': item['v'], 'fields': {'state': state}}], 'user')


def test_a_todowrite_adds_steps_and_follows_claudes_progress():
    mirror(plan(('a', 'in_progress'), ('b', 'pending')))
    assert {t: i['state'] for t, i in by_text().items()} == {'a': 'in_progress', 'b': 'pending'}
    mirror(plan(('a', 'completed'), ('b', 'in_progress')))
    assert {t: i['state'] for t, i in by_text().items()} == {'a': 'done', 'b': 'in_progress'}
    assert by_text()['a']['src'] == 'claude'


def test_a_user_tick_survives_a_todowrite_that_did_not_move_the_step():
    mirror(plan(('a', 'pending'), ('b', 'pending')))
    tick(by_text()['a'], 'done')
    mirror(plan(('a', 'pending'), ('b', 'in_progress')))
    assert by_text()['a']['state'] == 'done'
    assert by_text()['b']['state'] == 'in_progress'


def test_claude_moving_a_step_wins_over_an_earlier_tick():
    mirror(plan(('a', 'pending')))
    tick(by_text()['a'], 'done')
    mirror(plan(('a', 'in_progress')))
    assert by_text()['a']['state'] == 'in_progress'


def test_steps_without_src_are_never_touched_or_removed():
    widgets.patch('s', 'todo', [{'op': 'add', 'fields': {'text': 'mine', 'state': 'blocked'}}], 'agent')
    mirror(plan(('theirs', 'completed'), ('a', 'pending')))
    assert by_text()['mine']['state'] == 'blocked' and 'src' not in by_text()['mine']
    mirror([])
    assert 'mine' in by_text()


def test_a_dropped_step_is_removed_unless_someone_changed_it():
    mirror(plan(('keep', 'pending'), ('gone', 'pending')))
    tick(by_text()['keep'], 'blocked')
    mirror([])
    assert list(by_text()) == ['keep']
    assert by_text()['keep']['src'] == ''  # now a plain step: later TodoWrites leave it alone
    mirror(plan(('keep', 'completed')))
    assert [i['state'] for i in widgets.read('s', 'todo')['items'] if i['text'] == 'keep'] == ['blocked', 'done']


def test_claude_starting_a_step_parks_the_agents_own_in_progress_step():
    widgets.patch('s', 'todo', [{'op': 'add', 'fields': {'text': 'own', 'state': 'in_progress'}}], 'agent')
    mirror(plan(('a', 'in_progress')))
    assert by_text()['own']['state'] == 'pending' and by_text()['a']['state'] == 'in_progress'


def test_malformed_input_is_ignored():
    assert mirror('nope') == 0
    assert mirror([{'content': 5, 'status': 'pending'}, {'content': 'x', 'status': 'weird'}, 3]) == 0
    assert widgets.read('s', 'todo')['items'] == []


def test_a_new_step_lands_where_claudes_plan_puts_it():
    mirror(plan(('A', 'pending'), ('C', 'pending')))
    mirror(plan(('A', 'pending'), ('B', 'pending'), ('C', 'pending'), ('D', 'pending')))
    assert [i['text'] for i in widgets.read('s', 'todo')['items']] == ['A', 'B', 'C', 'D']


def test_a_reworded_step_is_detached_not_deleted_and_still_matches_its_claude_line():
    mirror(plan(('A', 'pending')))
    item = by_text()['A']
    widgets.patch('s', 'todo', [{'op': 'update', 'id': item['id'], 'base_v': item['v'], 'fields': {'text': 'A, reworded'}}], 'user')
    mirror(plan(('A', 'pending'), ('B', 'pending')))  # Claude did not move A: the user's words stay
    assert list(by_text()) == ['A, reworded', 'B']
    mirror(plan(('B', 'pending')))  # dropped while edited: kept as a plain step
    assert by_text()['A, reworded']['src'] == ''


def test_a_full_list_takes_a_replacement_because_removals_come_first():
    widgets.patch('s', 'todo', [{'op': 'add', 'fields': {'text': 'x%d' % n}} for n in range(widgets.MAX_ITEMS - 1)], 'agent')
    mirror(plan(('old', 'pending')))
    mirror(plan(('new', 'pending')))
    assert 'new' in by_text() and 'old' not in by_text()


def test_dropping_an_edited_started_step_still_parks_it():
    mirror(plan(('A', 'pending')))
    item = by_text()['A']
    widgets.patch('s', 'todo', [{'op': 'update', 'id': item['id'], 'base_v': item['v'], 'fields': {'state': 'in_progress'}}], 'agent')
    mirror(plan(('B', 'in_progress')))
    assert by_text()['A']['state'] == 'pending' and by_text()['B']['state'] == 'in_progress'


def test_a_concurrent_start_makes_the_mirror_retry_instead_of_leaving_two_in_progress(monkeypatch):
    widgets.patch('s', 'todo', [{'op': 'add', 'fields': {'text': 'p'}}, {'op': 'add', 'fields': {'text': 'q'}}], 'agent')
    racing = {'once': True}
    real = call

    def racy(action, **args):
        out = real(action, **args)
        if action == 'get' and racing.pop('once', False):
            item = by_text()['p']
            widgets.patch('s', 'todo', [{'op': 'update', 'id': item['id'], 'fields': {'state': 'in_progress'}}], 'agent')
        return out
    todo.mirror_claude(racy, plan(('c', 'in_progress')))
    states = [i['state'] for i in widgets.read('s', 'todo')['items'] if i['state'] == 'in_progress']
    assert len(states) == 1


def test_an_add_that_lands_after_the_read_makes_the_mirror_retry():
    racing = {'once': True}

    def racy(action, **args):
        out = call(action, **args)
        if action == 'get' and racing.pop('once', False):
            widgets.patch('s', 'todo', [{'op': 'add', 'fields': {'text': 'own', 'state': 'in_progress'}}], 'agent')
        return out
    todo.mirror_claude(racy, plan(('c', 'in_progress')))
    assert {i['text']: i['state'] for i in widgets.read('s', 'todo')['items']} == {'own': 'pending', 'c': 'in_progress'}


def test_two_mirrors_that_read_an_empty_list_do_not_both_add():
    stale = widgets.read('s', 'todo')
    todo.mirror_claude(call, plan(('c', 'pending')))
    reads = iter([stale])
    todo.mirror_claude(lambda a, **k: next(reads, None) or call(a, **k) if a == 'get' else call(a, **k), plan(('c', 'pending')))
    assert [i['text'] for i in widgets.read('s', 'todo')['items']] == ['c']


def test_the_hook_switches_to_the_relay_before_it_calls(monkeypatch):
    from devbox.cli import cli
    seen = []
    monkeypatch.setattr(cli, 'use_relay_without_socket', lambda: seen.append('relay'))
    monkeypatch.setattr(cli, 'invoke', lambda session, op, args: seen.append('invoke') or call(args.pop('action'), **args))
    devbox_status._mirror_todos('claude', {'hook_event_name': 'PostToolUse', 'tool_name': 'TodoWrite',
                                            'tool_input': {'todos': plan(('a', 'pending'))}}, 's')
    assert seen[0] == 'relay' and 'invoke' in seen


def test_only_claudes_posttooluse_todowrite_reaches_the_widget(monkeypatch):
    from devbox.cli import cli
    monkeypatch.setattr(cli, 'invoke', lambda session, op, args: call(args.pop('action'), **args))
    call_ = {'hook_event_name': 'PostToolUse', 'tool_name': 'TodoWrite', 'tool_input': {'todos': plan(('a', 'pending'))}}
    devbox_status._mirror_todos('codex', call_, 's')
    devbox_status._mirror_todos('claude', {**call_, 'hook_event_name': 'PreToolUse'}, 's')
    devbox_status._mirror_todos('claude', {**call_, 'tool_name': 'Bash'}, 's')
    assert widgets.read('s', 'todo')['items'] == []
    devbox_status._mirror_todos('claude', call_, 's')
    assert list(by_text()) == ['a']
