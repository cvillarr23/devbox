"""docs/reference/hooks.md stays in step with the hooks bootstrap writes and the fixtures."""
import json
import re
from pathlib import Path

import pytest

from devbox.install.bootstrap import install_hooks
from devbox.messaging import adapters
from devbox.agents import agent_state

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / 'docs/reference/hooks.md'
FIXTURES = ROOT / 'tests/fixtures/hooks'
CODEX = FIXTURES / 'codex-0.180'
HARNESSES = ('claude', 'codex')
STATUSES = ('**registered**', 'offered', '—')


def _event_table():
    """{event: {'claude': status, 'codex': status}} from the doc's Events table."""
    section = DOC.read_text().split('\n## Events\n', 1)[1].split('\n## ', 1)[0]
    rows = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        match = re.fullmatch(r'`(\w+)`', cells[0]) if line.startswith('|') else None
        if match:
            assert match[1] not in rows, f'{match[1]} listed twice'
            rows[match[1]] = dict(zip(HARNESSES, cells[1:3]))
    return rows


def _delivery_table():
    """(header cells, {channel label: [cell per adapter]}) from the doc's Delivery table, the first table in it."""
    section = DOC.read_text().split('\n## Delivery\n', 1)[1].split('\n## ', 1)[0]
    table = section.split('\n|', 1)[1].split('\n\n', 1)[0]
    rows = [[c.strip() for c in line.strip().strip('|').split('|')] for line in ('|' + table).splitlines()]
    return rows[0], {row[0]: row[1:] for row in rows[2:]}


def _dockerfile_pin(name):
    return re.search(r'^ARG %s=(\S+)$' % name, (ROOT / 'Dockerfile').read_text(), re.M)[1]


def _registered(home, agent):
    """The events bootstrap writes a devbox hook for in AGENT's user settings."""
    path = home / ('.codex/hooks.json' if agent == 'codex' else '.claude/settings.json')
    hooks = json.loads(path.read_text())['hooks']
    return {event for event, groups in hooks.items()
            if any('devbox-status' in h['command'] for g in groups for h in g['hooks'])}


def _schema_events():
    """Codex 0.180 events, from the schema file names (`pre-tool-use.input.json` -> PreToolUse)."""
    names = (p.name.split('.')[0] for p in (CODEX / 'schemas').glob('*.input.json'))
    return {_event_name(name) for name in names}


def _event_name(schema_name):
    return ''.join(part.title() for part in schema_name.split('-'))


def _fixture_events():
    events = set()
    for path in FIXTURES.glob('*/*.jsonl'):
        events |= {json.loads(line).get('hook_event_name') for line in path.read_text().splitlines() if line}
    return events - {None}


def test_every_row_has_a_known_status():
    for event, statuses in _event_table().items():
        assert set(statuses.values()) <= set(STATUSES), event


@pytest.mark.parametrize('agent', HARNESSES)
def test_registered_column_matches_what_bootstrap_writes(tmp_path, agent):
    install_hooks(tmp_path / 'root', tmp_path)
    documented = {e for e, s in _event_table().items() if s[agent] == '**registered**'}
    assert documented == _registered(tmp_path, agent)


def test_codex_column_matches_the_binarys_schemas():
    offered = {e for e, s in _event_table().items() if s['codex'] != '—'}
    assert offered == _schema_events()


def test_every_event_devbox_handles_or_has_recorded_is_listed():
    listed = set(_event_table())
    assert set(agent_state._EVENT_STATES) <= listed
    assert _fixture_events() <= listed


@pytest.mark.parametrize('flow', sorted(p.stem for p in CODEX.glob('*.jsonl')))
def test_codex_fixtures_fit_the_binarys_schemas(flow):
    schemas = {_event_name(p.name.split('.')[0]): json.loads(p.read_text()) for p in (CODEX / 'schemas').glob('*.input.json')}
    for line in (CODEX / f'{flow}.jsonl').read_text().splitlines():
        payload = json.loads(line)
        schema = schemas[payload['hook_event_name']]
        assert set(schema['required']) <= set(payload) <= set(schema['properties']), payload['hook_event_name']


def test_delivery_table_matches_the_adapters():
    header, rows = _delivery_table()
    columns = [adapters.ADAPTERS[name] for name in ('claude', 'codex', 'pi', adapters.CLI_ONLY)]
    assert header[1:] == ['Claude ' + _dockerfile_pin('CLAUDE_VERSION'),
                          'Codex ' + _dockerfile_pin('CODEX_VERSION').rsplit('.', 1)[0], 'Pi 1.12+', 'CLI only']
    assert list(rows) == [adapters.CHANNEL_LABELS[c] for c in adapters.CHANNELS]
    for channel in adapters.CHANNELS:
        cells = rows[adapters.CHANNEL_LABELS[channel]]
        assert cells == ['yes' if channel in a.channels else '—' for a in columns], channel


def test_the_intro_names_the_pinned_versions():
    intro = DOC.read_text().split('\n## ', 1)[0]
    assert 'Claude Code %s and Codex %s.' % (_dockerfile_pin('CLAUDE_VERSION'),
                                            _dockerfile_pin('CODEX_VERSION').rsplit('.', 1)[0]) in intro
