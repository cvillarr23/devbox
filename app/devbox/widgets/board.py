"""`devbox board` and the board_* MCP tools: a work manager's board, generated from records.

The board lists the work manager's efforts (each non-shell child, usually a PM) in the user's
priority order, with each PM's status block, its workers' progress and PRs, the open Needs-me
count and the dependencies between efforts, plus one decision list: the subtree's open `decide`
items and pending prompts. Everything but the order and the dependencies is read from other
records, so the `board` widget holds only those two:

    {kind: effort, effort, uid}                   one per ordered effort; list order is priority order
    {kind: dep, effort, uid, on, on_uid, note}    effort EFFORT waits on effort ON

Entries name a PM by its uid as well as its name, so a later session that reuses the name never
inherits the old PM's place. An entry is stale (shown as ended, dropped by the next write) only
when no live session holds its uid: a PM that is live but briefly not a child keeps its place.
snapshot() runs on the gateway (the `board` operation); order() and dep() run on the agent's side
as a `widget set` with base_rev, like needs.py.
"""
import time

from devbox.widgets import widgets
from devbox.store import devbox_store as store

WORKER_DEPTH = 2  # worker lines shown below each PM: its workers and theirs. Counts cover the whole subtree.
STATUS_LINE = 160  # characters of a status block shown on a board line


# --- the gateway's side ------------------------------------------------------

def snapshot(root, nodes, live):
    """ROOT's board from NODES (the status hub's whole subtree of ROOT), LIVE (the live session
    names) and the widget store. Nothing here takes a session lock or writes, so reading the board
    while a PM is being killed never recreates its folder or gives it a new uid."""
    live = set(live)
    nodes = {n: node for n, node in nodes.items() if n in live}
    live_uids = {}
    for name in sorted(live):
        uid = _uid(name)
        if uid:
            live_uids.setdefault(uid, name)
    efforts = _effort_names(root, nodes)
    statuses = {name: _status(name) for name in efforts}
    # The sessions `devbox needs` reaches (scratch shells left out, as read_subtree does), read without the lock.
    needs = sorted(({**i, 'session': name} for name in _without_shells(root, nodes) for i in widgets.document_now(name, 'needs')['items']),
                   key=lambda i: (i.get('created_at') or 0, i['session'], i['id']))  # oldest first: the first asker names a row
    return build(root, nodes, {name: _uid(name) for name in efforts}, widgets.document_now(root, 'board'), statuses, needs, live_uids)


def _uid(name):
    try:
        return store.read_meta(name)['uid']
    except (OSError, ValueError):
        return ''


def _status(name):
    return next((i for i in widgets.document_now(name, 'status')['items'] if i.get('id') == widgets.STATUS_ID), None)


# --- the board, from its records (pure) --------------------------------------

