"""`devbox watch`: start, list or cancel a session's watches, and end its watches of descendants.

A watch is a wait in ci_waits with a kind and an `until`. The PR watcher ends the PR and run watches with one
message, as it ends `devbox wait-ci`'s waits. `cycle` ends the child watches the same way, from the status hub's
nodes and the messages the child sends (`note_message`). Gateway only.
"""
import time

from devbox.ci import ci_waits
from devbox.ci import github_health
from devbox.ci import pr_watcher
from devbox.store import devbox_store as store

ACTIONS = ('add', 'list', 'cancel')
SETTLE = 60  # seconds a child stays done or idle with nothing pending before it counts as finished
CYCLE_TICKS = 2
BUDGET = 30  # seconds for one pass; delivery to a remote watcher is the only await
MESSAGE_UNTILS = {'done': 'finished', 'question': 'asks', 'blocker': 'asks'}
_done_since = {}  # watch id -> when its child was first read done or idle with nothing pending


async def command(rt, name, args):
    """The `watch` operation for session NAME: {watch}, {watches} or {cancelled}."""
    action = args.get('action') or 'add'
    if action not in ACTIONS:
        raise ValueError('action must be add, list or cancel')
    if action == 'list':
        return {'watches': ci_waits.listing(name, everything=True)}
    if action == 'cancel':
        return {'cancelled': ci_waits.cancel_ids(name, args.get('ids') or None)}
    what = args.get('what')
    if what not in ci_waits.UNTILS:
        raise ValueError('watch child, pr or run')
    until = args.get('until')
    if until not in ci_waits.UNTILS[what]:
        raise ValueError('watch %s takes --until %s' % (what, '|'.join(ci_waits.UNTILS[what])))
    if what == 'child':
        child = _child(rt, name, args.get('target'))
        return {'watch': ci_waits.add(name, child, args.get('timeout'), args.get('pane'), store.ensure_uid(name, create=True),
                                      watch='child', until=until, child_uid=store.ensure_uid(child, create=True))}
    _refuse_while_blind()
    uid = store.ensure_uid(name, create=True)
    if what == 'pr':
        return {'watch': ci_waits.add(name, _pr_ref(name, uid, args.get('target')), args.get('timeout'),
                                      args.get('pane'), uid, watch='pr', until=until)}
    repo, workflow, branch = await _run_target(args)
    return {'watch': ci_waits.add(name, repo, args.get('timeout'), args.get('pane'), uid, watch='run', until=until,
                                  workflow=workflow, branch=branch)}


def _refuse_while_blind():
    """A watch on GitHub could only time out while the gateway's gh cannot read it until someone acts."""
    blocked = github_health.blocked()
    if blocked:
        raise ValueError('devbox cannot read GitHub: ' + github_health.advice(blocked))


def _pr_ref(name, uid, text):
    """The PR TEXT names, by default NAME's own; a commit is refused, since its CI is what wait-ci waits for."""
    known = pr_watcher.pr_for(name, uid) or next(reversed(store.read_meta(name).get('prs') or []), None)
    ref = ci_waits.parse_ref(text, known) if text else known
    if not ref:
        raise ValueError('this session has no known PR; give one as owner/repo#N or a PR URL')
    if ci_waits.is_commit(ref):
        raise ValueError('watch pr takes a PR; for a commit use devbox wait-ci %s, or watch run for a workflow' % ref)
    return ref


async def _run_target(args):
    """(repo, workflow, branch) of a run watch, once gh has listed the workflow's runs: an unknown repository or
    workflow is refused now, with gh's reason, instead of timing out."""
    repo, workflow, branch = (args.get('target') or '').strip(), (args.get('workflow') or '').strip(), args.get('ref') or ''
    if not ci_waits.REPO_RE.match(repo):
        raise ValueError('watch run takes the repository as owner/repo')
    if not workflow:
        raise ValueError('watch run needs --workflow: its name, file name or id')
    runs, failure = await pr_watcher.fetch_runs(repo, workflow, branch)
    if runs is None:
        raise ValueError('cannot list the %s runs of %s: %s' % (workflow, repo, failure['reason']))
    return repo, workflow, branch


def _child(rt, name, child):
    """CHILD when it is one of NAME's live descendants, at any depth: a PM watches its own subtree only."""
    if not child or child == name:
        raise ValueError('watch child takes the name of one of your child sessions')
    if child not in rt._descendants(name) or child not in rt.sessions:
        raise ValueError('%s is not a live descendant of %s' % (child, name))
    return child


