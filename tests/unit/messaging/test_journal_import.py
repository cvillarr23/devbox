"""`devbox journal import`: extraction, the review and the write, against a real runtime's widget operation."""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))

from devbox.cli import cli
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
    rt.widget_command('worker', {'action': 'set', 'widget': 'notes', 'content': NOTES})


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


@pytest.mark.asyncio
async def test_a_pm_imports_into_its_childs_journal_and_needs(rt, notes, monkeypatch, capsys, tmp_path):
    as_session(monkeypatch, 'pm')
    path = tmp_path / 'p.json'
    path.write_text(json.dumps(PROPOSAL))
    run_cli(monkeypatch, capsys, 'journal', 'import', '--session', 'worker', '--proposal', str(path), '--apply')
    assert len(entries(rt)) == 4
    assert rt.widget_command('pm', {'action': 'get', 'widget': 'journal', 'limit': 0})['items'] == []
    assert len(rt.widget_command('worker', {'action': 'get', 'widget': 'needs'})['items']) == 1


@pytest.mark.asyncio
async def test_dry_run_and_apply_cannot_be_combined(rt, notes, monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', '-', '--dry-run', '--apply', stdin='{}')
    assert entries(rt) == []


@pytest.mark.asyncio
async def test_an_invalid_field_fails_the_review_before_any_write(rt, notes, monkeypatch, capsys):
    bad = {'entries': [{'text': 'ok'}, {'text': 'x', 'link': 'file:///tmp/report'}]}
    with pytest.raises(ValueError, match='entry 2'):
        run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', '-', '--apply', stdin=json.dumps(bad))
    assert entries(rt) == []


@pytest.mark.asyncio
async def test_an_import_leaves_the_pr_entry_devbox_keeps_alone(rt, notes, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'pr', '--pr', '12', 'live entry')
    proposal = {'entries': [{'section': 'Hand-off 2026-12-01', 'type': 'pr', 'text': 'imported', 'pr': '12'}],
                'skip': [{'ref': 'acme/widgets#13', 'why': 'x'}, {'ref': 'acme/other#7', 'why': 'x'},
                         {'ref': 'https://example.com/spec', 'why': 'x'}]}
    out = run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', '-', '--apply', stdin=json.dumps(proposal))
    assert '1 already imported' in out
    assert [e['text'] for e in entries(rt)] == ['live entry']


@pytest.mark.asyncio
async def test_a_back_dated_import_does_not_displace_the_newest_entry(rt, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'journal', 'add', 'recent')
    rt.widget_command('worker', {'action': 'patch', 'widget': 'journal',
                                 'ops': [{'op': 'add', 'at': at('2026-01-01'), 'fields': {'text': 'old'}}]})
    assert [e['text'] for e in rt.widget_command('worker', {'action': 'get', 'widget': 'journal', 'limit': 1})['items']] == ['recent']


@pytest.mark.asyncio
@pytest.mark.parametrize('bad', [float('nan'), float('-inf'), True])
async def test_a_non_finite_time_is_refused(rt, bad):
    with pytest.raises(ValueError, match='past time'):
        rt.widget_command('worker', {'action': 'patch', 'widget': 'journal',
                                     'ops': [{'op': 'add', 'at': bad, 'fields': {'text': 'x'}}]})


def test_refs_in_headings_and_proposed_commands_count():
    notes = '## Follow up #12\nprose only\n\n- run `gh pr view acme/widgets#13`\n'
    assert journal_import.extract(notes)['sections'][0]['prs'] == ['acme/widgets#13', '#12']
    checked = journal_import.check(notes, {'entries': [{'type': 'command', 'command': 'gh pr view acme/widgets#13'}]})
    assert checked['gaps']['prs'] == ['#12']
    assert [s['title'] for s in journal_import.extract('## Only a heading #3\n')['sections']] == ['Only a heading #3']


@pytest.mark.asyncio
async def test_repeats_inside_one_proposal_and_text_only_prs_are_written_once(rt, notes, monkeypatch, capsys):
    run_cli(monkeypatch, capsys, 'journal', 'add', '--type', 'pr', 'a text-only pr entry')
    skips = [{'ref': r, 'why': 'x'} for r in ('acme/widgets#12', 'acme/widgets#13', 'acme/other#7', 'https://example.com/spec')]
    proposal = {'entries': [{'type': 'pr', 'text': 'first', 'pr': 'Acme/Widgets#12', 'section': 's2'},
                            {'type': 'pr', 'text': 'second', 'pr': 'acme/widgets#12', 'section': 's3'},
                            {'type': 'pr', 'text': 'unrelated, no pr'}, {'text': 'same'}, {'text': 'same'}],
                'needs': [{'text': 'ask'}, {'text': 'ask'}], 'skip': skips}
    out = run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', '-', '--apply', stdin=json.dumps(proposal))
    assert 'wrote 3 journal entries and 1 Needs-me items; 3 already imported' in out


@pytest.mark.asyncio
async def test_another_sessions_bare_pr_numbers_stay_unqualified(rt, notes, monkeypatch, capsys):
    as_session(monkeypatch, 'pm')
    out = run_cli(monkeypatch, capsys, 'journal', 'import', '--session', 'worker')
    assert '"#13"' in out and 'acme/widgets#13' not in out


@pytest.mark.asyncio
async def test_unrelated_text_only_prs_and_needs_with_other_keys_are_all_written(rt, notes, monkeypatch, capsys):
    skips = [{'ref': r, 'why': 'x'} for r in ('acme/widgets#12', 'acme/widgets#13', 'acme/other#7', 'https://example.com/spec')]
    proposal = {'entries': [{'text': 'a note'}, {'type': 'pr', 'text': 'text-only pr'},
                            {'type': 'fix', 'text': 'fix', 'pr': '12'}, {'type': 'pr', 'text': 'summary', 'pr': '12'}],
                'needs': [{'text': 'Approve release', 'key': 'a'}, {'text': 'Approve release', 'key': 'b'}], 'skip': skips}
    out = run_cli(monkeypatch, capsys, 'journal', 'import', '--proposal', '-', '--apply', stdin=json.dumps(proposal))
    assert 'wrote 4 journal entries and 2 Needs-me items; 0 already imported' in out


@pytest.mark.asyncio
async def test_an_explicit_session_works_outside_a_detected_session(rt, notes, monkeypatch, capsys):
    def none(explicit=None):
        raise ValueError('no session')
    monkeypatch.setattr(cli, 'current_session', none)
    assert cli._target_origin('worker') is None
