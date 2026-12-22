"""`devbox journal import`: turn a session's notes.md hand-offs into journal entries and Needs-me items.

devbox has no LLM of its own (v1), so the session's agent classifies. This module does the
deterministic parts around it: `extract` splits the notes into sections and finds every PR, URL and
command in them; `check` validates the agent's proposal and reports what it leaves uncovered;
`apply` writes it. Nothing is written without `apply`, and the notes are never touched.

A proposal is {"entries": [...], "needs": [...], "skip": [{"ref", "why"}]}. An entry has `type` and
the journal fields (text, link, pr, command, output, problem, why) plus `section` (a title from the
extraction, which dates it); a need has `text` and `kind`, `link`, `command`, `key`.
"""
import datetime
import re
import time

from devbox.messaging import journal, needs, widgets

IMPORTED_TAG = 'imported'
ENTRY_FIELDS = ('text', 'link', 'pr', 'command', 'output', 'problem', 'why')
NEED_FIELDS = ('text', 'kind', 'link', 'command', 'key')
KINDS = ('do', 'check', 'decide')

HEADING_RE = re.compile(r'^(#{1,6})\s+(.*\S)\s*$')
DATE_RE = re.compile(r'\b(\d{4}-\d{2}-\d{2})\b')
PR_URL_RE = re.compile(r'https?://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)')
URL_RE = re.compile(r'https?://[^\s<>)\]`"\']+')
FULL_PR_RE = re.compile(r'(?<![\w/.-])((?:[\w.-]+/)?[\w.-]*[A-Za-z][\w.-]*)#(\d+)\b')
DATED_LINE_RE = re.compile(r'^\s*(?:[-*]\s+)?(\d{4}-\d{2}-\d{2})\b')
BARE_PR_RE = re.compile(r'(?<![\w/&#-])#(\d+)\b')
FENCE_RE = re.compile(r'^```')
INLINE_RE = re.compile(r'`([^`\n]+)`')

SCHEMA = {
    'entries': [{'section': '<section id or title>', 'type': '|'.join(widgets.JOURNAL_TYPES), 'text': '...',
                 'pr': 'N or OWNER/REPO#N', 'link': 'URL', 'command': '...', 'problem': '(fix)', 'why': '(decision)'}],
    'needs': [{'section': '<section id or title>', 'text': 'one thing only the user can do', 'kind': '|'.join(KINDS),
               'link': 'URL', 'command': '...', 'key': '...'}],
    'skip': [{'ref': 'a PR (OWNER/REPO#N) or URL left out on purpose', 'why': '...'}],
}


def extract(notes, origin=None):
    """The notes as sections: {id, title, date, body, prs, urls, commands}, in order. A section runs from
    a heading, or a line that starts with an ISO date, to the next one; text before the first is the
    untitled section. `prs` are every PR or issue reference: OWNER/REPO#N, REPO#N, #N or a pull URL."""
    found = [_section(title, body, origin) for title, body in _split(notes)]
    kept = [s for s in found if s['body'].strip() or s['title']]
    return {'sections': [{'id': 's%d' % (i + 1), **s} for i, s in enumerate(kept)], 'schema': SCHEMA}


def _split(notes):
    """(title, body) pairs; a heading or dated line inside fenced code does not split. A dated line
    stays in its body, and its first 60 characters are the title."""
    parts, title, body, fenced = [], '', [], False
    for line in notes.splitlines():
        if FENCE_RE.match(line.strip()):
            fenced = not fenced
        heading = None if fenced or FENCE_RE.match(line.strip()) else HEADING_RE.match(line)
        dated = None if fenced or heading else DATED_LINE_RE.match(line)
        if heading:
            parts.append((title, body))
            title, body = heading.group(2), []
        elif dated:
            parts.append((title, body))
            title, body = line.strip(' -*')[:60], [line]
        else:
            body.append(line)
    parts.append((title, body))
    return [(t, '\n'.join(b).strip('\n')) for t, b in parts]


