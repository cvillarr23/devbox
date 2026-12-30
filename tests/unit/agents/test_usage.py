import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.install import release  # noqa: E402
from devbox import usage  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[2] / 'fixtures/usage/transcript.jsonl'


def test_totals_match_hand_count(tmp_path):
    path = tmp_path / 't.jsonl'
    path.write_bytes(FIXTURE.read_bytes())
    got = usage.summarize(str(path))
    # m1 counted once (streamed duplicate), m2, m3
    assert got['totals'] == {'input': 18, 'output': 550, 'read': 5000, 'write_5m': 3000, 'write_1h': 500}
    # last turn: 3 input + 3000 read + 500 written
    assert got['context'] == 3503
    assert got['ttl'] == 3600
    assert got['last_at'] == '2026-01-01T00:02:00.000Z'
    sonnet = (15 * 2.0 + 500 * 10.0 + 2000 * 0.1 + 3000 * 2.5) / 1e6  # sonnet-5-5: m1 + m2
    opus = (3 * 4.0 + 50 * 20.0 + 3000 * 0.2 + 500 * 8.0) / 1e6  # opus-5-5
    assert got['cost'] == round(sonnet + opus, 4)
    assert got['estimate'] is True


def test_totals_split_by_model(tmp_path):
    path = tmp_path / 't.jsonl'
    path.write_bytes(FIXTURE.read_bytes())
    models = usage.summarize(str(path))['models']
    assert models['claude-opus-5-5']['totals'] == {'input': 3, 'output': 50, 'read': 3000, 'write_5m': 0, 'write_1h': 500}
    assert models['claude-opus-5-5']['cost'] == round((3 * 4.0 + 50 * 20.0 + 3000 * 0.2 + 500 * 8.0) / 1e6, 4)
    assert models['claude-sonnet-5-5']['totals']['output'] == 500


@pytest.mark.parametrize('model,family', [
    ('claude-opus-5-6', 'opus-5-6'), ('claude-opus-5-5', 'opus-5-5'), ('claude-opus-5', 'opus-5'),
    ('claude-opus-4-8', 'opus-4'), ('claude-opus-4-5-20251101', 'opus-4'), ('claude-opus-4-7[1m]', 'opus-4'),
    ('claude-sonnet-5-6', 'sonnet-5-6'), ('claude-sonnet-5-5', 'sonnet-5-5'), ('claude-sonnet-5', 'sonnet-5'),
    ('claude-sonnet-4-6', 'sonnet-4'), ('claude-sonnet-4-20250514', 'sonnet-4'),
    ('claude-fable-5-2', 'fable-5-2'), ('claude-fable-5-1', 'fable-5-1'), ('claude-fable-5', 'fable-5'),
    ('claude-haiku-5-5', 'haiku-5-5'), ('claude-haiku-4-5-20251001', 'haiku-4-5'),
    ('anthropic/claude-sonnet-4.5', 'sonnet-4'), ('us.anthropic.claude-opus-4-6-v1:0', 'opus-4'),
    ('claude-sonnet-4-5@20250929', 'sonnet-4')])
def test_a_listed_version_has_its_own_family_and_a_price(model, family):
    assert usage.family(model) == family and usage.cost({model: {'input': 1}}) > 0


@pytest.mark.parametrize('model,family', [
    ('opus', 'opus'), ('sonnet', 'sonnet'), ('haiku', 'haiku'), ('fable', 'fable'), ('sonnet[1m]', 'sonnet'), ('Opus', 'opus'),
    ('opusplan', 'claude'),
    ('claude-opus-5-7', 'opus'), ('claude-opus-6', 'opus'), ('claude-opus-5-55', 'opus'), ('claude-haiku-6', 'haiku'),
    ('claude-sonnet-5-7-20270101', 'sonnet'), ('claude-mythos-5-1', 'mythos'), ('claude-opus-4-1-20250805', 'opus'),
    ('claude-opus-4-20250514', 'opus'), ('claude-3-5-sonnet-20241022', 'sonnet'), ('claude-newline-7', 'claude')])
