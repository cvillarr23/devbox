"""Dotfiles status and sync against real temporary repositories: a bare remote, this machine's clone and another one."""
import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from devbox.install import dotfiles, updates
from devbox.store import settings_registry

INSTALLER = '#!/bin/sh\necho "installed $*"\necho "$*" >> "$HOME/runs"\n'


def git(cwd, *args):
    return subprocess.run(['git', '-C', str(cwd), *args], check=True, capture_output=True, text=True).stdout


class Repos:
    def __init__(self, root):
        self.home = root / 'home'
        self.remote, self.here, self.there = root / 'remote.git', self.home / 'dotfiles', root / 'there'
        git(root, 'init', '-q', '--bare', '-b', 'main', str(self.remote))
        git(root, 'clone', '-q', str(self.remote), str(self.there))
        self.push({'zshrc': 'one\n', 'vimrc': 'one\n', 'install.sh': INSTALLER, '.gitignore': 'secret*\n'})
        git(root, 'clone', '-q', str(self.remote), str(self.here))

    def push(self, files, force=False):
        self.commit(self.there, files, force)
        git(self.there, 'push', '-q', 'origin', 'HEAD:main')

    def commit(self, repo, files, force=False):
        for name, text in files.items():
            (repo / name).write_text(text)
            if name == 'install.sh':
                (repo / name).chmod(0o755)
        git(repo, 'add', *(['-f'] if force else []), *files)
        git(repo, 'commit', '-q', '-m', 'change')

    def snapshot(self):
        """Everything a refused sync must leave alone."""
        return {'head': git(self.here, 'rev-parse', 'HEAD'), 'index': git(self.here, 'ls-files', '--stage'),
                'stash': git(self.here, 'stash', 'list'), 'files': {
                    p.relative_to(self.here): p.read_bytes() for p in self.here.rglob('*')
                    if p.is_file() and '.git' not in p.parts}}

    @property
    def runs(self):
        file = self.home / 'runs'
        return file.read_text().splitlines() if file.exists() else []


@pytest.fixture
def repos(state, monkeypatch):
    home = state / 'home'
    home.mkdir()
    for name in [n for n in os.environ if n.startswith('GIT_')]:
        monkeypatch.delenv(name)
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(home / '.gitconfig'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(state / 'config/config.toml'))
    (home / '.gitconfig').write_text('[user]\nname = Test\nemail = test@example.com\n')
    made = Repos(state)
    settings_registry.update({'dotfiles.path': '~/dotfiles', 'dotfiles.installer_args': '--only "a b"'})
    return made


async def finish(jobs, kind='sync'):
    jobs.start(kind, '~/dotfiles')
    await asyncio.wait_for(jobs._job, 30)
    return await jobs.summary()


async def checked():
    jobs = dotfiles.Dotfiles()
    await jobs.check()
    return await jobs.summary()


@pytest.mark.asyncio
async def test_off_until_a_checkout_is_set(repos):
    settings_registry.update({'dotfiles.path': None})
    jobs = dotfiles.Dotfiles()
    assert (await jobs.summary())['state'] == 'off' and not jobs.check_due()
    with pytest.raises(ValueError, match='No dotfiles checkout'):
        jobs.start('sync', '')


@pytest.mark.asyncio
async def test_it_does_not_claim_up_to_date_before_the_first_check(repos):
    jobs = dotfiles.Dotfiles()
    assert (await jobs.summary())['state'] == 'unchecked' and jobs.check_due()
    await jobs.check()
    shown = await jobs.summary()
    assert shown['state'] == 'up_to_date' and shown['text'] == 'Up to date with origin/main.'
    assert not jobs.check_due()


@pytest.mark.asyncio
async def test_behind_ahead_and_diverged(repos):
    repos.push({'zshrc': 'two\n'})
    shown = await checked()
    assert (shown['state'], shown['behind'], shown['text']) == ('behind', 1, '1 commit behind origin/main.')
    repos.commit(repos.here, {'vimrc': 'mine\n'})
    shown = await checked()
    assert (shown['state'], shown['ahead'], shown['behind']) == ('diverged', 1, 1)
    git(repos.here, 'reset', '-q', '--hard', 'origin/main')
    repos.commit(repos.here, {'vimrc': 'mine\n'})
    assert (await checked())['state'] == 'ahead'


@pytest.mark.asyncio
async def test_uncommitted_changes_are_named_with_the_position(repos):
    repos.push({'zshrc': 'two\n'})
    (repos.here / 'vimrc').write_text('edited\n')
    (repos.here / 'new file').write_text('new\n')
    git(repos.here, 'mv', 'zshrc', 'zshrc-é')
    shown = await checked()
    assert shown['state'] == 'dirty' and shown['behind'] == 1
    assert set(shown['files']) == {'vimrc', 'new file', 'zshrc', 'zshrc-é'} and shown['file_count'] == 4
    assert '1 commit behind' in shown['text'] and '4 files have uncommitted changes' in shown['text']


