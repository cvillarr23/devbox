"""Attention: which sessions need the user, and why. Separate from the agent state.

Every tree node gets an `attention` block (level, reason, the cause behind it, the session's workflow and its
steps) and a PM node gets a `rollup` over its descendants. The status hub computes both on each tick from the
node it already built, so a remote session is judged by the same rules as a local one. Pure: no file reads.

A reason is active while its cause holds. Each active reason has a cause key (`prompt:0-3`, `pr_ready:acme/x#1`);
Dismiss, Snooze and Seen bind to the keys active when the user acted, so a new cause raises attention again
and a resolved one simply drops out. The session's own record of those actions (attention.json, on the
gateway) is `{rev, workflow, dismissed: [key], snooze: {at, keys, until?, next_event?}, seen: {at, keys}, marks}`.

The contract other code builds on (the attention UI, auto-nudge, graph halos) is docs/design/attention.md.
"""
import datetime

LEVELS = ('needs', 'check', 'ontrack', 'idle')  # most urgent first
WORKFLOWS = ('ticket', 'spike', 'pm', 'none')

# Each reason's default level, in tie-break order within a level.
REASONS = {
    'prompt': 'needs', 'question': 'needs', 'plan': 'needs', 'stuck': 'needs', 'ci_red': 'needs',
    'pr_ready': 'needs', 'blocked': 'needs', 'needs_item': 'needs', 'step': 'needs',
    'stalled': 'check', 'unreaped': 'check', 'done': 'check',
    'changes_requested': 'ontrack', 'ci_wait': 'ontrack', 'waiting_on': 'ontrack', 'working': 'ontrack',
    'idle': 'idle',
}
HIDEABLE = ('needs', 'check')  # an on-track or idle reason has nothing to dismiss
READY = ('ready', 'approved', 'merge_ready')  # a PR lifecycle that waits on the user
SNOOZE_HOUR = 9  # "until tomorrow" means 09:00, gateway local time


class Context:
    """What judging a node needs beyond the node: the time, the settings, the session's attention record,
    when it last made progress and whether its parent is live."""

    def __init__(self, now, stall_seconds, levels=None, record=None, progress_at=None, first_seen=None):
        self.now = now
        self.stall_seconds = stall_seconds
        self.levels = levels or {}
        self.record = record or {}
        self.progress_at = progress_at
        self.first_seen = first_seen or (lambda key: now)  # when the hub first saw a cause without a stamp


def level_of(reason, overrides):
    """REASON's level after the Settings → Attention overrides."""
    level = overrides.get(reason)
    return level if level in LEVELS else REASONS[reason]


def block(node, ctx, below=()):
    """The node's attention block, and every active cause key (for pruning the record). BELOW is every
    descendant node, for a PM's steps."""
    active = causes(node, ctx)
    for cause in active:
        cause['level'] = level_of(cause['reason'], ctx.levels)
    hidden = _hidden_keys(ctx.record, node, ctx.now)
    visible = [c for c in active if not (c['level'] in HIDEABLE and c['key'] in hidden)]
    top = min(visible, key=_rank) if visible else {'reason': 'idle', 'level': level_of('idle', ctx.levels),
                                                   'key': 'idle', 'since': None}
    flow = workflow(node, ctx.record)
    found = {'level': top['level'], 'reason': top['reason'], 'since': top['since'], 'rev': ctx.record.get('rev', 0),
             'workflow': flow, **_steps_fields(flow, node, ctx.record, below)}
    if top.get('ref'):
        found['ref'] = top['ref']
    found.update(_seen_fields(ctx.record, top))
    found.update(_snooze_fields(ctx.record, active, hidden, ctx.levels))
    return found, {c['key'] for c in active}


def _rank(cause):
    return LEVELS.index(cause['level']), list(REASONS).index(cause['reason']), cause['key']


def _seen_fields(record, top):
    seen = record.get('seen') or {}
    return {'seen_at': seen['at']} if top['key'] in (seen.get('keys') or ()) else {}


def _snooze_fields(record, active, hidden, overrides):
    """`snoozed_until` or `snooze_next_event` while a snooze still hides a cause that would raise attention."""
    snooze = record.get('snooze') or {}
    keys = set(snooze.get('keys') or ()) & hidden
    if not any(c['key'] in keys and c['level'] in HIDEABLE for c in active):
        return {}
    if snooze.get('next_event'):
        return {'snooze_next_event': True}
    return {'snoozed_until': snooze.get('until')}


def _hidden_keys(record, node, now):
    """Cause keys the user dismissed, or snoozed in a snooze that has not run out."""
    hidden = set(record.get('dismissed') or ())
    if snooze_active(record.get('snooze'), node, now):
        hidden |= set(record['snooze'].get('keys') or ())
    return hidden


