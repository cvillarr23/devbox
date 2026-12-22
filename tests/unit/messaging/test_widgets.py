"""The widget store: item documents with per-item versions, the append-only log and the notes wrapper."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import devbox_store as store
from devbox.messaging import widgets

AGENT = widgets.actor('s1', '0')
USER = widgets.actor(widgets.USER)


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    return tmp_path


def add(widget, by=AGENT, **fields):
    return widgets.patch('s1', widget, [{'op': 'add', 'fields': fields}], by)


def test_an_empty_widget_reads_as_no_items():
    assert widgets.read('s1', 'needs') == {'widget': 'needs', 'shape': 'items', 'rev': 0, 'items': []}


def test_add_fills_defaults_ids_and_who_added_it(state):
    result = add('needs', text='Check the phone layout', kind='check')
    item = result['items'][0]
    assert result['rev'] == 1
    assert item['id'] == 'n1' and item['v'] == 1
    assert (item['text'], item['kind'], item['state']) == ('Check the phone layout', 'check', 'open')
    assert item['added_by'] == {'session': 's1', 'pane': '0'}
    assert json.loads((state / 'sessions' / 's1' / 'widgets' / 'needs.json').read_text())['items'] == [item]
    assert add('needs', text='Second')['items'][1]['id'] == 'n2'


def test_update_bumps_only_that_item_and_records_the_writer():
    add('needs', text='a')
    add('needs', text='b')
    result = widgets.patch('s1', 'needs', [{'op': 'update', 'id': 'n1', 'base_v': 1, 'fields': {'state': 'done'}}], USER)
    first, second = result['items']
    assert (first['state'], first['v'], first['updated_by']) == ('done', 2, {'session': 'user'})
    assert second['v'] == 1
    assert result['changes'][0]['before']['state'] == 'open'


def test_concurrent_writers_to_different_items_both_succeed():
    add('needs', text='a')
    add('needs', text='b')
    widgets.patch('s1', 'needs', [{'op': 'update', 'id': 'n1', 'base_v': 1, 'fields': {'state': 'done'}}], USER)
    # The agent read n2 at v1 before the user's tick: still fine.
    widgets.patch('s1', 'needs', [{'op': 'update', 'id': 'n2', 'base_v': 1, 'fields': {'text': 'b2'}}], AGENT)
    assert [i['v'] for i in widgets.read('s1', 'needs')['items']] == [2, 2]


def test_a_stale_base_v_on_the_same_item_conflicts_and_writes_nothing():
    add('needs', text='a')
    widgets.patch('s1', 'needs', [{'op': 'update', 'id': 'n1', 'base_v': 1, 'fields': {'text': 'user'}}], USER)
    with pytest.raises(widgets.ItemConflict) as caught:
        widgets.patch('s1', 'needs', [{'op': 'add', 'fields': {'text': 'new'}},
                                      {'op': 'update', 'id': 'n1', 'base_v': 1, 'fields': {'text': 'agent'}}], AGENT)
    assert caught.value.item['text'] == 'user'
    doc = widgets.read('s1', 'needs')
    assert [i['text'] for i in doc['items']] == ['user'] and doc['rev'] == 2


def test_an_item_removed_meanwhile_conflicts_with_no_item():
    add('needs', text='a')
    widgets.patch('s1', 'needs', [{'op': 'remove', 'id': 'n1'}], USER)
    with pytest.raises(widgets.ItemConflict) as caught:
        widgets.patch('s1', 'needs', [{'op': 'update', 'id': 'n1', 'base_v': 1, 'fields': {'state': 'done'}}], AGENT)
    assert caught.value.item is None
    with pytest.raises(ValueError, match='no needs item'):
        widgets.patch('s1', 'needs', [{'op': 'remove', 'id': 'n1'}], AGENT)


def test_move_reorders_without_changing_versions():
    for text in 'abc':
        add('todo', text=text)
    result = widgets.patch('s1', 'todo', [{'op': 'move', 'id': 't3', 'before': 't1'}], USER)
    assert [i['id'] for i in result['items']] == ['t3', 't1', 't2']
    assert all(i['v'] == 1 for i in result['items'])
    result = widgets.patch('s1', 'todo', [{'op': 'move', 'id': 't3'}], USER)
    assert [i['id'] for i in result['items']] == ['t1', 't2', 't3']


@pytest.mark.parametrize('fields, message', [
    ({}, 'text is required'),
    ({'text': 'x', 'kind': 'maybe'}, 'kind must be one of'),
    ({'text': 'x', 'link': 'javascript:alert(1)'}, 'http'),
    ({'text': 'x', 'owner': 'me'}, 'unknown field'),
    ({'text': 'x' * 2001}, 'longer than'),
    ({'text': 5}, 'must be a string'),
])
def test_fields_are_checked_against_the_spec(fields, message):
    with pytest.raises(ValueError, match=message):
        add('needs', **fields)
    assert widgets.read('s1', 'needs')['rev'] == 0


def test_unknown_widget_and_bad_ops_are_refused():
    with pytest.raises(ValueError, match='unknown widget'):
        widgets.read('s1', 'nope')
    with pytest.raises(ValueError, match='non-empty list'):
        widgets.patch('s1', 'needs', [], AGENT)
    with pytest.raises(ValueError, match='op must be'):
        widgets.patch('s1', 'needs', [{'op': 'replace'}], AGENT)
    with pytest.raises(ValueError, match='id must be'):
        widgets.patch('s1', 'needs', [{'op': 'add', 'id': '../x', 'fields': {'text': 'a'}}], AGENT)
    add('needs', text='a')
    with pytest.raises(ValueError, match='unique'):
        widgets.patch('s1', 'needs', [{'op': 'add', 'id': 'n1', 'fields': {'text': 'b'}}], AGENT)


def test_set_items_keeps_unchanged_items_and_checks_base_rev():
    add('todo', text='a')
    add('todo', text='b')
    current = widgets.read('s1', 'todo')
    first, second = current['items']
    result = widgets.set_items('s1', 'todo', [{**second, 'state': 'done'}, first, {'text': 'c'}], USER,
                               base_rev=current['rev'])
    assert [(i['id'], i['v']) for i in result['items']] == [('t2', 2), ('t1', 1), ('t3', 1)]
    with pytest.raises(widgets.RevConflict) as caught:
        widgets.set_items('s1', 'todo', [], USER, base_rev=current['rev'])
    assert len(caught.value.document['items']) == 3


def test_journal_is_append_only_with_edits_folded_in(state):
    widgets.patch('s1', 'journal', [{'op': 'add', 'fields': {'type': 'decision', 'text': 'Use A'}},
                                    {'op': 'add', 'fields': {'text': 'plain note'}}], AGENT)
    widgets.patch('s1', 'journal', [{'op': 'update', 'id': 'j1', 'base_v': 1, 'fields': {'text': 'Use B'}}], USER)
    widgets.patch('s1', 'journal', [{'op': 'remove', 'id': 'j2'}], USER)
    doc = widgets.read('s1', 'journal')
    assert doc['rev'] == 3
    assert [(e['id'], e['type'], e['text'], e['v']) for e in doc['items']] == [('j1', 'decision', 'Use B', 2)]
    assert doc['items'][0]['added_by'] == AGENT and doc['items'][0]['updated_by'] == USER
    lines = (state / 'sessions' / 's1' / 'widgets' / 'journal.jsonl').read_text().splitlines()
    assert [json.loads(line)['op'] for line in lines] == ['add', 'add', 'update', 'remove']
    with pytest.raises(widgets.ItemConflict):
        widgets.patch('s1', 'journal', [{'op': 'update', 'id': 'j1', 'base_v': 1, 'fields': {'text': 'late'}}], AGENT)
    with pytest.raises(ValueError, match='append-only'):
        widgets.set_items('s1', 'journal', [], USER)


def test_journal_reads_filter_by_type_and_limit():
    widgets.patch('s1', 'journal', [{'op': 'add', 'fields': {'type': t, 'text': str(i)}}
                                    for i, t in enumerate(['fix', 'note', 'fix', 'fix'])], AGENT)
    assert [e['text'] for e in widgets.read('s1', 'journal', type='fix')['items']] == ['0', '2', '3']
    assert [e['text'] for e in widgets.read('s1', 'journal', type='fix', limit=2)['items']] == ['2', '3']
    assert len(widgets.read('s1', 'journal', limit=0)['items']) == 4


def test_journal_rotates_and_keeps_reading_the_previous_file(monkeypatch, state):
    monkeypatch.setattr(widgets, 'LOG_MAX_BYTES', 200)
    for i in range(6):
        widgets.patch('s1', 'journal', [{'op': 'add', 'fields': {'text': 'entry %d' % i}}], AGENT)
    assert (state / 'sessions' / 's1' / 'widgets' / 'journal.jsonl.1').exists()
    texts = [e['text'] for e in widgets.read('s1', 'journal')['items']]
    assert texts[-1] == 'entry 5' and len(texts) < 6


def test_a_torn_journal_line_is_skipped(state):
    widgets.patch('s1', 'journal', [{'op': 'add', 'fields': {'text': 'ok'}}], AGENT)
    with open(state / 'sessions' / 's1' / 'widgets' / 'journal.jsonl', 'a') as f:
        f.write('{"op": "add", "id"')
    assert [e['text'] for e in widgets.read('s1', 'journal')['items']] == ['ok']


def test_notes_wrap_the_notes_file_with_its_version_check():
    widgets.patch('s1', 'notes', [{'op': 'append', 'text': 'first'}], AGENT)
    doc = widgets.read('s1', 'notes')
    assert doc['content'] == 'first\n' and doc['rev'] == doc['version'] == store.read_notes('s1')[1]
    widgets.set_text('s1', 'notes', 'replaced\n', doc['version'])
    with pytest.raises(store.Conflict):
        widgets.set_text('s1', 'notes', 'stale\n', doc['version'])
    assert store.read_notes('s1')[0] == 'replaced\n'
    with pytest.raises(ValueError, match='append'):
        widgets.patch('s1', 'notes', [{'op': 'add', 'fields': {}}], AGENT)


def test_revs_and_listing_cover_every_widget():
    add('needs', text='a')
    revs = widgets.revs('s1')
    assert set(revs) == set(widgets.REGISTRY)
    assert revs['needs'] == 1 and revs['todo'] == 0 and revs['journal'] == 0
    listing = widgets.listing('s1')['widgets']
    assert listing['needs']['fields']['kind']['choices'] == ['do', 'check', 'decide']
    assert listing['needs']['on_end'] == 'hand_up' and listing['journal']['shape'] == 'log'


def test_ancestors_walks_up_through_valid_links():
    store.set_parent('child', 'pm:0')
    store.set_parent('pm', 'wm')
    assert store.ancestors('child') == ['pm', 'wm']
    assert store.ancestors('wm') == []


def test_a_log_type_filter_takes_several_types():
    for kind in ('decision', 'note', 'fix'):
        add('journal', type=kind, text=kind)
    assert [e['type'] for e in widgets.read('s1', 'journal', 'decision,fix')['items']] == ['decision', 'fix']


def test_a_whole_list_replace_reports_its_updates_and_removals():
    add('needs', text='a')
    add('needs', text='b')
    result = widgets.set_items('s1', 'needs', [{'id': 'n1', 'text': 'a', 'state': 'done'}], USER)
    assert [(c['op'], c['before']['id']) for c in result['changes']] == [('update', 'n1'), ('remove', 'n2')]


def test_subtree_reads_live_descendants_tagged_with_session_and_depth():
    store.set_parent('s2', 's1:0')
    store.set_parent('s3', 's2:0')
    store.set_parent('gone', 's1:0')
    for name in ('s1', 's2', 's3', 'gone'):
        widgets.patch(name, 'needs', [{'op': 'add', 'fields': {'text': 'from ' + name}}], AGENT)
    doc = widgets.read_subtree('s1', 'needs', {'s1', 's2', 's3'})
    assert [(i['session'], i['depth'], i['text']) for i in doc['items']] == [
        ('s1', 0, 'from s1'), ('s2', 1, 'from s2'), ('s3', 2, 'from s3')]
    assert doc['revs'] == {'s1': 1, 's2': 1, 's3': 1}
    with pytest.raises(ValueError, match='no subtree view'):
        widgets.read_subtree('s1', 'notes', {'s1'})


def test_a_subtree_log_is_merged_oldest_first_and_limited_as_a_whole():
    store.set_parent('s2', 's1:0')
    for name, text in (('s1', 'one'), ('s2', 'two'), ('s1', 'three')):
        widgets.patch(name, 'journal', [{'op': 'add', 'fields': {'text': text, 'type': 'decision'}}], AGENT)
    doc = widgets.read_subtree('s1', 'journal', {'s1', 's2'}, 'decision', 2)
    assert [(e['session'], e['text']) for e in doc['items']] == [('s2', 'two'), ('s1', 'three')]


def test_counters_count_open_needs_todo_progress_and_blockers():
    add('needs', text='open')
    widgets.patch('s1', 'needs', [{'op': 'add', 'fields': {'text': 'done', 'state': 'done'}}], AGENT)
    for state in ('done', 'blocked', 'pending'):
        add('todo', text=state, state=state)
    found = widgets.counters('s1')
    assert (found['needs_open'], found['todo'], found['blockers']) == (1, {'done': 1, 'total': 3}, 1)
    assert found['widget_revs']['todo'] == 3
    assert widgets.counters('s1') is found  # nothing changed: served from the cache
    add('needs', text='another')
    assert widgets.counters('s1')['needs_open'] == 2


def test_a_board_write_moves_its_rev_in_the_counters():
    before = widgets.counters('s1')['widget_revs']['board']
    widgets.patch('s1', 'board', [{'op': 'add', 'fields': {'effort': 'pm-a', 'uid': 'u1'}}], AGENT)
    assert widgets.counters('s1')['widget_revs']['board'] == before + 1


def test_hand_up_moves_open_needs_to_the_ancestor_and_logs_a_handoff():
    widgets.patch('pm', 'needs', [{'op': 'add', 'id': 'n2', 'fields': {'text': 'the PM\'s own'}}], USER)
    add('needs', text='Put the key in OpenBao', key='bao:x')
    add('needs', text='done already', state='done')
    add('todo', text='todo items archive, they do not hand up')
    moved = widgets.hand_up('s1', 'pm', '/archive/s1-1')
    assert moved == {'needs': 1}
    handed = widgets.read('pm', 'needs')['items'][-1]
    assert handed['id'] == 'n3' and handed['v'] == 1  # n2 was taken by an id its writer chose
    assert (handed['text'], handed['key'], handed['added_by']) == ('Put the key in OpenBao', 'bao:x', AGENT)
    assert handed['handed_from']['session'] == 's1' and handed['handed_from']['id'] == 'n1'
    assert handed['handed_from']['uid'] == store.ensure_uid('s1')
    entry = widgets.read('pm', 'journal')['items'][-1]
    assert entry['type'] == 'handoff' and '/archive/s1-1' in entry['text'] and '1 open needs' in entry['text']
    assert widgets.read('pm', 'todo')['items'] == []


def test_hand_up_with_nothing_open_writes_nothing():
    add('needs', text='done', state='done')
    assert widgets.hand_up('s1', 'pm', '/archive/s1-1') == {}
    assert widgets.read('pm', 'journal')['rev'] == 0


def test_hand_up_to_a_full_ancestor_still_moves_every_open_item(monkeypatch):
    monkeypatch.setattr(widgets, 'MAX_ITEMS', 2)
    widgets.patch('pm', 'needs', [{'op': 'add', 'fields': {'text': t}} for t in ('x', 'y')], USER)
    add('needs', text='still needed')
    assert widgets.hand_up('s1', 'pm', '/archive/s1-1') == {'needs': 1}
    assert [i['text'] for i in widgets.read('pm', 'needs')['items']] == ['x', 'y', 'still needed']


def test_counters_skip_items_that_are_not_objects(state):
    folder = state / 'sessions' / 's1' / 'widgets'
    folder.mkdir(parents=True)
    (folder / 'todo.json').write_text('{"rev": 1, "items": [null, {"id": "t1", "state": "blocked"}]}')
    assert widgets.counters('s1')['blockers'] == 1


def test_subtree_skips_scratch_shells_and_reads_each_log_only_to_the_limit():
    store.set_parent('s2', 's1:0')
    store.set_parent('sh', 's1:0')
    store.update_meta('sh', {'kind': 'shell'})
    widgets.patch('s2', 'journal', [{'op': 'add', 'fields': {'text': str(i)}} for i in range(5)], AGENT)
    widgets.patch('sh', 'journal', [{'op': 'add', 'fields': {'text': 'shell'}}], AGENT)
    doc = widgets.read_subtree('s1', 'journal', {'s1', 's2', 'sh'}, limit=2)
    assert [e['text'] for e in doc['items']] == ['3', '4'] and set(doc['revs']) == {'s1', 's2'}


def test_closing_a_needs_item_stamps_done_at_and_reopening_drops_it():
    add('needs', text='a')
    done = widgets.patch('s1', 'needs', [{'op': 'update', 'id': 'n1', 'fields': {'state': 'done', 'note': 'in bao'}}], USER)
    item = done['items'][0]
    assert item['done_at'] == item['updated_at'] and item['note'] == 'in bao'
    reopened = widgets.patch('s1', 'needs', [{'op': 'update', 'id': 'n1', 'fields': {'state': 'open'}}], USER)
    assert 'done_at' not in reopened['items'][0]
    todo = add('todo', text='t')['items'][0]
    assert 'done_at' not in widgets.patch('s1', 'todo', [{'op': 'update', 'id': todo['id'], 'fields': {'state': 'done'}}], USER)['items'][0]


def test_ancestors_reach_the_root_however_deep_the_chain_is():
    for i in range(12):
        store.set_parent('c%d' % i, 'c%d' % (i + 1))
    assert store.ancestors('c0') == ['c%d' % i for i in range(1, 13)]


def test_an_explicit_id_does_not_make_the_next_generated_id_collide():
    widgets.patch('s1', 'needs', [{'op': 'add', 'id': 'n2', 'fields': {'text': 'named'}}], AGENT)
    first = add('needs', text='a')['changes'][0]['after']['id']
    second = add('needs', text='b')['changes'][0]['after']['id']
    assert len({first, second, 'n2'}) == 3


def test_a_replacement_names_ids_the_generated_ones_avoid():
    add('needs', text='a')
    result = widgets.set_items('s1', 'needs', [{'id': 'n1', 'text': 'a'}, {'id': 'n3', 'text': 'named'}, {'text': 'new'}], USER)
    assert len({i['id'] for i in result['items']}) == 3


def test_a_replacement_refuses_a_misspelled_field_but_takes_what_a_get_returns():
    add('needs', text='a')
    with pytest.raises(ValueError, match='unknown field: stte'):
        widgets.set_items('s1', 'needs', [{'text': 'task', 'stte': 'done'}], USER)
    got = widgets.read('s1', 'needs')['items']
    assert widgets.set_items('s1', 'needs', got, USER)['items'] == got


def test_a_journal_add_with_an_explicit_id_is_refused():
    with pytest.raises(ValueError, match='ids are generated'):
        widgets.patch('s1', 'journal', [{'op': 'add', 'id': 'release', 'fields': {'text': 'x'}}], AGENT)


def test_a_journal_add_after_a_lost_sequence_write_does_not_overwrite_an_entry(state):
    add('journal', text='first')
    (state / 'sessions' / 's1' / 'widgets' / 'journal.meta.json').unlink()
    add('journal', text='second')
    assert [e['text'] for e in widgets.read('s1', 'journal')['items']] == ['first', 'second']


def test_a_journal_add_after_a_torn_last_line_survives(state):
    add('journal', text='first')
    log = widgets._path('s1', 'journal')
    with open(log, 'a') as f:
        f.write('{"op":"add","id":"j9","te')
    result = add('journal', text='after')
    assert [e['text'] for e in widgets.read('s1', 'journal')['items']][-1] == 'after'
    assert result['items'][-1]['text'] == 'after'


def test_a_multi_op_notes_patch_is_one_append(monkeypatch):
    appended = []
    real = store.append_notes
    monkeypatch.setattr(store, 'append_notes', lambda name, text: appended.append(text) or real(name, text))
    widgets.patch('s1', 'notes', [{'op': 'append', 'text': 'one'}, {'op': 'append', 'text': 'two\n'}], AGENT)
    assert appended == ['one\ntwo\n'] and store.read_notes('s1')[0] == 'one\ntwo\n'


def test_a_journal_add_never_reuses_the_id_of_a_removed_entry_after_a_lost_sequence_write(state):
    add('journal', text='first')
    widgets.patch('s1', 'journal', [{'op': 'remove', 'id': 'j1'}], AGENT)
    os.unlink(widgets._meta_path('s1', 'journal'))
    assert add('journal', text='second')['changes'][0]['after']['id'] == 'j2'
