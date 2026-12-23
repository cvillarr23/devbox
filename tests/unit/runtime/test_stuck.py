"""Sessions stuck in an uninterruptible wait: the process-table walk, the threshold and recovery."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import proc_info  # noqa: E402
from devbox.runtime import stuck  # noqa: E402


@pytest.fixture
def procs(monkeypatch):
    """A fake process table {pid: (ppid, state)} and argv {pid: [..]}."""
    table, argv = {}, {}
    monkeypatch.setattr(proc_info, 'table', lambda: dict(table))
    monkeypatch.setattr(proc_info, 'argv', lambda pid: argv[pid])
    monkeypatch.setenv('DEVBOX_STUCK_AFTER', '600')
    table.update({10: (1, 'S'), 11: (10, 'S'), 12: (11, 'D')})
    argv.update({12: ['ls', '/mnt/share']})
    return table, argv


def working(pid=10):
    return {'s': [{'pane': '0', 'state': 'working', 'pid': pid}]}


def test_a_blocked_descendant_counts_only_after_the_threshold(procs):
    tracker = stuck.Tracker()
    assert tracker.update(working(), 1000) == {}
    assert tracker.update(working(), 1585) == {}
    record = tracker.update(working(), 1600)['s']
    assert record == {'since': 1000, 'pid': 12, 'state': 'D', 'command': 'ls /mnt/share'}


def test_recovery_clears_and_a_new_wait_starts_over(procs):
    table, _ = procs
    tracker = stuck.Tracker()
    tracker.update(working(), 1000)
    assert 's' in tracker.update(working(), 1700)
    table[12] = (11, 'S')
    assert tracker.update(working(), 1720) == {}
    table[12] = (11, 'D')
    assert tracker.update(working(), 1740) == {}  # the clock restarted


def test_idle_agents_are_never_sampled(procs, monkeypatch):
    monkeypatch.setattr(proc_info, 'table', lambda: pytest.fail('sampled'))
    assert stuck.Tracker().update({'s': [{'state': 'idle', 'pid': 10}]}, 1000) == {}


def test_samples_at_most_every_fifteen_seconds(procs, monkeypatch):
    calls = []
    monkeypatch.setattr(proc_info, 'table', lambda: calls.append(1) or {10: (1, 'S')})
    tracker = stuck.Tracker()
    for now in (1000, 1005, 1014, 1015):
        tracker.update(working(), now)
    assert len(calls) == 2


def test_the_agent_itself_may_be_the_blocker(procs):
    table, argv = procs
    table[10] = (1, 'U')
    argv[10] = ['claude']
    tracker = stuck.Tracker()
    tracker.update(working(), 1000)
    assert tracker.update(working(), 1700)['s']['pid'] == 10


def test_the_command_is_redacted_and_capped(procs):
    _, argv = procs
    argv[12] = ['curl', '-H', 'Authorization: Bearer ghp_' + 'a' * 40, 'x' * 400]
    tracker = stuck.Tracker()
    tracker.update(working(), 1000)
    command = tracker.update(working(), 1700)['s']['command']
    assert 'ghp_' not in command and len(command) <= stuck.COMMAND_CAP


def test_a_failing_sample_keeps_the_last_answer(procs, monkeypatch):
    tracker = stuck.Tracker()
    tracker.update(working(), 1000)
    tracker.update(working(), 1700)

    def broken():
        raise OSError('ps failed')
    monkeypatch.setattr(proc_info, 'table', broken)
    assert 's' in tracker.update(working(), 1800)


def test_the_live_table_lists_this_process():
    import os
    assert os.getpid() in proc_info.table()


def test_the_fake_proc_root_table(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_PROC_ROOT', str(tmp_path))
    (tmp_path / '7').mkdir()
    (tmp_path / '7' / 'stat').write_text('7 (my (cmd)) D 3 7 7 0 -1\n')
    (tmp_path / '8').mkdir()  # no stat: gone
    assert proc_info.table() == {7: (3, 'D')}