def _section(title, body, origin):
    date = DATE_RE.search(title)
    found = mentions(title + '\n' + body, origin)
    return {'title': title, 'date': date.group(1) if date else None, 'body': body,
            'prs': found['prs'], 'urls': found['urls'], 'commands': _commands(body)}


def mentions(text, origin=None):
    """The PRs (as OWNER/REPO#N, or #N when ORIGIN does not name the repository) and other URLs in TEXT."""
    text = text or ''
    prs = [_pr(repo, number, origin) for repo, number in PR_URL_RE.findall(text)]
    without_urls = PR_URL_RE.sub(' ', text)
    prs += [_pr(repo, number, origin) for repo, number in FULL_PR_RE.findall(without_urls)]
    prs += [journal.pr_ref(n, origin) for n in BARE_PR_RE.findall(FULL_PR_RE.sub(' ', without_urls))]
    urls = [u.rstrip('.,;:') for u in URL_RE.findall(without_urls)]
    return {'prs': _unique(prs), 'urls': _unique(urls)}


def _pr(repo, number, origin):
    """REPO#N as written."""
    return '%s#%s' % (repo, number)


def _commands(body):
    """Fenced blocks, and inline code of two or more words, as candidate commands."""
    found, block, fenced = [], [], False
    for line in body.splitlines():
        if FENCE_RE.match(line.strip()):
            if fenced and block:
                found.append('\n'.join(block).strip())
            block, fenced = [], not fenced
        elif fenced:
            block.append(line)
        else:
            found += [c.strip() for c in INLINE_RE.findall(line) if len(c.split()) >= 2]
    return _unique(found)


def _unique(values):
    return list(dict.fromkeys(values))


def check(notes, proposal, origin=None):
    """Validate PROPOSAL against NOTES. Returns {entries, needs, gaps}: the cleaned items, each with its
    time `at` (None: now), and `gaps`, what the notes name that the proposal neither covers nor skips:
    prs (blocking), urls, commands and sections (advice). Raises ValueError listing every problem."""
    found = extract(notes, origin)['sections']
    sections = {**{s['title']: s for s in found if s['title']}, **{s['id']: s for s in found}}
    problems = []
    entries = [_clean_entry(e, i, sections, origin, problems) for i, e in enumerate(_list(proposal, 'entries', problems))]
    wanted = [_clean_need(n, i, sections, problems) for i, n in enumerate(_list(proposal, 'needs', problems))]
    skipped = _skipped(proposal, problems)
    if problems:
        raise ValueError('proposal is not valid:\n- ' + '\n- '.join(problems))
    return {'entries': entries, 'needs': wanted, 'gaps': _gaps(found, entries + wanted, skipped, origin)}


def _list(proposal, key, problems):
    if not isinstance(proposal, dict):
        problems.append('the proposal must be a JSON object with entries, needs and skip')
        return []
    value = proposal.get(key) or []
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        problems.append('%s must be a list of objects' % key)
        return []
    return value


def _skipped(proposal, problems):
    refs = {}
    for i, skip in enumerate(_list(proposal, 'skip', problems)):
        if not skip.get('ref') or not skip.get('why'):
            problems.append('skip %d needs a ref and a why' % (i + 1))
        else:
            refs[str(skip['ref']).lower()] = skip['why']
    return refs


def _clean_entry(entry, index, sections, origin, problems):
    name = 'entry %d' % (index + 1)
    kind = entry.get('type') or 'note'
    if kind not in widgets.JOURNAL_TYPES:
        problems.append('%s: type must be one of %s' % (name, ', '.join(widgets.JOURNAL_TYPES)))
    fields = {k: str(entry[k]).strip() for k in ENTRY_FIELDS if str(entry.get(k) or '').strip()}
    if not fields:
        problems.append('%s: has no text, link, pr or command' % name)
    if fields.get('pr'):
        fields['pr'] = journal.pr_ref(fields['pr'], origin)
    _fit(name, 'journal', {'type': kind, **fields}, problems)
    return {'type': kind, 'section': _section_title(entry, name, sections, problems),
            'at': _entry_at(entry, name, sections, problems), **fields}


