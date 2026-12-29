"""Is this machine's dotfiles checkout up to date, and bring it up to date on request.

The checkout, its installer and the installer's arguments are the `dotfiles.*` settings. Once an hour the
gateway fetches, which changes no file of the user's. A sync, only ever started by the user, fast-forwards and
runs the installer again. It never stashes, resets, commits or pushes: a pull that would touch a local edit
stops and changes nothing. The outcome is kept in <state>/dotfiles.json, so a reload or a restart still
explains it.
"""
import asyncio
import contextlib
import json
import os
import shlex
import signal
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

from devbox import redact
from devbox.install import home_setup
from devbox.store import devbox_store as store, settings_registry

CYCLE_TICKS = 60  # Runtime.poll ticks between looks at whether a check is due
CHECK_EVERY = 3600
READ_TIMEOUT = 5
FETCH_TIMEOUT = 60
MERGE_TIMEOUT = 30
PULL_GRACE = 8  # how long a gateway stop waits for a pull, so git isn't killed while it writes files
INSTALL_TIMEOUT = 600
OUTPUT_LIMIT = 20000  # characters of installer output kept, from the end
FILES_LIMIT = 50

# Variables that would point git at another repository than the checkout.
GIT_REDIRECTS = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE', 'GIT_NAMESPACE')
# The user's stored login works, but nothing may ask for one: no terminal or dialog can answer here.
NO_PROMPTS = {'GIT_TERMINAL_PROMPT': '0', 'GIT_ASKPASS': '', 'SSH_ASKPASS_REQUIRE': 'never',
              'GCM_INTERACTIVE': 'never', 'LC_ALL': 'C'}


class Refused(RuntimeError):
    """A sync that can't start now: one is running, or the settings changed under the page."""


class Failed(RuntimeError):
    """A step that stopped the job. FILES are the local files that were in the way."""

    def __init__(self, message, files=()):
        super().__init__(message)
        self.files = list(files)


class Config(NamedTuple):
    path: str  # as the user wrote it
    installer: str
    args: list

    @property
    def checkout(self):
        return Path(self.path).expanduser()


class Done(NamedTuple):
    code: object  # the exit code, or None after a timeout
    out: bytes
    err: bytes


class Tree(NamedTuple):
    """What `git status` says about the checkout."""
    head: object
    branch: object
    upstream: object
    ahead: object
    behind: object
    tracked: list    # tracked files with uncommitted changes
    untracked: list  # untracked files and folders


def configured():
    """The dotfiles settings, or None while no checkout is set."""
    path = settings_registry.get('dotfiles.path')
    if not path:
        return None
    return Config(path, settings_registry.get('dotfiles.installer'),
                  shlex.split(settings_registry.get('dotfiles.installer_args')))


# --- running programs -----------------------------------------------------------------------------------------

def _child_env(extra=()):
    env = {k: v for k, v in os.environ.items()
           if k not in GIT_REDIRECTS and not k.startswith('DEVBOX_TELEMETRY')}
    env.update(extra)
    return env


def _end_group(proc):
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)


async def _tail(stream, kept, limit):
    """Read STREAM to its end into the bytearray KEPT, holding only the last LIMIT bytes."""
    while chunk := await stream.read(65536):
        kept += chunk
        if limit:
            del kept[:-limit]


async def _exit_code(proc):
    """PROC's exit code as soon as it ends. proc.wait() would also wait for a daemon that holds its output open."""
    while proc.returncode is None:
        await asyncio.sleep(0.02)
    return proc.returncode


