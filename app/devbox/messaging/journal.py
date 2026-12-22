"""`devbox journal`, `devbox handoff` and their MCP tools: the session's typed journal over the
`journal` log widget, and the hand-off status block over the `status` widget.

Like needs.py, the logic runs on the agent's side as `widget` operations, through CALL
(cli.widget_request's shape: call(action, session=None, **args), as the calling session).
sync_pr is the exception: pr_watcher runs inside the runtime and writes the store directly.

The journal holds what happened; Needs me holds what the user must do; the status block holds
where the work stands now. An ancestor reads its subtree's journal curated (widgets.CURATED_TYPES)
rather than every entry, and the agent log (#40) is the journal's AGENT_TYPES.
"""
import datetime
import re
import time

from devbox.messaging import widgets

AUTHORS = ('agent', 'user', 'auto')
SCOPES = ('session', 'curated', 'subtree')
FIELDS = ('text', 'link', 'pr', 'command', 'output', 'problem', 'why', 'tags', 'state')
STATUS_FIELDS = ('goal', 'state', 'next')
SHOW_TYPES = ('decision', 'fix', 'pr', 'release', 'blocker', 'question', 'handoff')
SINCE_RE = re.compile(r'^(\d+)\s*([mhdw])$')
UNITS = {'m': 60, 'h': 3600, 'd': 86400, 'w': 7 * 86400}
REPO_RE = re.compile(r'github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$')


def add(call, type, text=None, at=None, **fields):
    """Add one entry of TYPE to the caller's journal; returns it. A `pr` entry for a PR the journal
    already has (devbox's own one, say) updates that entry instead, so each PR shows once. AT
    back-dates a new entry (epoch seconds; the journal importer's)."""
    given = {'type': type, 'text': text, **fields}
    clean = {k: v for k, v in given.items() if v not in (None, '')}
    existing = _pr_entry(call('get', widget='journal', type='pr', limit=0)['items'], clean['pr']) \
        if type == 'pr' and clean.get('pr') else None
    op = {'op': 'update', 'id': existing['id'], 'fields': _without(clean, 'type')} if existing else {'op': 'add', 'fields': clean, **({'at': at} if at else {})}
    return call('patch', widget='journal', ops=[op])['changes'][0]['after']


def _pr_entry(found, ref):
    """The newest `pr` entry in FOUND for REF, or None."""
    return next((e for e in reversed(found) if e.get('type') == 'pr' and e.get('pr') == ref), None)


def _without(fields, key):
    return {k: v for k, v in fields.items() if k != key}


def entries(call, types=None, since=None, author=None, scope=None, limit=None, now=None):
    """The caller's entries, oldest first, filtered. SCOPE `subtree` adds every live descendant's
    entries, `curated` only their CURATED_TYPES; either tags each entry with its session (None for
    the caller's own). AUTHOR is agent, user, auto or a session name; SINCE is 90m, 2h, 3d, 1w or
    an ISO date. LIMIT keeps the newest N after filtering (0: all)."""
    found = _read(call, scope or 'session')
    wanted = set(_types(types))
    after = parse_since(since, now) if since else None
    kept = [e for e in found if _matches(e, wanted, after, author)]
    return kept[-limit:] if limit else kept


def _read(call, scope):
    """Entries for SCOPE, oldest first, each tagged with its session (None: the caller's)."""
    if scope not in SCOPES:
        raise ValueError('scope must be one of: %s' % ', '.join(SCOPES))
    if scope == 'session':
        return [{**e, 'session': None} for e in call('get', widget='journal', limit=0)['items']]
    tree = call('get', widget='journal', scope='subtree', limit=0)['items']
    return [_own_or_tagged(e) for e in tree if _in_scope(e, scope)]


def _in_scope(entry, scope):
    """The caller's own entries always; a descendant's only when curated, unless the whole subtree."""
    return scope == 'subtree' or entry.get('depth') == 0 or entry.get('type') in widgets.CURATED_TYPES


def _own_or_tagged(entry):
    return {**entry, 'session': None} if entry.get('depth') == 0 else entry


def _types(types):
    """TYPES as a list: a comma-separated string, a list, `agent` for the agent log, or nothing."""
    if not types:
        return []
    names = types.split(',') if isinstance(types, str) else list(types)
    expanded = [t for name in names for t in (widgets.AGENT_TYPES if name == 'agent' else (name.strip(),)) if t]
    unknown = [t for t in expanded if t not in widgets.JOURNAL_TYPES]
    if unknown:
        raise ValueError('unknown journal type: %s (known: %s)' % (', '.join(unknown), ', '.join(widgets.JOURNAL_TYPES)))
    return expanded


def _matches(entry, wanted, after, author):
    if wanted and entry.get('type') not in wanted:
        return False
    if after is not None and (entry.get('at') or 0) < after:
        return False
    return not author or author_kind(entry) == author or author_session(entry) == author


def author_kind(entry):
    """user (the dashboard), auto (devbox itself, e.g. a PR's entry) or agent (a session)."""
    session = author_session(entry)
    return {widgets.USER: 'user', widgets.AUTO: 'auto'}.get(session, 'agent')


def author_session(entry):
    return (entry.get('added_by') or {}).get('session')


def author_label(entry):
    """SESSION:PANE for an agent, else `user` or `auto`."""
    by = entry.get('added_by') or {}
    if author_kind(entry) != 'agent':
        return author_kind(entry)
    return '%s:%s' % (by['session'], by['pane']) if by.get('pane') else by.get('session') or '?'


