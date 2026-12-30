"""The telemetry catalog: its types, validate and validate_row, and the files generated from it."""
import ast
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'app'))
from devbox import usage  # noqa: E402
from devbox.install import bootstrap  # noqa: E402
from devbox.runtime import spawn  # noqa: E402
from devbox.store import stats  # noqa: E402
from devbox.store import telemetry_catalog as catalog  # noqa: E402
from devbox.store.telemetry_catalog import CatalogError  # noqa: E402

MODULE = ROOT / 'app/devbox/store/telemetry_catalog.py'


def row(counters=(), histograms=(), **extra):
    return {'day': '2026-12-24', 'v': 1, 'closed': False, 'counters': list(counters), 'histograms': list(histograms), **extra}


def session(**fields):
    return {'name': 'agent.session', 'fields': {'role': 'pm', 'agent': 'claude', 'env_type': 'ssh', **fields}, 'value': 2}


def tick_histogram(**changes):
    return {'name': 'perf.status_tick_seconds', 'fields': {}, 'edges': list(catalog.TICK_EDGES),
            'counts': [0] * (len(catalog.TICK_EDGES) + 1), **changes}


# The generated files.

def test_catalog_json_is_up_to_date():
    assert (ROOT / 'telemetry-ingest/catalog.json').read_text() == catalog.catalog_json(), \
        'run: python app/devbox/store/telemetry_catalog.py --json'


def test_the_docs_tables_are_up_to_date():
    text = (ROOT / 'docs/guide/telemetry.md').read_text()
    assert catalog.replace_doc_section(text) == text, 'run: python app/devbox/store/telemetry_catalog.py --markdown'


def test_the_cli_writes_both_files(tmp_path, monkeypatch):
    doc = tmp_path / 'telemetry.md'
    doc.write_text('before\n%s\nstale\n%s\nafter\n' % (catalog.DOC_START, catalog.DOC_END))
    monkeypatch.setattr(catalog, 'JSON_PATH', str(tmp_path / 'ingest/catalog.json'))
    monkeypatch.setattr(catalog, 'DOC_PATH', str(doc))
    assert catalog.main(['--json', '--markdown']) == 0
    assert (tmp_path / 'ingest/catalog.json').read_text() == catalog.catalog_json()
    assert doc.read_text() == 'before\n%s\nafter\n' % catalog.markdown_tables()


# Every field is typed, and no type is a free string.

def test_every_field_and_value_has_an_allowed_type():
    for event in catalog.EVENTS.values():
        assert event.kind in ('counter', 'histogram')
        assert isinstance(event.value, catalog.Bucket if event.kind == 'histogram' else (catalog.Int, catalog.Number))
        for field in list(event.fields.values()) + list(catalog.INSTALL.values()):
            assert isinstance(field.type, catalog.TYPES) and not isinstance(field.type, catalog.Bucket)
    assert {t.name for t in (catalog.Hash8, catalog.Version)} == {'hash8', 'version'}  # the only pattern types


def test_every_enum_value_matches_the_pattern():
    for event in catalog.EVENTS.values():
        for field in list(event.fields.values()) + list(catalog.INSTALL.values()):
            if isinstance(field.type, catalog.Enum):
                assert all(catalog.ENUM_VALUE.fullmatch(v) for v in field.type.values)
    with pytest.raises(CatalogError):
        catalog.Enum(('ok', 'Not:ok'))
    with pytest.raises(CatalogError):
        catalog.Enum(('a', 'a'))


# The types.

def test_enum():
    one, many = catalog.Enum(('a', 'b')), catalog.Enum(('a', 'b'), many=True)
    assert one.clean('a') == 'a'
    assert many.clean(['b', 'a']) == ['b', 'a']
    for bad in ('c', 1, None, ['a']):
        with pytest.raises(CatalogError):
            one.clean(bad)
    for bad in ('a', ['a', 'a'], ['c']):
        with pytest.raises(CatalogError):
            many.clean(bad)


def test_int():
    kind = catalog.Int(0, 10)
    assert kind.clean(0) == 0 and kind.clean(10) == 10
    for bad in (True, -1, 11, 1.0, '1', None):
        with pytest.raises(CatalogError):
            kind.clean(bad)