async def run(argv, cwd, timeout, env, limit=None, merge_output=False):
    """Run ARGV in a process group of its own. A timeout or a cancel ends the whole group."""
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=cwd, env=env, start_new_session=True, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT if merge_output else asyncio.subprocess.PIPE)
    out, err = bytearray(), bytearray()
    readers = [asyncio.create_task(_tail(proc.stdout, out, limit))]
    if proc.stderr:
        readers.append(asyncio.create_task(_tail(proc.stderr, err, limit)))
    code = None
    try:
        code = await asyncio.wait_for(_exit_code(proc), timeout)
    except asyncio.TimeoutError:
        pass
    finally:
        if code is None:
            _end_group(proc)
        await _finish_reading(readers, code)
    return Done(code, bytes(out), bytes(err))


async def _finish_reading(readers, code):
    """Take what is left in the pipes. A daemon the program started may hold them open, so don't wait for the end."""
    await asyncio.wait(readers, timeout=2 if code is not None else 0.5)
    for reader in readers:
        reader.cancel()
    await asyncio.gather(*readers, return_exceptions=True)


def _clean(raw):
    return redact.redact(raw.decode(errors='replace')).strip()


async def _git(checkout, timeout, *args):
    """The output of one git command, or Failed with what git said."""
    try:
        done = await run(['git', '-C', str(checkout), *args], None, timeout, _child_env(NO_PROMPTS))
    except OSError as exc:
        raise Failed('could not run git: %s' % (exc.strerror or exc)) from None
    name = next(arg for arg in args if arg in ('status', 'fetch', 'rev-parse', 'diff', 'merge', 'rev-list'))
    if done.code is None:
        raise Failed('git %s took longer than %d seconds' % (name, timeout))
    if done.code:
        raise Failed(_clean(done.err) or 'git %s failed (exit %d)' % (name, done.code))
    return done.out.decode(errors='surrogateescape')


# --- reading the checkout -------------------------------------------------------------------------------------

async def read_tree(checkout):
    """The checkout's state from local data only: nothing is fetched or written, no repository hook runs."""
    if not checkout.is_dir():
        raise Failed('%s is not a directory' % checkout)
    return parse_status(await _git(
        checkout, READ_TIMEOUT, '--no-optional-locks', '-c', 'core.fsmonitor=false', 'status', '--porcelain=v2',
        '--branch', '-z', '--untracked-files=normal', '--ignore-submodules=dirty'))


def parse_status(out):
    head = branch = upstream = ahead = behind = None
    tracked, untracked = [], []
    records = iter(out.split('\0'))
    for record in records:
        if record.startswith('# branch.'):
            field, _, value = record[len('# branch.'):].partition(' ')
            if field == 'oid':
                head = None if value == '(initial)' else value
            elif field == 'head':
                branch = None if value == '(detached)' else value
            elif field == 'upstream':
                upstream = value
            elif field == 'ab':
                ahead, behind = (abs(int(n)) for n in value.split(' '))
        elif record.startswith('1 '):
            tracked.append(record.split(' ', 8)[8])
        elif record.startswith('2 '):
            tracked += [record.split(' ', 9)[9], next(records)]  # a rename: the new path, then the old one
        elif record.startswith('u '):
            tracked.append(record.split(' ', 10)[10])
        elif record.startswith('? '):
            untracked.append(record[2:])
    return Tree(head, branch, upstream, ahead, behind, tracked, untracked)


def _plural(count, noun):
    return '%d %s%s' % (count, noun, '' if count == 1 else 's')


def _position(tree):
    """(state, sentence) for where the branch is compared with the last fetched upstream."""
    if tree.ahead and tree.behind:
        return 'diverged', '%s and %s have both changed: %s here, %s there.' % (
            tree.branch, tree.upstream, _plural(tree.ahead, 'commit'), _plural(tree.behind, 'commit'))
    if tree.behind:
        return 'behind', '%s behind %s.' % (_plural(tree.behind, 'commit'), tree.upstream)
    if tree.ahead:
        return 'ahead', '%s ahead of %s.' % (_plural(tree.ahead, 'commit'), tree.upstream)
    return 'up_to_date', 'Up to date with %s.' % tree.upstream