def snooze_active(snooze, node, now):
    """A timed snooze holds until its time; a next-event snooze until the session's next hook event."""
    if not snooze:
        return False
    if snooze.get('next_event'):
        return (node.get('last_activity_at') or 0) <= snooze.get('at', 0)
    return now < (snooze.get('until') or 0)


def snooze_until(text, now):
    """The epoch a snooze of TEXT ('1h', '30m', 'tomorrow' or an epoch) ends at; ValueError otherwise."""
    text = str(text).strip()
    if text == 'tomorrow':
        day = datetime.date.fromtimestamp(now) + datetime.timedelta(days=1)
        return datetime.datetime.combine(day, datetime.time(SNOOZE_HOUR)).timestamp()
    units = {'m': 60, 'h': 3600, 'd': 86400}
    if text[-1:] in units and text[:-1].isdigit() and int(text[:-1]) > 0:
        return now + int(text[:-1]) * units[text[-1]]
    try:
        until = float(text)
    except ValueError:
        raise ValueError('snooze for 1h, 30m, 2d, tomorrow or until an epoch') from None
    if until <= now:
        raise ValueError('snooze until a time in the future')
    return until


# --- causes ---------------------------------------------------------------------------------------------

def causes(node, ctx):
    """Every active cause on NODE as {reason, key, since, ref?}, unordered."""
    found = _prompt_causes(node) + _pr_causes(node) + _work_causes(node, ctx)
    if node.get('stuck'):
        found.append(_cause('stuck', 'stuck:%s' % node['stuck'].get('since'), node['stuck'].get('since')))
    if node.get('blockers'):
        found.append(_cause('blocked', 'blocked', None))
    if node.get('needs_open'):
        found.append(_cause('needs_item', 'needs_item', None))
    if node.get('ci_wait'):
        wait = node['ci_wait']
        found.append(_cause('ci_wait', 'ci_wait:%s' % wait.get('ref'), wait.get('since'), wait.get('ref')))
    if node.get('waiting_on'):
        wait = node['waiting_on']
        found.append(_cause('waiting_on', 'waiting_on:%s' % wait.get('ref'), wait.get('since'), wait.get('ref')))
    found += _step_causes(node, ctx.record)
    for cause in found:
        if cause['since'] is None:
            cause['since'] = ctx.first_seen(cause['key'])
    return found


def _cause(reason, key, since, ref=None):
    cause = {'reason': reason, 'key': key, 'since': since}
    if ref:
        cause['ref'] = ref
    return cause


def _prompt_causes(node):
    """One cause per pending prompt; a waiting agent with no prompt record still waits on the user."""
    kinds = {'question': 'question', 'plan': 'plan'}
    found = [_cause(kinds.get(p.get('type'), 'prompt'), 'prompt:%s' % p.get('id'), p.get('created_at'), p.get('id'))
             for p in node.get('prompts') or []]
    if not found and node.get('state') == 'waiting':
        since = max((a.get('since') or 0 for a in node.get('agents') or [] if a.get('state') == 'waiting'), default=0)
        found.append(_cause('prompt', 'waiting:%s' % since, since or None))
    return found


def _pr_causes(node):
    """CI red, ready for the user, changes requested and checks running, for each open PR."""
    found = []
    for pr in _open_prs(node):
        ref, since = pr.get('ref'), pr.get('updated_at') or None
        if pr.get('checks') == 'FAILURE':
            found.append(_cause('ci_red', 'ci_red:%s' % ref, since, ref))
        elif pr.get('checks') == 'PENDING':
            found.append(_cause('ci_wait', 'ci_wait:%s' % ref, since, ref))
        elif pr.get('lifecycle') == 'changes_requested':
            found.append(_cause('changes_requested', 'changes_requested:%s' % ref, since, ref))
        elif pr.get('lifecycle') in READY and not pr.get('draft'):
            found.append(_cause('pr_ready', 'pr_ready:%s' % ref, since, ref))
    return found


def _work_causes(node, ctx):
    """Done (or unreaped under a live PM), stalled or working, from the agent state."""
    state = node.get('state')
    if state == 'done':
        since = max((a.get('since') or 0 for a in node.get('agents') or [] if a.get('state') == 'done'), default=0) or None
        reason = 'unreaped' if _unreaped(node, since, ctx) and not node.get('holding') else 'done'
        return [_cause(reason, 'done:%s' % since, since)]
    if state != 'working':
        return []
    if not node.get('holding') and stalled(ctx.progress_at, ctx.now, ctx.stall_seconds):
        return [_cause('stalled', 'stalled:%s' % ctx.progress_at, ctx.progress_at)]
    return [_cause('working', 'working', None)]


