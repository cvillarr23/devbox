"""The attention model: each reason's level, causes resolving, Dismiss, Snooze and Seen bound to causes,
stalls, unreaped children, workflows and their steps, and PM roll-ups."""
import datetime
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.runtime import attention
from devbox.store import settings_registry

NOW = 100_000.0
STALL = 20 * 60


def node(**fields):
    base = {'name': 's', 'state': 'idle', 'agents': [], 'prompts': [], 'prs': [], 'children': [], 'parent': '',
            'parent_gone': False, 'kind': '', 'stuck': None, 'ci_wait': None, 'waiting_on': None, 'holding': False, 'blockers': 0, 'needs_open': 0,
            'work_item': None, 'todo': None, 'last_activity_at': NOW}
    return {**base, **fields}


def judge(n, record=None, levels=None, now=NOW, progress=None, below=()):
    ctx = attention.Context(now, STALL, levels, record, n.get('last_activity_at') if progress is None else progress)
    return attention.block(n, ctx, below)[0]


def prompt(kind, ident='0-1', created=NOW - 5):
    return {'id': ident, 'type': kind, 'created_at': created}


def pr(ref='acme/x#1', state='OPEN', lifecycle='ready', checks='SUCCESS', review=None, draft=False):
    return {'ref': ref, 'state': state, 'lifecycle': lifecycle, 'checks': checks, 'review': review, 'draft': draft,
            'updated_at': NOW - 60}


def act(n, record, action, now=NOW, **kw):
    ctx = attention.Context(now, STALL, None, record, n.get('last_activity_at'))
    return {**attention.apply(record, action, attention.hideable_keys(n, ctx), now, **kw),
            'rev': record.get('rev', 0) + 1}


def test_registry_lists_the_same_reasons_and_levels():
    assert settings_registry.ATTENTION_REASONS == tuple(attention.REASONS)
    assert settings_registry.ATTENTION_LEVELS == attention.LEVELS


@pytest.mark.parametrize('n, level, reason', [
    (node(state='waiting', prompts=[prompt('permission')]), 'needs', 'prompt'),
    (node(state='waiting', prompts=[prompt('question')]), 'needs', 'question'),
    (node(state='waiting', prompts=[prompt('plan')]), 'needs', 'plan'),
    (node(state='waiting', agents=[{'state': 'waiting', 'since': NOW - 3}]), 'needs', 'prompt'),
    (node(state='working', stuck={'since': NOW - 700}), 'needs', 'stuck'),
    (node(prs=[pr(checks='FAILURE', lifecycle='checks_failed')]), 'needs', 'ci_red'),
    (node(prs=[pr()]), 'needs', 'pr_ready'),
    (node(prs=[pr(lifecycle='merge_ready')]), 'needs', 'pr_ready'),
    (node(state='working', blockers=1), 'needs', 'blocked'),
    (node(needs_open=2), 'needs', 'needs_item'),
    (node(state='done', agents=[{'state': 'done', 'since': NOW - 60}]), 'check', 'done'),
    (node(state='working', last_activity_at=NOW - STALL), 'check', 'stalled'),
    (node(state='working'), 'ontrack', 'working'),
    (node(state='working', ci_wait={'ref': 'acme/x#1', 'since': NOW - 30}), 'ontrack', 'ci_wait'),
    (node(prs=[pr(checks='PENDING')]), 'ontrack', 'ci_wait'),
    (node(waiting_on={'ref': 'acme/x#9', 'kind': 'pr', 'since': NOW - 30}, holding=True), 'ontrack', 'waiting_on'),
    (node(prs=[pr(lifecycle='changes_requested', review='CHANGES_REQUESTED')]), 'ontrack', 'changes_requested'),
    (node(prs=[pr(draft=True, lifecycle='draft')]), 'idle', 'idle'),
    (node(), 'idle', 'idle'),
])
def test_each_reason_has_its_default_level(n, level, reason):
    found = judge(n)
    assert (found['level'], found['reason']) == (level, reason)