def _clean_need(need, index, sections, problems):
    name = 'need %d' % (index + 1)
    if not str(need.get('text') or '').strip():
        problems.append('%s: has no text' % name)
    if need.get('kind') not in (None, *KINDS):
        problems.append('%s: kind must be one of %s' % (name, ', '.join(KINDS)))
    fields = {k: str(need[k]).strip() for k in NEED_FIELDS if str(need.get(k) or '').strip()}
    _fit(name, 'needs', fields, problems)
    return {'section': _section_title(need, name, sections, problems), **fields}


def _fit(name, widget, fields, problems):
    """Problem for each field the WIDGET's store would refuse, so a write cannot fail part way on one."""
    for key, value in fields.items():
        try:
            widgets.spec(widget).fields[key].check(key, value)
        except ValueError as exc:
            problems.append('%s: %s' % (name, exc))


def _section_title(item, name, sections, problems):
    title = item.get('section')
    if title not in (None, '') and title not in sections:
        problems.append('%s: section %r is not in the notes (sections: %s)' % (name, title, ', '.join(s for s in sections if s.startswith('s') and s[1:].isdigit())))
    return sections[title]['id'] if title in sections else None


def _entry_at(entry, name, sections, problems):
    """The entry's own `at` (an ISO date or time), else its section's date; None when it has neither."""
    given = entry.get('at') or (sections.get(entry.get('section')) or {}).get('date')
    if not given:
        return None
    try:
        when = datetime.datetime.fromisoformat(str(given))
        if str(given).count('-') == 2 and len(str(given)) == 10:
            when = when.replace(hour=12)
        return min(when.timestamp(), time.time())
    except ValueError:
        problems.append('%s: at must be an ISO date or time, not %r' % (name, given))
        return None


def _gaps(sections, items, skipped, origin):
    covered = {k: set() for k in ('prs', 'urls')}
    covered_commands = ''
    for item in items:
        text = ' '.join(str(item.get(k) or '') for k in ENTRY_FIELDS)
        found = mentions(' '.join([text, item.get('pr') or '']), origin)
        covered['prs'] |= {p.lower() for p in found['prs']}
        covered['urls'] |= {u.lower() for u in found['urls'] + [item.get('link') or '']}
        covered_commands += '\n' + text
    prs = [p for s in sections for p in s['prs']]
    urls = [u for s in sections for u in s['urls']]
    commands = [c for s in sections for c in s['commands']]
    used = {item.get('section') for item in items}
    return {'prs': [p for p in _unique(prs) if not _pr_covered(p, covered['prs']) and p.lower() not in skipped],
            'urls': [u for u in _unique(urls) if u.lower() not in covered['urls'] and u.lower() not in skipped],
            'commands': [c for c in _unique(commands) if c not in covered_commands],
            'sections': ['%s %s' % (s['id'], s['title']) for s in sections if s['title'] and s['id'] not in used]}


def _pr_covered(ref, covered):
    """Whether COVERED (lowercase refs) names REF; a bare #N and OWNER/REPO#N match on the number, since
    another session's bare numbers cannot be qualified."""
    ref = ref.lower()
    number = ref.rpartition('#')[2]
    return any(c == ref or (c.rpartition('#')[2] == number and '' in (c.partition('#')[0], ref.partition('#')[0]))
               for c in covered)


