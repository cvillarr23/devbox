"""`devbox watch`: start, list or cancel a session's watches. A watch is a wait in ci_waits with a kind and an
`until`; the PR watcher ends the PR and run watches with one message, as it ends `devbox wait-ci`'s waits.
Gateway only.
"""
from devbox.ci import ci_waits
from devbox.ci import github_health
from devbox.ci import pr_watcher
from devbox.store import devbox_store as store

ACTIONS = ('add', 'list', 'cancel')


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
        raise ValueError('watch pr or run')
    until = args.get('until')
    if until not in ci_waits.UNTILS[what]:
        raise ValueError('watch %s takes --until %s' % (what, '|'.join(ci_waits.UNTILS[what])))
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
