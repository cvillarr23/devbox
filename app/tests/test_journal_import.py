"""`devbox journal import`: extraction, the review and the write, against a real runtime's widget operation."""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli
from devbox.messaging import journal_import
from test_journal import as_session, rt, run_cli  # noqa: F401  (rt is a fixture)

NOTES = """Preamble line.

## Hand-off 2026-12-01
- Merged https://github.com/acme/widgets/pull/12 and #13 (the importer).
- Decided: edits stay append-only because one writer per line.
- Run `devbox journal list --scope curated` to check.
- See https://example.com/spec

```sh
node --test app/tests/*.test.cjs
```

## Hand-off 2026-12-05
- acme/other#7 still open.
- Needs the user to put the key in OpenBao.
"""

PROPOSAL = {
    'entries': [
        {'section': 'Hand-off 2026-12-01', 'type': 'pr', 'text': 'Importer merged', 'pr': '12'},
        {'section': 'Hand-off 2026-12-01', 'type': 'fix', 'text': 'Importer', 'pr': '13', 'problem': 'no import'},
        {'section': 'Hand-off 2026-12-01', 'type': 'decision', 'text': 'Edits are append-only', 'why': 'one writer per line',
         'link': 'https://example.com/spec'},
        {'section': 'Hand-off 2026-12-05', 'type': 'note', 'text': 'acme/other#7 still open'},
    ],
    'needs': [{'section': 'Hand-off 2026-12-05', 'text': 'Put the key in OpenBao', 'kind': 'do'}],
}


@pytest.fixture
def notes(rt, monkeypatch):
    monkeypatch.setattr(cli, 'notes_command', lambda session, action, content='': {'content': NOTES})


def at(day):
    return datetime.fromisoformat(day + 'T12:00:00').timestamp()


def entries(rt):
    return rt.widget_command('worker', {'action': 'get', 'widget': 'journal', 'limit': 0})['items']


def test_extract_splits_sections_and_finds_prs_urls_and_commands():
    found = journal_import.extract(NOTES, 'git@github.com:acme/widgets.git')['sections']
    first = found[1]
    assert [s['title'] for s in found] == ['', 'Hand-off 2026-12-01', 'Hand-off 2026-12-05']
    assert first['date'] == '2026-12-01'
    assert first['prs'] == ['acme/widgets#12', 'acme/widgets#13']
    assert first['urls'] == ['https://example.com/spec']
    assert first['commands'] == ['devbox journal list --scope curated', 'node --test app/tests/*.test.cjs']
    assert found[2]['prs'] == ['acme/other#7']


def test_a_heading_inside_a_fence_does_not_split():
    found = journal_import.extract('## A\n```\n## not a heading\n```\n', None)['sections']
    assert [s['title'] for s in found] == ['A']


@pytest.mark.asyncio
async def test_the_review_writes_nothing_and_lists_what_is_uncovered(rt, notes, monkeypatch, capsys, tmp_path):
    path = tmp_path / 'p.json'
    path.write_text(json.dumps({'entries': PROPOSAL['entries'][:1]}))
    out = run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', str(path), '--dry-run')
    assert 'acme/widgets#13' in out and 'acme/other#7' in out and 'dry run: nothing written' in out
    assert entries(rt) == []


@pytest.mark.asyncio
async def test_apply_refuses_while_a_pr_is_uncovered_unless_it_is_skipped(rt, notes, monkeypatch, capsys, tmp_path):
    proposal = {'entries': PROPOSAL['entries'][:3]}
    path = tmp_path / 'p.json'
    path.write_text(json.dumps(proposal))
    with pytest.raises(ValueError, match='acme/other#7'):
        run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', str(path), '--apply')
    assert entries(rt) == []
    path.write_text(json.dumps({**proposal, 'skip': [{'ref': 'acme/other#7', 'why': 'another repository'}]}))
    assert 'wrote 3 journal entries' in run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', str(path), '--apply')


@pytest.mark.asyncio
async def test_apply_dates_entries_from_their_section_and_tags_them(rt, notes, monkeypatch, capsys, tmp_path):
    path = tmp_path / 'p.json'
    path.write_text(json.dumps(PROPOSAL))
    out = run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', str(path), '--apply')
    assert 'wrote 4 journal entries and 1 Needs-me items' in out
    written = entries(rt)
    assert [e['at'] for e in written] == [at('2026-12-01')] * 3 + [at('2026-12-05')]
    assert all(e['tags'] == 'imported' for e in written)
    assert written[0]['pr'] == 'acme/widgets#12'
    assert [n['text'] for n in rt.widget_command('worker', {'action': 'get', 'widget': 'needs'})['items']] == ['Put the key in OpenBao']


@pytest.mark.asyncio
async def test_a_second_apply_skips_what_is_already_imported(rt, notes, monkeypatch, capsys, tmp_path):
    path = tmp_path / 'p.json'
    path.write_text(json.dumps(PROPOSAL))
    run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', str(path), '--apply')
    out = run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', str(path), '--apply')
    assert 'wrote 0 journal entries and 0 Needs-me items; 5 already imported' in out
    assert len(entries(rt)) == 4


def test_a_bad_proposal_lists_every_problem():
    bad = {'entries': [{'type': 'nope', 'text': 'x'}, {'type': 'fix'}, {'text': 'y', 'section': 'Missing'}],
           'needs': [{'kind': 'do'}]}
    with pytest.raises(ValueError) as error:
        journal_import.check(NOTES, bad)
    message = str(error.value)
    for part in ('entry 1: type must be', 'entry 2: has no text', "entry 3: section 'Missing'", 'need 1: has no text'):
        assert part in message


def test_pr_coverage_ignores_case():
    checked = journal_import.check(NOTES, {'entries': [{'text': 'ACME/Other#7'}, {'text': 'Acme/Widgets#12 #13'}]})
    assert checked['gaps']['prs'] == []


@pytest.mark.asyncio
async def test_a_future_time_is_refused_by_the_journal(rt):
    with pytest.raises(ValueError, match='past time'):
        rt.widget_command('worker', {'action': 'patch', 'widget': 'journal',
                                     'ops': [{'op': 'add', 'at': time.time() + 3600, 'fields': {'text': 'x'}}]})


def test_dated_lines_without_headings_are_sections_and_short_repo_refs_are_prs():
    notes = '2026-11-28 core#460 and fantasy-web-ui#295 done; #77 closed.\n\n- 2026-11-29: merged core#468.\nmore text\n'
    found = journal_import.extract(notes, None)['sections']
    assert [(s['id'], s['date'], s['prs']) for s in found] == [
        ('s1', '2026-11-28', ['core#460', 'fantasy-web-ui#295', '#77']), ('s2', '2026-11-29', ['core#468'])]
    checked = journal_import.check(notes, {'entries': [{'section': 's2', 'text': 'core#468 merged'}]})
    assert checked['gaps']['prs'] == ['core#460', 'fantasy-web-ui#295', '#77']
    assert checked['entries'][0]['at'] == at('2026-11-29')
