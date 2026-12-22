"""`devbox board` and the board_* MCP tools: a work manager's board, generated from records.

The board lists the work manager's efforts (each non-shell child, usually a PM) in the user's
priority order, with each PM's status block, its workers' progress and PRs, the open Needs-me
count and the dependencies between efforts, plus one decision list: the subtree's open `decide`
items and pending prompts. Everything but the order and the dependencies is read from other
records, so the `board` widget holds only those two:

    {kind: effort, session, uid}            one per ordered effort; list order is priority order
    {kind: dep, session, uid, on, on_uid, note}   effort SESSION waits on effort ON

Entries name a PM by its uid as well as its name, so a later session that reuses the name never
inherits the old PM's place. snapshot() runs on the gateway (the `board` operation); order() and
dep() run on the agent's side as a `widget set` with base_rev, like needs.py.
"""
import time

from devbox.messaging import widgets
from devbox.store import devbox_store as store

DEPTH = 3  # the work manager, its PMs, their workers and one level below: what the PM workspace streams
STATUS_LINE = 160  # characters of a status block shown on a board line


# --- the gateway's side ------------------------------------------------------

def snapshot(root, nodes, live):
    """ROOT's board from NODES (the status hub's subtree of ROOT, DEPTH levels) and the widget store."""
    doc = widgets.read(root, 'board')
    efforts = _effort_names(root, nodes)
    statuses = {name: _status(name) for name in efforts}
    needs = [i for i in widgets.read_subtree(root, 'needs', live)['items'] if i['session'] in nodes]
    uids = {name: store.ensure_uid(name, create=True) for name in efforts}
    return build(root, nodes, uids, doc, statuses, needs)


def _status(name):
    return next((i for i in widgets.read(name, 'status')['items'] if i.get('id') == widgets.STATUS_ID), None)


# --- the board, from its records (pure) --------------------------------------

def build(root, nodes, uids, doc, statuses, needs):
    """The board as {root, title, rev, items, efforts, stale, decisions}. DOC is the board widget
    ({rev, items}), STATUSES {effort: status item or None}, NEEDS the subtree's needs items tagged
    with session. ITEMS is the widget's items as read, for a writer's base_rev round trip."""
    names = _ordered(_effort_names(root, nodes), uids, doc['items'])
    by_uid = {uids[n]: n for n in names if uids.get(n)}
    efforts = [_effort(n, i + 1, nodes, uids, statuses, needs) for i, n in enumerate(names)]
    for effort in efforts:
        effort['waits_on'] = _deps(doc['items'], effort, by_uid, nodes)
    return {'root': root, 'title': nodes.get(root, {}).get('title', ''), 'rev': doc['rev'], 'items': doc['items'],
            'efforts': efforts, 'stale': [i for i in doc['items'] if not _live_entry(i, by_uid)],
            'decisions': _decisions(root, names, nodes, needs)}


def _effort_names(root, nodes):
    """ROOT's children that are efforts: every child but scratch shells, by name."""
    return sorted(c for c in nodes.get(root, {}).get('children', ()) if c in nodes and nodes[c].get('kind') != 'shell')


def _ordered(names, uids, items):
    """NAMES with the ones the board orders first, in its order (matched by uid), then the rest by name."""
    by_uid = {uids[n]: n for n in names if uids.get(n)}
    ordered = []
    for item in items:
        name = by_uid.get(item.get('uid')) if item.get('kind') == 'effort' else None
        if name and name not in ordered:
            ordered.append(name)
    return ordered + [n for n in names if n not in ordered]


def _effort(name, priority, nodes, uids, statuses, needs):
    node = nodes[name]
    below = _descendants(name, nodes)
    sessions = {name} | {w['session'] for w in below}
    return {'session': name, 'uid': uids.get(name, ''), 'title': node.get('title', ''), 'priority': priority,
            'state': node.get('state', ''), 'connection': node.get('connection', ''),
            'prompts': sum(len(nodes[s].get('prompts') or ()) for s in sessions),
            'needs_open': sum(1 for i in needs if i['session'] in sessions and i.get('state') == 'open'),
            'todo': node.get('todo'), 'blockers': node.get('blockers', 0), 'prs': _prs(node),
            'status': _status_fields(statuses.get(name)), 'workers': below}


def _descendants(name, nodes, depth=1):
    """NAME's non-shell descendants in NODES, depth first, each as a worker line."""
    found = []
    for child in sorted(nodes[name].get('children', ())):
        if child in nodes and nodes[child].get('kind') != 'shell':
            found.append(_worker(child, nodes[child], depth))
            found.extend(_descendants(child, nodes, depth + 1))
    return found


