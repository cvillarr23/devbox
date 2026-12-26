"""Claude Code's TodoWrite and Codex's update_plan, mirrored into the todo widget by the PostToolUse status hook."""
import json
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.cli import devbox_status
from devbox.widgets import todo, widgets


@pytest.fixture(autouse=True)
def state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))


def call(action, **args):
    """The widget operation as the session's agent: what cli.widget_request reaches through the gateway."""
    if action == 'get':
        return widgets.read('s', args['widget'])
    if action == 'list':
        return widgets.listing('s')
    try:
        return widgets.patch('s', args['widget'], args['ops'], 'agent', args.get('base_rev'))
    except (widgets.ItemConflict, widgets.RevConflict) as exc:
        raise RuntimeError(str(exc))


def mirror(todos):
    return todo.mirror_plan(call, 'claude', todos)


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
    todo.mirror_plan(racy, 'claude', plan(('c', 'in_progress')))
    states = [i['state'] for i in widgets.read('s', 'todo')['items'] if i['state'] == 'in_progress']
    assert len(states) == 1


def test_an_add_that_lands_after_the_read_makes_the_mirror_retry():
    racing = {'once': True}

    def racy(action, **args):
        out = call(action, **args)
        if action == 'get' and racing.pop('once', False):
            widgets.patch('s', 'todo', [{'op': 'add', 'fields': {'text': 'own', 'state': 'in_progress'}}], 'agent')
        return out
    todo.mirror_plan(racy, 'claude', plan(('c', 'in_progress')))
    assert {i['text']: i['state'] for i in widgets.read('s', 'todo')['items']} == {'own': 'pending', 'c': 'in_progress'}


def test_two_mirrors_that_read_an_empty_list_do_not_both_add():
    stale = widgets.read('s', 'todo')
    todo.mirror_plan(call, 'claude', plan(('c', 'pending')))
    reads = iter([stale])
    todo.mirror_plan(lambda a, **k: next(reads, None) or call(a, **k) if a == 'get' else call(a, **k), 'claude', plan(('c', 'pending')))
    assert [i['text'] for i in widgets.read('s', 'todo')['items']] == ['c']


def test_the_hook_switches_to_the_relay_before_it_calls(monkeypatch):
    from devbox.cli import cli
    seen = []
    monkeypatch.setattr(cli, 'use_relay_without_socket', lambda: seen.append('relay'))
    monkeypatch.setattr(cli, 'invoke', lambda session, op, args: seen.append('invoke') or call(args.pop('action'), **args))
    devbox_status._mirror_todos('claude', {'hook_event_name': 'PostToolUse', 'tool_name': 'TodoWrite',
                                            'tool_input': {'todos': plan(('a', 'pending'))}}, 's')
    assert seen[0] == 'relay' and 'invoke' in seen


def test_only_a_posttooluse_plan_reaches_the_widget(monkeypatch):
    from devbox.cli import cli
    monkeypatch.setattr(cli, 'invoke', lambda session, op, args: call(args.pop('action'), **args))
    call_ = {'hook_event_name': 'PostToolUse', 'tool_name': 'TodoWrite', 'tool_input': {'todos': plan(('a', 'pending'))}}
    devbox_status._mirror_todos('codex', call_, 's')
    devbox_status._mirror_todos('claude', {**call_, 'hook_event_name': 'PreToolUse'}, 's')
    devbox_status._mirror_todos('claude', {**call_, 'tool_name': 'Bash'}, 's')
    assert widgets.read('s', 'todo')['items'] == []
    devbox_status._mirror_todos('claude', call_, 's')
    assert list(by_text()) == ['a']


FIXTURES = Path(__file__).resolve().parents[2] / 'fixtures' / 'hooks' / 'codex-0.180'


def recorded_plan(name):
    """The recorded PostToolUse update_plan payload of the NAME flow."""
    events = [json.loads(line) for line in (FIXTURES / name).read_text().splitlines() if line]
    return next(e for e in events if e['hook_event_name'] == 'PostToolUse' and e.get('tool_name') == 'update_plan')


def update_plan(*pairs):
    return {'hook_event_name': 'PostToolUse', 'tool_name': 'update_plan',
            'tool_input': {'plan': [{'step': c, 'status': s} for c, s in pairs]}}


def hook(monkeypatch, payload, agent='codex', gateway=call):
    from devbox.cli import cli
    monkeypatch.setattr(cli, 'use_relay_without_socket', lambda: None)
    monkeypatch.setattr(cli, 'invoke', lambda session, op, args: gateway(args.pop('action'), **args))
    devbox_status._mirror_todos(agent, payload, 's')


def states():
    return {text: (i['state'], i['src']) for text, i in by_text().items()}


def test_a_recorded_codex_plan_reaches_the_widget(monkeypatch):
    payload = recorded_plan('plan-compact.jsonl')
    hook(monkeypatch, payload)
    steps = payload['tool_input']['plan']
    assert [i['text'] for i in widgets.read('s', 'todo')['items']] == [s['step'] for s in steps]
    assert {i['src'] for i in by_text().values()} == {'codex'}


def test_a_user_tick_survives_an_update_plan_that_did_not_move_the_step(monkeypatch):
    hook(monkeypatch, update_plan(('a', 'in_progress'), ('b', 'pending')))
    tick(by_text()['b'], 'done')
    hook(monkeypatch, update_plan(('a', 'completed'), ('b', 'pending')))
    assert states() == {'a': ('done', 'codex'), 'b': ('done', 'codex')}


