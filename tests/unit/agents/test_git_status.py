import os
import subprocess
import time

import pytest

from devbox.agents import git_status
from devbox.runtime import git_info


def git(cwd, *args):
    return subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', '-C', str(cwd), *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name, text='x'):
    (repo / name).write_text(text)
    git(repo, 'add', name)
    git(repo, 'commit', '-qm', name)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv('GIT_CEILING_DIRECTORIES', str(tmp_path.parent))
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    return tmp_path.resolve()


@pytest.fixture
def repo(root):
    """A clone on `main`, tracking its origin."""
    origin = root / 'origin'
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(origin)], check=True)
    commit(origin, 'a')
    clone = root / 'clone'
    subprocess.run(['git', 'clone', '-q', str(origin), str(clone)], check=True)
    return clone


def test_clean_checkout(repo):
    seen = git_status.read(str(repo))
    assert seen['state'] == 'ok'
    assert (seen['root'], seen['branch'], seen['upstream'], seen['detached']) == (str(repo), 'main', 'origin/main', False)
    assert (seen['ahead'], seen['behind'], seen['changed'], seen['untracked'], seen['conflicts'], seen['stashes']) == (0, 0, 0, 0, 0, 0)
    assert seen['head'] == git(repo, 'rev-parse', 'HEAD')
    assert seen['repo_url'] is None and seen['branch_url'] is None  # a path origin is not GitHub


def test_counts_ahead_behind_dirty_untracked_and_stashes(repo, root):
    commit(root / 'origin', 'b')
    git(repo, 'fetch', '-q')
    commit(repo, 'c')
    commit(repo, 'd')
    (repo / 'a').write_text('one')
    git(repo, 'stash')
    (repo / 'a').write_text('two')
    git(repo, 'stash')
    (repo / 'a').write_text('dirty')
    (repo / 'c').write_text('staged')
    git(repo, 'add', 'c')
    (repo / 'new\nfile').write_text('u')
    seen = git_status.read(str(repo))
    assert (seen['ahead'], seen['behind'], seen['changed'], seen['untracked'], seen['stashes']) == (2, 1, 2, 1, 2)


def test_rename_and_conflict(repo):
    git(repo, 'mv', 'a', 'moved')
    assert git_status.read(str(repo))['changed'] == 1
    git(repo, 'commit', '-qm', 'move')
    git(repo, 'checkout', '-qb', 'other')
    commit(repo, 'clash', 'theirs')
    git(repo, 'checkout', '-q', 'main')
    commit(repo, 'clash', 'ours')
    with pytest.raises(subprocess.CalledProcessError):
        git(repo, 'merge', 'other')
    seen = git_status.read(str(repo))
    assert (seen['conflicts'], seen['changed']) == (1, 1)


def test_no_upstream_detached_and_gone_upstream(repo):
    git(repo, 'checkout', '-qb', 'local-only')
    seen = git_status.read(str(repo))
    assert (seen['branch'], seen['upstream'], seen['ahead'], seen['behind']) == ('local-only', None, None, None)
    git(repo, 'checkout', '-q', 'main')
    git(repo, 'update-ref', '-d', 'refs/remotes/origin/main')
    seen = git_status.read(str(repo))
    assert (seen['upstream'], seen['ahead'], seen['behind']) == ('origin/main', None, None)
    git(repo, 'checkout', '-q', '--detach')
    seen = git_status.read(str(repo))
    assert seen['detached'] and seen['branch'] is None


def test_unborn_repository(root):
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(root / 'new')], check=True)
    seen = git_status.read(str(root / 'new'))
    assert (seen['state'], seen['branch'], seen['head'], seen['stashes']) == ('ok', 'main', None, 0)


def test_worktrees_mark_the_current_one(repo, root):
    git(repo, 'worktree', 'add', '-qb', 'side', str(root / 'side'))
    seen = git_status.read(str(root / 'side'))
    assert [(w['path'], w['branch'], w['current']) for w in seen['worktrees']] == [
        (str(repo), 'main', False), (str(root / 'side'), 'side', True)]
    assert seen['more_worktrees'] == 0


def test_worktree_list_is_capped(repo, root, monkeypatch):
    monkeypatch.setattr(git_status, 'MAX_WORKTREES', 2)
    for name in ('one', 'two'):
        git(repo, 'worktree', 'add', '-qb', name, str(root / name))
    seen = git_status.read(str(root / 'two'))
    assert len(seen['worktrees']) == 2 and seen['more_worktrees'] == 1
    assert any(w['current'] for w in seen['worktrees'])  # the current one survives the cap