def _no_upstream(tree):
    if tree.branch is None:
        return 'No branch is checked out, so there is nothing to compare with.'
    if tree.upstream:
        return 'The upstream %s of %s does not exist.' % (tree.upstream, tree.branch)
    return 'The branch %s has no upstream to compare with.' % tree.branch


def describe(tree, saved):
    """(state, text) of a readable checkout, given what the last check left in SAVED."""
    edits = [*tree.tracked, *tree.untracked]
    edited = ' %s uncommitted changes.' % (_plural(len(edits), 'file') + (' has' if len(edits) == 1 else ' have')) \
        if edits else ''
    if tree.ahead is None:
        return 'no_upstream', _no_upstream(tree) + edited
    state, text = _position(tree)
    if saved.get('check_error'):
        known = ' At the last successful check: %s' % text if saved.get('fetched_at') else ''
        return 'error', 'Could not check: %s.%s%s' % (saved['check_error'].rstrip('.'), known, edited)
    if not saved.get('fetched_at'):
        state, text = 'unchecked', 'Not checked yet.'
    return ('dirty' if edits else state), text + edited


# --- the saved outcome ----------------------------------------------------------------------------------------

def state_path():
    return Path(store.state_dir()) / 'dotfiles.json'


def load_state(path):
    """What is saved about the checkout at PATH; empty when the file is about another one."""
    try:
        saved = json.loads(state_path().read_text())
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) and saved.get('path') == path else {}


def save_state(path, **changes):
    """Merge CHANGES into the saved state of PATH, unless the user has pointed the setting elsewhere meanwhile."""
    if settings_registry.get('dotfiles.path') != path:
        return
    file = state_path()
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=file.parent, prefix='.dotfiles.')  # mode 0600
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump({**load_state(path), **changes, 'path': path}, out, indent=2)
        os.replace(temp, file)
    except BaseException:
        os.unlink(temp)
        raise


# --- the gateway's side ---------------------------------------------------------------------------------------