def build(root, nodes, uids, doc, statuses, needs, live_uids):
    """The board as {root, title, rev, items, efforts, stale, ended, decisions}. DOC is the board
    widget ({rev, items}), UIDS {effort: uid}, STATUSES {effort: status item or None}, NEEDS the
    subtree's needs items tagged with session, LIVE_UIDS {uid: name} over every live session.
    ITEMS is the widget's items as read, for a writer's base_rev round trip. Scratch shells and what
    runs under them are left out, as `devbox needs` leaves them out, so every decision shown can be
    closed from the CLI too."""
    nodes = {n: nodes[n] for n in _without_shells(root, nodes)}
    names = _ordered(_effort_names(root, nodes), uids, doc['items'])
    by_uid = {uids[n]: n for n in names if uids.get(n)}
    efforts = [_effort(n, i + 1, nodes, uids, statuses, needs) for i, n in enumerate(names)]
    for effort in efforts:
        effort['waits_on'] = _deps(doc['items'], effort, by_uid, nodes)
    stale = [i for i in doc['items'] if _ended_names(i, live_uids)]
    return {'root': root, 'title': nodes.get(root, {}).get('title', ''), 'rev': doc['rev'], 'items': doc['items'],
            'efforts': efforts, 'stale': stale, 'ended': sorted({n for i in stale for n in _ended_names(i, live_uids)}),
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
    sessions = {name} | set(_below(name, nodes))
    return {'session': name, 'uid': uids.get(name, ''), 'title': node.get('title', ''), 'priority': priority,
            'state': node.get('state', ''), 'connection': node.get('connection', ''),
            'prompts': sum(len(nodes[s].get('prompts') or ()) for s in sessions),
            'needs_open': sum(1 for i in needs if i['session'] in sessions and i.get('state') == 'open'),
            'todo': node.get('todo'), 'blockers': node.get('blockers', 0), 'prs': _prs(node),
            'status': _status_fields(statuses.get(name)), 'model': node.get('model'), 'workers': _workers(name, nodes)}


def _without_shells(root, nodes):
    """ROOT and the sessions under it in NODES that are reached without passing a scratch shell."""
    found, level = set(), [root]
    while level:
        found.update(n for n in level if n in nodes)
        level = [c for n in level if n in nodes for c in nodes[n].get('children', ())
                 if c in nodes and c not in found and nodes[c].get('kind') != 'shell']
    return found


def _below(name, nodes, seen=None):
    """Every session under NAME in NODES: what its counts cover."""
    seen = set() if seen is None else seen
    for child in nodes[name].get('children', ()):
        if child in nodes and child not in seen:
            seen.add(child)
            _below(child, nodes, seen)
    return seen


def _workers(name, nodes, depth=1):
    """NAME's non-shell descendants down to WORKER_DEPTH, depth first, each as a worker line."""
    found = []
    for child in sorted(nodes[name].get('children', ())):
        if child in nodes and nodes[child].get('kind') != 'shell' and depth <= WORKER_DEPTH:
            found.append(_worker(child, nodes[child], depth))
            found.extend(_workers(child, nodes, depth + 1))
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
    """What EFFORT waits on: its dep entries whose other end is on the board, each naming that effort."""
    found = []
    for item in items:
        on = by_uid.get(item.get('on_uid'))
        if item.get('kind') == 'dep' and item.get('uid') == effort['uid'] and on:
            found.append({'id': item['id'], 'session': on, 'title': nodes[on].get('title', ''), 'note': item.get('note', '')})
    return found


def _ended_names(item, live_uids):
    """The PMs a board entry names that no live session holds any more: its own, and a dep's other end."""
    ends = [(item.get('effort'), item.get('uid'))] + ([(item.get('on'), item.get('on_uid'))] if item.get('kind') == 'dep' else [])
    return [name or '?' for name, uid in ends if uid not in live_uids]


def _decisions(root, names, nodes, needs):
    """The decision list: one group per effort in priority order, then "across efforts" (the work
    manager's own, and anything not under an effort), each with its open decide items and pending
    prompts. Items that share a key are one row, under the highest-priority effort among them; open
    do and check items with a decision's key join its row, as they do in Needs me."""
    order = names + [None]
    groups = {name: {'session': name, 'title': nodes[name].get('title', '') if name else 'across efforts', 'rows': [], 'prompts': []}
              for name in order}
    rows, by_key = [], {}
    for item in needs:
        if item.get('kind') == 'decide' and item.get('state') == 'open':
            row = by_key.get(item.get('key')) if item.get('key') else None
            if row is None:
                row = {'key': item.get('key', ''), 'text': item.get('text', ''), 'items': [], 'efforts': set()}
                rows.append(row)
                if row['key']:
                    by_key[row['key']] = row
            row['items'].append(item)
            row['efforts'].add(_group_of(item['session'], root, nodes, groups))
    for item in needs:  # a do or check item that shares a decision's key is the same thing: one tick closes it too
        if item.get('kind') != 'decide' and item.get('state') == 'open' and item.get('key') in by_key:
            by_key[item['key']]['items'].append(item)
            by_key[item['key']]['efforts'].add(_group_of(item['session'], root, nodes, groups))
    for row in rows:
        home = min(row.pop('efforts'), key=order.index)
        groups[home]['rows'].append(row)
    for name in sorted(nodes):
        for prompt in nodes[name].get('prompts') or ():
            groups[_group_of(name, root, nodes, groups)]['prompts'].append(
                {'session': name, 'title': nodes[name].get('title', ''), 'id': prompt.get('id'), 'type': prompt.get('type', '')})
    return [g for g in groups.values() if g['rows'] or g['prompts']]


def _group_of(name, root, nodes, groups):
    """The decision group NAME belongs to: the effort above it, else None (across efforts)."""
    seen = set()
    while name in nodes and name not in seen and nodes[name].get('parent') != root:
        seen.add(name)
        name = nodes[name].get('parent')
    return name if name in groups and name != root else None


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
    entry = {**(match[0] if match else {}), 'kind': 'dep', 'effort': effort['session'], 'uid': effort['uid'],
             'on': other['session'], 'on_uid': other['uid'], **({'note': note} if note is not None else {})}
    return _write(call, board, rest + [entry])


def _efforts_named(board, names):
    efforts = {e['session']: e for e in board['efforts']}
    missing = [n for n in names if n not in efforts]
    if missing:
        raise ValueError('not an effort on %s\'s board: %s (efforts: %s)'
                         % (board['root'], ', '.join(missing), ', '.join(efforts) or 'none'))
    unnamed = [n for n in names if not efforts[n]['uid']]
    if unnamed:
        raise ValueError('%s has no session uid (it is ending, or was never started here), so the board cannot name it'
                         % ', '.join(unnamed))
    return [efforts[n] for n in names]


def _effort_entry(board, effort):
    """EFFORT's existing effort entry (so it keeps its id), or a new one."""
    found = next((i for i in board['items'] if i.get('kind') == 'effort' and i.get('uid') == effort['uid']), None)
    return {**(found or {}), 'kind': 'effort', 'effort': effort['session'], 'uid': effort['uid']}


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
    if not board['efforts'] and not board['decisions'] and not board['ended']:
        return ['%s has no efforts yet: its children (PMs) show here once it has some.' % board['root']]
    out = [] if board['efforts'] else ['No efforts: %s has no child PMs now.' % board['root'], '']
    for effort in board['efforts']:
        out += _effort_lines(effort, now)
    if board['ended']:
        out.append('Ended: %s (their board entries are dropped by the next board order or dep)' % ', '.join(board['ended']))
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
