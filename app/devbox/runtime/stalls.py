"""Children that need their PM although they said nothing: stalled ones, and ones that gave up on red CI.

A child is stalled when it is working with no hook event for WORKING_AFTER seconds, or has sat at its prompt
for DRAFT_IDLE_AFTER seconds with an open draft PR and no `done`. It gave up on red CI when a PR's checks
failed and it has been at its prompt for GAVE_UP_AFTER seconds since, without a push (which would turn the
checks pending) or a message to its PM. The status hub logs both for the PM digest, which wakes the PM for
them. A child with an active wait or watch (`waiting`) is never stalled: it sits in a blocking call or at its
prompt on purpose. Pure: the hub passes each child's status, PRs, `waiting` and two lookups.
"""

WORKING_AFTER = 1200
DRAFT_IDLE_AFTER = 1800
GAVE_UP_AFTER = 600
RESTING = ('idle', 'done')  # at its prompt: done with its turn, or acknowledged


def _stamps(status, key):
    return [a.get(key) for a in status.get('agents') or [] if isinstance(a.get(key), (int, float))]


def last_hook(status):
    """When the child's agents last sent a hook event; None when unknown."""
    stamps = _stamps(status, 'updated_at') + _stamps(status, 'since')
    return max(stamps) if stamps else None


def _resting_since(status):
    """Since when the child has sat at its prompt; None while it is not."""
    if status.get('state') not in RESTING:
        return None
    stamps = _stamps(status, 'since')
    return max(stamps) if stamps else None


def _open(prs):
    return [p for p in prs if p.get('state') == 'OPEN']


def stalled(child, now):
    """(reason, since) when CHILD is stalled, else None. CHILD is {status, prs, waiting, reported(), messaged_since(t)}."""
    if child.get('waiting'):
        return None
    status = child['status']
    last = last_hook(status)
    if status.get('state') == 'working' and not status.get('stuck') and last is not None and now - last >= WORKING_AFTER:
        return 'working', last
    rest = _resting_since(status)
    if rest is not None and now - rest >= DRAFT_IDLE_AFTER and _draft_without_done(child):
        return 'draft_idle', rest
    return None


def _draft_without_done(child):
    return any(p.get('draft') for p in _open(child['prs'])) and not child['reported']()


def _really_red(pr):
    """Whether PR has a failed check. GitHub rolls a run whose only non-passing check was cancelled up as FAILURE, but the
    summary then lists no failed check, and nothing is broken."""
    return pr.get('checks') == 'FAILURE' and bool(pr.get('failed'))


def _gave_up(child, red_since, now):
    """Whether CHILD has sat at its prompt GAVE_UP_AFTER seconds since its checks went red at RED_SINCE and has not
    messaged its PM since."""
    rest = _resting_since(child['status'])
    return rest is not None and now - max(rest, red_since) >= GAVE_UP_AFTER and not child['messaged_since'](red_since)


class Tracker:
    def __init__(self):
        self._stalled = None  # name -> {reason, since}, as of the last update; None before the first
        self._red = {}        # (name, ref) -> when its failed checks were first seen
        self._reported = set()  # (name, ref, red since) already reported, or seen at the first update

    def update(self, children, now):
        """The changes since the last update, as [(event type, child, fields)]: `stalled` opened or cleared and
        `ci_gave_up`. CHILDREN is {name: child} for the children with a live PM. The first update only seeds."""
        first = self._stalled is None
        changes = self._stall_changes(children, now)
        self._track_red(children, now, seed=first)
        if first:
            return []
        return changes + [('ci_gave_up', name, {'ref': ref, 'since': since}) for name, ref, since in self._gave_up(children, now)]

    def _stall_changes(self, children, now):
        before = self._stalled or {}
        found = {}
        for name, child in children.items():
            hit = stalled(child, now)
            if hit:
                found[name] = before.get(name) if name in before else {'reason': hit[0], 'since': hit[1]}
        self._stalled = found
        changes = [('stalled', n, {'action': 'opened', **found[n]}) for n in found if n not in before]
        return changes + [('stalled', n, {'action': 'cleared', **before[n]}) for n in before if n not in found and n in children]

    def _track_red(self, children, now, seed):
        """Start a red spell for each newly failed PR and end the spells whose checks are no longer failing."""
        red = {(name, p.get('ref')) for name, child in children.items() for p in _open(child['prs']) if _really_red(p)}
        self._red = {key: self._red.get(key, now) for key in red}
        if seed:
            self._reported |= {(*key, since) for key, since in self._red.items()}
        live = {(*key, since) for key, since in self._red.items()}
        self._reported &= live

    def _gave_up(self, children, now):
        found = []
        for (name, ref), since in self._red.items():
            if (name, ref, since) not in self._reported and _gave_up(children[name], since, now):
                self._reported.add((name, ref, since))
                found.append((name, ref, since))
        return found