def test_the_most_urgent_reason_wins_and_names_its_cause():
    found = judge(node(state='waiting', prompts=[prompt('question', created=NOW - 9)],
                       prs=[pr(checks='PENDING')], blockers=1))
    assert found['level'] == 'needs' and found['reason'] == 'question'
    assert found['ref'] == '0-1' and found['since'] == NOW - 9


def test_settings_move_a_reason_to_another_level():
    stalled = node(state='working', last_activity_at=NOW - STALL)
    assert judge(stalled, levels={'stalled': 'needs'})['level'] == 'needs'
    done = node(state='done', agents=[{'state': 'done', 'since': NOW - 60}])
    assert (judge(done, levels={'done': 'idle'})['level'], judge(done, levels={'done': 'idle'})['reason']) == ('idle', 'done')
    assert settings_registry.parse_attention_levels(' stalled=needs, done=idle ') == {'stalled': 'needs', 'done': 'idle'}
    with pytest.raises(ValueError):
        settings_registry.parse_attention_levels('stalled=urgent')


@pytest.mark.parametrize('before, after', [
    (node(state='waiting', prompts=[prompt('permission')]), node(state='working')),       # prompt answered
    (node(prs=[pr()]), node(prs=[pr(state='MERGED', lifecycle='merged')])),                # PR merged
    (node(prs=[pr()]), node(prs=[pr(state='CLOSED', lifecycle='closed')])),                # PR closed
    (node(prs=[pr(checks='FAILURE')]), node(prs=[pr(checks='PENDING')])),                  # CI re-running
    (node(state='done', agents=[{'state': 'done', 'since': NOW - 60}]), node(state='working')),  # input sent
])
def test_attention_clears_when_its_cause_resolves(before, after):
    assert judge(before)['level'] in ('needs', 'check')
    assert judge(after)['level'] in ('ontrack', 'idle')


def test_ci_green_clears_ci_red():
    assert judge(node(prs=[pr(checks='FAILURE', lifecycle='checks_failed')]))['reason'] == 'ci_red'
    assert judge(node(prs=[pr(checks='SUCCESS', lifecycle='approved', review='APPROVED')]))['reason'] == 'pr_ready'
    assert judge(node(prs=[pr(state='MERGED', lifecycle='merged')]))['level'] == 'idle'


def test_dismiss_clears_now_and_a_new_cause_raises_again():
    asked = node(state='waiting', prompts=[prompt('permission', '0-1')])
    record = act(asked, {}, 'dismiss')
    assert judge(asked, record)['level'] == 'idle'
    again = node(state='waiting', prompts=[prompt('permission', '0-2')])
    assert judge(again, record)['reason'] == 'prompt'


def test_dismiss_hides_attention_but_not_being_on_track():
    n = node(state='working', blockers=1)
    record = act(n, {}, 'dismiss')
    assert record['dismissed'] == ['blocked']
    assert (judge(n, record)['level'], judge(n, record)['reason']) == ('ontrack', 'working')


def test_snooze_for_an_hour_returns_at_the_same_level():
    n = node(prs=[pr()])
    record = act(n, {}, 'snooze', until=attention.snooze_until('1h', NOW))
    hidden = judge(n, record)
    assert hidden['level'] == 'idle' and hidden['snoozed_until'] == NOW + 3600
    back = judge(n, record, now=NOW + 3600)
    assert (back['level'], back['reason']) == ('needs', 'pr_ready') and 'snoozed_until' not in back


def test_snooze_until_tomorrow_is_nine_in_the_morning():
    until = attention.snooze_until('tomorrow', NOW)
    moment = datetime.datetime.fromtimestamp(until)
    assert (moment.hour, moment.minute) == (9, 0)
    assert moment.date() == datetime.date.fromtimestamp(NOW) + datetime.timedelta(days=1)
    with pytest.raises(ValueError):
        attention.snooze_until(str(NOW - 1), NOW)
    with pytest.raises(ValueError):
        attention.snooze_until('soon', NOW)


def test_snooze_until_the_next_event():
    n = node(state='done', agents=[{'state': 'done', 'since': NOW - 60}], last_activity_at=NOW - 60)
    record = act(n, {}, 'snooze', next_event=True)
    hidden = judge(n, record)
    assert hidden['level'] == 'idle' and hidden['snooze_next_event'] is True
    assert judge({**n, 'last_activity_at': NOW + 1}, record)['level'] == 'check'