def test_an_alias_or_unlisted_version_has_its_lines_family_and_no_price(model, family):
    assert usage.family(model) == family and usage.cost({model: {'input': 1}}) is None


def test_a_model_that_is_not_claude_is_other():
    for model in ('gpt-5', 'z-ai/glm-5', 'acme/opus-mt-en', '', None):
        assert usage.family(model) == 'other'
        assert usage.cost({model or '': {'input': 1}}) is None


# Per million tokens: input, output, cache read.
@pytest.mark.parametrize('model,inp,out,read', [
    ('claude-opus-5-6', 4, 20, .20), ('claude-opus-5-5', 4, 20, .20), ('claude-opus-5', 5, 25, .50), ('claude-opus-4-8', 5, 25, .50),
    ('claude-sonnet-5-6', 2, 10, .10), ('claude-sonnet-5-5', 2, 10, .10), ('claude-sonnet-5', 2, 10, .20), ('claude-sonnet-4-6', 3, 15, .30),
    ('claude-fable-5-2', 8, 40, .20), ('claude-fable-5-1', 10, 50, .25), ('claude-fable-5', 10, 50, 1.0),
    ('claude-haiku-5-5', .10, .50, .01), ('claude-haiku-4-5', 1, 5, .10)])
def test_costs_match_the_price_table(model, inp, out, read):
    million = lambda field: usage.cost({model: {field: 1_000_000}})  # noqa: E731
    assert [million(f) for f in ('input', 'output', 'read', 'write_5m', 'write_1h')] == pytest.approx(
        [inp, out, read, inp * 1.25, inp * 2])


def haiku_turn(ident, read, model='claude-haiku-5-5'):
    """One request of 1,000 input, 2,000 5-minute write and READ cache-read tokens, with 500 out."""
    return json.dumps({'type': 'assistant', 'requestId': ident, 'timestamp': '2026-01-01T00:00:00Z', 'message': {
        'id': ident, 'model': model, 'usage': {'input_tokens': 1000, 'output_tokens': 500, 'cache_read_input_tokens': read,
                                               'cache_creation_input_tokens': 2000}}}) + '\n'


def test_haiku_5_5_prices_each_request_by_its_own_prompt_length(tmp_path):
    short = (1000 * .10 + 500 * .50 + 97_000 * .01 + 2000 * .125) / 1e6  # 100,000 prompt tokens
    long = (1000 * .50 + 500 * 2.50 + 97_001 * .05 + 2000 * .625) / 1e6  # 100,001
    path = tmp_path / 't.jsonl'
    path.write_text(haiku_turn('a', 97_000))
    assert usage.summarize(str(path), keep=False)['cost'] == round(short, 4)
    path.write_text(haiku_turn('a', 97_001))
    assert usage.summarize(str(path), keep=False)['cost'] == round(long, 4)
    path.write_text(haiku_turn('a', 97_000) + haiku_turn('b', 97_001) + haiku_turn('c', 97_000))
    got = usage.summarize(str(path), keep=False)
    assert usage.cost({m: u['totals'] for m, u in got['models'].items()}) == pytest.approx(2 * short + long)
    assert got['totals'] == {'input': 3000, 'output': 1500, 'read': 291_001, 'write_5m': 6000, 'write_1h': 0}


def test_only_a_model_with_a_long_prompt_price_splits_its_totals(tmp_path):
    path = tmp_path / 't.jsonl'
    path.write_text(haiku_turn('a', 500_000, model='claude-opus-5-6'))
    totals = usage.summarize(str(path))['models']['claude-opus-5-6']['totals']
    assert set(totals) == {'input', 'output', 'read', 'write_5m', 'write_1h'}