def note_message(rt, sender, recipient, kind, body, now=None):
    """SENDER sent RECIPIENT a KIND message: when RECIPIENT is one of its ancestors, a done ends the watches of
    SENDER until finished and a question or blocker those until asks. The text is stored on each watch, so it is
    sent on the next cycle even across a restart."""
    until = MESSAGE_UNTILS.get(kind)
    if not until or recipient not in store.ancestors(sender):
        return
    now = now or time.time()
    uid = pr_watcher.live_uid(rt, sender)
    for session, wait in ci_waits.all_waits():
        if _heard(wait, sender, until, uid, now):
            ci_waits.record_outcome(session, wait, _message_text(sender, kind, body))


def _heard(wait, sender, until, uid, now):
    return (ci_waits.kind(wait) == 'child' and wait['ref'] == sender and ci_waits.until(wait) == until
            and not wait.get('outcome') and bool(uid) and wait.get('child_uid') == uid and wait['since'] <= now)


def _message_text(sender, kind, body):
    line = next((l.strip() for l in (body or '').splitlines() if l.strip()), '')[:300]
    said = {'done': 'reported done', 'question': 'asked a question', 'blocker': 'is blocked'}[kind]
    return '%s %s: %s' % (sender, said, line) if line else '%s %s' % (sender, said)


async def cycle(rt, now=None):
    """End the child watches whose child finished, asks, ended or ran out of time, each with one urgent
    `update` message to the watching pane. Skipped while the hub's view is stale."""
    if not rt.hub.fresh:
        return
    now = now or time.time()
    ci_waits.drop_stale(pr_watcher.live_uids(rt))
    waits = ci_waits.all_waits()
    busy = {s for s, w in waits}  # sessions with a wait-ci or watch pending are not finished
    children = [(s, w) for s, w in waits if ci_waits.kind(w) == 'child']
    for gone in set(_done_since) - {w['id'] for _, w in children}:
        del _done_since[gone]
    for session, wait in children:
        await _settle(rt, session, wait, now, busy)


async def _settle(rt, session, wait, now, busy):
    """Send WAIT's message once its outcome is in, then drop it; a failed delivery is retried on later cycles
    until DELIVERY_GRACE past its deadline. The first decided text is kept, so a retry sends that."""
    text = wait.get('outcome') or _outcome(rt, wait, now, busy)
    if not text or not ci_waits.owned_by(session, wait, pr_watcher.live_uid(rt, session)):
        return
    if not wait.get('outcome'):
        wait = ci_waits.record_outcome(session, wait, text)
    if await pr_watcher.deliver(rt, session, text, wait.get('pane'), kind='update', refs=ci_waits.message_refs(wait)) or \
            now >= wait['deadline'] + pr_watcher.DELIVERY_GRACE:
        ci_waits.finish(session, wait)


def _outcome(rt, wait, now, busy):
    """The message that ends a child watch now, or None while it waits on."""
    child, until = wait['ref'], ci_waits.until(wait)
    if _ended(rt, wait):  # a child that ended has finished too
        return '%s ended before it asked anything' % child if until == 'asks' else '%s ended' % child
    node = rt.hub.nodes.get(child) or {}
    if until == 'asks' and node.get('prompts'):
        return _prompt_text(child, node['prompts'][0])
    if until == 'finished' and _turn_settled(wait, node, now, child in busy):
        return '%s ended its turn with nothing pending%s' % (child, _pr_note(node))
    if now >= wait['deadline']:
        hours = round((wait['deadline'] - wait['since']) / 3600, 1)
        return 'Stopped watching %s after %gh; it is %s' % (child, hours, node.get('state') or 'unavailable')
    return None


def _ended(rt, wait):
    """True once the child was killed, or its name now belongs to another session. A remote child that is
    out of reach is not ended."""
    uid = pr_watcher.live_uid(rt, wait['ref'])
    return uid == '' or (uid is not None and uid != wait.get('child_uid'))


def _turn_settled(wait, node, now, busy):
    """True once the child has been done or idle for SETTLE seconds with no prompt and no wait-ci or watch of its
    own: a worker that ended its turn on a CI wait is not finished. Read from the session's state, so it does not
    depend on the child sending a done message; a done message is one more signal (note_message)."""
    if node.get('prompts') or busy or node.get('state') not in ('done', 'idle'):
        _done_since.pop(wait['id'], None)
        return False
    return now - _done_since.setdefault(wait['id'], now) >= SETTLE


def _prompt_text(child, prompt):
    what = prompt.get('summary') or prompt.get('tool') or ''
    return '%s has a %s prompt pending%s; `devbox prompts --child %s` shows it' % (
        child, prompt.get('type') or 'permission', ': ' + what if what else '', child)


def _pr_note(node):
    pr = node.get('pr') or {}
    return ' (%s %s)' % (pr['ref'], (pr.get('lifecycle') or '').replace('_', ' ')) if pr.get('ref') else ''