class Dotfiles:
    """The checks and the one sync of a gateway."""

    def __init__(self):
        self.running = None    # {'kind': 'sync' | 'install', 'step': ...} while a job runs
        self._git_lock = asyncio.Lock()  # a check's fetch and a job never overlap
        self._job = None
        self._checking = None

    async def summary(self):
        """GET /api/dotfiles. It reads the checkout but never fetches."""
        config = configured()
        if config is None:
            return {'state': 'off', 'text': 'No dotfiles checkout is set.', 'path': '', 'running': None}
        saved = load_state(config.path)
        shown = {'path': config.path, 'installer_path': config.installer, 'running': self.running,
                 'checked_at': saved.get('checked_at'), 'last': self._last(saved),
                 'needs_installer': bool(config.installer and saved.get('needs_installer'))}
        try:
            tree = await read_tree(config.checkout)
        except Failed as exc:
            return {**shown, 'state': 'error', 'text': 'Could not check: %s' % exc, 'files': [], 'file_count': 0}
        state, text = describe(tree, saved)
        files = [*tree.tracked, *tree.untracked]
        return {**shown, 'state': state, 'text': text, 'branch': tree.branch, 'upstream': tree.upstream,
                'ahead': tree.ahead, 'behind': tree.behind, 'files': _shown(files), 'file_count': len(files)}

    def _last(self, saved):
        """The last job's outcome. One still marked running with no job here was cut off by a restart."""
        last = saved.get('last')
        if last and last['outcome'] == 'running' and not self.running:
            return {**last, 'outcome': 'interrupted',
                    'message': 'devbox stopped during this step: %s. Sync again to finish.' % last['step']}
        return last

    async def check(self):
        """Fetch now. Callers that arrive during a fetch share it; during a job there is nothing to add."""
        if self.running or configured() is None:
            return
        if self._checking is None or self._checking.done():
            self._checking = asyncio.create_task(self._check(configured()))
        await asyncio.shield(self._checking)

    async def _check(self, config):
        async with self._git_lock:
            with contextlib.suppress(Failed):  # saved, so the page explains it
                await self._fetch(config)

    def check_due(self):
        """True when no check or job runs and the last check is CHECK_EVERY old."""
        config = configured()
        if config is None or self.running or (self._checking and not self._checking.done()):
            return False
        return time.time() - (load_state(config.path).get('checked_at') or 0) >= CHECK_EVERY

    async def _fetch(self, config):
        """The tree after a fetch; the time and any error are saved either way."""
        try:
            tree = await read_tree(config.checkout)
            if tree.upstream:
                await _git(config.checkout, FETCH_TIMEOUT, 'fetch', '--quiet', '--no-recurse-submodules')
                tree = await read_tree(config.checkout)
        except Failed as exc:
            save_state(config.path, checked_at=time.time(), check_error=str(exc))
            raise
        save_state(config.path, checked_at=time.time(), fetched_at=time.time(), check_error=None)
        return tree

    def start(self, kind, path):
        """Start a 'sync' or an 'install' of the checkout the user saw as PATH."""
        config = configured()
        if config is None:
            raise ValueError('No dotfiles checkout is set')
        if path != config.path:
            raise Refused('The checkout path changed to %s; look again before you start' % config.path)
        if self.running:
            raise Refused('A dotfiles %s is already running' % self.running['kind'])
        self.running = {'kind': kind, 'step': 'starting'}  # no await since the check, so only one can start
        self._job = asyncio.create_task(self._run_job(kind, config))

    async def _run_job(self, kind, config):
        record = {'kind': kind, 'at': time.time(), 'outcome': 'running', 'step': 'starting', 'message': '',
                  'pulled': 0, 'changed': [], 'files': [], 'installer': None}
        try:
            async with self._git_lock:
                await (self._sync if kind == 'sync' else self._install)(config, record)
            record['outcome'] = 'ok'
        except Failed as exc:
            record.update(outcome='failed', message=str(exc), files=_shown(exc.files))
        except Exception as exc:  # an unexpected failure must still end the job with an outcome
            record.update(outcome='failed', message=redact.redact(str(exc)) or type(exc).__name__)
        finally:
            self.running = None
        try:
            save_state(config.path, last=record)
        except OSError as exc:
            print('dotfiles: the outcome was not saved: %s' % exc, flush=True)
        print('dotfiles: %s %s' % (kind, record['outcome']), flush=True)

    def _step(self, config, record, step):
        record['step'] = self.running['step'] = step
        save_state(config.path, last=record)

    async def _sync(self, config, record):
        self._step(config, record, 'fetching')
        tree = await self._fetch(config)
        if tree.ahead is None:
            raise Failed(_no_upstream(tree))
        if tree.behind:
            await self._pull(config, record, tree)
        if config.installer and (tree.behind or load_state(config.path).get('needs_installer')):
            await self._install(config, record)
        elif not tree.behind:
            record['message'] = 'Nothing to pull.'

    async def _pull(self, config, record, tree):
        self._step(config, record, 'pulling')
        if tree.ahead:
            raise Failed(_position(tree)[1] + ' It cannot fast-forward, so nothing was changed.')
        target = (await _git(config.checkout, READ_TIMEOUT, 'rev-parse', '--verify', '@{upstream}^{commit}')).strip()
        record['changed'] = await self._incoming(config, tree, target)
        # Noted before the pull: if devbox stops right after it, the next sync still runs the installer.
        pending = load_state(config.path).get('needs_installer', False)
        save_state(config.path, needs_installer=bool(config.installer))
        try:
            await _merge(config.checkout, target)
        except Failed as exc:
            after = await read_tree(config.checkout)
            if after.head == tree.head:
                record['changed'] = []
                save_state(config.path, needs_installer=pending)
            raise Failed('%s %s' % (exc, _after_failed_merge(tree, after))) from None
        record['pulled'] = tree.behind
        record['message'] = 'Pulled %s.' % _plural(tree.behind, 'commit')

    async def _incoming(self, config, tree, target):
        """The files TARGET changes, after making sure none of them holds local work."""
        root = Path((await _git(config.checkout, READ_TIMEOUT, 'rev-parse', '--show-toplevel')).rstrip('\n'))
        diff = ('diff', '--name-only', '--no-renames', '-z')
        changed = _names(await _git(config.checkout, READ_TIMEOUT, *diff, tree.head, target))
        added = _names(await _git(config.checkout, READ_TIMEOUT, *diff, '--diff-filter=A', tree.head, target))
        # An added path that already exists is an untracked or ignored file, which `git status` may not name.
        blocked = sorted({*changed} & {*tree.tracked} | {name for name in added if os.path.lexists(root / name)})
        if blocked:
            raise Failed('The pull would change %s with local edits, so nothing was changed.'
                         % _plural(len(blocked), 'file'), blocked)
        return _shown(changed)

    async def _install(self, config, record):
        if not config.installer:
            raise Failed('No installer is set')
        self._step(config, record, 'running the installer')
        save_state(config.path, needs_installer=True)
        pulled = record['message'] + ' ' if record['message'] else ''
        record['installer'] = result = await _run_installer(config)
        if result['status'] != 'ok':
            raise Failed(pulled + result['error'])
        save_state(config.path, needs_installer=False)
        record['message'] = pulled + 'The installer finished.'

    async def close(self):
        """Stop a running check and job; cancelling one ends its programs too."""
        if self.running and self.running['step'] == 'pulling':
            await asyncio.wait([self._job], timeout=PULL_GRACE)
        tasks = [task for task in (self._checking, self._job) if task and not task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _names(out):
    return [name for name in out.split('\0') if name]


def _shown(files):
    """FILES for the page: capped, and with bytes that are not UTF-8 replaced so JSON can carry them."""
    return [name.encode(errors='surrogateescape').decode(errors='replace') for name in files[:FILES_LIMIT]]


async def _merge(checkout, target):
    """Fast-forward to TARGET. Without --no-overwrite-ignore git silently replaces ignored files, and an
    autostash would move the user's edits."""
    await _git(checkout, MERGE_TIMEOUT, '-c', 'merge.autoStash=false', 'merge', '--quiet', '--ff-only',
               '--no-overwrite-ignore', target)


def _after_failed_merge(before, after):
    """What a failed merge left behind. One that ran out of time may have written some files already."""
    if after.head != before.head:
        return '(The checkout did move to the new commit.)'
    if (after.tracked, after.untracked) != (before.tracked, before.untracked):
        return '(Files changed during the pull; look at the checkout with git status.)'
    return '(Nothing was changed.)'


async def _run_installer(config):
    """{status, exit_code, output, error} of one run of the checkout's installer."""
    failed = {'status': 'failed', 'exit_code': None, 'output': ''}
    try:
        checkout, script = home_setup.resolve_installer(config.checkout, config.installer)
        await asyncio.to_thread(home_setup.backup_shell_files, Path.home())
        # Twice the limit, so that a secret cut in half by the byte limit is not in what is kept.
        done = await run([str(script), *config.args], str(checkout), INSTALL_TIMEOUT, _child_env(),
                         limit=OUTPUT_LIMIT * 2, merge_output=True)
    except (OSError, ValueError) as exc:
        return {**failed, 'error': 'The installer did not start: %s' % redact.redact(str(exc))}
    result = {'exit_code': done.code, 'output': _clean(done.out)[-OUTPUT_LIMIT:]}
    if done.code is None:
        return {**result, 'status': 'timeout',
                'error': 'The installer was stopped after %d minutes.' % (INSTALL_TIMEOUT // 60)}
    if done.code:
        return {**result, 'status': 'failed', 'error': 'The installer failed (exit %d).' % done.code}
    return {**result, 'status': 'ok', 'error': ''}