def test_haiku_5_5_turn_and_cold_costs_follow_the_context():
    level = lambda context: usage.context_level(context, 'claude-haiku-5-5', 60, 80)  # noqa: E731
    assert (level(100_000)['turn_cost'], level(100_000)['cold_cost']) == (.001, .02)
    assert (level(200_000)['turn_cost'], level(200_000)['cold_cost']) == (.01, .2)


def test_second_call_reads_only_new_bytes(tmp_path, monkeypatch):
    path = tmp_path / 't.jsonl'
    path.write_bytes(FIXTURE.read_bytes())
    usage.summarize(str(path))
    extra = json.dumps({'type': 'assistant', 'requestId': 'r9', 'timestamp': '2026-01-01T00:09:00Z', 'message': {
        'id': 'm9', 'model': 'claude-haiku-4-5', 'usage': {'input_tokens': 1, 'output_tokens': 2}}}) + '\n'
    with open(path, 'ab') as f:
        f.write(extra.encode() + b'{"partial')  # an unfinished last line
    reads = []
    real_open = open

    def spy(file, mode='r', *a, **kw):
        f = real_open(file, mode, *a, **kw)
        if str(file) == str(path):
            real_read = f.read
            f.read = lambda *x: reads.append(len(r := real_read(*x))) or r
        return f
    monkeypatch.setattr('builtins.open', spy)
    got = usage.summarize(str(path))
    assert reads == [len(extra) + len('{"partial')]
    assert got['totals']['input'] == 19 and got['context'] == 1 and got['ttl'] is None
    with real_open(path, 'ab') as f:
        f.write(b'"}\n')  # the line completes without a type: ignored, offset advances
    assert usage.summarize(str(path))['totals']['input'] == 19


def test_truncated_file_is_reparsed(tmp_path):
    path = tmp_path / 't.jsonl'
    path.write_bytes(FIXTURE.read_bytes())
    usage.summarize(str(path))
    first = FIXTURE.read_bytes().splitlines(True)[:2]
    path.write_bytes(b''.join(first))
    assert usage.summarize(str(path))['totals']['output'] == 100


def test_missing_or_empty_transcript(tmp_path):
    assert usage.summarize(str(tmp_path / 'none.jsonl')) is None
    empty = tmp_path / 'e.jsonl'
    empty.write_text('{"type":"user"}\n')
    assert usage.summarize(str(empty)) is None


def test_unknown_model_has_no_cost(tmp_path):
    path = tmp_path / 't.jsonl'
    path.write_text(json.dumps({'type': 'assistant', 'message': {'id': 'x', 'model': 'mystery', 'usage': {'input_tokens': 5}}}) + '\n')
    assert usage.summarize(str(path))['cost'] is None


def test_transcript_path_and_status(tmp_path):
    agent = {'agent': 'claude', 'session_id': 'abc', 'cwd': '/work/my.repo', 'updated_at': 1}
    assert usage.transcript_path(agent, home='/h') == '/h/.claude/projects/-work-my-repo/abc.jsonl'
    assert usage.transcript_path({**agent, 'transcript_path': '/x/y.jsonl'}) == '/x/y.jsonl'
    assert usage.for_status({'agents': [{'agent': 'codex', 'session_id': 'c'}]}) is None


def test_feature_announced_and_bundled():
    from devbox.install import bootstrap
    assert 'usage' in release.FEATURES
    assert 'devbox/usage.py' in bootstrap.BUNDLE_APP_FILES


def test_context_level_thresholds_are_absolute_tokens():
    level = lambda context, model='claude-opus-5-5', warn=150_000, high=250_000: usage.context_level(context, model, warn, high)  # noqa: E731
    assert level(149_999)['level'] is None
    assert level(150_000)['level'] == 'warn'
    assert level(249_999)['level'] == 'warn'
    assert level(250_000)['level'] == 'high'
    assert level(300_000)['level'] == 'high'  # 30% of 1M: the old percent levels stayed silent until 600K
    assert level(300_000)['pct'] == 30
    assert level(100_000, warn=40_000, high=45_000)['level'] == 'high'


