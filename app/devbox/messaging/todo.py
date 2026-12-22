"""`devbox todo` and the todo_* MCP tools: an agent's plan and progress over the `todo` widget.

Like needs.py, the logic runs on the agent's side as `widget` operations, so a remote session
needs nothing new on the gateway. CALL is cli.widget_request's shape:
call(action, session=None, **args) -> the operation's result, as the calling session.

Every write names the item's `base_v`, so a tick the user made meanwhile is not overwritten:
a stale item raises a ValueError telling the caller to read the list again.
"""
import re

from devbox.messaging import widgets

STATES = ('pending', 'in_progress', 'done', 'blocked')
BOXES = {'pending': '[ ]', 'in_progress': '[>]', 'done': '[x]', 'blocked': '[!]'}


def add(call, text, start=False):
    """Add a pending item (in progress with START, which parks the item that was, in the same patch,
    so a full list refuses the add without parking anything); returns it."""
    found = items(call) if start else []
    parked = [i['id'] for i in found if i['state'] == 'in_progress']
    ops = _transition(found, None) if start else []
    ops.append({'op': 'add', 'fields': {'text': text, **({'state': 'in_progress'} if start else {})}})
    item = _write(call, ops, None)['changes'][-1]['after']
    return {**item, **({'parked': parked} if parked else {})}


def items(call):
    return call('get', widget='todo')['items']


def start(call, ref):
    """Make REF the one item in progress; the one that was goes back to pending. Returns the item."""
    found = items(call)
    target = _find(found, ref)
    result = _write(call, _transition(found, target), target)
    return next((i for i in result['items'] if i['id'] == target['id']), target)


def done(call, ref):
    return _set(call, ref, {'state': 'done'})


def block(call, ref, reason=None):
    """Mark REF blocked, with REASON shown beside it."""
    return _set(call, ref, {'state': 'blocked', **({'note': reason} if reason else {})})


def complete(call):
    """Mark every pending and in-progress item done: the session's plan is finished. Blocked items stay
    blocked, since a blocker is not finished work. Returns {completed, still_blocked}."""
    found = items(call)
    finishing = [i for i in found if i['state'] in ('pending', 'in_progress')]
    if finishing:
        _write(call, [_update(i, {'state': 'done'}) for i in finishing], None)
    return {'completed': [i['id'] for i in finishing], 'still_blocked': [i['id'] for i in found if i['state'] == 'blocked']}


def _transition(found, target):
    """Ops that leave TARGET (None: a new item) the one step in progress: the others in progress go back
    to pending, and every remaining item is guarded at its version. The guard changes nothing, but a
    concurrent start that read the same list then conflicts instead of leaving two steps in progress."""
    ops = []
    for item in found:
        if item is target:
            ops.append(_update(item, {'state': 'in_progress', 'note': ''}))
        elif item['state'] == 'in_progress':
            ops.append(_update(item, {'state': 'pending'}))
        else:
            ops.append(_update(item, {}))
    return ops


def _set(call, ref, fields):
    target = _find(items(call), ref)
    result = _write(call, [_update(target, fields)], target)
    return next((i for i in result['items'] if i['id'] == target['id']), target)


def _update(item, fields):
    return {'op': 'update', 'id': item['id'], 'base_v': item['v'], 'fields': fields}


def _write(call, ops, target):
    """Apply OPS, returning the patch result (its `items` hold TARGET as stored). A conflict (an item
    changed since the read) is a ValueError; any other failure propagates unchanged."""
    try:
        return call('patch', widget='todo', ops=ops)
    except (widgets.ItemConflict, RuntimeError) as exc:
        if not _is_conflict(exc):
            raise
        raise ValueError('todo changed meanwhile (%s). Read the list again and retry' % exc) from exc


def _is_conflict(exc):
    """The CLI and relay turn the server's 409 into a RuntimeError carrying only its text ("todo item t1 changed")."""
    return isinstance(exc, widgets.ItemConflict) or bool(re.fullmatch(r'todo item \S+ changed', str(exc)))


