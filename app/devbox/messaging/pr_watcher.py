"""Tell sessions about their PR's events: merged, reviewed, failed checks.

One `gh api graphql` search per cycle with the runtime's own `gh` auth. A PR
belongs to the session whose view URL is in the PR body, else the one whose
cwd has the PR's repository and head branch checked out. Remote sessions report
their checkout when the watcher asks the helper; messages reach them through the router.
"""
import asyncio
import calendar
import json
import re
import sys
import time
from pathlib import Path

from devbox.store import devbox_store as store
from devbox.store import environments
from devbox.store import events
from devbox.messaging import journal
from devbox.messaging import message_router
from devbox.messaging import messages
from devbox.store import work_items

CYCLE_TICKS = 60
MERGED_WINDOW = 24 * 3600
SENDER = {"session": "devbox", "pane": None}
PR_FIELDS = """
  number title url body headRefName merged state mergedAt createdAt isDraft reviewDecision mergeable updatedAt
  autoMergeRequest { enabledAt }
  closingIssuesReferences(first: 1) { nodes { number title state url repository { nameWithOwner } } }
  repository { nameWithOwner viewerDefaultMergeMethod }
  reviews(last: 10) { nodes { id state author { login } } }
  commits(last: 1) { nodes { commit { oid statusCheckRollup { state
    contexts(first: 50) { nodes { __typename
      ... on CheckRun { name conclusion }
      ... on StatusContext { context state } } } } } } }
"""
QUERY = """
query($q: String!) { search(query: $q, type: ISSUE, first: 50) { nodes { ... on PullRequest {""" + PR_FIELDS + """} } } }
"""
# One PR by ref, for the PRs a session lists in its meta that the author/branch search did not return.
PR_QUERY = """
query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) {
  pullRequest(number: $number) {""" + PR_FIELDS + """} } }
"""
LIFECYCLES = ("draft", "ready", "checks_failed", "changes_requested", "approved", "merge_ready", "merged", "closed")
MERGE_FLAGS = {"SQUASH": "--squash", "MERGE": "--merge", "REBASE": "--rebase"}
# Lines that never go into a merge message: agent attribution trailers and footers.
TRAILER_RE = re.compile(r"^\s*(co-authored-by:|claude-session:|🤖 generated with|https://claude\.ai/code/session_)", re.I)
FAILED = {"FAILURE", "TIMED_OUT", "CANCELLED", "STARTUP_FAILURE", "ERROR"}
REVIEW_STATES = {"CHANGES_REQUESTED": "requested changes on", "COMMENTED": "commented on",
                 "APPROVED": "approved"}
_warned = False
STARTED = time.time()


def _merged_since_start(pr):
    merged_at = pr.get("mergedAt")
    return bool(merged_at) and calendar.timegm(time.strptime(merged_at, "%Y-%m-%dT%H:%M:%SZ")) > STARTED


def _created_since_start(pr):
    return _epoch(pr.get("createdAt")) > STARTED


def _state_path():
    return Path(store.state_dir()) / "pr-events.json"


def _status_path():
    return Path(store.state_dir()) / "pr-status.json"


def _epoch(stamp):
    try:
        return calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return 0


def lifecycle(state, draft, review, checks, mergeable):
    """The one state the rail, header and digest show for a PR."""
    if state == "MERGED":
        return "merged"
    if state == "CLOSED":
        return "closed"
    if draft:
        return "draft"
    if checks == "FAILURE":
        return "checks_failed"
    if review == "CHANGES_REQUESTED":
        return "changes_requested"
    clean = checks in (None, "SUCCESS") and mergeable == "MERGEABLE"
    if review == "APPROVED":
        return "merge_ready" if clean else "approved"
    if review is None and clean:  # no review required
        return "merge_ready"
    return "ready"