def test_seen_dims_and_keeps_the_level_and_unseen_undoes_it():
    n = node(state='done', agents=[{'state': 'done', 'since': NOW - 60}])
    record = act(n, {}, 'seen')
    found = judge(n, record)
    assert (found['level'], found['seen_at']) == ('check', NOW)
    assert 'seen_at' not in judge(n, act(n, record, 'unseen'))


def test_seen_does_not_carry_over_to_a_new_cause():
    n = node(state='done', agents=[{'state': 'done', 'since': NOW - 60}])
    record = act(n, {}, 'seen')
    later = node(state='done', agents=[{'state': 'done', 'since': NOW + 30}])
    assert 'seen_at' not in judge(later, record, now=NOW + 40)


def test_resolved_causes_are_pruned_so_they_raise_again_when_they_return():
    red = node(prs=[pr(checks='FAILURE', lifecycle='checks_failed')])
    record = act(red, {}, 'dismiss')
    green = node(prs=[pr(checks='SUCCESS', state='MERGED', lifecycle='merged')])
    ctx = attention.Context(NOW, STALL, None, record, NOW)
    _, active = attention.block(green, ctx)
    record = attention.pruned(record, active, green, NOW)
    assert record['dismissed'] == []
    assert judge(red, record)['reason'] == 'ci_red'
    assert attention.pruned(record, active, green, NOW) is None


def test_stall_starts_exactly_at_the_threshold():
    working = node(state='working')
    assert judge(working, progress=NOW - STALL + 1)['reason'] == 'working'
    found = judge(working, progress=NOW - STALL)
    assert (found['level'], found['reason'], found['since']) == ('check', 'stalled', NOW - STALL)


def test_progress_counts_hook_events_commits_and_todo_changes():
    n = node(last_activity_at=NOW - 3000,
             agents=[{'signals': {'checkpoints': [{'at': NOW - 100, 'kind': 'commit', 'text': 'x'}]}}])
    assert attention.progress_at(n) == NOW - 100
    assert attention.progress_at(n, todo_changed_at=NOW - 10) == NOW - 10
    assert attention.progress_at(node(last_activity_at=None)) is None


def test_a_done_child_is_unreaped_after_the_threshold_and_never_needs_you():
    child = node(state='done', parent='pm', agents=[{'state': 'done', 'since': NOW - 60}])
    assert judge(child)['reason'] == 'done'
    found = judge(child, now=NOW - 60 + STALL)
    assert (found['level'], found['reason']) == ('check', 'unreaped')
    assert judge(child, now=NOW + 86400)['level'] == 'check'
    assert judge({**child, 'parent_gone': True}, now=NOW + 86400)['reason'] == 'done'
    assert judge({**child, 'kind': 'shell'}, now=NOW + 86400)['reason'] == 'done'


def test_rollup_counts_a_pms_descendants():
    nodes = {'pm': node(name='pm', children=['a', 'b']), 'a': node(name='a', children=['c']), 'b': node(name='b'),
             'c': node(name='c')}
    nodes['a']['attention'] = {'level': 'needs', 'reason': 'pr_ready'}
    nodes['b']['attention'] = {'level': 'check', 'reason': 'unreaped'}
    nodes['c']['attention'] = {'level': 'needs', 'reason': 'question'}
    below = attention.descendants('pm', nodes)
    assert attention.rollup(below) == {'needs': 2, 'check': 1, 'unreaped': 1}
    nodes['c']['children'] = ['pm']  # a parent loop
    assert len(attention.descendants('pm', nodes)) == 3


def test_workflow_inference_order():
    assert judge(node(), {'workflow': 'spike'})['workflow'] == 'spike'
    assert judge(node(children=['c'], work_item={'key': 'acme/x#1'}))['workflow'] == 'pm'
    assert judge(node(work_item={'key': 'acme/x#1'}))['workflow'] == 'ticket'
    assert judge(node())['workflow'] == 'none' and judge(node())['steps'] == []