def test_a_codex_subagents_own_plan_is_not_mirrored(monkeypatch):
    hook(monkeypatch, recorded_plan('subagent.jsonl'))
    assert widgets.read('s', 'todo')['items'] == []


def test_a_gateway_that_does_not_list_codex_is_not_sent_a_plan(monkeypatch):
    seen = []

    def older(action, **args):
        seen.append(action)
        listing = call(action, **args)
        if action == 'list':
            listing['widgets']['todo']['fields']['src']['choices'] = ['claude', '']
        return listing
    hook(monkeypatch, update_plan(('a', 'pending')), gateway=older)
    assert seen == ['list']


def test_each_agents_mirror_leaves_the_others_steps_alone(monkeypatch):
    mirror(plan(('claude step', 'pending')))
    hook(monkeypatch, update_plan(('codex step', 'pending')))
    mirror(plan(('claude step', 'completed')))
    assert states() == {'claude step': ('done', 'claude'), 'codex step': ('pending', 'codex')}


@pytest.mark.parametrize('tool_input', [None, 'x', {}, {'plan': 'x'}])
def test_a_malformed_update_plan_removes_nothing(monkeypatch, tool_input):
    hook(monkeypatch, update_plan(('a', 'pending')))
    hook(monkeypatch, {**update_plan(), 'tool_input': tool_input})
    assert list(by_text()) == ['a']


def test_an_empty_update_plan_clears_the_untouched_steps(monkeypatch):
    hook(monkeypatch, update_plan(('a', 'pending')))
    hook(monkeypatch, update_plan())
    assert widgets.read('s', 'todo')['items'] == []


LIMIT = 0.5


@pytest.fixture
def short_budget(monkeypatch):
    monkeypatch.setattr(devbox_status, 'MIRROR_SECONDS', LIMIT)


def timed(run):
    start = time.monotonic()
    run()
    return time.monotonic() - start


def mirror_event(agent='codex'):
    devbox_status._mirror_todos(agent, update_plan(('a', 'pending')) if agent == 'codex' else
                                {'hook_event_name': 'PostToolUse', 'tool_name': 'TodoWrite',
                                 'tool_input': {'todos': plan(('a', 'pending'))}}, 's')


@pytest.mark.parametrize('agent', ['claude', 'codex'])
def test_a_gateway_that_never_answers_costs_the_mirror_only_the_time_limit(monkeypatch, short_budget, agent):
    folder = tempfile.mkdtemp()  # tmp_path can be too long for a Unix socket
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(folder + '/s')
        server.listen()  # accepts into the backlog and never answers
        monkeypatch.setenv('DEVBOX_SOCKET', folder + '/s')
        monkeypatch.delenv('DEVBOX_REMOTE', raising=False)
        assert timed(lambda: mirror_event(agent)) < LIMIT + 1
    finally:
        server.close()
        shutil.rmtree(folder)


def test_an_unserved_relay_costs_the_mirror_only_the_time_limit_and_leaves_no_request(monkeypatch, short_budget, tmp_path):
    monkeypatch.setenv('DEVBOX_REMOTE', '1')
    monkeypatch.setenv('DEVBOX_SESSION', 's')
    assert timed(mirror_event) < LIMIT + 1
    assert list((tmp_path / 'state' / 'requests').iterdir()) == []


def slow_gateway(seen, seconds, only=None):
    def gateway(action, **args):
        seen.append(action)
        if only in (None, action):
            time.sleep(seconds)
        return call(action, **args)
    return gateway


def test_the_calls_of_one_mirror_share_the_time_limit(monkeypatch, short_budget):
    seen = []
    elapsed = timed(lambda: hook(monkeypatch, update_plan(('a', 'pending')), gateway=slow_gateway(seen, LIMIT * .7)))
    assert elapsed < LIMIT + .3 and 'patch' not in seen
    assert widgets.read('s', 'todo')['items'] == []


def test_the_gateway_is_asked_about_codex_only_until_it_says_yes(monkeypatch, short_budget):
    seen = []
    Path(devbox_status.store.session_dir('s')).mkdir(parents=True)  # a live session has its folder
    hook(monkeypatch, update_plan(('a', 'pending')), gateway=slow_gateway(seen, LIMIT * 2, only='get'))
    assert seen == ['list', 'get']
    seen.clear()
    hook(monkeypatch, update_plan(('a', 'pending')), gateway=slow_gateway(seen, 0))
    assert seen == ['get', 'patch']
    assert list(by_text()) == ['a']


def test_the_mirrors_time_limit_fits_inside_the_hooks():
    assert devbox_status.MIRROR_SECONDS < 5  # bootstrap registers PostToolUse with timeout 5


def test_a_hook_without_a_session_folder_mirrors_the_plan_and_creates_none(monkeypatch):
    """A killed agent's last hook must not bring its ended session back."""
    patches, counted = [], []
    monkeypatch.setattr(devbox_status.counter_spool, 'append_exception', lambda *args: counted.append(args))

    def elsewhere(action, **args):  # a gateway that keeps its state somewhere else
        if action == 'patch':
            patches.append(args['ops'])
        return widgets.listing('gateway') if action == 'list' else {'rev': 0, 'items': []}
    hook(monkeypatch, update_plan(('a', 'pending')), gateway=elsewhere)
    assert len(patches) == 1 and counted == []
    assert not Path(devbox_status.store.session_dir('s')).exists()
