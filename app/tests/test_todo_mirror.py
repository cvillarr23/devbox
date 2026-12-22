"""Claude Code's TodoWrite, mirrored into the todo widget by the PostToolUse status hook."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devbox.cli import devbox_status
from devbox.messaging import todo, widgets


@pytest.fixture(autouse=True)
def state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))


def plan(*pairs):
    return [{'content': c, 'status': s, 'activeForm': c} for c, s in pairs]


def by_text(session='s'):
    return {i['text']: i for i in widgets.read(session, 'todo')['items']}


def tick(item, state):
    widgets.patch('s', 'todo', [{'op': 'update', 'id': item['id'], 'base_v': item['v'], 'fields': {'state': state}}], 'user')


def test_a_todowrite_adds_steps_and_follows_claudes_progress():
    todo.mirror_claude('s', plan(('a', 'in_progress'), ('b', 'pending')))
    assert {t: i['state'] for t, i in by_text().items()} == {'a': 'in_progress', 'b': 'pending'}
    todo.mirror_claude('s', plan(('a', 'completed'), ('b', 'in_progress')))
    assert {t: i['state'] for t, i in by_text().items()} == {'a': 'done', 'b': 'in_progress'}
    assert by_text()['a']['src'] == 'claude'


def test_a_user_tick_survives_a_todowrite_that_did_not_move_the_step():
    todo.mirror_claude('s', plan(('a', 'pending'), ('b', 'pending')))
    tick(by_text()['a'], 'done')
    todo.mirror_claude('s', plan(('a', 'pending'), ('b', 'in_progress')))
    assert by_text()['a']['state'] == 'done'
    assert by_text()['b']['state'] == 'in_progress'


def test_claude_moving_a_step_wins_over_an_earlier_tick():
    todo.mirror_claude('s', plan(('a', 'pending')))
    tick(by_text()['a'], 'done')
    todo.mirror_claude('s', plan(('a', 'in_progress')))
    assert by_text()['a']['state'] == 'in_progress'


def test_steps_without_src_are_never_touched_or_removed():
    widgets.patch('s', 'todo', [{'op': 'add', 'fields': {'text': 'mine', 'state': 'blocked'}}], 'agent')
    todo.mirror_claude('s', plan(('theirs', 'completed'), ('a', 'pending')))
    assert by_text()['mine']['state'] == 'blocked' and 'src' not in by_text()['mine']
    todo.mirror_claude('s', [])
    assert 'mine' in by_text()


def test_a_dropped_step_is_removed_unless_someone_changed_it():
    todo.mirror_claude('s', plan(('keep', 'pending'), ('gone', 'pending')))
    tick(by_text()['keep'], 'blocked')
    todo.mirror_claude('s', [])
    assert list(by_text()) == ['keep']
    assert by_text()['keep']['src'] == ''  # now a plain step: later TodoWrites leave it alone
    todo.mirror_claude('s', plan(('keep', 'completed')))
    assert [i['state'] for i in widgets.read('s', 'todo')['items'] if i['text'] == 'keep'] == ['blocked', 'done']


def test_claude_starting_a_step_parks_the_agents_own_in_progress_step():
    widgets.patch('s', 'todo', [{'op': 'add', 'fields': {'text': 'own', 'state': 'in_progress'}}], 'agent')
    todo.mirror_claude('s', plan(('a', 'in_progress')))
    assert by_text()['own']['state'] == 'pending' and by_text()['a']['state'] == 'in_progress'


def test_malformed_input_is_ignored():
    assert todo.mirror_claude('s', 'nope') == 0
    assert todo.mirror_claude('s', [{'content': 5, 'status': 'pending'}, {'content': 'x', 'status': 'weird'}, 3]) == 0
    assert widgets.read('s', 'todo')['items'] == []


def test_only_claudes_posttooluse_todowrite_reaches_the_widget():
    call = {'hook_event_name': 'PostToolUse', 'tool_name': 'TodoWrite', 'tool_input': {'todos': plan(('a', 'pending'))}}
    devbox_status._mirror_todos('codex', call, 's')
    devbox_status._mirror_todos('claude', {**call, 'hook_event_name': 'PreToolUse'}, 's')
    devbox_status._mirror_todos('claude', {**call, 'tool_name': 'Bash'}, 's')
    assert widgets.read('s', 'todo')['items'] == []
    devbox_status._mirror_todos('claude', call, 's')
    assert list(by_text()) == ['a']
