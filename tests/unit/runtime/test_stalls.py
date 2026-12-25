import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.runtime import stalls

NOW = 1_000_000.0
DRAFT = [{'ref': 'acme/web#1', 'state': 'OPEN', 'draft': True, 'checks': 'SUCCESS'}]
READY = [{'ref': 'acme/web#1', 'state': 'OPEN', 'draft': False, 'checks': 'SUCCESS'}]
RED = [{'ref': 'acme/web#1', 'state': 'OPEN', 'draft': False, 'checks': 'FAILURE', 'failed': ['build']}]
CANCELLED = [{'ref': 'acme/web#1', 'state': 'OPEN', 'draft': False, 'checks': 'FAILURE', 'failed': []}]


def status(state, since=NOW, updated=None, stuck=None):
    agent = {'state': state, 'since': since, 'updated_at': since if updated is None else updated}
    return {'state': state, 'agents': [agent], **({'stuck': stuck} if stuck else {})}


def child(st, prs=(), reported=False, messaged=False):
    return {'status': st, 'prs': list(prs), 'reported': lambda: reported, 'messaged_since': lambda since: messaged}


def test_a_working_child_with_no_hook_event_for_20_minutes_is_stalled():
    assert stalls.stalled(child(status('working', NOW - 1200)), NOW) == ('working', NOW - 1200)
    assert stalls.stalled(child(status('working', NOW - 1199)), NOW) is None
    assert stalls.stalled(child(status('working', NOW - 5000, stuck={'since': 1})), NOW) is None  # reported as stuck


def test_an_idle_child_with_a_draft_pr_and_no_done_is_stalled_after_30_minutes():
    for state in ('idle', 'done'):
        assert stalls.stalled(child(status(state, NOW - 1800), DRAFT), NOW) == ('draft_idle', NOW - 1800)
    assert stalls.stalled(child(status('idle', NOW - 1799), DRAFT), NOW) is None
    assert stalls.stalled(child(status('idle', NOW - 1800), READY), NOW) is None
    assert stalls.stalled(child(status('idle', NOW - 1800), DRAFT, reported=True), NOW) is None
    assert stalls.stalled(child(status('idle', NOW - 1800)), NOW) is None


def test_a_child_inside_a_wait_or_watch_is_not_stalled_but_the_same_child_without_one_is():
    silent, resting = status('working', NOW - 5000), status('idle', NOW - 5000)
    assert stalls.stalled(child(silent), NOW) == ('working', NOW - 5000)
    assert stalls.stalled({**child(silent), 'waiting': True}, NOW) is None
    assert stalls.stalled(child(resting, DRAFT), NOW) == ('draft_idle', NOW - 5000)
    assert stalls.stalled({**child(resting, DRAFT), 'waiting': True}, NOW) is None


def test_the_tracker_seeds_then_reports_a_stall_once_and_its_end():
    tracker = stalls.Tracker()
    assert tracker.update({'a': child(status('working', NOW - 5000))}, NOW) == []  # the first update only seeds
    assert tracker.update({'b': child(status('working', NOW - 1300))}, NOW) == [
        ('stalled', 'b', {'action': 'opened', 'reason': 'working', 'since': NOW - 1300})]
    assert tracker.update({'b': child(status('working', NOW - 1300))}, NOW + 5) == []
    assert tracker.update({'b': child(status('working', NOW))}, NOW + 10) == [
        ('stalled', 'b', {'action': 'cleared', 'reason': 'working', 'since': NOW - 1300})]


def test_red_checks_the_child_gave_up_on_are_reported_once_per_red_spell():
    tracker = stalls.Tracker()
    tracker.update({}, NOW)
    resting = status('idle', NOW - 100)
    assert tracker.update({'a': child(resting, RED)}, NOW) == []  # red seen now
    assert tracker.update({'a': child(resting, RED)}, NOW + 599) == []
    assert tracker.update({'a': child(resting, RED)}, NOW + 600) == [
        ('ci_gave_up', 'a', {'ref': 'acme/web#1', 'since': NOW})]
    assert tracker.update({'a': child(resting, RED)}, NOW + 700) == []
    tracker.update({'a': child(resting, READY)}, NOW + 800)  # a push: the spell ends
    tracker.update({'a': child(resting, RED)}, NOW + 900)
    assert tracker.update({'a': child(resting, RED)}, NOW + 1500) == [
        ('ci_gave_up', 'a', {'ref': 'acme/web#1', 'since': NOW + 900})]


def test_a_cancelled_only_run_is_not_red_checks_to_give_up_on():
    tracker = stalls.Tracker()
    tracker.update({}, NOW)
    resting = status('idle', NOW - 100)
    assert tracker.update({'a': child(resting, CANCELLED)}, NOW) == []
    assert tracker.update({'a': child(resting, CANCELLED)}, NOW + 600) == []
    assert tracker.update({'a': child(resting, CANCELLED)}, NOW + 5000) == []


def test_a_child_that_works_or_messages_after_red_has_not_given_up():
    tracker = stalls.Tracker()
    tracker.update({}, NOW)
    tracker.update({'a': child(status('working', NOW), RED)}, NOW)
    assert tracker.update({'a': child(status('working', NOW + 900), RED)}, NOW + 900) == []
    assert tracker.update({'a': child(status('idle', NOW + 900), RED)}, NOW + 1400) == []  # idle only 500 s
    assert tracker.update({'a': child(status('idle', NOW + 900), RED, messaged=True)}, NOW + 2000) == []


def test_red_already_seen_at_the_first_update_is_never_reported():
    tracker = stalls.Tracker()
    tracker.update({'a': child(status('idle', NOW - 9000), RED)}, NOW)
    assert tracker.update({'a': child(status('idle', NOW - 9000), RED)}, NOW + 5000) == []