def test_high_below_warn_counts_as_warn():
    got = usage.context_level(130_000, 'claude-sonnet-5-5', 120_000, 100_000)
    assert got['level'] == 'high'  # passes the raised level of 120K
    assert usage.context_level(110_000, 'claude-sonnet-5-5', 120_000, 100_000)['level'] is None


def test_the_window_only_sets_the_displayed_percent():
    assert usage.context_level(300_000, 'claude-sonnet-5-5', 150_000, 250_000, window=500_000)['pct'] == 60
    assert usage.context_level(300_000, 'claude-sonnet-5-5', 150_000, 250_000, window=500_000)['level'] == 'high'
    assert usage.context_level(100_000, 'claude-haiku-4-5', 150_000, 250_000)['pct'] == 50  # a 200K model


def test_current_models_default_to_the_extended_window():
    for model in ('claude-opus-5-5', 'claude-sonnet-5-5', 'claude-fable-5-1'):
        assert usage.window_of(100_000, [model]) == 1_000_000, model
    for model in ('claude-haiku-4-5-20251001', 'claude-opus-4-5', 'claude-opus-4-7', 'claude-sonnet-4-5'):
        assert usage.window_of(100_000, [model]) == 200_000, model
    assert usage.context_level(150_000, 'claude-opus-5-5', 150_000, 250_000)['pct'] == 15


def test_cold_cost_is_the_one_hour_cache_write_price():
    assert usage.context_level(250_000, 'claude-opus-5-5', 60, 80)['cold_cost'] == 2.0  # 4.0 input x 2
    assert usage.context_level(250_000, 'mystery', 60, 80)['cold_cost'] is None


def test_turn_cost_is_the_warm_cache_read_price():
    assert usage.context_level(100_000, 'claude-opus-5-5', 60, 80)['turn_cost'] == round(100_000 * 0.20 / 1e6, 4)
    assert usage.context_level(100_000, 'mystery', 60, 80)['turn_cost'] is None


def test_window_override_wins_and_the_extended_model_suffix_counts():
    assert usage.window_of(100_000) == 200_000
    assert usage.window_of(100_000, ['claude-opus-4-7[1m]']) == 1_000_000
    assert usage.window_of(100_000, ['', 'claude-opus-4-7']) == 200_000
    assert usage.window_of(100_000, ['claude-opus-4-7[1m]'], override=300_000) == 300_000
    got = usage.context_level(160_000, 'claude-opus-4-7', 150_000, 250_000, hints=('claude-opus-4-7[1m]',))
    assert got['level'] == 'warn' and got['pct'] == 16  # the level is in tokens, the percent is only the display
    assert usage.context_level(160_000, 'claude-opus-4-7', 150_000, 250_000, window=1_000_000)['pct'] == 16


