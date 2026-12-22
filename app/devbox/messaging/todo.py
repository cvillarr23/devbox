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