def summary(pr):
    """The `pr` object the status hub puts on a tree node, from one GraphQL PR node."""
    _, failed = _failed_checks(pr)
    commit = (pr["commits"]["nodes"] or [{}])[0].get("commit") or {}
    checks = (commit.get("statusCheckRollup") or {}).get("state")
    if failed or checks == "ERROR":
        checks = "FAILURE"
    state = "MERGED" if pr["merged"] else pr.get("state", "OPEN")
    review, mergeable = pr.get("reviewDecision"), pr.get("mergeable")
    closing = ((pr.get("closingIssuesReferences") or {}).get("nodes") or [None])[0]
    issue = None
    if closing:
        issue = {"ref": "%s#%d" % (closing["repository"]["nameWithOwner"], closing["number"]), "url": closing["url"],
                 "title": closing.get("title") or "", "state": closing.get("state") or ""}
    return {"ref": "%s#%d" % (pr["repository"]["nameWithOwner"], pr["number"]), "url": pr["url"],
            "title": pr.get("title") or "", "state": state, "draft": bool(pr.get("isDraft")), "review": review, "checks": checks,
            "failed": failed, "mergeable": mergeable, "issue": issue, "updated_at": _epoch(pr.get("updatedAt")),
            "lifecycle": lifecycle(state, bool(pr.get("isDraft")), review, checks, mergeable)}


def _with_all(items):
    """The summary the rail shows (an open PR wins, then the newest), plus `prs`: every PR of the session, best first."""
    ranked = sorted(items, key=lambda s: (s["state"] == "OPEN", s["updated_at"]), reverse=True)
    return {**ranked[0], "prs": ranked}


_fetched = {}  # listed ref (lowercase) -> when it was last fetched
FETCH_CONCURRENCY = 4
FETCH_TIMEOUT = 15
LISTED_BUDGET = 45  # seconds for all listed-PR fetches of one cycle, so the poll loop is never held for long


def _key(ref):
    """GitHub owner and repository names are case-insensitive."""
    return ref.lower()


def _listed_refs(name):
    try:
        return list(store.read_meta(name).get("prs") or [])
    except (OSError, ValueError):
        return []


async def _listed(rt, matched):
    """Add to MATCHED the PRs each session lists in its meta (any repo, any author) that the search did not return.
    Fetches run a few at a time within a time budget; returns session -> the listed refs (lowercase), so a PR whose
    fetch failed keeps its last summary and a PR taken off the list goes."""
    wanted, todo = {}, []
    for name in list(rt.sessions):  # a snapshot: sessions come and go while the fetches are awaited
        refs = _listed_refs(name)
        wanted[name] = {_key(r) for r in refs}
        have = {_key(s["ref"]) for s in matched.get(name, [])}
        for ref in refs:
            if _key(ref) not in have:
                have.add(_key(ref))
                todo.append((name, ref))
    todo.sort(key=lambda item: _fetched.get(_key(item[1]), 0))  # least recently fetched first, so none starves
    gate = asyncio.Semaphore(FETCH_CONCURRENCY)

    async def one(name, ref):
        async with gate:
            return name, await _fetch(ref)

    tasks = [asyncio.ensure_future(one(n, r)) for n, r in todo]
    if tasks:
        await asyncio.wait(tasks, timeout=LISTED_BUDGET)
    for task in tasks:
        if not task.done():
            task.cancel()  # unfinished PRs keep their last summaries until a later cycle
        elif not task.cancelled() and task.exception() is None and task.result()[1]:
            name, found = task.result()
            _fetched[_key("%s#%d" % (found["repository"]["nameWithOwner"], found["number"]))] = time.time()
            matched.setdefault(name, []).append({**summary(found), "listed": True})
    return wanted


async def _fetch(ref):
    """The GraphQL node of the PR REF ("owner/repo#N"), or None when it cannot be read."""
    repo, number = ref.rsplit("#", 1)
    owner_name, name = repo.split("/")
    try:
        out = await environments.run(["gh", "api", "graphql", "-f", "query=" + PR_QUERY, "-f", "owner=" + owner_name,
                                      "-f", "name=" + name, "-F", "number=" + number], timeout=FETCH_TIMEOUT)
        return json.loads(out)["data"]["repository"]["pullRequest"]
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, asyncio.TimeoutError):
        return None