def _unreaped(node, since, ctx):
    """A done child its live PM has not killed or given new work within the stall threshold."""
    live_parent = node.get('parent') and not node.get('parent_gone') and node.get('kind') != 'shell'
    return bool(live_parent and since and ctx.now - since >= ctx.stall_seconds)


def stalled(progress_at, now, stall_seconds):
    """Working with no hook event, todo change or commit for the stall threshold."""
    return progress_at is not None and now - progress_at >= stall_seconds


def progress_at(node, todo_changed_at=None):
    """The newest sign of progress: a hook event, a checkpoint (commit, PR) or a todo change."""
    stamps = [node.get('last_activity_at'), todo_changed_at]
    stamps += [c.get('at') for c in checkpoints(node)]
    stamps = [s for s in stamps if isinstance(s, (int, float))]
    return max(stamps) if stamps else None


def checkpoints(node):
    return [c for a in node.get('agents') or [] for c in ((a.get('signals') or {}).get('checkpoints') or [])
            if isinstance(c, dict)]


def _step_causes(node, record):
    """A spike's comments step waits on the user's comments on the artifact it published."""
    if workflow(node, record) != 'spike':
        return []
    marks = record.get('marks') or {}
    if _comments_pending(marks):
        return [_cause('step', 'step:comments:%s' % marks['artifact'], marks['artifact'])]
    return []


def _comments_pending(marks):
    return bool(marks.get('artifact')) and (marks.get('issue') or 0) < marks['artifact']


# --- workflows ------------------------------------------------------------------------------------------

def workflow(node, record):
    """The session's chosen workflow, else pm for a session with children, ticket for one with a work item, else none."""
    chosen = record.get('workflow')
    if chosen in WORKFLOWS:
        return chosen
    if _workers(node):
        return 'pm'
    return 'ticket' if node.get('work_item') else 'none'


def _workers(node):
    return node.get('children') or []


def _steps_fields(flow, node, record, below):
    """{steps, prs_total?} for FLOW."""
    if flow == 'ticket':
        return ticket_steps(node, record)
    if flow == 'spike':
        return {'steps': spike_steps(record.get('marks') or {})}
    if flow == 'pm':
        return {'steps': pm_steps(node, below)}
    return {'steps': []}


def _states(steps):
    """Mark the first step that is neither done nor the user's as `now`; the rest stay `todo`."""
    for step in steps:
        if step['state'] == 'todo':
            step['state'] = 'now'
            break
    return steps


def _step(ident, state, n=None, of=None):
    step = {'id': ident, 'state': state}
    if of is not None:
        step.update(n=n, of=of)
    return step


def _open_prs(node):
    return [p for p in node.get('prs') or [] if isinstance(p, dict) and p.get('state') == 'OPEN']


def _live_prs(node):
    """Every PR of the session that was not closed unmerged."""
    return [p for p in node.get('prs') or [] if isinstance(p, dict) and p.get('state') != 'CLOSED']


def ticket_steps(node, record):
    """plan → PR → CI → review → merged. With several PRs, PR, CI and merged count over them."""
    prs = _live_prs(node)
    total = len(prs)
    several = total > 1
    merged = sum(1 for p in prs if p.get('state') == 'MERGED')
    green = sum(1 for p in prs if p.get('state') == 'MERGED' or p.get('checks') == 'SUCCESS')
    steps = [_step('plan', _plan_state(node, record, total)),
             _step('pr', 'done' if total else 'todo', total if several else None, total if several else None),
             _step('ci', _ci_state(prs, green, total), green if several else None, total if several else None),
             _step('review', _review_state(prs)),
             _step('merged', 'done' if total and merged == total else 'todo', merged if several else None,
                   total if several else None)]
    found = {'steps': _states(steps)}
    if several:
        found['prs_total'] = total
    return found


def _plan_state(node, record, prs):
    """`you` while a plan waits for approval; done once a plan was approved, a todo exists or a PR is open."""
    if any(p.get('type') == 'plan' for p in node.get('prompts') or []):
        return 'you'
    todo = node.get('todo') or {}
    todos = any(((a.get('signals') or {}).get('todos') or {}).get('total') for a in node.get('agents') or [])
    planned = (record.get('marks') or {}).get('plan') or todo.get('total') or todos or prs
    return 'done' if planned else 'todo'


def _ci_state(prs, green, total):
    if any(p.get('state') == 'OPEN' and p.get('checks') == 'FAILURE' for p in prs):
        return 'you'
    return 'done' if total and green == total else 'todo'


