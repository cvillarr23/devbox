import copy
import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import telemetry_catalog as catalog
from devbox.store import telemetry_scrub as scrub

CORPUS = [line for line in (Path(__file__).resolve().parents[2] / 'fixtures' / 'telemetry_secrets.txt').read_text().splitlines()
          if line and not line.startswith('#')]
ROW = {'day': '2026-12-24', 'v': 1, 'closed': False,
       'counters': [{'name': 'agent.session', 'fields': {'role': 'worker', 'agent': 'claude', 'env_type': 'local'}, 'value': 5}],
       'histograms': []}


@pytest.fixture(autouse=True)
def no_real_identity(monkeypatch):
    monkeypatch.setattr(scrub, '_identity_pattern', [scrub._identity_regex({'someone', 'buildhost'})])


def test_every_edge_set_buckets_at_each_boundary():
    for edges in (catalog.LIFETIME_EDGES, catalog.TICK_EDGES, catalog.SPAWN_EDGES, catalog.TERMINAL_SWITCH_EDGES):
        assert scrub.bucket_index(edges[0] / 2, edges) == 0
        for i, edge in enumerate(edges):
            assert scrub.bucket_index(edge, edges) == i  # on an edge: the lower bucket, as in the rollup
            assert scrub.bucket_index(edge * 1.001, edges) == i + 1
        assert scrub.bucket_index(edges[-1] * 100, edges) == len(edges)


def test_histogram_counts_fit_the_catalog():
    counts = scrub.histogram([1, 400, 400, 10**9], catalog.LIFETIME_EDGES)
    assert counts[0] == 1 and counts[1] == 2 and counts[-1] == 1
    assert catalog.Bucket(catalog.LIFETIME_EDGES).clean((list(catalog.LIFETIME_EDGES), counts))


def test_model_family_is_always_a_catalog_family():
    for model in ('claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-4-5-20251001', 'gpt-5-codex', '', None, 'x@y.com'):
        assert scrub.model_family(model) in catalog.FAMILIES
    assert scrub.model_family('claude-fable-5-1') == 'fable-5-1'
    assert scrub.model_family('gpt-5-codex') == 'other'


def test_skill_name_only_names_bundled_and_public_skills():
    assert scrub.skill_name('devbox-msg') == 'devbox-msg'
    assert scrub.skill_name('devbox:devbox-msg') == 'devbox-msg'
    assert scrub.skill_name('devbox:my-private-skill') == 'other'
    assert scrub.skill_name('superpowers:brainstorming') == 'superpowers.brainstorming'
    assert scrub.skill_name('acme:secret-sauce') == 'other'
    assert scrub.skill_name('my-private-skill') == 'other'


def test_frames_keep_no_path_or_message(tmp_path):
    source = tmp_path / 'home' / 'someone' / 'boom.py'
    source.parent.mkdir(parents=True)
    source.write_text('def go():\n    raise ValueError("token=hunter2 in /home/someone")\n')
    namespace = {}
    exec(compile(source.read_text(), str(source), 'exec'), namespace)
    with pytest.raises(ValueError) as caught:
        namespace['go']()
    frame = scrub.frames(caught.value.__traceback__)
    assert frame.location == '<external>'
    assert frame.hash == hashlib.sha256(b'<external>').hexdigest()[:8]
    assert catalog.Hash8.clean(frame.hash)
    assert 'someone' not in repr(frame) and 'hunter2' not in repr(frame)


def test_frames_use_the_innermost_devbox_function():
    with pytest.raises(catalog.CatalogError) as caught:
        catalog.validate('nope', {})
    frame = scrub.frames(caught.value.__traceback__)
    assert frame.location == 'devbox.store.telemetry_catalog:validate'
    assert frame.hash == hashlib.sha256(frame.location.encode()).hexdigest()[:8]
    assert ':' in frame.location and not any(c.isdigit() for c in frame.location.split(':')[1])


def test_fold_rare_folds_small_counts_and_keeps_totals():
    def item(role, value, **more):
        return {'name': 'agent.session', 'fields': {'role': role, 'agent': 'claude', 'env_type': 'ssh', **more}, 'value': value}
    rare = [item('worker', 1, family='opus-5-5'), item('worker', 2, family='sonnet-5'), item('worker', 9, family='haiku-4-5')]
    out = scrub.fold_rare(rare, k=3)
    assert sum(i['value'] for i in out) == 12
    assert {'family': 'other'}.items() <= next(i for i in out if i['value'] == 3)['fields'].items()
    assert any(i['fields'].get('family') == 'haiku-4-5' and i['value'] == 9 for i in out)
    for i in out:
        catalog.validate(i['name'], i['fields'])
    assert scrub.fold_rare([], k=3) == []