def test_number():
    kind = catalog.Number(0, 100)
    assert kind.clean(1.23456789) == 1.234568
    assert kind.clean(5) == 5
    for bad in (True, -0.1, 100.5, math.nan, math.inf, '1', None):
        with pytest.raises(CatalogError):
            kind.clean(bad)


def test_bucket():
    kind = catalog.Bucket((1, 2))
    assert kind.clean(([1, 2], [0, 3, 1])) == ([1, 2], [0, 3, 1])
    for bad in (([1, 3], [0, 0, 0]), ([1, 2], [0, 0]), ([1, 2], [0, -1, 0]), ([1, 2], [0, 1.5, 0]),
                ([1, 2], [0, True, 0]), ((1, 2), [0, 0, 0])):
        with pytest.raises(CatalogError):
            kind.clean(bad)


def test_hash8_version_and_bool():
    assert catalog.Hash8.clean('0a1b2c3d') == '0a1b2c3d'
    for bad in ('0A1B2C3D', '0a1b2c3', '0a1b2c3d4', 'g0000000', 12345678):
        with pytest.raises(CatalogError):
            catalog.Hash8.clean(bad)
    for good in ('0.32.23', '1.0.0-rc1'):
        assert catalog.Version.clean(good) == good
    for bad in ('0.32', 'v1.0.0', '1.0.0 ', '1.0.0-rc.1', '1.0.0\n'):
        with pytest.raises(CatalogError):
            catalog.Version.clean(bad)
    assert catalog.Bool.clean(False) is False
    with pytest.raises(CatalogError):
        catalog.Bool.clean(0)


# validate and validate_row.

def test_validate_returns_the_cleaned_fields():
    assert catalog.validate('agent.cost_usd', {'family': 'opus', 'role': 'pm'}) == {'family': 'opus', 'role': 'pm'}
    assert catalog.validate('error.status_tick', {}) == {}


@pytest.mark.parametrize('name, fields', [
    ('agent.unknown', {}),
    (None, {}),
    ('agent.cost_usd', {'family': 'opus', 'role': 'pm', 'repo': 'acme'}),   # unknown field
    ('agent.cost_usd', {'family': 'opus'}),                                 # missing field
    ('agent.cost_usd', {'family': 'gpt-9', 'role': 'pm'}),                  # not in the enum
    ('agent.cost_usd', {'family': 'opus', 'role': 1}),                      # wrong type
    ('error.exception', {'source': 'hub', 'exc_type': 'valueerror', 'frame': '/home/alice'}),
    ('agent.cost_usd', ['family']),
])
def test_validate_rejects(name, fields):
    with pytest.raises(CatalogError):
        catalog.validate(name, fields)


def test_optional_fields_may_be_left_out():
    assert catalog.validate('agent.session', session()['fields']) == session()['fields']
    with_effort = session(family='sonnet-5', effort='high')['fields']
    assert catalog.validate('agent.session', with_effort) == with_effort


def test_validate_row_cleans_a_whole_row():
    cost = {'name': 'agent.cost_usd', 'fields': {'family': 'opus', 'role': 'pm'}, 'value': 1.123456789}
    found = catalog.validate_row(row([session(), cost], [tick_histogram(counts=[1] + [0] * 8)]))
    assert found['counters'][1]['value'] == 1.123457
    assert found['histograms'][0]['counts'][0] == 1


@pytest.mark.parametrize('bad', [
    row(extra=1),
    row(day='24/12/2026'),
    row(closed='yes'),
    row(v=0),
    {**row(), 'counters': {}},
    row([{**session(), 'value': 1.5}]),                                         # a count must be an integer
    row([{**session(), 'value': -1}]),
    row([{**session(), 'note': 'hi'}]),                                         # unknown key on a counter
    row([{'name': 'perf.status_tick_seconds', 'fields': {}, 'value': 1}]),      # a histogram sent as a counter
    row(histograms=[{**session(), 'edges': [], 'counts': []}]),                 # a counter sent as a histogram
    row(histograms=[tick_histogram(edges=[1, 2])]),
    row(histograms=[tick_histogram(counts=[1])]),
    row(histograms=[tick_histogram(fields={'role': 'pm'})]),
])
def test_validate_row_rejects(bad):
    with pytest.raises(CatalogError):
        catalog.validate_row(bad)