@pytest.mark.asyncio
async def test_no_upstream_and_detached(repos):
    git(repos.here, 'checkout', '-q', '-b', 'local')
    shown = await checked()
    assert shown['state'] == 'no_upstream' and 'local' in shown['text']
    git(repos.here, 'checkout', '-q', '--detach')
    assert (await checked())['state'] == 'no_upstream'
    last = (await finish(dotfiles.Dotfiles()))['last']
    assert last['outcome'] == 'failed' and 'No branch' in last['message']


@pytest.mark.asyncio
async def test_not_a_checkout(repos, tmp_path):
    settings_registry.update({'dotfiles.path': str(tmp_path / 'nope')})
    shown = await checked()
    assert shown['state'] == 'error' and 'not a directory' in shown['text']
    (tmp_path / 'plain').mkdir()
    settings_registry.update({'dotfiles.path': str(tmp_path / 'plain')})
    shown = await checked()
    assert shown['state'] == 'error' and 'not a git repository' in shown['text']


@pytest.mark.asyncio
async def test_a_failed_fetch_says_why_and_never_shows_the_login_in_the_url(repos, capfd):
    git(repos.here, 'remote', 'set-url', 'origin', 'https://ada:hunter2@127.0.0.1:1/dotfiles.git')
    shown = (await finish(dotfiles.Dotfiles()))
    assert shown['state'] == 'error' and 'Could not check: ' in shown['text']
    assert shown['last']['outcome'] == 'failed'
    said = json.dumps(shown) + dotfiles.state_path().read_text() + ''.join(capfd.readouterr())
    assert 'hunter2' not in said and 'ada' not in said


@pytest.mark.asyncio
async def test_a_hanging_fetch_ends_with_its_children(repos, monkeypatch):
    monkeypatch.setattr(dotfiles, 'FETCH_TIMEOUT', 1)
    pid = repos.home / 'pid'
    git(repos.here, 'config', 'remote.origin.uploadpack', f'echo $$ > {pid}; sleep 60; true')
    shown = await checked()
    assert shown['state'] == 'error' and 'took longer than 1 seconds' in shown['text']
    await gone(int(pid.read_text()))


async def gone(pid):
    for _ in range(50):
        try:
            os.kill(pid, 0)
            if ' Z ' in Path(f'/proc/{pid}/stat').read_text():
                return
        except OSError:
            return
        await asyncio.sleep(0.1)
    raise AssertionError('process %d still runs' % pid)


@pytest.mark.asyncio
async def test_checks_share_one_fetch(repos, monkeypatch):
    fetches, real = [], dotfiles._git

    async def counting(checkout, timeout, *args):
        fetches.extend(a for a in args if a == 'fetch')
        return await real(checkout, timeout, *args)
    monkeypatch.setattr(dotfiles, '_git', counting)
    jobs = dotfiles.Dotfiles()
    await asyncio.gather(jobs.check(), jobs.check(), jobs.check())
    assert fetches == ['fetch']


@pytest.mark.asyncio
async def test_sync_fast_forwards_and_runs_the_installer(repos):
    repos.push({'zshrc': 'two\n'})
    repos.push({'zshrc': 'three\n'})
    (repos.here / 'vimrc').write_text('unrelated edit\n')
    shown = await finish(dotfiles.Dotfiles())
    last = shown['last']
    assert last['outcome'] == 'ok' and last['message'] == 'Pulled 2 commits. The installer finished.'
    assert last['pulled'] == 2 and last['changed'] == ['zshrc']
    assert last['installer'] == {'status': 'ok', 'exit_code': 0, 'output': 'installed --only a b', 'error': ''}
    assert repos.runs == ['--only a b']
    assert (repos.here / 'zshrc').read_text() == 'three\n'
    assert (repos.here / 'vimrc').read_text() == 'unrelated edit\n'
    assert dotfiles.state_path().stat().st_mode & 0o777 == 0o600


@pytest.mark.asyncio
async def test_sync_with_nothing_to_pull_runs_nothing(repos):
    last = (await finish(dotfiles.Dotfiles()))['last']
    assert last['outcome'] == 'ok' and last['message'] == 'Nothing to pull.' and repos.runs == []