def _kept(old, current, wanted):
    """The PRs of an earlier pass that this one did not return and still shows: a merged one that left the query
    window, and a listed one whose fetch failed (a listed one that was merged only because it was listed goes
    when it comes off the list)."""
    seen = {_key(s["ref"]) for s in current}
    entries = old.get("prs") or [old] if isinstance(old, dict) and old.get("ref") else []
    keep = []
    for pr in entries:
        if not isinstance(pr, dict) or _key(pr.get("ref", "")) in seen:
            continue
        listed_now = _key(pr["ref"]) in wanted
        if listed_now or (pr.get("state") == "MERGED" and not pr.get("listed")):
            keep.append(pr)
    return keep


def _provenance(old, items):
    """ITEMS with `listed` dropped from a PR the last pass had matched on its own: listing it too must not make it
    go when it comes off the list."""
    entries = old.get("prs") or [old] if isinstance(old, dict) and old.get("ref") else []
    own = {_key(p["ref"]) for p in entries if isinstance(p, dict) and p.get("ref") and not p.get("listed")}
    return [{k: v for k, v in s.items() if k != "listed"} if s.get("listed") and _key(s["ref"]) in own else s
            for s in items]


def _write_status(rt, matched, wanted):
    """Write pr-status.json: session -> summary of its best PR, with every PR of the session under `prs`.
    Each PR is reconciled by its ref against the last pass (see _kept)."""
    try:
        old = json.loads(_status_path().read_text())
    except (OSError, ValueError):
        old = {}
    result = {}
    for name in list(rt.sessions):
        items = _provenance(old.get(name), matched.get(name, []))
        items = items + _kept(old.get(name), items, wanted.get(name, set()))
        if items:
            result[name] = _with_all(items)
    text = json.dumps(result, sort_keys=True)
    if text != json.dumps(old, sort_keys=True):
        store._atomic_write(str(_status_path()), text)


def _load():
    try:
        return json.loads(_state_path().read_text())
    except (OSError, ValueError):
        return {}


def _failed_checks(pr):
    commit = (pr["commits"]["nodes"] or [{}])[0].get("commit") or {}
    rollup = commit.get("statusCheckRollup") or {}
    names = []
    for node in rollup.get("contexts", {}).get("nodes", []):
        if node.get("conclusion") in FAILED:
            names.append(node["name"])
        elif node.get("state") in FAILED:
            names.append(node["context"])
    return commit.get("oid", ""), sorted(names)


async def _git(cwd, *args):
    try:
        return (await environments.run(["git", "-C", cwd, *args])).decode().strip()
    except (RuntimeError, OSError, asyncio.TimeoutError):
        return ""


def _repo_of(url):
    url = url.removesuffix(".git").replace(":", "/")
    return "/".join(url.split("/")[-2:]).lower()


async def owner(rt, pr):
    """The session that owns PR, or None."""
    local = {n: e for n, e in rt.sessions.items() if e["target"]["type"] == "local"}
    for name in rt.sessions:
        url = store.public_view_url(name)
        if url and re.search(re.escape(url) + r"(?![\w-])", pr["body"] or ""):
            return name
    repo = pr["repository"]["nameWithOwner"].lower()
    for name, entry in local.items():
        if await _git(entry["cwd"], "rev-parse", "--abbrev-ref", "HEAD") != pr["headRefName"]:
            continue
        if _repo_of(await _git(entry["cwd"], "remote", "get-url", "origin")) == repo:
            return name
    for name, entry in rt.sessions.items():
        if entry["target"]["type"] == "local" or entry["connection"] != "connected":
            continue
        remote = rt.remotes.get(name)
        try:
            seen = await remote.call({"operation": "checkout", "cwd": entry["cwd"]}) if remote else {}
        except (ValueError, RuntimeError, OSError, asyncio.TimeoutError):
            continue  # a helper without the operation, or briefly unreachable: no match
        if seen.get("branch") == pr["headRefName"] and _repo_of(seen.get("repo", "")) == repo:
            return name
    return None