def lines(checked):
    """The review the user reads: each proposed item, then the gaps."""
    out = ['%d journal entries, %d Needs-me items proposed' % (len(checked['entries']), len(checked['needs']))]
    for entry in checked['entries']:
        out.append('  journal %-9s %s  %s' % (entry['type'], _day(entry['at']), _summary(entry)))
    for need in checked['needs']:
        out.append('  needs   %-9s %s' % (need.get('kind', 'do'), need['text']))
    gaps = checked['gaps']
    for key, label in (('prs', 'PRs'), ('urls', 'URLs'), ('commands', 'commands'), ('sections', 'sections')):
        if gaps[key]:
            out.append('not covered (%s):' % label)
            out += ['  ' + g for g in gaps[key]]
    out.append('add the PRs to an entry, or to `skip` with a reason, before --apply' if gaps['prs'] else
               'covers every PR in the notes; --apply writes it')
    return out


def _day(at):
    return datetime.date.fromtimestamp(at).isoformat() if at else 'now       '


def _summary(entry):
    return ' '.join(str(v).splitlines()[0] for v in (entry.get('text'), entry.get('pr'), entry.get('link'),
                                                      entry.get('command')) if v)[:120]


def bound(call, session):
    """CALL with every operation aimed at SESSION's widgets (still as the caller)."""
    return lambda action, session_=None, **args: call(action, session=session, **args)


def apply(call, checked):
    """Write CHECKED (check's result) to the caller's journal and Needs-me list; returns {entries, needs}
    of what was written and the number skipped as already imported. Refuses with a PR gap. A failure
    part way names what was written first, and a re-run skips that."""
    if checked['gaps']['prs']:
        raise ValueError('not written: the proposal does not cover %s; add them or list them under skip' %
                         ', '.join(checked['gaps']['prs']))
    done = {'entries': [], 'needs': [], 'already': 0}
    try:
        _write_entries(call, checked['entries'], done)
        _write_needs(call, checked['needs'], done)
    except Exception as exc:
        raise RuntimeError('stopped after writing %d entries and %d needs (%s); a re-run skips them: %s' %
                           (len(done['entries']), len(done['needs']), ', '.join(done['entries'] + done['needs']) or 'none', exc)) from exc
    return done


def _write_entries(call, entries, done):
    found = journal.entries(call, limit=0)
    have = {_identity(e) for e in found if IMPORTED_TAG in (e.get('tags') or '').split(',')}
    have_prs = {_ref_key(e.get('pr')) for e in found if e.get('type') == 'pr'} - {None}
    for entry in entries:
        fields = {k: v for k, v in entry.items() if k not in ('type', 'section', 'at')}
        if _identity(entry) in have or (entry['type'] == 'pr' and _ref_key(entry.get('pr')) in have_prs):
            done['already'] += 1  # devbox keeps a PR's own entry live: an import leaves it alone
            continue
        written = journal.add(call, entry['type'], at=entry['at'], **{**fields, 'tags': IMPORTED_TAG})
        done['entries'].append(written['id'])
        have.add(_identity(entry))
        if entry['type'] == 'pr' and entry.get('pr'):
            have_prs.add(_ref_key(entry['pr']))
        if entry['at'] and abs(written['at'] - entry['at']) > 1:
            raise ValueError('the gateway ignored the entry time: update the devbox gateway before importing')


def _ref_key(ref):
    """A PR reference compared case-insensitively; None for none."""
    return str(ref).lower() if ref else None


def _identity(entry):
    return (entry.get('type'), entry.get('text'), entry.get('pr'), entry.get('link'), entry.get('command'))


def _need_identity(need):
    """What makes two Needs-me items the same ask: text, key, link and command, kind aside."""
    return tuple(need.get(k) or None for k in ('text', 'key', 'link', 'command'))


def _write_needs(call, wanted, done):
    have = {_need_identity(n) for n in needs.items(call, everything=True)}
    for need in wanted:
        if _need_identity(need) in have:
            done['already'] += 1
            continue
        fields = {k: v for k, v in need.items() if k not in ('section', 'text')}
        have.add(_need_identity(need))
        done['needs'].append(needs.add(call, need['text'], fields.get('kind'), fields.get('link'),
                                       fields.get('command'), fields.get('key'))['id'])