@pytest.mark.asyncio
async def test_the_installer_runs_alone_on_request(repos):
    last = (await finish(dotfiles.Dotfiles(), 'install'))['last']
    assert last['outcome'] == 'ok' and last['kind'] == 'install' and len(repos.runs) == 1


@pytest.mark.parametrize('name,staged', [('zshrc', False), ('zshrc', True), ('brand-new', False), ('secret', False)])
@pytest.mark.asyncio
async def test_a_pull_over_a_local_edit_changes_nothing(repos, name, staged):
    """An edited, a staged, an untracked and an ignored file: git replaces an ignored one without a word."""
    git(repos.here, 'config', 'merge.autoStash', 'true')
    repos.push({name: 'theirs\n', 'vimrc': 'theirs\n'}, force=True)
    (repos.here / name).write_text('mine, not committed\n')
    if staged:
        git(repos.here, 'add', name)
    before = repos.snapshot()
    last = (await finish(dotfiles.Dotfiles()))['last']
    assert last['outcome'] == 'failed' and last['files'] == [name] and last['pulled'] == 0
    assert repos.snapshot() == before and repos.runs == []


@pytest.mark.parametrize('name', ['zshrc', 'brand-new', 'secret'])
@pytest.mark.asyncio
async def test_an_edit_made_after_the_comparison_is_still_safe(repos, monkeypatch, name):
    repos.push({name: 'theirs\n'}, force=True)
    real = dotfiles._merge

    async def late_edit(checkout, target):
        (repos.here / name).write_text('typed just now\n')
        await real(checkout, target)
    monkeypatch.setattr(dotfiles, '_merge', late_edit)
    shown = await finish(dotfiles.Dotfiles())
    assert shown['last']['outcome'] == 'failed' and shown['last']['changed'] == []
    assert (repos.here / name).read_text() == 'typed just now\n'
    assert repos.runs == [] and not shown['needs_installer']


@pytest.mark.asyncio
async def test_diverged_is_not_merged(repos):
    repos.push({'zshrc': 'two\n'})
    repos.commit(repos.here, {'vimrc': 'mine\n'})
    before = repos.snapshot()
    last = (await finish(dotfiles.Dotfiles()))['last']
    assert last['outcome'] == 'failed' and 'cannot fast-forward' in last['message']
    assert repos.snapshot() == before and repos.runs == []


@pytest.mark.asyncio
async def test_a_failing_installer_is_reported_and_the_next_sync_runs_it_again(repos):
    repos.push({'install.sh': '#!/bin/sh\necho "API_TOKEN=hunter2hunter2 is wrong" >&2\n[ -e "$HOME/fixed" ] || exit 7\n'})
    jobs = dotfiles.Dotfiles()
    shown = await finish(jobs)
    last = shown['last']
    assert last['outcome'] == 'failed' and last['pulled'] == 1 and shown['needs_installer']
    assert last['message'] == 'Pulled 1 commit. The installer failed (exit 7).'
    assert last['installer']['exit_code'] == 7 and 'is wrong' in last['installer']['output']
    assert 'hunter2' not in json.dumps(shown) + dotfiles.state_path().read_text()
    (repos.home / 'fixed').touch()
    shown = await finish(jobs)
    assert shown['last']['outcome'] == 'ok' and shown['last']['pulled'] == 0 and not shown['needs_installer']


@pytest.mark.asyncio
async def test_a_hanging_installer_is_stopped_with_its_children(repos, monkeypatch):
    monkeypatch.setattr(dotfiles, 'INSTALL_TIMEOUT', 1)
    repos.push({'install.sh': '#!/bin/sh\necho started\nsleep 60 & echo $! > "$HOME/pid"\nwait\n'})
    last = (await finish(dotfiles.Dotfiles()))['last']
    assert last['outcome'] == 'failed' and last['pulled'] == 1
    assert last['installer']['status'] == 'timeout' and last['installer']['output'] == 'started'
    await gone(int((repos.home / 'pid').read_text()))


@pytest.mark.asyncio
async def test_an_installer_that_leaves_a_daemon_behind_still_finishes(repos):
    repos.push({'install.sh': '#!/bin/sh\nsleep 20 & echo $! > "$HOME/pid"\necho done\n'})
    started = time.monotonic()
    last = (await finish(dotfiles.Dotfiles()))['last']
    os.kill(int((repos.home / 'pid').read_text()), 9)
    assert last['outcome'] == 'ok' and last['installer']['output'] == 'done' and time.monotonic() - started < 15


@pytest.mark.asyncio
async def test_only_the_end_of_a_long_output_is_kept(repos):
    repos.push({'install.sh': '#!/bin/sh\nseq 1 200000\n'})
    output = (await finish(dotfiles.Dotfiles()))['last']['installer']['output']
    assert len(output) == dotfiles.OUTPUT_LIMIT and output.endswith('200000')