def _worker(name, node, depth):
    return {'session': name, 'title': node.get('title', ''), 'depth': depth, 'state': node.get('state', ''),
            'todo': node.get('todo'), 'blockers': node.get('blockers', 0), 'needs_open': node.get('needs_open', 0),
            'prompts': len(node.get('prompts') or ()), 'prs': _prs(node)}


def _prs(node):
    return [{'ref': p.get('ref', ''), 'lifecycle': p.get('lifecycle', ''), 'url': p.get('url', ''), 'checks': p.get('checks', '')}
            for p in node.get('prs') or () if isinstance(p, dict) and p.get('ref')]


def _status_fields(item):
    if not item:
        return None
    return {k: item.get(k, '') for k in ('goal', 'state', 'next', 'updated_at')}


def _deps(items, effort, by_uid, nodes):
    """What EFFORT waits on: its live dep entries, each naming the other effort."""
    found = []
    for item in items:
        on = by_uid.get(item.get('on_uid'))
        if item.get('kind') == 'dep' and item.get('uid') == effort['uid'] and on:
            found.append({'id': item['id'], 'session': on, 'title': nodes[on].get('title', ''), 'note': item.get('note', '')})
    return found


def _live_entry(item, by_uid):
    """Whether a board entry still names live efforts (its PM, and for a dep the one it waits on)."""
    return item.get('uid') in by_uid and (item.get('kind') != 'dep' or item.get('on_uid') in by_uid)


def _decisions(root, names, nodes, needs):
    """The decision list: one group per effort in priority order, then the work manager's own
    ("across efforts"), each with its open decide items (one row per shared key) and pending prompts."""
    groups = {name: {'session': name, 'title': nodes[name].get('title', ''), 'rows': [], 'prompts': []} for name in names}
    groups[None] = {'session': None, 'title': 'across efforts', 'rows': [], 'prompts': []}
    for item in needs:
        if item.get('kind') == 'decide' and item.get('state') == 'open':
            _add_row(groups[_effort_of(item['session'], root, nodes)]['rows'], item)
    for name in nodes:
        for prompt in nodes[name].get('prompts') or ():
            if name != root:
                groups[_effort_of(name, root, nodes)]['prompts'].append(
                    {'session': name, 'title': nodes[name].get('title', ''), 'id': prompt.get('id'), 'type': prompt.get('type', '')})
    return [g for g in list(groups.values()) if g['rows'] or g['prompts']]


def _effort_of(name, root, nodes):
    """The effort NAME belongs to (the root's child above it), or None for the root's own."""
    seen = set()
    while name in nodes and name not in seen and nodes[name].get('parent') != root:
        seen.add(name)
        name = nodes[name].get('parent')
    return name if name in nodes and name != root else None


def _add_row(rows, item):
    """ITEM (a needs item tagged with its session) as a decision row, or into the row that already holds its key."""
    row = next((r for r in rows if item.get('key') and r['key'] == item['key']), None)
    if row is None:
        rows.append({'key': item.get('key', ''), 'text': item.get('text', ''), 'items': []})
        row = rows[-1]
    row['items'].append(item)


# --- the agent's side: order and dependencies ---------------------------------

def order(show, call, names):
    """Put the efforts NAMES first, in that order, ahead of the efforts already ordered (which keep
    their order). Entries for efforts that ended are dropped. SHOW reads the board (the `board`
    operation), CALL is cli.widget_request. Returns the board widget as now stored ({rev, items})."""
    board = show()
    efforts = _efforts_named(board, names)
    if len(set(names)) != len(names):
        raise ValueError('name each effort once')
    named = [_effort_entry(board, e) for e in efforts]
    moved = {e['uid'] for e in efforts}
    kept = [i for i in board['items'] if i.get('kind') == 'effort' and i.get('uid') not in moved and i not in board['stale']]
    deps = [i for i in board['items'] if i.get('kind') == 'dep' and i not in board['stale']]
    return _write(call, board, named + kept + deps)


def dep(show, call, action, name, on, note=None):
    """Add (or, with a NOTE, re-note) or remove the dependency "effort NAME waits on effort ON"."""
    board = show()
    effort, other = _efforts_named(board, [name, on])
    if effort is other:
        raise ValueError('an effort cannot wait on itself')
    match = [i for i in board['items'] if i.get('kind') == 'dep' and i.get('uid') == effort['uid'] and i.get('on_uid') == other['uid']]
    rest = [i for i in board['items'] if i not in match and i not in board['stale']]
    if action == 'remove':
        if not match:
            raise ValueError('%s does not wait on %s' % (name, on))
        return _write(call, board, rest)
    if action != 'add':
        raise ValueError('action must be add or remove')
    entry = {**(match[0] if match else {}), 'kind': 'dep', 'session': effort['session'], 'uid': effort['uid'],
             'on': other['session'], 'on_uid': other['uid'], **({'note': note} if note is not None else {})}
    return _write(call, board, rest + [entry])