def _review_state(prs):
    """`you` while a PR is ready for the user; done when every PR is approved or merged."""
    if any(p.get('state') == 'OPEN' and p.get('lifecycle') in READY and not p.get('draft')
           and p.get('checks') not in ('FAILURE', 'PENDING') for p in prs):
        return 'you'
    reviewed = [p for p in prs if p.get('state') == 'MERGED' or p.get('review') == 'APPROVED']
    return 'done' if prs and len(reviewed) == len(prs) else 'todo'


def spike_steps(marks):
    """questions → artifact → comments → specs → report, from the milestones the hub recorded."""
    comments = 'you' if _comments_pending(marks) else ('done' if marks.get('issue') and marks.get('artifact') else 'todo')
    steps = [_step('questions', 'done' if marks.get('question') else 'todo'),
             _step('artifact', 'done' if marks.get('artifact') else 'todo'),
             _step('comments', comments),
             _step('specs', 'done' if marks.get('issue') else 'todo'),
             _step('report', 'done' if marks.get('report') else 'todo')]
    return _states(steps)


def pm_steps(node, descendants):
    """children → PRs merged (over every descendant) → epic closed."""
    prs = [p for d in descendants for p in _live_prs(d)]
    merged = sum(1 for p in prs if p.get('state') == 'MERGED')
    workers = len(_workers(node))
    closed = str((node.get('work_item') or {}).get('state') or '').upper() == 'CLOSED'
    steps = [_step('children', 'done' if workers else 'todo', workers, workers),
             _step('merged', 'done' if prs and merged == len(prs) else 'todo', merged, len(prs)),
             _step('epic', 'done' if closed else 'todo')]
    return _states(steps)


# --- roll-ups -------------------------------------------------------------------------------------------

def descendants(name, nodes):
    """Every node below NAME, each once, however the parent links loop."""
    found, queue = {}, list(nodes[name].get('children') or [])
    while queue:
        child = queue.pop()
        if child in found or child == name or child not in nodes:
            continue
        found[child] = nodes[child]
        queue.extend(nodes[child].get('children') or [])
    return list(found.values())


def rollup(below):
    """{needs, check, unreaped} over a PM's descendants, from their attention blocks."""
    levels = [(d.get('attention') or {}) for d in below]
    return {'needs': sum(1 for a in levels if a.get('level') == 'needs'),
            'check': sum(1 for a in levels if a.get('level') == 'check'),
            'unreaped': sum(1 for a in levels if a.get('reason') == 'unreaped')}


# --- the user's actions ---------------------------------------------------------------------------------

ACTIONS = ('dismiss', 'snooze', 'seen', 'unseen', 'workflow')


def hideable_keys(node, ctx):
    """The keys Dismiss, Snooze and Seen bind to: the active causes that raise attention."""
    active = causes(node, ctx)
    return sorted(c['key'] for c in active if level_of(c['reason'], ctx.levels) in HIDEABLE)


def apply(record, action, keys, now, until=None, next_event=False, flow=None):
    """RECORD after ACTION on the active cause KEYS; ValueError for a bad action."""
    record = dict(record)
    if action == 'dismiss':
        record['dismissed'] = sorted(set(record.get('dismissed') or ()) | set(keys))
    elif action == 'snooze':
        if not next_event and until is None:
            raise ValueError('snooze needs a time or next_event')
        snooze = {'at': now, 'keys': sorted(keys)}
        snooze.update({'next_event': True} if next_event else {'until': until})
        record['snooze'] = snooze
    elif action == 'seen':
        record['seen'] = {'at': now, 'keys': sorted(keys)}
    elif action == 'unseen':
        record['seen'] = None
    elif action == 'workflow':
        if flow not in WORKFLOWS and flow is not None:
            raise ValueError('workflow is one of %s' % ', '.join(WORKFLOWS))
        record['workflow'] = flow
    else:
        raise ValueError('action is one of %s' % ', '.join(ACTIONS))
    return record


def pruned(record, active, node, now):
    """RECORD without dismissed or seen keys whose cause resolved, and without a snooze that ran out:
    a cause that comes back later raises attention again. None when nothing changes."""
    dismissed = [k for k in record.get('dismissed') or () if k in active]
    seen = record.get('seen') or None
    if seen and not set(seen.get('keys') or ()) & active:
        seen = None
    snooze = record.get('snooze') or None
    if snooze and not (snooze_active(snooze, node, now) and set(snooze.get('keys') or ()) & active):
        snooze = None
    changed = (dismissed != list(record.get('dismissed') or ()), seen != (record.get('seen') or None),
               snooze != (record.get('snooze') or None))
    if not any(changed):
        return None
    return {**record, 'dismissed': dismissed, 'seen': seen, 'snooze': snooze}