def test_parse_context_window():
    assert usage.parse_context_window('auto') is None and usage.parse_context_window('') is None
    assert usage.parse_context_window(' 1000000 ') == 1_000_000
    for bad in ('big', '5', '-1', '1.5'):
        try:
            usage.parse_context_window(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def _turn(i, context):
    return json.dumps({'type': 'assistant', 'timestamp': 't', 'requestId': 'r%d' % i,
                       'message': {'id': 'm%d' % i, 'model': 'claude-sonnet-5-5',
                                   'usage': {'input_tokens': 0, 'output_tokens': 1, 'cache_read_input_tokens': context}}}) + '\n'


def test_last_context_reads_only_the_end_of_a_large_transcript(tmp_path, monkeypatch):
    path = tmp_path / 'big.jsonl'
    path.write_text(''.join(_turn(i, 1000 + i) + json.dumps({'type': 'user', 'text': 'x' * 2000}) + '\n' for i in range(4000))
                    + _turn(9999, 123_456))
    assert path.stat().st_size > 8_000_000
    read = []
    real_open = open

    class Counting:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

        def read(self, *n):
            data = self.f.read(*n)
            read.append(len(data))
            return data

        def __getattr__(self, name):
            return getattr(self.f, name)

    monkeypatch.setattr(usage, 'open', lambda p, mode='r': Counting(real_open(p, mode)), raising=False)
    assert usage.last_context(str(path)) == {'context': 123_456, 'model': 'claude-sonnet-5-5'}
    assert sum(read) <= usage.TAIL_BYTES[0]


def test_last_context_widens_when_the_tail_has_no_turn_and_handles_small_or_missing_files(tmp_path):
    path = tmp_path / 't.jsonl'
    path.write_text(_turn(1, 777) + json.dumps({'type': 'user', 'text': 'y' * 400_000}) + '\n')
    assert usage.last_context(str(path))['context'] == 777  # the turn is older than the first 256 KB
    path.write_text(_turn(1, 5))
    assert usage.last_context(str(path))['context'] == 5
    path.write_text('')
    assert usage.last_context(str(path)) is None
    assert usage.last_context(str(tmp_path / 'none')) is None


def test_parse_autocompact():
    for off in ('off', 'auto', '', ' OFF '):
        assert usage.parse_autocompact(off) is None
    assert usage.parse_autocompact('250k') == 250_000 and usage.parse_autocompact(' 250000 ') == 250_000
    assert usage.parse_autocompact('1m') == 1_000_000 and usage.parse_autocompact('100K') == 100_000
    for bad in ('99999', '99k', '1001k', '2m', 'k', '1.5m', '-250k', 'big'):
        with pytest.raises(ValueError):
            usage.parse_autocompact(bad)


def _provider_summary():
    totals = {'input': 1000, 'output': 2000, 'read': 90_000, 'write_5m': 5000, 'write_1h': 0}
    return {'context': 96_000, 'model': 'anthropic/claude-sonnet-4', 'totals': totals, 'cost': 0.5,
            'models': {'anthropic/claude-sonnet-4': {'totals': totals, 'cost': 0.5}}, 'level': None, 'pct': 48,
            'turn_cost': 0.03, 'cold_cost': 0.6}


def test_a_per_token_provider_is_priced_by_its_own_list_not_claude_prices():
    pricing = {'context': 1_000_000, 'price_in': 1.0, 'price_out': 4.0, 'price_read': 0.1, 'billing': 'per_token'}
    got = usage.priced(_provider_summary(), pricing)
    cost = round((1000 * 1.0 + 2000 * 4.0 + 90_000 * 0.1 + 5000 * 1.0) / 1e6, 4)
    assert (got['window'], got['pct'], got['billing'], got['cost']) == (1_000_000, 9, 'per_token', cost)
    assert got['models']['anthropic/claude-sonnet-4']['cost'] == cost
    assert got['turn_cost'] == round(96_000 * 0.1 / 1e6, 4) and got['cold_cost'] == round(96_000 * 1.0 / 1e6, 4)
    no_read = usage.priced(_provider_summary(), {**pricing, 'price_read': None})
    assert no_read['turn_cost'] == round(96_000 * 1.0 / 1e6, 4)


def test_a_subscription_or_unpriced_provider_shows_tokens_only():
    for pricing in ({'context': 1_000_000, 'price_in': 1.0, 'price_out': 4.0, 'billing': 'subscription'},
                    {'context': 64_000, 'billing': 'none'}):
        got = usage.priced(_provider_summary(), pricing)
        assert (got['cost'], got['turn_cost'], got['cold_cost'], got['billing']) == (None, None, None, pricing['billing'])
        assert got['models']['anthropic/claude-sonnet-4']['cost'] is None and got['window'] == pricing['context']
    unknown = usage.priced(_provider_summary(), None)
    assert (unknown['window'], unknown['pct'], unknown['cost'], unknown['billing']) == (None, None, None, 'none')


ROLLOUT = Path(__file__).resolve().parents[2] / 'fixtures/usage/codex-0.180/rollout.jsonl'
THREAD = '01a2b41d-76b1-70f2-b7d0-97d27eb3b38e'


def _rollout_lines():
    return ROLLOUT.read_bytes().splitlines(True)


def _codex_agent(path, **extra):
    return {'agent': 'codex', 'session_id': THREAD, 'transcript_path': str(path), 'updated_at': 1, **extra}


def test_codex_rollout_totals_split_cached_from_input(tmp_path):
    path = tmp_path / 'r.jsonl'
    path.write_bytes(ROLLOUT.read_bytes())
    got = usage.summarize_codex(str(path))
    assert got['totals'] == {'input': 7300, 'output': 380, 'read': 3300, 'write_5m': 0, 'write_1h': 0}
    assert (got['agent'], got['context'], got['window'], got['model']) == ('codex', 1800, 258_400, 'gpt-5.4')
    assert (got['cost'], got['ttl'], got['estimate']) == (None, None, True)
    assert got['last_at'].startswith('2026-12-26T')
    assert got['models']['gpt-5.5']['totals'] == {'input': 6200, 'output': 330, 'read': 2600, 'write_5m': 0, 'write_1h': 0}
    assert got['models']['gpt-5.4']['totals'] == {'input': 1100, 'output': 50, 'read': 700, 'write_5m': 0, 'write_1h': 0}
    assert got['models']['gpt-5.4']['cost'] is None


def test_codex_context_after_a_compaction_is_its_estimated_total(tmp_path):
    lines = _rollout_lines()
    compacted = next(i for i, line in enumerate(lines) if b'"total_tokens":11038' in line)
    path = tmp_path / 'r.jsonl'
    path.write_bytes(b''.join(lines[:compacted + 1]))
    assert usage.summarize_codex(str(path))['context'] == 11_038


def test_codex_rollout_is_read_incrementally(tmp_path):
    lines = _rollout_lines()
    path = tmp_path / 'r.jsonl'
    path.write_bytes(b''.join(lines[:6]))
    usage.summarize_codex(str(path))
    with open(path, 'ab') as f:
        f.write(b''.join(lines[6:]))
    assert usage.summarize_codex(str(path))['totals']['input'] == 7300


def test_codex_cache_writes_are_not_counted_as_input(tmp_path):
    use = {'input_tokens': 100, 'cached_input_tokens': 60, 'cache_write_input_tokens': 30, 'output_tokens': 5}
    path = tmp_path / 'r.jsonl'
    path.write_text(json.dumps({'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {
        'total_token_usage': use, 'last_token_usage': use}}}) + '\n')
    got = usage.summarize_codex(str(path))
    assert got['totals'] == {'input': 10, 'output': 5, 'read': 60, 'write_5m': 30, 'write_1h': 0}
    assert got['window'] is None