def pr_for(session):
    """"owner/repo#N" of the PR the watcher last matched to SESSION, preferring an open one; None if unknown.
    Reads only the watcher's stored state, so it makes no GitHub calls."""
    mine = [(ref, st) for ref, st in _load().items() if st.get("session") == session]
    mine.sort(key=lambda item: bool(item[1].get("merged")), reverse=True)  # open ones sort last
    return mine[-1][0] if mine else None


async def _send(rt, session, kind, body, pane=None):
    try:
        pane = pane or message_router._primary_pane(rt, session)
        await message_router._route(rt, SENDER, session, pane, kind, body)
    except ValueError as exc:
        print("pr_watcher: %s: %s" % (session, exc), file=sys.stderr)


def _log(rt, session, type, **fields):
    """One event in SESSION's log and, naming it as the child, in its live parent's log.
    The parent learns of it from the digest (messages.digest_due), never from a message per event."""
    try:
        events.append(session, type, **fields)
        link = message_router._parent(session)
        parent = message_router._split(link)[0] if link else None
        if parent in rt.sessions:
            events.append(parent, type, child=session, **fields)
    except (OSError, ValueError) as exc:
        print("pr_watcher: %s: could not log %s: %s" % (session, type, exc), file=sys.stderr)


def _journal_pr(rt, session, ref, pr, stage):
    """Keep SESSION's journal entry for the PR at STAGE, so its badge follows the PR with no agent action.
    Runs on every pass, not only on a transition: it writes only when the entry is missing or behind,
    so a PR tracked before the journal, an agent entry added since, or a failed write catch up."""
    if session not in rt.sessions:
        return
    try:
        journal.sync_pr(session, ref, pr["url"], pr["title"], stage)
    except (OSError, ValueError) as exc:
        print("pr_watcher: %s: could not update the journal for %s: %s" % (session, ref, exc), file=sys.stderr)


async def _handle(rt, pr, seen, session):
    """Send what is new about PR into SEEN (its stored state); returns the new state."""
    ref = "%s#%d" % (pr["repository"]["nameWithOwner"], pr["number"])
    first = not seen
    reviews = [r for r in pr["reviews"]["nodes"] if r["state"] in REVIEW_STATES]
    oid, failed = _failed_checks(pr)
    stage = summary(pr)["lifecycle"]
    state = {"session": session, "merged": bool(pr["merged"]), "reviews": sorted(r["id"] for r in reviews),
             "failed": {"sha": oid, "names": failed}, "lifecycle": stage}
    # A PR seen for the first time is news only when it was opened (or merged) after we started,
    # so a deploy or lost state file doesn't replay old transitions; state stored before
    # lifecycles were tracked seeds silently too.
    known = "lifecycle" in seen or (not seen and (_created_since_start(pr) or _merged_since_start(pr)))
    if known and seen.get("lifecycle") != stage:
        _log(rt, session, "pr", ref=ref, url=pr["url"], title=pr["title"],
             **{"from": seen.get("lifecycle"), "to": stage})
    _journal_pr(rt, session, ref, pr, stage)
    if pr["merged"]:
        if not seen.get("merged") and (seen or _merged_since_start(pr)):
            text = "%s merged: %s (%s)" % (ref, pr["title"], pr["url"])
            await _send(rt, session, "github", text + ". Run the post-merge skill.")
        return state
    if not first:
        for review in reviews:
            if review["id"] not in seen.get("reviews", []):
                who = (review.get("author") or {}).get("login", "someone")
                await _send(rt, session, "review", "%s %s %s: %s" % (who, REVIEW_STATES[review["state"]], ref, pr["url"]))
        old = seen.get("failed", {})
        new = [n for n in failed if old.get("sha") != oid or n not in old.get("names", [])]
        if new:
            await _send(rt, session, "blocker", "Failed checks on %s: %s (%s)" % (ref, ", ".join(new), pr["url"]))
    return state


def merge_policy(rt, session):
    """The merge policy of SESSION's live parent (its PM), set on the PM page; "off" without one."""
    try:
        link = message_router._parent(session)
        parent = message_router._split(link)[0] if link else None
        return store.read_meta(parent)["merge_policy"] if parent in rt.sessions else "off"
    except (OSError, ValueError):
        return "off"