def _efforts_named(board, names):
    efforts = {e['session']: e for e in board['efforts']}
    missing = [n for n in names if n not in efforts]
    if missing:
        raise ValueError('not an effort on %s\'s board: %s (efforts: %s)'
                         % (board['root'], ', '.join(missing), ', '.join(efforts) or 'none'))
    return [efforts[n] for n in names]


def _effort_entry(board, effort):
    """EFFORT's existing effort entry (so it keeps its id), or a new one."""
    found = next((i for i in board['items'] if i.get('kind') == 'effort' and i.get('uid') == effort['uid']), None)
    return {**(found or {}), 'kind': 'effort', 'session': effort['session'], 'uid': effort['uid']}


def _write(call, board, items):
    try:
        return call('set', widget='board', items=items, base_rev=board['rev'])
    except (widgets.RevConflict, RuntimeError) as exc:
        if not _rev_conflict(exc):
            raise
        raise ValueError('the board changed meanwhile, so nothing was written: run it again') from exc


def _rev_conflict(exc):
    """Whether EXC is a base_rev conflict: the CLI and relay turn one into a RuntimeError with its message."""
    return isinstance(exc, widgets.RevConflict) or 'changed since base_rev' in str(exc)


# --- text ---------------------------------------------------------------------

def lines(board, now=None):
    """`devbox board show` as text: the efforts in priority order, then the decision list."""
    now = time.time() if now is None else now
    if not board['efforts']:
        return ['%s has no efforts yet: its children (PMs) show here once it has some.' % board['root']]
    out = []
    for effort in board['efforts']:
        out += _effort_lines(effort, now)
    if board['stale']:
        out.append('Ended: %s (dropped by the next board order)' % ', '.join(sorted({i.get('session', '?') for i in board['stale']})))
        out.append('')
    count = sum(len(g['rows']) + len(g['prompts']) for g in board['decisions'])
    out.append('Decisions for you: %d' % count if count else 'No decisions waiting.')
    for group in board['decisions']:
        out.append('  %s' % _label(group))
        out += ['    %s %s%s  [%s]' % (_ref(r['items'][0], board['root']), r['text'], ' x%d' % len(r['items']) if len(r['items']) > 1 else '',
                                      ', '.join(sorted({i['session'] for i in r['items']}))) for r in group['rows']]
        out += ['    prompt: %s (%s)' % (p['session'], p['type'] or 'waiting') for p in group['prompts']]
    return out


def _effort_lines(effort, now):
    waiting = effort['needs_open'] + effort['prompts']
    head = 'P%d %s  %s%s' % (effort['priority'], _label(effort), effort['state'] or '?',
                            '  needs %d' % waiting if waiting else '')
    out = [head]
    status = effort['status']
    if status:
        text = ' '.join((status.get('state') or status.get('goal') or '').split())
        out.append('   status (%s): %s' % (_ago(status.get('updated_at'), now), _clip(text)))
    for worker in effort['workers']:
        out.append('   %s- %s' % ('  ' * (worker['depth'] - 1), _worker_text(worker)))
    out += ['   waits on %s%s' % (_label(d), ': ' + d['note'] if d['note'] else '') for d in effort['waits_on']]
    return out + ['']


def _worker_text(worker):
    parts = [worker['session'], worker['state'] or '?']
    todo = worker['todo'] or {}
    if todo.get('total'):
        parts.append('todo %d/%d' % (todo['done'], todo['total']))
    if worker['blockers']:
        parts.append('%d blocked' % worker['blockers'])
    if worker['needs_open'] + worker['prompts']:
        parts.append('needs %d' % (worker['needs_open'] + worker['prompts']))
    parts += ['%s %s' % (p['ref'], p['lifecycle']) for p in worker['prs']]
    return '  '.join(parts)


def _label(entry):
    if entry['session'] is None:
        return entry['title']
    return '%s (%s)' % (entry['title'], entry['session']) if entry['title'] else entry['session']


def _ref(item, root):
    return item['id'] if item['session'] == root else '%s/%s' % (item['session'], item['id'])


def _clip(text):
    return text if len(text) <= STATUS_LINE else text[:STATUS_LINE - 1] + '…'


def _ago(at, now):
    if not isinstance(at, (int, float)):
        return 'undated'
    minutes = max(0, int(now - at) // 60)
    return '%dm ago' % minutes if minutes < 60 else '%dh ago' % (minutes // 60) if minutes < 48 * 60 else '%dd ago' % (minutes // 1440)