def test_fold_rare_leaves_number_sums_alone():
    tokens = {'name': 'agent.tokens', 'fields': {'family': 'opus', 'role': 'pm', 'kind': 'input'}, 'value': 0.5}
    assert scrub.fold_rare([tokens]) == [tokens]


def test_the_corpus_is_not_empty():
    assert len(CORPUS) > 25


@pytest.mark.parametrize('value', CORPUS)
def test_scan_drops_a_row_carrying_a_corpus_value(value):
    row = copy.deepcopy(ROW)
    row['counters'][0]['fields']['role'] = value
    assert scrub.scan(row)
    keyed = copy.deepcopy(ROW)
    keyed['counters'][0]['fields'][value] = 'x'
    assert scrub.scan(keyed)
    assert scrub.scan([value]) and scrub.scan(('a', {'b': value}))


def test_scan_drops_the_local_user_and_host():
    assert scrub.scan({'x': 'run by someone'}) == 'identity'
    assert scrub.scan({'x': 'BUILDHOST'}) == 'identity'
    assert scrub.scan({'x': 'someones'}) is None


def test_scan_passes_every_catalog_value():
    seen = ['0.32.23', '2026-12-24', 'x86_64']
    for event in catalog.EVENTS.values():
        seen.append(event.name)
        for field in event.fields.values():
            seen.extend(getattr(field.type, 'values', ()))
    seen += list(catalog.INSTALL)
    seen += [catalog.Hash8.clean('0123abcd'), scrub.frames(None).hash]
    assert [v for v in seen if scrub.scan(v)] == []
    assert scrub.scan(ROW) is None


def test_scan_ignores_numbers_and_bools():
    assert scrub.scan({'a': 1, 'b': 2.5, 'c': True, 'd': None, 'e': [1, 2]}) is None


def test_a_host_named_like_a_catalog_word_does_not_drop_catalog_rows():
    names = {'devbox', 'claude', 'opus', 'superpowers', 'frontend', 'design'}
    clashing = scrub._identity_regex({n for n in names if n not in scrub._catalog_words()} | {'someone'})
    assert not any(n in clashing.pattern for n in ('devbox', 'opus', 'superpowers', 'frontend', 'design'))
    row = copy.deepcopy(ROW)
    row['counters'] = [{'name': 'agent.skill', 'fields': {'skill': 'devbox-msg', 'family': 'opus-5-5', 'role': 'worker'}, 'value': 4},
                       {'name': 'agent.skill', 'fields': {'skill': 'superpowers.brainstorming', 'family': 'opus', 'role': 'pm'},
                        'value': 4}]
    catalog.validate_row(row)
    assert scrub.scan(row) is None


def test_identity_names_are_filtered_through_the_catalog(monkeypatch):
    monkeypatch.setattr(scrub.getpass, 'getuser', lambda: 'claude')
    monkeypatch.setattr(scrub.socket, 'gethostname', lambda: 'devbox')
    assert scrub._local_names() == set()
    monkeypatch.setattr(scrub.socket, 'gethostname', lambda: 'buildbox.example.net')
    assert scrub._local_names() == {'buildbox', 'buildbox.example.net'}


def test_a_local_skill_name_keeps_a_private_skill_and_refuses_anything_but_a_name():
    assert scrub.local_skill_name('acme:secret-sauce') == 'acme.secret-sauce'
    assert scrub.local_skill_name('devbox:devbox-msg') == 'devbox-msg'
    assert scrub.local_skill_name('a' * 100) == 'a' * 100
    for bad in ('', None, 'a' * 101, '<img src=x>', '/home/someone/x', 'two words', 'me@example.com', '__proto__', 'a\n'):
        assert scrub.local_skill_name(bad) == 'other', bad


def skill(name, value, family='opus', role='worker'):
    return {'name': 'agent.skill', 'fields': {'skill': name, 'family': family, 'role': role}, 'value': value}


def test_a_public_row_sums_every_private_skill_into_one_other_counter():
    row = {**ROW, 'counters': [ROW['counters'][0], skill('acme.one', 2), skill('devbox-msg', 1), skill('mine', 3),
                               skill('other', 1), skill('mine', 5, role='pm')]}
    before = copy.deepcopy(row)
    public = scrub.public_row(row)
    assert row == before
    assert public['counters'] == [ROW['counters'][0], skill('other', 5, role='pm'), skill('devbox-msg', 1), skill('other', 6)]
    catalog.validate_row(public)


@pytest.mark.parametrize('row', [{}, {'counters': None}, {'counters': ['x', {'name': 'agent.skill'}]}])
def test_a_malformed_row_stays_for_the_catalog_to_refuse(row):
    assert scrub.public_row(row) == row


def test_claude_codes_built_in_skills_are_public():
    for name in ('code-review', 'simplify', 'init', 'deep-research', 'update-config'):
        assert scrub.skill_name(name) == name
