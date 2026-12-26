"""`devbox todo` and the todo_* MCP tools: an agent's plan and progress over the `todo` widget.

Like needs.py, the logic runs on the agent's side as `widget` operations, so a remote session
needs nothing new on the gateway. CALL is cli.widget_request's shape:
call(action, session=None, **args) -> the operation's result, as the calling session.

Every write names the item's `base_v`, so a tick the user made meanwhile is not overwritten:
a stale item raises a ValueError telling the caller to read the list again.
"""
import re

from devbox.widgets import widgets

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
    return (isinstance(exc, (widgets.ItemConflict, widgets.RevConflict))
            or bool(re.fullmatch(r'todo item \S+ changed|todo changed since base_rev', str(exc))))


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


def mirror_plan(call, src, steps):
    """Reconcile an agent's plan into the todo widget, through CALL (cli.widget_request's shape, so a remote
    target reaches the gateway's widget store like `devbox todo`). SRC is `claude` (STEPS is TodoWrite's
    {content, status} list) or `codex` (update_plan's {step, status}). Steps added here carry `src: SRC`, `cc`
    (the status the agent last reported) and `cc_text` (the text they were added for, which is what a later
    plan matches on; the user may reword `text`). A step takes the agent's state only when the agent's status
    for it changed, so a tick, a block or a `devbox todo` write made since survives a plan that did not move
    that step. Items of another `src`, or of none, are never removed or reworded.
    Returns the number of ops written."""
    if not isinstance(steps, list):
        return 0  # an empty list clears the mirrored steps; anything else says nothing about the plan
    wanted = _plan_steps(steps)
    for _ in range(3):
        doc = call('get', widget='todo')
        ops = _mirror_ops(doc['items'], src, wanted)
        if not ops:
            return 0
        try:
            call('patch', widget='todo', ops=ops, base_rev=doc.get('rev'))
            return len(ops)
        except (widgets.ItemConflict, widgets.RevConflict, RuntimeError) as exc:
            if not _is_conflict(exc):
                raise
    return 0  # still racing a user: the next plan reconciles


def accepts_source(call, src):
    """Whether the gateway's todo widget takes `src: SRC`. A helper can be newer than its gateway, which
    would refuse a value it doesn't list."""
    fields = call('list')['widgets']['todo']['fields']
    return src in fields.get('src', {}).get('choices', ())


def _plan_steps(steps):
    """[(text, status)] of the well-formed steps in a plan."""
    found = [(_step_text(s), s.get('status')) for s in steps if isinstance(s, dict)]
    return [(text.strip(), status) for text, status in found
            if isinstance(text, str) and text.strip() and status in CC_STATE]


def _step_text(step):
    """TodoWrite names a step's text `content`; update_plan names it `step`."""
    return step.get('content', step.get('step'))


def _mirror_ops(found, src, wanted):
    """The patch for one plan: removals first (a full list takes the replacement), then updates, then
    adds placed in the plan's order. Each item appears once, so a step the agent starts can park the one that
    was in progress inside the op that already touches it."""
    pool = [i for i in found if i.get('src') == src]
    matched = [(text, status, _take(pool, text)) for text, status in wanted]
    removals = [{'op': 'remove', 'id': i['id'], 'base_v': i['v']} for i in pool if _untouched(i)]
    updates = {i['id']: _update(i, {'src': '', 'cc': '', 'cc_text': ''}) for i in pool if not _untouched(i)}
    for text, status, item in matched:
        if item and item.get('cc') != status:
            updates[item['id']] = _update(item, {'state': CC_STATE[status], 'cc': status, 'note': ''})
    started = any(status == 'in_progress' and (item is None or item.get('cc') != status) for _, status, item in matched)
    removed = {o['id'] for o in removals}
    if started:
        _park_others(found, updates, removed)
    return removals + list(updates.values()) + _adds(matched, src)


def _take(pool, text):
    """The mirrored step added for TEXT, taken out of POOL so a repeated line pairs with its own step."""
    item = next((i for i in pool if i.get('cc_text') == text), None)
    if item:
        pool.remove(item)
    return item


def _untouched(item):
    """A mirrored step nobody changed since the mirror wrote it: same state as the agent gave it, same words."""
    return item.get('state') == CC_STATE.get(item.get('cc')) and item.get('text') == item.get('cc_text')


def _update(item, fields):
    return {'op': 'update', 'id': item['id'], 'base_v': item['v'], 'fields': fields}


def _park_others(found, updates, removed):
    """The agent started a step: every other step in progress (the agent's own `devbox todo start`) goes back
    to pending, merged into any update already planned for it, and every remaining item is guarded at its
    version, so a concurrent start conflicts instead of leaving two steps in progress."""
    for item in found:
        if item['id'] in removed:
            continue
        planned = updates.get(item['id'])
        if planned and planned['fields'].get('state') == 'in_progress':
            continue  # the step the agent started
        fields = planned['fields'] if planned else {}
        parked = {'state': 'pending'} if item['state'] == 'in_progress' and 'state' not in fields else {}
        updates[item['id']] = _update(item, {**fields, **parked})


def _adds(matched, src):
    """Add ops for the steps the plan has and the widget lacks, each in front of the next step it already has."""
    ops, pending = [], []
    for text, status, item in matched:
        if item is None:
            pending.append({'op': 'add', 'fields': {'text': text, 'state': CC_STATE[status], 'src': src,
                                                      'cc': status, 'cc_text': text}})
            continue
        ops.extend({**op, 'before': item['id']} for op in pending)
        pending = []
    return ops + pending
