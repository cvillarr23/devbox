"""The git state of one checkout for the Git widget: read-only commands under one deadline.

Runs in the gateway for a local session and in the remote helper for a remote one."""
import os
import re
import signal
import subprocess
import time
from urllib.parse import quote, urlsplit

from devbox.agents import session_details

BUDGET = 5  # seconds for all the commands of one read together
MAX_WORKTREES = 50

# Never write (the index refresh of `status` included), and turn off core.fsmonitor, a command the
# repository's config names that `status` would execute. Its clean filters still run, as for any
# `git status`.
_GIT = ('git', '--no-optional-locks', '-c', 'core.fsmonitor=false')
_INHERITED = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE', 'GIT_NAMESPACE')


class GitError(RuntimeError):
    """Git could not be run, failed or took too long."""


def read(cwd):
    """{'state': 'ok', ...} for the checkout containing CWD, or {'state': 'none', 'cwd': cwd}."""
    deadline = time.monotonic() + BUDGET
    root = _root(cwd, deadline)
    if root is None:
        return {'state': 'none', 'cwd': cwd}
    status = _parse_status(_checked(cwd, deadline, 'status', '--porcelain=v2', '--branch', '-z',
                                    '--untracked-files=normal', '--ignore-submodules=dirty'))
    worktrees, more = _worktrees(_checked(cwd, deadline, 'worktree', 'list', '--porcelain'), root)
    return {'state': 'ok', 'cwd': cwd, 'root': root, **status, 'stashes': _stashes(cwd, deadline),
            'worktrees': worktrees, 'more_worktrees': more, **_links(cwd, deadline, status['branch'])}


def read_session(status, cwd):
    """read() for a session: where its active agent is, else its CWD."""
    return read(session_details.active_cwd(status, cwd))


def _git(cwd, deadline, *args):
    env = {k: v for k, v in os.environ.items() if k not in _INHERITED}
    env.update(GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0', LC_ALL='C')
    try:
        return _run([*_GIT, '-C', cwd, *args], env, max(deadline - time.monotonic(), 0.01))
    except subprocess.TimeoutExpired:
        raise GitError('git timed out') from None
    except OSError as exc:
        raise GitError('could not run git: %s' % (exc.strerror or exc)) from None


def _run(argv, env, timeout):
    """subprocess.run, but a timeout ends the whole process group: git's own children (a filter, say)
    would otherwise keep running, and keep its pipes open so that the read never returns."""
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env, start_new_session=True) as process:
        try:
            out, err = process.communicate(timeout=timeout)
        except BaseException:
            _end_group(process)
            raise
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


def _end_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()


def _checked(cwd, deadline, *args):
    done = _git(cwd, deadline, *args)
    if done.returncode:
        lines = done.stderr.decode(errors='replace').strip().splitlines()
        raise GitError('git %s failed: %s' % (args[0], lines[-1] if lines else done.returncode))
    return done.stdout.decode(errors='replace')


def _root(cwd, deadline):
    """The top of the work tree containing CWD, or None outside one (a bare repository or .git included)."""
    if not cwd or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        return None
    done = _git(cwd, deadline, 'rev-parse', '--show-toplevel')
    if done.returncode:
        error = done.stderr.decode(errors='replace')
        if 'not a git repository' in error or 'must be run in a work tree' in error:
            return None
        raise GitError(error.strip().splitlines()[-1] if error.strip() else 'git rev-parse failed')
    return done.stdout.decode(errors='replace').rstrip('\n')


def _parse_status(out):
    """The fields of `git status --porcelain=v2 --branch -z`."""
    head, branch, upstream, ahead, behind = None, None, None, None, None
    changed = conflicts = untracked = 0
    records = iter(out.split('\0'))
    for record in records:
        if record.startswith('# branch.oid '):
            oid = record.split(' ', 2)[2]
            head = None if oid == '(initial)' else oid
        elif record.startswith('# branch.head '):
            name = record.split(' ', 2)[2]
            branch = None if name == '(detached)' else name
        elif record.startswith('# branch.upstream '):
            upstream = record.split(' ', 2)[2]
        elif record.startswith('# branch.ab '):
            ahead, behind = (abs(int(n)) for n in record.split(' ')[2:4])
        elif record.startswith(('1 ', '2 ')):
            changed += 1
            if record.startswith('2 '):
                next(records, None)  # a rename's original path is a record of its own
        elif record.startswith('u '):
            conflicts += 1
            changed += 1
        elif record.startswith('? '):
            untracked += 1
    return {'head': head, 'branch': branch, 'detached': branch is None, 'upstream': upstream, 'ahead': ahead,
            'behind': behind, 'changed': changed, 'conflicts': conflicts, 'untracked': untracked}


def _stashes(cwd, deadline):
    done = _git(cwd, deadline, 'rev-list', '--walk-reflogs', '--count', 'refs/stash')
    return 0 if done.returncode else int(done.stdout)  # no refs/stash: nothing was ever stashed


def _worktree(block, root):
    fields = dict(line.partition(' ')[::2] for line in block.splitlines())
    path = fields.get('worktree', '')
    branch = fields.get('branch', '')
    return {'path': path, 'branch': branch.removeprefix('refs/heads/') or None, 'head': fields.get('HEAD'),
            'current': os.path.realpath(path) == os.path.realpath(root),
            **{flag: flag in fields for flag in ('bare', 'detached', 'locked', 'prunable')}}


def _worktrees(out, root):
    """(worktrees, how many more): at most MAX_WORKTREES, the current one always among them."""
    found = [_worktree(block, root) for block in out.split('\n\n') if block.strip()]
    kept = found[:MAX_WORKTREES]
    current = next((w for w in found[MAX_WORKTREES:] if w['current']), None)
    if current:
        kept[-1] = current
    return kept, len(found) - len(kept)


def _github_repo(remote):
    """"owner/name" when REMOTE is a github.com URL (https, ssh or scp form), else None."""
    scp = re.fullmatch(r'(?:[^@/:]+@)?([^/:]+):(?!//)(.+)', remote)
    if scp:
        host, path = scp.groups()
    else:
        try:
            url = urlsplit(remote)
            host, path = url.hostname or '', url.path
        except ValueError:
            return None
        if url.scheme not in ('https', 'http', 'ssh', 'git'):
            return None
    found = re.fullmatch(r'/?([\w.-]+)/([\w.-]+?)(?:\.git)?/?', path, re.ASCII)
    return '%s/%s' % found.groups() if host.lower() == 'github.com' and found else None


def _links(cwd, deadline, branch):
    """The GitHub links of origin. The remote URL itself is never returned: it can hold a token."""
    done = _git(cwd, deadline, 'remote', 'get-url', 'origin')
    repo = None if done.returncode else _github_repo(done.stdout.decode(errors='replace').strip())
    repo_url = 'https://github.com/' + repo if repo else None
    pushed = repo_url and branch and _on_origin(cwd, deadline, branch)
    return {'repo_url': repo_url, 'branch_url': '%s/tree/%s' % (repo_url, quote(branch)) if pushed else None}


def _on_origin(cwd, deadline, branch):
    """Whether origin has a branch of this name, as of the last fetch or push. Not the upstream: a new
    worktree's branch tracks origin/main until it is pushed."""
    return not _git(cwd, deadline, 'show-ref', '--verify', '--quiet', 'refs/remotes/origin/' + branch).returncode