def test_ticket_steps_with_one_pr_waiting_on_review():
    found = judge(node(work_item={'key': 'acme/x#1'}, prs=[pr()]))
    assert found['steps'] == [{'id': 'plan', 'state': 'done'}, {'id': 'pr', 'state': 'done'},
                              {'id': 'ci', 'state': 'done'}, {'id': 'review', 'state': 'you'},
                              {'id': 'merged', 'state': 'now'}]
    assert 'prs_total' not in found


def test_ticket_steps_wait_on_plan_approval():
    found = judge(node(state='waiting', work_item={'key': 'acme/x#1'}, prompts=[prompt('plan')]))
    assert found['steps'][0] == {'id': 'plan', 'state': 'you'} and found['steps'][1]['state'] == 'now'
    assert found['reason'] == 'plan'


def test_ticket_steps_count_over_several_prs_and_the_ready_one_sets_the_reason():
    prs = [pr('acme/x#1', state='MERGED', lifecycle='merged', review='APPROVED'),
           pr('acme/x#2', lifecycle='ready'), pr('acme/x#3', state='CLOSED', lifecycle='closed')]
    found = judge(node(work_item={'key': 'acme/x#1'}, prs=prs))
    assert found['prs_total'] == 2 and found['ref'] == 'acme/x#2' and found['reason'] == 'pr_ready'
    assert found['steps'] == [{'id': 'plan', 'state': 'done'}, {'id': 'pr', 'state': 'done', 'n': 2, 'of': 2},
                              {'id': 'ci', 'state': 'done', 'n': 2, 'of': 2}, {'id': 'review', 'state': 'you'},
                              {'id': 'merged', 'state': 'now', 'n': 1, 'of': 2}]


def test_ci_red_is_the_users_step():
    found = judge(node(work_item={'key': 'acme/x#1'}, prs=[pr(checks='FAILURE', lifecycle='checks_failed')]))
    assert found['steps'][2] == {'id': 'ci', 'state': 'you'}


def test_spike_steps_and_the_comments_step_needs_you():
    marks = {'question': NOW - 500, 'artifact': NOW - 100}
    found = judge(node(state='idle'), {'workflow': 'spike', 'marks': marks})
    assert [s['state'] for s in found['steps']] == ['done', 'done', 'you', 'now', 'todo']
    assert (found['level'], found['reason']) == ('needs', 'step')
    marks['issue'] = NOW - 10
    found = judge(node(state='idle'), {'workflow': 'spike', 'marks': marks})
    assert [s['state'] for s in found['steps']] == ['done', 'done', 'done', 'done', 'now']
    assert found['level'] == 'idle'


def test_pm_steps_count_children_and_merged_prs_below():
    below = [node(prs=[pr(state='MERGED', lifecycle='merged')]), node(prs=[pr(), pr('acme/x#9', state='CLOSED')])]
    found = judge(node(children=['a', 'b'], work_item={'key': 'acme/x#120', 'state': 'OPEN'}), below=below)
    assert found['steps'] == [{'id': 'children', 'state': 'done', 'n': 2, 'of': 2},
                              {'id': 'merged', 'state': 'now', 'n': 1, 'of': 2}, {'id': 'epic', 'state': 'todo'}]


def test_bad_actions_are_refused():
    with pytest.raises(ValueError):
        attention.apply({}, 'forget', [], NOW)
    with pytest.raises(ValueError):
        attention.apply({}, 'snooze', [], NOW)
    with pytest.raises(ValueError):
        attention.apply({}, 'workflow', [], NOW, flow='waterfall')


def test_a_holding_child_is_neither_stalled_nor_unreaped():
    silent = node(state='working', last_activity_at=NOW - 2 * STALL)
    assert judge(silent)['reason'] == 'stalled'
    assert judge({**silent, 'holding': True})['reason'] == 'working'
    done = node(state='done', parent='pm', agents=[{'state': 'done', 'since': NOW - 2 * STALL}])
    assert judge(done)['reason'] == 'unreaped'
    assert judge({**done, 'holding': True})['reason'] == 'done'
