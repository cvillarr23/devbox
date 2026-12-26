import asyncio
from unittest.mock import AsyncMock

import pytest

from devbox.agents import git_status
from devbox.runtime import git_info, runtime
from devbox.store import environments


pytestmark = pytest.mark.asyncio


@pytest.fixture
def rt(state, monkeypatch):
    rt = runtime.Runtime()
    rt.sessions['one'] = {'name': 'one', 'port': 7697, 'connection': 'connected', 'environment': 'local',
                          'target': {'type': 'local'}, 'cwd': str(state), 'started_at': 1}
    return rt


def remote_session(rt, features=('git-status',)):
    rt.sessions['one'].update(environment='box', target={'type': 'ssh', 'host': 'recorded'}, cwd='/srv/app')
    rt.targets['box'] = {'type': 'ssh', 'host': 'retargeted'}
    rt.remotes['one'] = type('R', (), {'features': frozenset(features)})()


async def test_one_read_is_shared_and_cached(monkeypatch):
    cache, calls, release = git_info.Cache(), [], asyncio.Event()

    async def read():
        calls.append(1)
        await release.wait()
        return {'n': len(calls)}

    waiting = [asyncio.ensure_future(cache.get('k', read)) for _ in range(3)]
    await asyncio.sleep(0)
    release.set()
    assert await asyncio.gather(*waiting) == [{'n': 1}] * 3
    assert await cache.get('k', read) == {'n': 1}
    monkeypatch.setattr(git_info, 'TTL', 0)
    assert await cache.get('k', read) == {'n': 2}


async def test_an_error_is_cached_too():
    cache, read = git_info.Cache(), AsyncMock(side_effect=git_status.GitError('git timed out'))
    for _ in range(2):
        with pytest.raises(git_status.GitError):
            await cache.get('k', read)
    assert read.await_count == 1


async def test_a_viewer_that_leaves_does_not_cancel_the_shared_read():
    cache, release = git_info.Cache(), asyncio.Event()

    async def read():
        await release.wait()
        return 1

    first, second = (asyncio.ensure_future(cache.get('k', read)) for _ in range(2))
    await asyncio.sleep(0)
    first.cancel()
    release.set()
    assert await second == 1


async def test_local_session_reads_its_cwd(rt, state, monkeypatch):
    monkeypatch.setattr(git_status, 'read', lambda cwd: {'state': 'none', 'cwd': cwd})
    assert await rt.git_status('one') == {'state': 'none', 'cwd': str(state)}


async def test_remote_session_runs_the_helper_on_its_recorded_target(rt, monkeypatch):
    remote_session(rt)
    run = AsyncMock(return_value=b'{"state": "none", "cwd": "/srv/app"}\n')
    monkeypatch.setattr(environments, 'run', run)
    assert await rt.git_status('one') == {'state': 'none', 'cwd': '/srv/app'}
    argv = run.await_args.args[0]
    assert argv[0] == 'ssh' and 'recorded' in argv and 'retargeted' not in argv
    assert argv[-1].endswith('git-status one /srv/app')


@pytest.mark.parametrize('failure', [RuntimeError('ssh: no route'), OSError('no ssh'), asyncio.TimeoutError(), None])
async def test_an_unreachable_target_is_offline(rt, monkeypatch, failure):
    remote_session(rt)
    monkeypatch.setattr(environments, 'run', AsyncMock(side_effect=failure, return_value=b'not json'))
    with pytest.raises(runtime.TargetOffline):
        await rt.git_status('one')


async def test_a_git_failure_on_the_target_is_reported_as_one(rt, monkeypatch):
    remote_session(rt)
    monkeypatch.setattr(environments, 'run', AsyncMock(return_value=b'{"error": "git timed out"}'))
    with pytest.raises(git_status.GitError, match='timed out'):
        await rt.git_status('one')


async def test_disconnected_and_old_helpers_run_nothing(rt, monkeypatch):
    run = AsyncMock()
    monkeypatch.setattr(environments, 'run', run)
    remote_session(rt, features=())
    with pytest.raises(runtime.HelperTooOld, match='env bootstrap'):
        await rt.git_status('one')
    rt.sessions['one']['connection'] = 'disconnected'
    with pytest.raises(runtime.TargetOffline):
        await rt.git_status('one')
    run.assert_not_awaited()