@pytest.mark.asyncio
async def test_a_missing_installer_is_reported_and_none_is_allowed(repos):
    settings_registry.update({'dotfiles.installer': 'setup/run'})
    repos.push({'zshrc': 'two\n'})
    jobs = dotfiles.Dotfiles()
    shown = await finish(jobs)
    assert shown['last']['outcome'] == 'failed' and 'not found' in shown['last']['message'] and shown['needs_installer']
    settings_registry.update({'dotfiles.installer': ''})
    repos.push({'zshrc': 'three\n'})
    last = (await finish(jobs))['last']
    assert last['outcome'] == 'ok' and last['message'] == 'Pulled 1 commit.'


@pytest.mark.asyncio
async def test_one_job_at_a_time_and_only_for_the_path_the_user_saw(repos):
    jobs = dotfiles.Dotfiles()
    with pytest.raises(dotfiles.Refused, match='changed'):
        jobs.start('sync', '~/other')
    jobs.start('sync', '~/dotfiles')
    with pytest.raises(dotfiles.Refused, match='already running'):
        jobs.start('install', '~/dotfiles')
    await jobs._job
    assert jobs.running is None


@pytest.mark.asyncio
async def test_a_gateway_stop_ends_the_installer_and_the_next_start_explains_it(repos):
    repos.push({'install.sh': '#!/bin/sh\necho $$ > "$HOME/pid"\nsleep 60\n'})
    jobs = dotfiles.Dotfiles()
    jobs.start('sync', '~/dotfiles')
    while not (repos.home / 'pid').exists() or not (repos.home / 'pid').read_text():
        await asyncio.sleep(0.05)
    assert (await jobs.summary())['running']['step'] == 'running the installer'
    await jobs.close()
    await gone(int((repos.home / 'pid').read_text()))
    shown = await dotfiles.Dotfiles().summary()
    assert shown['last']['outcome'] == 'interrupted' and 'running the installer' in shown['last']['message']
    assert shown['needs_installer'] and shown['running'] is None


@pytest.mark.asyncio
async def test_an_outcome_never_shows_up_under_another_checkout(repos):
    await finish(dotfiles.Dotfiles())
    settings_registry.update({'dotfiles.path': str(repos.there)})
    shown = await dotfiles.Dotfiles().summary()
    assert shown['last'] is None and shown['state'] == 'unchecked'


def test_an_automatic_update_waits_for_a_running_job():
    class Runtime:
        hub = type('Hub', (), {'nodes': {}})
        spawning, sessions = 0, {}
        dotfiles = type('Jobs', (), {'running': {'kind': 'sync'}})
    assert updates.safe_moment(Runtime) == (False, 'a dotfiles sync is running')


@pytest.mark.asyncio
async def test_a_path_changed_during_a_sync_does_not_skip_the_installer(repos, monkeypatch):
    repos.push({'zshrc': 'two\n'})
    real = dotfiles._merge

    async def then_change(checkout, target):
        await real(checkout, target)
        settings_registry.update({'dotfiles.path': str(repos.there)})
    monkeypatch.setattr(dotfiles, '_merge', then_change)
    jobs = dotfiles.Dotfiles()
    jobs.start('sync', '~/dotfiles')
    await jobs._job
    assert len(repos.runs) == 1
    assert (await jobs.summary())['last'] is None  # the other checkout has no outcome


@pytest.mark.asyncio
async def test_clearing_the_installer_ends_a_pending_run(repos):
    repos.push({'install.sh': '#!/bin/sh\nexit 1\n'})
    jobs = dotfiles.Dotfiles()
    assert (await finish(jobs))['needs_installer']
    settings_registry.update({'dotfiles.installer': ''})
    shown = await finish(jobs)
    assert shown['last']['outcome'] == 'ok' and not shown['needs_installer']


@pytest.mark.asyncio
async def test_a_gateway_stop_lets_the_pull_finish(repos, monkeypatch):
    """Git killed while it writes files leaves a half-updated checkout and a lock."""
    repos.push({'zshrc': 'two\n'})
    real, merging = dotfiles._merge, asyncio.Event()

    async def slow(checkout, target):
        merging.set()
        await asyncio.sleep(0.5)
        await real(checkout, target)
    monkeypatch.setattr(dotfiles, '_merge', slow)
    jobs = dotfiles.Dotfiles()
    jobs.start('sync', '~/dotfiles')
    await merging.wait()
    await jobs.close()
    assert (repos.here / 'zshrc').read_text() == 'two\n' and not (repos.here / '.git/index.lock').exists()