def _find(found, ref):
    """The item named by its id (t3) or its 1-based position in the list (3)."""
    ref = str(ref)
    by_id = next((i for i in found if i['id'] == ref), None)
    if by_id:
        return by_id
    if ref.isdigit() and 1 <= int(ref) <= len(found):
        return found[int(ref) - 1]
    raise ValueError('no todo item %s: name its id (t3) or its position in `devbox todo list`' % ref)


def lines(found):
    """`devbox todo list` as text: one line per item, a blocker's reason indented below."""
    if not found:
        return ['No todo items.']
    done_count = sum(1 for i in found if i['state'] == 'done')
    out = ['%d/%d done' % (done_count, len(found))]
    for position, item in enumerate(found, 1):
        out.append('%2d %-5s %s %s' % (position, item['id'], BOXES.get(item['state'], '[?]'), item.get('text', '')))
        if item.get('note') and item['state'] == 'blocked':
            out.append('        blocked: %s' % item['note'])
    return out


CC_STATE = {'pending': 'pending', 'in_progress': 'in_progress', 'completed': 'done'}


def mirror_claude(session, todos):
    """Reconcile Claude Code's TodoWrite list TODOS ({content, status}) into SESSION's todo widget, on
    the agent's side, under the widget's own versions. Steps added here carry `src: claude` and `cc`, the
    status Claude last reported. A step takes Claude's state only when Claude's status for it changed, so a
    tick, a block or a `devbox todo` write the user or agent made since survives a TodoWrite that did not
    move that step. Items without `src` are never touched. Returns the number of ops written."""
    wanted = _claude_steps(todos)
    for _ in range(2):
        try:
            ops = _mirror_ops(widgets.read(session, 'todo')['items'], wanted)
            if ops:
                widgets.patch(session, 'todo', ops, widgets.actor(session))
            return len(ops)
        except widgets.ItemConflict:
            continue  # a tick landed between the read and the write: reconcile against it
    return 0


def _claude_steps(todos):
    """[(text, status)] of the well-formed steps in a TodoWrite list."""
    steps = [(t.get('content'), t.get('status')) for t in todos if isinstance(t, dict)] if isinstance(todos, list) else []
    return [(text.strip(), status) for text, status in steps
            if isinstance(text, str) and text.strip() and status in CC_STATE]


def _mirror_ops(found, wanted):
    mirrored = [i for i in found if i.get('src') == 'claude']
    pool = list(mirrored)
    ops, in_progress = [], None
    for text, status in wanted:
        item = next((i for i in pool if i.get('text') == text), None)
        if item is None:
            ops.append({'op': 'add', 'fields': {'text': text, 'state': CC_STATE[status], 'src': 'claude', 'cc': status}})
        else:
            pool.remove(item)
            ops.extend(_follow(item, status))
        if status == 'in_progress':
            in_progress = text
    ops.extend(_leaving(i) for i in pool)
    return ops + _park_others(found, in_progress, ops)


def _follow(item, status):
    """Ops moving a known mirrored step to Claude's STATUS, when Claude moved it."""
    if item.get('cc') == status:
        return []
    return [{'op': 'update', 'id': item['id'], 'base_v': item['v'], 'fields': {'state': CC_STATE[status], 'cc': status, 'note': ''}}]


def _leaving(item):
    """The op for a step Claude dropped: removed while it still has the state Claude gave it, else kept as a
    plain step, since someone changed it after."""
    untouched = item.get('state') == CC_STATE.get(item.get('cc'))
    if untouched:
        return {'op': 'remove', 'id': item['id'], 'base_v': item['v']}
    return {'op': 'update', 'id': item['id'], 'base_v': item['v'], 'fields': {'src': '', 'cc': ''}}


def _park_others(found, in_progress, ops):
    """When Claude starts a step, the other steps in progress (the agent's own `devbox todo start`) go back
    to pending, so one step stays in progress."""
    started = {o['fields'].get('text') for o in ops if o['op'] == 'add' and o['fields']['state'] == 'in_progress'}
    moved = {o['id'] for o in ops if o['op'] == 'update' and o['fields'].get('state') == 'in_progress'}
    if not started and not moved:
        return []
    touched = {o.get('id') for o in ops}
    return [{'op': 'update', 'id': i['id'], 'base_v': i['v'], 'fields': {'state': 'pending'}}
            for i in found if i['state'] == 'in_progress' and i['id'] not in touched and i['id'] not in moved]