def test_validate_install():
    install = {'devbox_version': '0.33.0', 'deploy': 'native', 'platform': 'darwin', 'arch': 'arm64', 'env_types': ['local', 'ssh']}
    assert catalog.validate_install(install) == install
    for bad in ({**install, 'hostname': 'box'}, {**install, 'platform': 'windows'}, {**install, 'env_types': 'local'},
                {k: v for k, v in install.items() if k != 'arch'}):
        with pytest.raises(CatalogError):
            catalog.validate_install(bad)


def test_accepts_this_schema_and_the_one_before():
    assert catalog.accepts(catalog.SCHEMA) and catalog.accepts(catalog.SCHEMA - 1)
    assert not catalog.accepts(catalog.SCHEMA + 1)
    assert not catalog.accepts(catalog.SCHEMA - 2)
    assert not catalog.accepts(True)


# The literals match the code that writes them.

def test_the_values_match_the_rollup():
    assert catalog.ROLES == stats.ROLES
    assert set(catalog.AGENTS) == set(stats.AGENTS) | {'unknown'}
    assert set(catalog.ENV_TYPES) == set(stats.ENV_TYPES) | {'other', 'unknown'}
    assert catalog.FAMILIES == usage.FAMILIES + ('other',) == stats.FAMILIES
    assert catalog.TOKEN_KINDS == stats.TOKEN_KINDS
    assert catalog.ERROR_EVENTS == stats.ERROR_EVENTS
    assert catalog.LIFETIME_EDGES == stats.LIFETIME_EDGES
    assert catalog.TICK_EDGES == stats.TICK_EDGES
    assert catalog.EFFORTS == stats.EFFORTS
    assert all(catalog.EVENTS[metric].value.edges == edges for _, metric, edges in stats.TURN_COUNTS)
    assert set(stats.EFFORTS) == {e for levels in spawn.EFFORTS.values() for e in levels} | {'default'}
    assert {metric for _, metric in stats.SIGNAL_COUNTS} <= set(catalog.EVENTS)


def test_families_an_older_gateway_sends_are_still_accepted():
    assert {'opus-5-5', 'fable-5', 'opus', 'sonnet-5', 'sonnet-4', 'haiku-4-5', 'other'} <= set(catalog.FAMILIES)


def test_the_bundled_skills_are_the_plugins_skills():
    found = sorted(p.name for p in (ROOT / 'plugins/devbox/skills').iterdir() if (p / 'SKILL.md').is_file())
    assert sorted(catalog.BUNDLED_SKILLS) == found, 'a new skill goes in BUNDLED_SKILLS in telemetry_catalog.py'


def test_the_catalog_stays_out_of_the_helper_bundle_and_imports_no_devbox_module():
    assert 'devbox/store/telemetry_catalog.py' not in bootstrap.BUNDLE_APP_FILES
    imported = set()
    for node in ast.walk(ast.parse(MODULE.read_text())):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or '')
    assert not any(name.split('.')[0] == 'devbox' for name in imported)


def test_pi_sessions_effort_off_and_provider_kinds_validate():
    fields = {'role': 'worker', 'agent': 'pi', 'env_type': 'local', 'family': 'other', 'effort': 'off',
              'provider': 'openrouter'}
    assert catalog.validate('agent.session', fields) == fields
    for provider in catalog.PROVIDER_KINDS:
        assert catalog.validate('agent.cost_usd', {'family': 'other', 'role': 'worker', 'provider': provider})
    with pytest.raises(CatalogError):
        catalog.validate('agent.session', {**fields, 'provider': 'https://openrouter.ai/api'})
    with pytest.raises(CatalogError):
        catalog.validate('agent.session', {**fields, 'provider': 'my-provider-id'})
    assert catalog.validate_row(row([session(agent='pi', family='other', effort='off', provider='openrouter')]))[
               'counters'][0]['fields']['agent'] == 'pi'
