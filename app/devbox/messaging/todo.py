"""`devbox todo` and the todo_* MCP tools: an agent's plan and progress over the `todo` widget.

Like needs.py, the logic runs on the agent's side as `widget` operations, so a remote session
needs nothing new on the gateway. CALL is cli.widget_request's shape:
call(action, session=None, **args) -> the operation's result, as the calling session.

Every write names the item's `base_v`, so a tick the user made meanwhile is not overwritten:
a stale item raises a ValueError telling the caller to read the list again.
"""
from devbox.messaging import widgets

STATES = ('pending', 'in_progress', 'done', 'blocked')
BOXES = {'pending': '[ ]', 'in_progress': '[>]', 'done': '[x]', 'blocked': '[!]'}


def add(call, text, start=False):
    """Add a pending item (in progress with START, which first parks the item that was); returns it."""
    parked = _park_active(call) if start else []
    item = call('patch', widget='todo', ops=[{'op': 'add', 'fields': {'text': text, **({'state': 'in_progress'} if start else {})}}])['changes'][0]['after']
    return {**item, **({'parked': parked} if parked else {})}


def items(call):
    return call('get', widget='todo')['items']


def start(call, ref):
    """Make REF the one item in progress; the one that was goes back to pending. Returns the item."""
    found = items(call)
    target = _find(found, ref)
    ops = [_update(i, {'state': 'pending'}) for i in found if i['state'] == 'in_progress' and i is not target]
    ops.append(_update(target, {'state': 'in_progress', 'note': ''}))
    return _write(call, ops, target)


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
        call('patch', widget='todo', ops=[_update(i, {'state': 'done'}) for i in finishing])
    return {'completed': [i['id'] for i in finishing], 'still_blocked': [i['id'] for i in found if i['state'] == 'blocked']}


def _park_active(call):
    active = [i for i in items(call) if i['state'] == 'in_progress']
    if active:
        call('patch', widget='todo', ops=[_update(i, {'state': 'pending'}) for i in active])
    return [i['id'] for i in active]


def _set(call, ref, fields):
    target = _find(items(call), ref)
    return _write(call, [_update(target, fields)], target)


def _update(item, fields):
    return {'op': 'update', 'id': item['id'], 'base_v': item['v'], 'fields': fields}


def _write(call, ops, target):
    """Apply OPS, returning TARGET as stored. A conflict (an item changed since the read) is a ValueError."""
    try:
        result = call('patch', widget='todo', ops=ops)
    except (widgets.ItemConflict, RuntimeError) as exc:  # the CLI and relay turn a conflict into a RuntimeError
        raise ValueError('todo changed meanwhile (%s). Read the list again and retry' % exc) from exc
    return next((i for i in result['items'] if i['id'] == target['id']), target)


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