@pytest.mark.parametrize('cwd', ['', '/nonexistent/devbox', 'relative'])
def test_not_a_checkout(root, cwd):
    assert git_status.read(cwd) == {'state': 'none', 'cwd': cwd}


def test_plain_folder_and_git_dir_are_not_checkouts(repo, root):
    assert git_status.read(str(root))['state'] == 'none'
    assert git_status.read(str(repo / '.git'))['state'] == 'none'


def test_read_only(repo, root):
    marker = root / 'ran'
    hook = root / 'fsmonitor.sh'
    hook.write_text('#!/bin/sh\ntouch "%s"\n' % marker)
    hook.chmod(0o755)
    git(repo, 'config', 'core.fsmonitor', str(hook))
    os.utime(repo / 'a', (1, 1))  # a plain `git status` would rewrite the index for this
    before = (repo / '.git' / 'index').read_bytes()
    git_status.read(str(repo))
    assert not marker.exists()
    assert (repo / '.git' / 'index').read_bytes() == before


def test_ignores_an_inherited_git_dir(repo, root, monkeypatch):
    monkeypatch.setenv('GIT_DIR', str(root / 'origin' / '.git'))
    assert git_status.read(str(repo))['upstream'] == 'origin/main'


def test_slow_git_times_out(root, monkeypatch):
    fake = root / 'bin'
    fake.mkdir()
    (fake / 'git').write_text('#!/bin/sh\nexec sleep 5\n')
    (fake / 'git').chmod(0o755)
    monkeypatch.setenv('PATH', str(fake) + os.pathsep + os.environ['PATH'])
    monkeypatch.setattr(git_status, 'BUDGET', 0.2)
    with pytest.raises(git_status.GitError, match='timed out'):
        git_status.read(str(root))


@pytest.mark.parametrize('remote', [
    'https://github.com/Acme/Web.git', 'https://user:ghp_secret@github.com/Acme/Web',
    'git@github.com:Acme/Web.git', 'ssh://git@GitHub.com/Acme/Web.git', 'ssh://git@github.com:22/Acme/Web/'])
def test_github_links(repo, remote):
    git(repo, 'remote', 'set-url', 'origin', remote)
    seen = git_status.read(str(repo))
    assert seen['repo_url'] == 'https://github.com/Acme/Web'
    assert seen['branch_url'] == 'https://github.com/Acme/Web/tree/main'
    assert 'secret' not in repr(seen)


@pytest.mark.parametrize('remote', ['https://gitlab.com/a/b.git', 'https://evilgithub.com/a/b', 'https://github.com/a',
                                    'https://github.com.evil.test/a/b', 'git@github.com:a/b/c'])
def test_no_links_for_other_remotes(repo, remote):
    git(repo, 'remote', 'set-url', 'origin', remote)
    assert git_status.read(str(repo))['repo_url'] is None


def test_branch_link_needs_the_branch_on_origin_and_is_escaped(repo):
    git(repo, 'remote', 'set-url', 'origin', 'git@github.com:acme/web.git')
    # A new worktree branch tracks origin/main before it is ever pushed.
    git(repo, 'checkout', '-qb', 'feat/a#1', '--track', 'origin/main')
    assert git_status.read(str(repo))['branch_url'] is None
    git(repo, 'update-ref', 'refs/remotes/origin/feat/a#1', 'HEAD')  # as a push leaves it, without -u
    assert git_status.read(str(repo))['branch_url'] == 'https://github.com/acme/web/tree/feat/a%231'
    git(repo, 'checkout', '-q', '--detach')
    assert git_status.read(str(repo))['branch_url'] is None


def running(pid):
    state = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith('Z')


def test_a_hung_git_is_ended_with_its_children(root, monkeypatch):
    pidfile = root / 'child.pid'
    stub = root / 'bin' / 'git'
    stub.parent.mkdir()
    stub.write_text('#!/bin/sh\nsleep 30 &\necho $! > "%s"\nwait\n' % pidfile)
    stub.chmod(0o755)
    monkeypatch.setenv('PATH', '%s%s%s' % (stub.parent, os.pathsep, os.environ['PATH']))
    monkeypatch.setattr(git_status, 'BUDGET', 1)
    started = time.monotonic()
    with pytest.raises(git_status.GitError, match='timed out'):
        git_status.read(str(root))
    assert time.monotonic() - started < 10
    child = int(pidfile.read_text())
    for _ in range(50):
        if not running(child):
            break
        time.sleep(0.1)
    assert not running(child)


def test_the_deadline_ends_before_the_gateway_stops_waiting():
    assert git_status.BUDGET < git_info.REMOTE_TIMEOUT
