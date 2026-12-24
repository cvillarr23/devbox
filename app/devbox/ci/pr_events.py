"""Push for CI waits: one `gh event listen --follow` per PR an agent waits on, so a wait ends seconds after GitHub
says a check suite finished instead of on the next poll.

gh's event subscriptions (a preview) cover pull requests on github.com only, so commit waits keep polling. Events
are thin: any one of them, and each (re)attach of the stream, only marks the PR due, and the watcher reads the PR
itself (pr_watcher.wait_cycle). Events that happen while the stream is detached are lost, which is why an attach
counts as an event. While a PR's listener is attached its regular 15-second poll is skipped; a listener that exits
is restarted after a growing pause, and its PR is polled meanwhile. Accounts hold a limited number of
subscriptions, so at most MAX_LISTENERS PRs listen at once and the rest poll.

How the listeners fare goes on github_health's `push` channel; stats() counts what push saved.
"""
import asyncio
import contextlib
import time

from devbox.ci import github_health
from devbox.secrets.gh_token import trim

EVENTS = ",".join("com.github.pull_request." + e for e in ("check_suite.status.changed.v1", "head.changed.v1",
                                                            "state.changed.v1"))
ATTACHED = "Listening for events."  # gh's stderr line each time the stream attaches
MAX_LISTENERS = 10
RETRY_FIRST, RETRY_MAX = 15, 600  # seconds before a listener that exited starts again, doubling up to the max
STDERR_KEEP = 20


def pr_url(ref):
    """The github.com page of the PR REF ("owner/repo#N"), which gh takes as the resource."""
    repo, number = ref.rsplit("#", 1)
    return "https://github.com/%s/pull/%s" % (repo, number)


class PrEvents:
    def __init__(self, gh="gh", clock=time.monotonic):
        self.gh, self.clock = gh, clock
        self._listeners = {}  # PR key -> its task
        self._attached = set()  # PR keys whose stream is attached now
        self._due = set()  # PR keys with news since the watcher last took them
        self._failure = {}  # PR key -> why its listener last exited
        self.counts = {"events": 0, "attaches": 0, "pushed_reads": 0, "skipped_polls": 0}

    def sync(self, refs):
        """Listen on REFS ({PR key: ref}), at most MAX_LISTENERS of them, and stop listening on any other PR."""
        wanted = dict(sorted(refs.items())[:MAX_LISTENERS])
        for key in [k for k in self._listeners if k not in wanted]:
            self._stop(key)
        for key, ref in wanted.items():
            if key not in self._listeners:
                self._listeners[key] = asyncio.ensure_future(self._run(key, pr_url(ref)))

    def pushed(self, key):
        """True while the PR KEY's stream is attached, so its regular poll can be skipped."""
        return key in self._attached

    def due(self):
        return bool(self._due)

    def take_due(self):
        """The PR keys with news since the last call, now cleared."""
        due, self._due = self._due, set()
        return due

    def stats(self):
        """For doctor: the listeners, the attached ones and what push saved since the gateway started."""
        return {"listening": len(self._listeners), "attached": len(self._attached), **self.counts,
                "failures": dict(self._failure)}

    def requeue(self, keys):
        """Mark KEYS due again: a watcher pass that took them was cut off before it read them all."""
        self._due |= set(keys)

    async def close(self):
        """Stop every listener and wait for its gh to be killed."""
        tasks = list(self._listeners.values())
        for key in list(self._listeners):
            self._stop(key)
        await asyncio.gather(*tasks, return_exceptions=True)

    def _stop(self, key):
        self._listeners.pop(key).cancel()
        self._detach(key)
        self._failure.pop(key, None)

    async def _run(self, key, url):
        """Keep KEY's listener running until it is stopped, pausing longer after each exit that never attached."""
        pause = RETRY_FIRST
        while True:
            attached = await self._listen_once(key, url)
            pause = RETRY_FIRST if attached else min(pause * 2, RETRY_MAX)
            await asyncio.sleep(pause)

    async def _listen_once(self, key, url):
        """Run gh until it exits; True when its stream attached at least once."""
        try:
            proc = await asyncio.create_subprocess_exec(
                self.gh, "event", "listen", "--resource", url, "--event", EVENTS, "--follow",
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except OSError as exc:
            self._exited(key, exc)
            return False
        stderr, seen = [], []
        try:
            await asyncio.gather(self._read_events(key, proc.stdout), self._read_status(key, proc.stderr, stderr, seen))
            await proc.wait()
        finally:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            if proc.returncode is None:
                await proc.wait()
            self._detach(key)
        self._exited(key, RuntimeError(trim("\n".join(stderr)) if stderr else "gh exited %s" % proc.returncode))
        return bool(seen)

    async def _read_events(self, key, stream):
        """Each event line marks KEY due; what changed is read from the PR itself."""
        while line := await stream.readline():
            if line.strip():
                self.counts["events"] += 1
                self._due.add(key)

    async def _read_status(self, key, stream, tail, seen):
        """gh's status lines: an attach marks KEY attached and due; the last lines say why gh exits."""
        while line := await stream.readline():
            text = line.decode(errors="replace").strip()
            if text == ATTACHED:
                seen.append(text)
                self._attach(key)
            elif text:
                tail[:] = (tail + [text])[-STDERR_KEEP:]

    def _attach(self, key):
        self.counts["attaches"] += 1
        self._attached.add(key)
        self._due.add(key)  # events before the attach are not replayed: read the PR now
        self._failure.pop(key, None)
        github_health.note("push")

    def _detach(self, key):
        self._attached.discard(key)

    def _exited(self, key, exc):
        """Note why KEY's listener stopped. The `push` channel shows a failure only while no other PR is attached."""
        failure = github_health.classify(exc) or {"kind": "error", "reason": str(exc)}
        self._failure[key] = failure["reason"]
        if not self._attached:
            github_health.note("push", exc)