def parse_since(text, now=None):
    """The unix time SINCE names: a duration back from NOW (90m, 2h, 3d, 1w) or an ISO date or time."""
    now = time.time() if now is None else now
    match = SINCE_RE.match(str(text).strip())
    if match:
        return now - int(match.group(1)) * UNITS[match.group(2)]
    try:
        return datetime.datetime.fromisoformat(str(text).strip()).timestamp()
    except ValueError:
        raise ValueError('--since takes 90m, 2h, 3d, 1w or an ISO date, not %r' % text) from None


def pr_ref(value, origin=None):
    """A PR named N, #N or OWNER/REPO#N, as OWNER/REPO#N when ORIGIN (a GitHub remote URL) names
    the repository; a reference that is neither stays as given."""
    value = str(value).strip()
    number = value.lstrip('#')
    match = REPO_RE.search(origin or '')
    if number.isdigit() and match:
        return '%s#%s' % (match.group(1), number)
    return '#' + number if number.isdigit() else value


def lines(found, now=None):
    """`devbox journal list` as text: one line per entry, its details indented below."""
    if not found:
        return ['No journal entries.']
    out = []
    for entry in found:
        source = '%s/' % entry['session'] if entry.get('session') else ''
        out.append('%-14s %s  %-9s %-14s %s' % (source + entry['id'], _when(entry.get('at')),
                                                 entry.get('type', 'note'), author_label(entry), _headline(entry)))
        out.extend('    %s: %s' % (k, _first_line(entry[k])) for k in _DETAIL_FIELDS if entry.get(k))
    return out


_DETAIL_FIELDS = ('problem', 'why', 'link', 'pr', 'state', 'command', 'output', 'tags')


def _headline(entry):
    return _first_line(entry.get('text') or entry.get('command') or entry.get('pr') or entry.get('link') or '')


def _first_line(value):
    first, _, rest = str(value).partition('\n')
    return first + (' …' if rest.strip() else '')


def _when(at):
    return time.strftime('%m-%d %H:%M', time.localtime(at)) if at else '--:--'


# --- hand-off ----------------------------------------------------------------

def handoff_write(call, goal=None, state=None, next_steps=None):
    """Replace the caller's status block and add one `handoff` entry with a snapshot of it.
    Returns {status, entry}. Open Needs-me items stay live in their widget, never copied here."""
    fields = {'goal': goal or '', 'state': state or '', 'next': next_steps or ''}
    if not any(v.strip() for v in fields.values()):
        raise ValueError('a hand-off needs a goal, state or next steps')
    open_needs = sum(1 for i in call('get', widget='needs')['items'] if i.get('state') == 'open')
    snapshot = _checked_snapshot(fields, open_needs)
    doc = call('set', widget='status', items=[{'id': widgets.STATUS_ID, **fields}])
    entry = add(call, 'handoff', snapshot)
    return {'status': status_item(doc['items']), 'entry': entry}


def _checked_snapshot(fields, open_needs):
    """The handoff entry's text, checked before anything is written, so a status block too long
    for its journal entry is refused whole instead of leaving the block written and no entry."""
    for key in STATUS_FIELDS:
        widgets.spec('status').fields[key].check(key, fields[key])
    snapshot = status_text(fields, open_needs)
    widgets.spec('journal').fields['text'].check('the hand-off', snapshot)
    return snapshot


def status_item(items):
    return next((i for i in items if i.get('id') == widgets.STATUS_ID), None)


def status_text(status, open_needs=0):
    """The status block as Markdown: Goal, State and Next, then the open Needs-me count."""
    parts = ['**%s:** %s' % (k.capitalize(), status[k].strip()) for k in STATUS_FIELDS if (status or {}).get(k, '').strip()]
    if open_needs:
        parts.append('%d open Needs-me item%s.' % (open_needs, '' if open_needs == 1 else 's'))
    return '\n\n'.join(parts)


def handoff_show(call, recent=15):
    """What a new context reads after a resume: {status, needs, journal}, the status block, the open
    Needs-me items and the newest RECENT entries of the types that matter for picking work up."""
    from devbox.messaging import needs
    status = status_item(call('get', widget='status')['items'])
    return {'status': status, 'needs': needs.items(call),
            'journal': entries(call, types=SHOW_TYPES, limit=recent)}


def handoff_lines(shown, caller):
    from devbox.messaging import needs
    status = shown['status']
    out = ['## Status' + (' (%s)' % _when(status.get('updated_at')) if status else '')]
    out += [status_text(status)] if status else ['No hand-off written yet: run devbox handoff write.']
    out += ['', '## Needs me'] + needs.lines(shown['needs'], caller)
    out += ['', '## Journal'] + lines(shown['journal'])
    return out


# --- devbox's own entries ----------------------------------------------------

def sync_pr(session, ref, url, title, stage):
    """Keep SESSION's journal entry for the PR REF at lifecycle STAGE: add one the first time,
    else update the `pr` entry for REF (the agent's own one, if it wrote it first). Returns the
    patch result, or None when the entry already shows STAGE."""
    current = _pr_entry(widgets.read(session, 'journal', 'pr', 0)['items'], ref)
    if current and current.get('state') == stage:
        return None
    if current:
        op = {'op': 'update', 'id': current['id'], 'fields': {'state': stage}}
    else:
        op = {'op': 'add', 'fields': {'type': 'pr', 'pr': ref, 'text': title, 'link': url, 'state': stage}}
    return widgets.patch(session, 'journal', [op], widgets.actor(widgets.AUTO))


def sync_release(session, ref, tag, url):
    """Add a `release` entry TAG for the PR REF to SESSION's journal, unless one for the release is there
    already. Returns the patch result, or None when the journal has it."""
    if any(e.get('link') == url for e in widgets.read(session, 'journal', 'release', 0)['items']):
        return None
    fields = {'type': 'release', 'text': tag, 'link': url, 'pr': ref}
    return widgets.patch(session, 'journal', [{'op': 'add', 'fields': fields}], widgets.actor(widgets.AUTO))
