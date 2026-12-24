"""pr_events: one `gh event listen` per waited PR, and what its stream tells the CI-wait watcher."""
import asyncio
import os
import sys

import pytest

from devbox.ci import github_health
from devbox.ci import pr_events

FAKE_GH = """#!%s
import os, sys, time
d = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(d, "argv-%%d" %% os.getpid()), "w") as f:
    f.write("\\n".join(sys.argv[1:]))
if os.path.exists(os.path.join(d, "fail")):
    sys.stderr.write("HTTP 403: event subscriptions are not enabled for this account\\n")
    sys.exit(1)
sys.stderr.write("Listening for events.\\n"); sys.stderr.flush()
fired = False
while True:
    if not fired and os.path.exists(os.path.join(d, "fire")):
        print('{"type": "com.github.pull_request.check_suite.status.changed.v1"}', flush=True)
        fired = True
    time.sleep(0.02)
"""


def fake_gh(tmp_path):
    gh = tmp_path / "gh"
    gh.write_text(FAKE_GH % sys.executable)
    gh.chmod(0o755)
    return str(gh)


async def until(check, timeout=5):
    for _ in range(int(timeout / 0.02)):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


def pids(tmp_path):
    return [int(p.name.split("-")[1]) for p in tmp_path.glob("argv-*")]


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with open("/proc/%d/stat" % pid) as f:  # a zombie the event loop has not reaped yet is gone too
        return f.read().split(") ")[1][0] != "Z"


@pytest.mark.asyncio
async def test_a_listener_marks_its_pr_due_when_it_attaches_and_on_each_event(tmp_path):
    events = pr_events.PrEvents(gh=fake_gh(tmp_path))
    events.sync({"o/r#5": "O/R#5"})
    await until(lambda: events.pushed("o/r#5"))
    assert events.take_due() == {"o/r#5"} and not events.due()  # an attach reads the PR: earlier events are lost
    (tmp_path / "fire").write_text("")
    await until(events.due)
    assert events.take_due() == {"o/r#5"} and events.counts["events"] == 1
    [argv] = [p.read_text().split("\n") for p in tmp_path.glob("argv-*")]
    assert argv[:4] == ["event", "listen", "--resource", "https://github.com/O/R/pull/5"] and "--follow" in argv
    assert "com.github.pull_request.check_suite.status.changed.v1" in argv[argv.index("--event") + 1]
    assert github_health.summary()["push"]["ok"]
    await events.close()


@pytest.mark.asyncio
async def test_a_pr_no_longer_waited_on_stops_its_listener_and_kills_gh(tmp_path):
    events = pr_events.PrEvents(gh=fake_gh(tmp_path))
    events.sync({"o/r#5": "o/r#5"})
    await until(lambda: events.pushed("o/r#5"))
    [pid] = pids(tmp_path)
    events.sync({})
    assert not events.pushed("o/r#5")
    await until(lambda: not alive(pid))
    assert events.stats()["listening"] == 0


@pytest.mark.asyncio
async def test_close_kills_every_listener(tmp_path):
    events = pr_events.PrEvents(gh=fake_gh(tmp_path))
    events.sync({"o/r#5": "o/r#5", "o/r#6": "o/r#6"})
    await until(lambda: events.stats()["attached"] == 2)
    await events.close()
    assert not any(alive(pid) for pid in pids(tmp_path))


@pytest.mark.asyncio
async def test_a_listener_that_cannot_attach_leaves_its_pr_to_polling_and_is_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(pr_events, "RETRY_FIRST", 0.05)
    (tmp_path / "fail").write_text("")
    events = pr_events.PrEvents(gh=fake_gh(tmp_path))
    events.sync({"o/r#5": "o/r#5"})
    await until(lambda: len(pids(tmp_path)) >= 2)  # tried again after a pause
    assert not events.pushed("o/r#5") and not events.due()
    assert "HTTP 403" in events.stats()["failures"]["o/r#5"]
    push = github_health.summary()["push"]
    assert not push["ok"] and "HTTP 403" in push["reason"] and github_health.blocked() is None
    (tmp_path / "fail").unlink()
    await until(lambda: events.pushed("o/r#5"), timeout=10)
    assert github_health.summary()["push"]["ok"] and events.stats()["failures"] == {}
    await events.close()


@pytest.mark.asyncio
async def test_at_most_max_listeners_prs_listen_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(pr_events, "MAX_LISTENERS", 1)
    events = pr_events.PrEvents(gh=fake_gh(tmp_path))
    events.sync({"o/r#6": "o/r#6", "o/r#5": "o/r#5"})
    await until(lambda: events.pushed("o/r#5"))
    assert events.stats()["listening"] == 1 and not events.pushed("o/r#6")
    await events.close()


@pytest.mark.asyncio
async def test_a_missing_gh_is_a_failure_not_a_crash(tmp_path):
    events = pr_events.PrEvents(gh=str(tmp_path / "no-gh"))
    events.sync({"o/r#5": "o/r#5"})
    await until(lambda: "push" in github_health.summary())
    assert github_health.summary()["push"]["kind"] == "missing" and not events.pushed("o/r#5")
    await events.close()
