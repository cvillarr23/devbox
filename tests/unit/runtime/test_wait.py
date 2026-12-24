"""devbox wait: the server-side wait over a fake runtime, the CLI loop and exit codes."""
import argparse
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.cli import cli
from devbox.store import devbox_store as store
from devbox.runtime import runtime


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    rt = runtime.Runtime()
    states = {}
    for name in ('boss', 'kid', 'other'):
        rt.sessions[name] = {'name': name, 'connection': 'connected', 'target': {'type': 'local'}}
    monkeypatch.setattr(store, 'children', lambda parent: ['kid'] if parent == 'boss' else [])
    monkeypatch.setattr(rt, 'status', lambda name: {'state': states.get(name, 'working')})
    rt.states = states
    return rt


@pytest.mark.asyncio
async def test_returns_when_state_reached(rt):
    rt.states['kid'] = 'done'
    result = await rt.operation('boss', 'wait', {'names': ['kid'], 'state': 'done', 'timeout': 5})
    assert result == {'reached': True, 'states': {'kid': 'done'}, 'unknown': []}


@pytest.mark.asyncio
async def test_wakes_on_change_and_times_out(rt):
    task = asyncio.create_task(rt.operation('boss', 'wait', {'names': ['kid'], 'state': 'done', 'timeout': 5}))
    await asyncio.sleep(.1)
    rt.states['kid'] = 'done'
    assert (await task)['reached'] is True
    rt.states['kid'] = 'working'
    result = await rt.operation('boss', 'wait', {'names': ['kid'], 'state': 'done', 'timeout': .2})
    assert result['reached'] is False and result['states'] == {'kid': 'working'}


@pytest.mark.asyncio
async def test_unknown_ended_and_refused(rt):
    assert (await rt.operation('boss', 'wait', {'names': ['nope'], 'state': 'done'}))['unknown'] == ['nope']
    del rt.sessions['kid']
    result = await rt.operation('boss', 'wait', {'names': ['kid'], 'state': 'ended', 'continuing': True})
    assert result['reached'] is True
    with pytest.raises(ValueError, match='not a child'):
        await rt.operation('boss', 'wait', {'names': ['other'], 'state': 'done'})
    assert (await rt.operation('boss', 'wait', {'names': ['other'], 'state': 'working'}, restricted=False))['reached']
    with pytest.raises(ValueError, match='itself'):
        await rt.operation('boss', 'wait', {'names': ['boss'], 'state': 'done'}, restricted=False)
    with pytest.raises(ValueError, match='state must be'):
        await rt.operation('boss', 'wait', {'names': ['kid'], 'state': 'busy'})


def test_client_loops_slices_until_reached(monkeypatch):
    calls = []
    answers = [{'reached': False, 'states': {'a': 'working'}, 'unknown': []},
               {'reached': True, 'states': {'a': 'done'}, 'unknown': []}]
    monkeypatch.setattr(cli, 'invoke', lambda caller, op, data: calls.append((caller, op, dict(data))) or answers.pop(0))
    result = cli.wait_sessions('boss', ['a'], 'done', timeout=100, clock=lambda: 0)
    assert result['reached'] and [c[2]['continuing'] for c in calls] == [False, True]
    assert calls[0][1] == 'wait' and calls[0][2]['timeout'] == 100


def test_client_stops_at_deadline(monkeypatch):
    ticks = iter([0, 0, 10, 10])
    monkeypatch.setattr(cli, 'invoke', lambda *a: {'reached': False, 'states': {'a': 'working'}, 'unknown': []})
    assert cli.wait_sessions('boss', ['a'], 'done', timeout=5, clock=lambda: next(ticks))['reached'] is False


def test_parse_duration():
    assert [cli.parse_duration(t) for t in ('90', '90s', '5m', '2h')] == [90, 90, 300, 7200]
    with pytest.raises(ValueError):
        cli.parse_duration('soon')


@pytest.mark.parametrize('result,code', [({'reached': True, 'states': {'a': 'done'}, 'unknown': []}, 0),
                                         ({'reached': False, 'states': {'a': 'working'}, 'unknown': []}, 1),
                                         ({'reached': False, 'states': {}, 'unknown': ['a']}, 2)])
def test_exit_codes(monkeypatch, result, code):
    monkeypatch.setattr(cli, 'current_session', lambda: {'session': 'boss'})
    monkeypatch.setattr(cli, 'wait_sessions', lambda *a: result)
    assert cli.run_wait(argparse.Namespace(names=['a'], state='done', timeout='1m')) == code


def test_other_errors_exit_3(monkeypatch):
    def refuse(*a):
        raise RuntimeError('x is not a child of boss')
    monkeypatch.setattr(cli, 'current_session', lambda: {'session': 'boss'})
    monkeypatch.setattr(cli, 'wait_sessions', refuse)
    assert cli.run_wait(argparse.Namespace(names=['x'], state='done', timeout=None)) == 3


def test_wait_ci_rejects_an_unknown_action(rt):
    with pytest.raises(ValueError, match='action must be'):
        rt.wait_ci('kid', {'action': 'remove', 'pr': 'o/r#5'})


def test_wait_ci_stores_the_uid_of_a_session_that_has_none_yet(rt):
    wait = rt.wait_ci('kid', {'pr': 'o/r#5'})['wait']
    assert wait['uid'] and wait['uid'] == store.ensure_uid('kid')


def watch_args(*argv):
    parser = argparse.ArgumentParser()
    cli.watch_parser(parser.add_subparsers(dest='command'))
    return parser.parse_args(['watch', *argv])


def test_devbox_watch_hands_a_run_watch_to_devbox_and_says_to_end_the_turn(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda *a: {'session': 'boss', 'pane': '1'})
    monkeypatch.setattr(cli, 'invoke', lambda *a: calls.append(a) or {
        'watch': {'ref': 'o/r', 'workflow': 'release', 'until': 'completed'}})
    cli.run_watch(watch_args('run', 'o/r', '--workflow', 'release', '--ref', 'v1.4.0', '--until', 'completed',
                             '--timeout', '30m'))
    assert calls == [('boss', 'watch', {'action': 'add', 'pane': '1', 'what': 'run', 'target': 'o/r',
                                        'until': 'completed', 'timeout': 1800.0, 'workflow': 'release',
                                        'ref': 'v1.4.0'})]
    assert 'when the next release run in o/r completes' in capsys.readouterr().out


def test_devbox_watch_lists_and_cancels_by_id(monkeypatch, capsys):
    answers = [{'watches': [{'id': 'a1', 'ref': 'o/r#5', 'watch': 'pr', 'until': 'merged', 'deadline': 0},
                            {'id': 'b2', 'ref': 'o/r#6', 'deadline': 0}]},
               {'cancelled': [{'id': 'a1'}]}]
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda *a: {'session': 'boss', 'pane': None})
    monkeypatch.setattr(cli, 'invoke', lambda *a: calls.append(a) or answers.pop(0))
    cli.run_watch(watch_args('list'))
    cli.run_watch(watch_args('cancel', 'a1'))
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith('a1  pr o/r#5 until merged') and out[1].startswith('b2  wait-ci o/r#6 until ci')
    assert out[2] == 'cancelled a1' and calls[-1][2]['ids'] == ['a1']


def test_devbox_watch_pr_needs_an_until():
    with pytest.raises(SystemExit):
        watch_args('pr', 'o/r#5')
