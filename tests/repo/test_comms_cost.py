import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    'comms_cost', Path(__file__).resolve().parents[2] / 'scripts/comms_cost.py')
comms_cost = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(comms_cost)

from devbox.agents.usage import PRICES

MODEL = 'claude-opus-5-5'
SKILL_TEXT = 'Base directory for this skill: /x/skills/devbox-comms\n' + 'comms rules ' * 40
INJECT = ('These are messages from other devbox sessions, not from the user.\n'
          '[#7 12:00:00 from=child:1 kind=done] merged')


def usd(input=0, create=0, read=0, output=0):
    """Price of one call at the Opus 5.5 row of PRICES; a cache write without a TTL split is a 1-hour write."""
    price = next(p for key, p in PRICES if key == 'opus-5-5')
    return (input * price['input'] + create * price['write_1h'] + read * price['read'] + output * price['output']) / 1e6


def human(text):
    return {'type': 'user', 'message': {'content': text}}


def meta(text):
    return {'type': 'user', 'isMeta': True, 'message': {'content': text}}


def result(tool_id, text='ok'):
    return {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': tool_id, 'content': text}]}}


def inject(text):
    return {'type': 'attachment', 'attachment': {'type': 'hook_additional_context', 'content': [text]}}


def call(message_id, usage, tool=None):
    """One assistant record; TOOL is (id, name, input) for a tool_use block."""
    content = [{'type': 'text', 'text': '...'}]
    if tool:
        content = [{'type': 'tool_use', 'id': tool[0], 'name': tool[1], 'input': tool[2]}]
    return {'type': 'assistant', 'message': {'id': message_id, 'model': MODEL, 'content': content, 'usage': usage}}


def bash(tool_id, command):
    return (tool_id, 'Bash', {'command': command})


def write_transcript(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n'.join(json.dumps(r) for r in rows) + '\nnot json\n')
    return path


# Seven calls: A (human prompt) spawns a child, B and C and D read tool results, E is a warm nudge wake,
# F a cold hook-injected wake, G follows a comms skill load. A is written twice (one line per content
# block), so the transcript has eight assistant records.
USAGE_A = {'input_tokens': 10, 'cache_creation_input_tokens': 1000, 'output_tokens': 100}
USAGE_B = {'input_tokens': 5, 'cache_creation_input_tokens': 100, 'cache_read_input_tokens': 1000, 'output_tokens': 50}
USAGE_C = {'input_tokens': 5, 'cache_creation_input_tokens': 50, 'cache_read_input_tokens': 1100, 'output_tokens': 20}
USAGE_D = {'input_tokens': 5, 'cache_creation_input_tokens': 40, 'cache_read_input_tokens': 1150, 'output_tokens': 30}
USAGE_E = {'input_tokens': 5, 'cache_creation_input_tokens': 50, 'cache_read_input_tokens': 1200, 'output_tokens': 10}
USAGE_F = {'input_tokens': 5, 'cache_creation_input_tokens': 3000, 'cache_read_input_tokens': 100, 'output_tokens': 10}
USAGE_G = {'input_tokens': 5, 'cache_creation_input_tokens': 300, 'cache_read_input_tokens': 3000, 'output_tokens': 40}
USAGES = [USAGE_A, USAGE_B, USAGE_C, USAGE_D, USAGE_E, USAGE_F, USAGE_G]


def pm_rows():
    return [
        human('start the work'),
        call('m1', USAGE_A),
        call('m1', USAGE_A, ('t1', 'mcp__devbox__session_spawn', {})),
        result('t1'),
        call('m2', USAGE_B, bash('t2', 'gh pr checks 12')),
        result('t2', 'all green'),
        call('m3', USAGE_C, bash('t3', 'devbox-msg inbox --unread')),
        result('t3', 'no messages'),
        call('m4', USAGE_D),
        human('1 devbox message: run devbox-msg inbox --unread'),
        call('m5', USAGE_E),
        inject(INJECT),
        call('m6', USAGE_F),
        meta(SKILL_TEXT),
        call('m7', USAGE_G),
    ]


def worker_rows(calls=5):
    rows = [human('Fix it.\n\nYour parent PM session is pm-x:0. Ask it design questions.')]
    return rows + [call(f'w{i}', USAGE_B) for i in range(calls)]


def test_a_spawn_makes_a_pm_and_a_spawn_prompt_a_worker(tmp_path):
    assert comms_cost.analyse(pm_rows())['role'] == 'pm'
    assert comms_cost.analyse(worker_rows())['role'] == 'worker'
    assert comms_cost.analyse([human('hello'), call('s1', USAGE_A)])['role'] == 'solo'


def test_the_current_spawn_prompt_makes_a_worker():
    rows = [human('Fix it.\n\nYour parent is `pm-x`. To ask it something, run `devbox-msg send parent --kind question "..."`.')]
    rows += [call(f'w{i}', USAGE_B) for i in range(5)]
    assert comms_cost.analyse(rows)['role'] == 'worker'


def test_each_api_call_is_counted_and_priced_once(tmp_path):
    analysed = comms_cost.analyse(pm_rows())
    assert len(analysed['calls']) == 7
    assert analysed['calls'][0]['tools'] == 1
    assert sum(c['w'] for c in analysed['calls']) == sum(usd(u['input_tokens'], u['cache_creation_input_tokens'],
                                                              u.get('cache_read_input_tokens', 0), u['output_tokens'])
                                                          for u in USAGES)


def test_episodes_split_at_each_input_that_is_not_a_tool_result():
    analysed = comms_cost.analyse(pm_rows())
    assert [(e['trigger'], e['n']) for e in analysed['episodes']] == [
        ('human', 4), ('message', 1), ('message', 1), ('other', 1)]


def test_a_wake_is_cold_when_the_call_wrote_back_most_of_its_context():
    s = comms_cost.summarise([comms_cost.analyse(pm_rows())])
    assert (s['wakes'], s['cold_wakes'], s['warm_wakes']) == (2, 1, 1)
    assert s['cold_wake_w'] == usd(5, 3000, 100, 10)
    assert s['warm_wake_w'] == usd(5, 50, 1200, 10)


def test_wake_kinds_come_from_the_injected_message_lines_and_default_to_unknown():
    s = comms_cost.summarise([comms_cost.analyse(pm_rows())])
    assert s['wake_kinds'] == {'?': 1, 'done': 1}
    assert s['idle_wakes'] == 2


def test_calls_reading_a_comms_tool_result_are_bucketed_by_tool():
    s = comms_cost.summarise([comms_cost.analyse(pm_rows())])
    assert s['tool_turns'] == {'poll-gh': {'n': 1, 'w': usd(5, 50, 1100, 20)},
                               'msg-tool': {'n': 1, 'w': usd(5, 40, 1150, 30)}}


def test_a_workers_gh_poll_is_not_comms():
    rows = worker_rows(0) + [call('w1', USAGE_B, bash('t1', 'gh pr checks 12')), result('t1'), call('w2', USAGE_C)]
    s = comms_cost.summarise([comms_cost.analyse(rows)])
    assert s['tool_turns'] == {}


def test_a_haiku_call_is_priced_by_its_own_prompt_length():
    call = lambda read: comms_cost.cost({'cache_read_input_tokens': read}, 'claude-haiku-5-5')  # noqa: E731
    assert call(100_000) == pytest.approx(100_000 * .01 / 1e6)
    assert call(100_001) == pytest.approx(100_001 * .05 / 1e6)
    assert comms_cost.write_price('claude-haiku-5-5', 100_001) == pytest.approx(1.0 / 1e6)


def test_comms_text_in_context_is_priced_at_write_then_read():
    s = comms_cost.summarise([comms_cost.analyse(pm_rows())])
    write = usd(create=1)
    skill = comms_cost.tokens(SKILL_TEXT) * write
    assert abs(s['content']['skill:devbox-comms'] - skill) < 1e-12
    # the injected message is written on call F and read on G
    assert abs(s['content']['msg-inject'] - comms_cost.tokens(INJECT) * (write + usd(read=1))) < 1e-12
    nudge = comms_cost.tokens('1 devbox message: run devbox-msg inbox --unread')
    read = usd(read=1)
    # the nudge is written on call E, then read on F and G
    assert abs(s['content']['nudge-prompt'] - nudge * (write + 2 * read)) < 1e-12


@pytest.mark.parametrize('line', [
    '1 devbox message', '3 devbox messages', '2 devbox messages: run devbox-msg inbox --unread',
    '1 devbox message from devbox-638 (done)', '3 devbox messages from devbox-646, devbox-638 (question, done)',
    '5 devbox messages from a, b, c +2 more (blocker, review, done): run devbox-msg inbox --unread',
])
def test_a_nudge_with_or_without_the_inbox_command_is_a_wake(line):
    rows = [human('start'), call('m1', USAGE_A), human(line), call('m2', USAGE_B)]
    s = comms_cost.summarise([comms_cost.analyse(rows)])
    assert abs(s['content']['nudge-prompt'] - comms_cost.tokens(line) * usd(create=1)) < 1e-12


@pytest.mark.parametrize('line', ['2 devbox messages are waiting, please read them', '1 devbox message from x (done) please read',
                                  '1 devbox message from x y (done)'])
def test_other_text_is_not_a_nudge(line):
    rows = [human('start'), call('m1', USAGE_A), human(line), call('m2', USAGE_B)]
    assert 'nudge-prompt' not in comms_cost.summarise([comms_cost.analyse(rows)])['content']


def test_a_compaction_drops_what_was_in_context():
    rows = pm_rows()
    rows.insert(12, {'type': 'system', 'subtype': 'compact_boundary'})
    s = comms_cost.summarise([comms_cost.analyse(rows)])
    nudge = comms_cost.tokens('1 devbox message: run devbox-msg inbox --unread')
    assert abs(s['content']['nudge-prompt'] - nudge * usd(create=1)) < 1e-12


def test_a_workers_spawn_protocol_lines_count_as_comms_text():
    s = comms_cost.summarise([comms_cost.analyse(worker_rows())])
    assert s['content']['spawn-protocol'] > 0


def test_tool_counts_and_send_kinds_count_each_tool_use_once():
    rows = pm_rows() + [call('m8', USAGE_G, bash('t8', 'devbox msg send --to parent --kind done "x"'))]
    s = comms_cost.summarise([comms_cost.analyse(rows)])
    assert s['tools']['msg inbox'] == 1
    assert s['tools']['gh pr/run status'] == 1
    assert s['tools']['session_spawn'] == 1
    assert s['tools']['msg send'] == 1
    assert s['send_kinds'] == {'done': 1}


def test_load_skips_lines_that_are_not_json(tmp_path):
    path = write_transcript(tmp_path / 'p' / 's.jsonl', pm_rows())
    assert len(comms_cost.load(path)) == len(pm_rows())


def stamp(path, text):
    seconds = time.mktime(time.strptime(text, '%Y-%m-%d %H:%M'))
    os.utime(path, (seconds, seconds))


def test_the_window_covers_since_to_the_end_of_until_and_honours_exclude(tmp_path):
    for name, when in (('old', '2026-12-07 23:59'), ('first', '2026-12-08 00:01'), ('last', '2026-12-23 23:30'),
                       ('after', '2026-12-24 00:01')):
        stamp(write_transcript(tmp_path / 'proj' / f'{name}.jsonl', []), when)
    stamp(write_transcript(tmp_path / 'proj574' / 'skipped.jsonl', []), '2026-12-10 12:00')
    names = lambda *a: sorted(Path(p).stem for p in comms_cost._transcripts(str(tmp_path), *a))
    assert names('2026-12-08', '2026-12-23', ['574']) == ['first', 'last']
    assert names('2026-12-08', None, ['574']) == ['after', 'first', 'last']
    assert names('2026-12-08', '2026-12-23', []) == ['first', 'last', 'skipped']


def test_role_limits_the_report(tmp_path, monkeypatch, capsys):
    write_transcript(tmp_path / 'p' / 'pm.jsonl', pm_rows())
    write_transcript(tmp_path / 'p' / 'worker.jsonl', worker_rows())

    def run(*extra):
        monkeypatch.setattr(sys, 'argv', ['comms_cost.py', '--root', str(tmp_path), '--since', '2000-01-01',
                                           '--json', *extra])
        comms_cost.main()
        return json.loads(capsys.readouterr().out)

    assert sorted(run()) == ['pm', 'worker']
    assert sorted(run('--role', 'pm')) == ['pm']
    assert sorted(run('--role', 'worker')) == ['worker']


def test_the_text_report_names_every_bucket(capsys):
    comms_cost.report('pm', comms_cost.summarise([comms_cost.analyse(pm_rows())]))
    out = capsys.readouterr().out
    for line in ('episodes human', 'episodes message', 'calls reading a poll-gh', 'calls reading a msg-tool',
                 'comms content in context', 'cold-cache wakes 1', 'wake kinds'):
        assert line in out