def test_codex_rollout_without_token_counts_has_no_usage(tmp_path):
    path = tmp_path / 'r.jsonl'
    path.write_bytes(b''.join(_rollout_lines()[:2]) + b'{"type":"event_msg","payload":{"type":"token_count","info":null}}\n')
    assert usage.summarize_codex(str(path)) is None
    assert usage.summarize_codex(str(tmp_path / 'none')) is None


def test_rollout_path_is_found_by_thread_id(tmp_path, monkeypatch):
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    folder = tmp_path / 'sessions/2026/12/26'
    folder.mkdir(parents=True)
    path = folder / ('rollout-2026-12-26T20-49-19-%s.jsonl' % THREAD)
    path.write_text('')
    assert usage.rollout_path({'session_id': THREAD}) == str(path)
    assert usage.rollout_path({'session_id': '*'}) is None
    assert usage.rollout_path({'session_id': '01a2b41d-0000-0000-0000-000000000000'}) is None
    assert usage.rollout_path({'session_id': THREAD, 'transcript_path': '/x/y.jsonl'}) == '/x/y.jsonl'


def test_status_of_a_codex_session_measures_against_the_reported_window(tmp_path):
    path = tmp_path / 'r.jsonl'
    path.write_bytes(ROLLOUT.read_bytes())
    got = usage.for_status({'agents': [_codex_agent(path)]}, warn=1000, high=5000, window=500_000,
                           hints=('claude-opus-4-7[1m]',))
    assert (got['level'], got['pct'], got['window']) == ('warn', 0, 258_400)
    assert (got['turn_cost'], got['cold_cost']) == (None, None)


