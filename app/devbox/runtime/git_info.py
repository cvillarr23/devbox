"""The Git widget's reads for the gateway: cached briefly, one at a time per session, a few at once overall."""
import asyncio
import json
import time

from devbox.agents import git_status
from devbox.store import environments

TTL = 5  # seconds an answer, or a failure, is served again
LOCAL_READS = 4
REMOTE_READS = 4  # apart from the local ones, so a hung target never delays them
REMOTE_TIMEOUT = 15  # one connection and the helper's read, itself bounded by git_status.BUDGET


class Cache:
    def __init__(self):
        self._reads = {}  # key -> (task, {'at': when it finished})

    async def get(self, key, read):
        """READ()'s result: the one under way, or one finished within TTL, else a new one."""
        self._drop_expired()
        if key not in self._reads:
            self._reads[key] = self._start(read)
        return await asyncio.shield(self._reads[key][0])  # one viewer leaving must not cancel the others' read

    def _start(self, read):
        done = {}

        def finished(task):
            done['at'] = time.monotonic()
            if not task.cancelled():
                task.exception()  # retrieved here in case every viewer left

        task = asyncio.ensure_future(read())
        task.add_done_callback(finished)
        return task, done

    def _drop_expired(self):
        now = time.monotonic()
        for key, (_, done) in list(self._reads.items()):
            if 'at' in done and now - done['at'] >= TTL:
                del self._reads[key]


class GitReads:
    def __init__(self):
        self.cache = Cache()
        self._local = asyncio.Semaphore(LOCAL_READS)
        self._remote = asyncio.Semaphore(REMOTE_READS)

    async def local(self, key, status, cwd):
        async def read():
            async with self._local:
                return await asyncio.to_thread(git_status.read_session, status, cwd)
        return await self.cache.get(key, read)

    async def remote(self, key, target, name, cwd):
        """A helper command of its own over TARGET's transport, not the control connection: the
        per-second snapshot waits for that one, so a slow git there would stall every session's poll."""
        async def read():
            async with self._remote:
                argv = environments.transport(target, environments.helper_command(target, 'git-status', name, cwd))
                return _answer(await environments.run(argv, timeout=REMOTE_TIMEOUT))
        return await self.cache.get(key, read)


def _answer(out):
    result = json.loads(out)
    if 'error' in result:
        raise git_status.GitError(result['error'])
    return result