def merge_args(pr):
    """The method flag, and for a squash or merge commit an explicit message: "<title> (#N)" and the
    PR body without attribution trailers, so GitHub never builds one from the branch's commits.
    The repository's default method, else squash (never a merge commit by accident)."""
    flag = MERGE_FLAGS.get(pr["repository"].get("viewerDefaultMergeMethod"), "--squash")
    if flag == "--rebase":
        return [flag]
    lines = [line for line in (pr.get("body") or "").replace("\r\n", "\n").split("\n") if not TRAILER_RE.match(line)]
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return [flag, "--subject", "%s (#%d)" % (pr["title"], pr["number"]), "--body", body]


async def _apply_policy(rt, pr, state, seen, session):
    """Merge PR, or enable GitHub auto-merge, when its PM's policy says so. One try per head commit:
    a refusal (branch protection, a merge queue, missing rights) is logged for the digest and
    not tried again until the branch moves or the policy changes. Returns the merge record to keep."""
    record = seen.get("merge")
    policy, stage, sha = merge_policy(rt, session), state["lifecycle"], state["failed"]["sha"]
    if policy == "auto-merge":
        due = stage not in ("draft", "merged", "closed") and not pr.get("autoMergeRequest")
    elif policy == "merge-when-ready":
        due = stage == "merge_ready"
    else:
        due = False
    if not due or (record and record.get("sha") == sha and record.get("policy") == policy):
        return record
    argv = ["gh", "pr", "merge", pr["url"], *merge_args(pr)] + (["--auto"] if policy == "auto-merge" else [])
    ref = "%s#%d" % (pr["repository"]["nameWithOwner"], pr["number"])
    try:
        await environments.run(argv, timeout=60)
    except (RuntimeError, OSError, asyncio.TimeoutError) as exc:
        reason = next((line.strip() for line in str(exc).splitlines() if line.strip()), "gh failed")[:300]
        _log(rt, session, "pr_merge", ref=ref, url=pr["url"], policy=policy, result="refused",
             summary="merge refused: " + reason)
        return {"sha": sha, "policy": policy, "result": "refused", "error": reason}
    result = "enabled" if policy == "auto-merge" else "merged"
    _log(rt, session, "pr_merge", ref=ref, url=pr["url"], policy=policy, result=result,
         summary="auto-merge enabled" if result == "enabled" else "merged by the merge policy")
    return {"sha": sha, "policy": policy, "result": result}


async def cycle(rt):
    """One watcher pass over the user's recent PRs, then the work items' cached titles and states."""
    try:
        await _cycle(rt)
    finally:
        await work_items.refresh()


async def _cycle(rt):
    global _warned
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - MERGED_WINDOW))
    query = "is:pr author:@me sort:updated-desc (is:open OR closed:>=%s)" % since  # closed: merged or not
    try:
        out = await environments.run(["gh", "api", "graphql", "-f", "query=" + QUERY, "-f", "q=" + query], timeout=30)
        prs = [p for p in json.loads(out)["data"]["search"]["nodes"] if p]
    except (RuntimeError, OSError, ValueError, KeyError, asyncio.TimeoutError) as exc:
        if not _warned:
            print("pr_watcher: gh query failed: %s" % exc, file=sys.stderr)
            _warned = True
        return
    _warned = False
    stored = _load()
    result = dict(stored)
    matched = {}
    for pr in prs:
        ref = "%s#%d" % (pr["repository"]["nameWithOwner"], pr["number"])
        session = await owner(rt, pr)
        if not session:
            continue
        matched.setdefault(session, []).append(summary(pr))
        seen = stored.get(ref, {})
        result[ref] = await _handle(rt, pr, seen, session)
        merge = await _apply_policy(rt, pr, result[ref], seen, session)
        if merge:
            result[ref]["merge"] = merge
    wanted = await _listed(rt, matched)
    _write_status(rt, matched, wanted)
    if result != stored:
        store._atomic_write(str(_state_path()), json.dumps(result))