def test_status_prefers_the_claude_agent_over_a_newer_codex_one(tmp_path):
    rollout, transcript = tmp_path / 'r.jsonl', tmp_path / 't.jsonl'
    rollout.write_bytes(ROLLOUT.read_bytes())
    transcript.write_bytes(FIXTURE.read_bytes())
    claude = {'agent': 'claude', 'transcript_path': str(transcript), 'updated_at': 0}
    assert usage.for_status({'agents': [_codex_agent(rollout, updated_at=9), claude]})['context'] == 3503


def test_a_codex_session_on_a_per_token_provider_is_priced(tmp_path):
    path = tmp_path / 'r.jsonl'
    path.write_bytes(ROLLOUT.read_bytes())
    pricing = {'context': 1_000_000, 'price_in': 1.0, 'price_out': 4.0, 'price_read': 0.1, 'billing': 'per_token'}
    got = usage.priced(usage.for_status({'agents': [_codex_agent(path)]}), pricing)
    assert (got['window'], got['cost']) == (1_000_000, round((7300 * 1.0 + 380 * 4.0 + 3300 * 0.1) / 1e6, 4))


def test_each_model_is_priced_by_its_own_provider_entry():
    pricing = {'context': 1_000_000, 'price_in': 1.0, 'price_out': 4.0, 'price_read': 0.1, 'billing': 'per_token'}
    summary = _provider_summary()
    summary['models']['z-ai/glm-5.3'] = {'totals': dict(summary['totals']), 'cost': None}
    entries = {'anthropic/claude-sonnet-4': pricing, 'z-ai/glm-5.3': {**pricing, 'price_out': 40.0}}
    got = usage.priced(summary, pricing, entries.get)
    one, two = got['models']['anthropic/claude-sonnet-4'], got['models']['z-ai/glm-5.3']
    assert one['price']['output'] == 4.0 and two['price']['output'] == 40.0 and two['cost'] > one['cost']
    assert usage.priced(summary, pricing, lambda model: None)['models']['z-ai/glm-5.3']['price'] is None


def test_a_summary_without_per_model_totals_keeps_having_none():
    summary = _provider_summary()
    del summary['models']
    assert 'models' not in usage.priced(summary, None)


def _pi_entry(provider='openrouter', model='model-a', usage=None, **message):
    body = {'role': 'assistant', 'provider': provider, 'model': model, 'usage': usage or {
        'input': 100, 'output': 50, 'cacheRead': 1000, 'cacheWrite': 300, 'cacheWrite1h': 100,
        'cost': {'total': 0.123}}}
    body.update(message)
    return json.dumps({'type': 'message', 'timestamp': '2026-12-30T00:00:00Z', 'message': body}) + '\n'


def test_pi_transcript_counts_recorded_costs_and_cache_writes(tmp_path):
    path = tmp_path / 'pi.jsonl'
    path.write_text(
        _pi_entry() +
        _pi_entry(provider='', model='claude-opus-5-5', usage={
            'input': 1_000_000, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0}) +
        json.dumps({'type': 'message', 'message': {'role': 'user', 'content': 'hi'}}) + '\n' +
        json.dumps({'type': 'message', 'message': {'role': 'assistant', 'model': 'x'}}) + '\n' +
        json.dumps({'type': 'other'}) + '\n' + 'not json\n')
    got = usage.summarize_pi(str(path))
    assert got['agent'] == 'pi' and got['estimate'] is False and got['billing'] == 'per_token'
    assert got['totals'] == {'input': 1_000_100, 'output': 50, 'read': 1000, 'write_5m': 200, 'write_1h': 100}
    assert got['context'] == 1_000_000 and got['model'] == 'claude-opus-5-5'
    assert got['models']['openrouter/model-a'] == {
        'totals': {'input': 100, 'output': 50, 'read': 1000, 'write_5m': 200, 'write_1h': 100},
        'cost': 0.123}
    assert got['models']['claude-opus-5-5']['cost'] == 4.0
    assert got['cost'] == 4.123
    assert got['last_at'] == '2026-12-30T00:00:00Z'


def test_pi_transcript_without_usage_entries_is_empty(tmp_path):
    path = tmp_path / 'pi.jsonl'
    path.write_text(json.dumps({'type': 'message', 'message': {'role': 'user', 'content': 'hi'}}) + '\n')
    assert usage.summarize_pi(str(path)) is None
    assert usage.summarize_pi(str(tmp_path / 'none.jsonl')) is None
    zero = tmp_path / 'zero.jsonl'
    zero.write_text(_pi_entry(usage={'input': 10, 'output': 0, 'cost': 0}))
    got = usage.summarize_pi(str(zero))
    assert got['cost'] == 0 and got['context'] == 10


def test_pi_transcript_path_uses_pi_environment_and_safe_ids(tmp_path, monkeypatch):
    for name in ('PI_CODING_AGENT_DIR', 'PI_CODING_AGENT_SESSION_DIR'):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / 'home'
    default_root = home / '.pi' / 'agent' / 'sessions' / 'project'
    default_root.mkdir(parents=True)
    found = default_root / '2026-12-30_abc-123.jsonl'
    found.write_text('')
    agent = {'agent': 'pi', 'session_id': 'abc-123', 'cwd': '/work/repo', 'updated_at': 1}
    assert usage.transcript_path(agent, home=str(home)) == str(found)
    assert usage.transcript_path({**agent, 'transcript_path': str(tmp_path / 'explicit.jsonl')}) == str(
        tmp_path / 'explicit.jsonl')
    assert usage.transcript_path({'agent': 'pi', 'session_id': '*'}, home=str(home)) is None
    assert usage.transcript_path({'agent': 'pi', 'session_id': '../abc'}, home=str(home)) is None
    assert usage.transcript_path({'agent': 'pi', 'session_id': 'missing'}, home=str(home)) is None
    assert usage.transcript_path({'agent': 'pi'}, home=str(home)) is None

    agent_dir = tmp_path / 'pi-agent'
    nested = agent_dir / 'sessions' / 'x'
    nested.mkdir(parents=True)
    from_agent_dir = nested / 'sid-456.jsonl'
    from_agent_dir.write_text('')
    monkeypatch.setenv('PI_CODING_AGENT_DIR', str(agent_dir))
    assert usage.transcript_path({'agent': 'pi', 'session_id': 'sid-456'}, home=str(tmp_path / 'other')) == str(
        from_agent_dir)

    custom = tmp_path / 'sessions-custom' / 'y'
    custom.mkdir(parents=True)
    moved = custom / 'sid-456-later.jsonl'
    moved.write_text('')
    monkeypatch.setenv('PI_CODING_AGENT_SESSION_DIR', str(custom.parent))
    assert usage.transcript_path({'agent': 'pi', 'session_id': 'sid-456'}) == str(moved)


def test_status_of_a_pi_session_uses_its_transcript_and_context_thresholds(tmp_path):
    path = tmp_path / 'pi.jsonl'
    path.write_text(_pi_entry())
    agent = {'agent': 'pi', 'session_id': 'abc-123', 'transcript_path': str(path), 'updated_at': 1}
    got = usage.for_status({'agents': [agent]}, warn=1000, high=1200)
    assert got['agent'] == 'pi' and got['context'] == 1400
    assert got['level'] == 'high' and got['pct'] == 0 and got['cost'] == 0.123
    assert usage.last_context(str(path)) == {'context': 1400, 'model': 'openrouter/model-a'}
