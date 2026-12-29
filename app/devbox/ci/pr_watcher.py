"""Tell sessions about their PR's events: merged, reviewed, failed checks, and CI finishing for a wait.

One `gh api graphql` request per cycle with the runtime's own `gh` auth: two searches, the open PRs and those
closed within MERGED_WINDOW. A PR belongs to the session whose view URL is in the PR body, else the one whose
cwd has the PR's repository and head branch checked out, read once per session per cycle. Remote sessions report
their checkout when the watcher asks the helper; messages reach them through the router.
While an agent waits on CI (ci_waits), wait_cycle polls the waited PRs every WAIT_TICKS and ends each wait
with one message.
"""
import asyncio
import calendar
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path

from devbox.ci import ci_waits
from devbox.ci import github_health
from devbox.ci import pr_approvals
from devbox.store import devbox_store as store
from devbox.store import environments
from devbox.store import events
from devbox.widgets import journal
from devbox.messaging import message_router
from devbox.messaging import messages
from devbox.store import work_items

CYCLE_TICKS = 60
WAIT_TICKS = 15  # the fast poll of the PRs agents wait on
MERGED_WINDOW = 24 * 3600
SENDER = {"session": "devbox", "pane": None}
COMMIT_FIELDS = """oid statusCheckRollup { state
    contexts(first: 50) { nodes { __typename
      ... on CheckRun { name status conclusion detailsUrl completedAt }
      ... on StatusContext { context state targetUrl createdAt } } } }"""
PR_FIELDS = """
  number title url body viewerDidAuthor headRefName baseRefName merged state mergedAt createdAt isDraft reviewDecision mergeable updatedAt
  mergeCommit { oid }
  autoMergeRequest { enabledAt }
  closingIssuesReferences(first: 1) { nodes { number title state url repository { nameWithOwner }
    blockedBy(first: 10) { nodes { number repository { nameWithOwner } } }
    blocking(first: 10) { nodes { number repository { nameWithOwner } } }
    parent { number title url repository { nameWithOwner } } } }
  repository { nameWithOwner viewerDefaultMergeMethod }
  reviews(last: 10) { nodes { id state author { login } } }
  commits(last: 1) { nodes { commit { """ + COMMIT_FIELDS + """ } } }
"""
# Two plain searches, not one `(is:open OR closed:>=DATE)`: GitHub's issue search returns nothing for an OR group.
SEARCH = """search(query: $%s, type: ISSUE, first: 50) { nodes { ... on PullRequest {""" + PR_FIELDS + """} } }"""
QUERY = "query($open: String!, $closed: String!) { open: %s closed: %s }" % (SEARCH % "open", SEARCH % "closed")
# One PR by ref, for the PRs a session lists in its meta that the author/branch search did not return.
PR_QUERY = """
query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) {
  pullRequest(number: $number) {""" + PR_FIELDS + """} } }
"""
# One commit by SHA, branch or tag, for a CI wait on a commit. `_fetch_commit` asks for REV^{commit}, which
# peels a tag, or a chain of annotated tags, to its commit.
COMMIT_QUERY = """
query($owner: String!, $name: String!, $rev: String!) { repository(owner: $owner, name: $name) {
  object(expression: $rev) { ... on Commit { """ + COMMIT_FIELDS + """ } } } }
"""
LIFECYCLES = ("draft", "ready", "checks_failed", "changes_requested", "approved", "merge_ready", "merged", "closed")
MERGE_FLAGS = {"SQUASH": "--squash", "MERGE": "--merge", "REBASE": "--rebase"}
OK_POLICY = "merge-on-pm-ok"  # merge_ready, and the PM's OK on the head commit (merge_ok)
SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")
# A head just pushed has no checks until CI registers them, which looks the same as a repository without CI. So under
# OK_POLICY such a head merges only once the OK is this old: the OK was given on the head, so the push is older still.
NO_CHECKS_GRACE = 5 * 60
# Lines that never go into a merge message: agent attribution trailers and footers.
TRAILER_RE = re.compile(r"^\s*(co-authored-by:|claude-session:|🤖 generated with|https://claude\.ai/code/session_)", re.I)
FAILED = {"FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "ERROR", "ACTION_REQUIRED", "STALE"}
CANCELLED = "CANCELLED"  # superseded by a newer run, or GitHub had no runner: not a verdict on the code
PENDING_STATUSES = {"PENDING", "EXPECTED"}
WAIT_BUDGET = 120  # seconds for one fast CI-wait poll, fetches and log tails included
LOG_READ_BYTES = 256 * 1024  # of a job log only its end is read: the failure lines are near it
DELIVERY_GRACE = 3600  # a finished wait whose message cannot be delivered is retried this long past its deadline
JOB_URL_RE = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/actions/runs/\d+/job/(\d+)")
LOG_STAMP_RE = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
LOG_JOBS, LOG_LINES, LOG_LINE_CHARS, LOG_JOB_CHARS = 3, 12, 200, 800
CI_ENDS = {"ci": ("passed", "cancelled", "failed"), "green": ("passed",), "red": ("failed",)}
WAITED_FOR = {"ci": "CI", "green": "green CI", "red": "a failed check", "merged": "a merge"}
RUN_FIELDS = "databaseId,status,conclusion,createdAt,startedAt,updatedAt,url,displayTitle,headBranch,workflowName"
RUN_LOOKBACK = 5 * 60  # a run created this long before its watch began still counts: the push came first
RUN_CONCLUSIONS = {"success": "succeeded", "failure": "failed", "cancelled": "was cancelled",
                   "timed_out": "timed out", "startup_failure": "failed to start", "action_required": "needs approval"}
REVIEW_STATES = {"CHANGES_REQUESTED": "requested changes on", "COMMENTED": "commented on",
                 "APPROVED": "approved"}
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


def _issue_links(issue):
    """The closing issue's dependencies as [{type: blocks|blocked_by, key: owner/repo#n}], from the
    same query (the first 10 each way), so the graph view can draw them without another call."""
    links = []
    for field, kind in (("blocking", "blocks"), ("blockedBy", "blocked_by")):
        for node in ((issue.get(field) or {}).get("nodes") or []):
            if isinstance(node, dict) and node.get("number") and (node.get("repository") or {}).get("nameWithOwner"):
                links.append({"type": kind, "key": "%s#%d" % (node["repository"]["nameWithOwner"], node["number"])})
    return links


def _issue_parent(issue):
    """The closing issue's sub-issue parent (its epic) as a work item, or None: from the same query, so the
    graph can group by epic without another call."""
    parent = issue.get("parent")
    if not (isinstance(parent, dict) and parent.get("number") and (parent.get("repository") or {}).get("nameWithOwner")):
        return None
    return {"provider": "github", "key": "%s#%d" % (parent["repository"]["nameWithOwner"], parent["number"]),
            "title": parent.get("title") or "", "url": parent.get("url") or ""}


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
                 "title": closing.get("title") or "", "state": closing.get("state") or "", "links": _issue_links(closing),
                 "parent": _issue_parent(closing)}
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
CHECKOUT_BUDGET = 20  # seconds for reading every session's checkout in one cycle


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
    Fetches run a few at a time within a time budget; returns (wanted, found): session -> the listed refs
    (lowercase), so a PR whose fetch failed keeps its last summary and a PR taken off the list goes, and the
    (session, node) pairs that were read, for _handle_listed."""
    wanted, todo, found = {}, [], []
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
            name, node = task.result()
            _fetched[_key("%s#%d" % (node["repository"]["nameWithOwner"], node["number"]))] = time.time()
            matched.setdefault(name, []).append({**summary(node), "listed": True})
            found.append((name, node))
    return wanted, found


async def _handle_listed(rt, found, stored, result, handled, fetched):
    """Run _handle, so the PR logs its lifecycle and finished head, on each listed PR FOUND by _listed, as on a
    searched one: the session listed it because it is its PR, whoever opened it. A PR in HANDLED (matched by the
    search, or listed by an earlier session) is skipped, so it has one owner per pass. The merge policy never
    runs on a listed PR."""
    for name, node in found:
        ref = "%s#%d" % (node["repository"]["nameWithOwner"], node["number"])
        if _key(ref) in handled or name not in rt.sessions:
            continue
        handled.add(_key(ref))
        result[ref] = await _handle(rt, node, stored.get(ref, {}), name, fetched)


MISSING = object()  # a PR or repository GitHub says does not exist (or this auth cannot see)


GH_ERRORS = (RuntimeError, OSError, ValueError, asyncio.TimeoutError)


async def _gh_json(argv, timeout):
    """gh's JSON output for ARGV, with how the call went noted on github_health's `api` channel. Raises what
    environments.run raises, or ValueError for output that is not JSON."""
    try:
        data = json.loads(await environments.run(argv, timeout=timeout))
    except GH_ERRORS as exc:
        github_health.note("api", exc)
        raise
    github_health.note("api")
    return data


def _unread(exc, missing):
    """(node, failure) for a read that raised EXC: MISSING when GitHub says the thing does not exist, else None
    with why it could not be read."""
    failure = github_health.classify(exc)
    return (missing if failure is None else None), failure


async def _fetch_pr(ref, missing=None):
    """(node, failure) for the PR REF ("owner/repo#N"): its GraphQL node, or None with why it could not be read;
    MISSING with no failure when GitHub says there is no such PR or repository, so a CI wait on it ends at once."""
    repo, number = ref.rsplit("#", 1)
    owner_name, name = repo.split("/")
    try:
        data = await _gh_json(["gh", "api", "graphql", "-f", "query=" + PR_QUERY, "-f", "owner=" + owner_name,
                               "-f", "name=" + name, "-F", "number=" + number], FETCH_TIMEOUT)
        return data["data"]["repository"]["pullRequest"], None
    except GH_ERRORS as exc:
        return _unread(exc, missing)
    except (KeyError, TypeError):
        return None, {"kind": "error", "reason": "unexpected answer from GitHub"}


async def _fetch(ref, missing=None):
    """The GraphQL node of the PR REF, or None when it cannot be read (MISSING instead, see _fetch_pr)."""
    return (await _fetch_pr(ref, missing))[0]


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


def _checkout_readable(rt, name, entry):
    """True for a local session, and for a remote one while its helper is connected."""
    return entry["target"]["type"] == "local" or (entry["connection"] == "connected" and name in rt.remotes)


async def _checkout(rt, name, entry):
    """(repo, branch) checked out in the cwd of session NAME, or None: git for a local session, its helper for a
    remote one. A helper without the operation, or briefly unreachable, is no match, not a disconnect."""
    if entry["target"]["type"] == "local":
        branch = await _git(entry["cwd"], "rev-parse", "--abbrev-ref", "HEAD")
        return (_repo_of(await _git(entry["cwd"], "remote", "get-url", "origin")), branch) if branch else None
    try:
        seen = await rt.remotes[name].call({"operation": "checkout", "cwd": entry["cwd"]})
    except (KeyError, ValueError, RuntimeError, OSError, asyncio.TimeoutError):
        return None
    return _repo_of(seen.get("repo", "")), seen.get("branch")


async def _checkouts(rt):
    """{session: (repo, branch)} for the sessions whose checkout could be read, local ones first: one read per
    session per pass, whatever the number of PRs. Reads run a few at a time within CHECKOUT_BUDGET. One still
    running then is not cancelled, since a cancelled helper call would leave its answer owed on the control
    connection; its own timeout ends it, and its session matches no PR this pass."""
    order = sorted(rt.sessions.items(), key=lambda item: item[1]["target"]["type"] != "local")
    gate = asyncio.Semaphore(FETCH_CONCURRENCY)

    async def one(name, entry):
        async with gate:
            return name, await _checkout(rt, name, entry)

    tasks = [asyncio.ensure_future(one(n, e)) for n, e in order if _checkout_readable(rt, n, e)]
    if tasks:
        await asyncio.wait(tasks, timeout=CHECKOUT_BUDGET)
    done = [t.result() for t in tasks if t.done() and not t.cancelled() and t.exception() is None]
    return {name: seen for name, seen in done if seen}


def owner(rt, pr, checkouts):
    """The session that owns PR, or None: the one whose view URL is in the PR body, else the one with the PR's
    repository and head branch checked out (CHECKOUTS, from _checkouts)."""
    for name in rt.sessions:
        url = store.public_view_url(name)
        if url and re.search(re.escape(url) + r"(?![\w-])", pr["body"] or ""):
            return name
    wanted = (pr["repository"]["nameWithOwner"].lower(), pr["headRefName"])
    return next((name for name, seen in checkouts.items() if seen == wanted and name in rt.sessions), None)


def pr_for(session, uid=""):
    """"owner/repo#N" of the PR the watcher last matched to SESSION, preferring an open one; None if unknown.
    With UID, only a PR recorded for exactly that session uid counts, so a session reusing the name does not
    default to its predecessor's PR. Reads only the watcher's stored state, so it makes no GitHub calls."""
    mine = [(ref, st) for ref, st in _load().items()
            if st.get("session") == session and (not uid or st.get("uid") == uid)]
    mine.sort(key=lambda item: not item[1].get("merged") and item[1].get("lifecycle") != "closed")  # open ones last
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
    except (OSError, ValueError) as exc:
        print("pr_watcher: %s: could not log %s: %s" % (session, type, exc), file=sys.stderr)
        return
    _log_to_parent(rt, session, type, **fields)


def _log_to_parent(rt, session, type, **fields):
    """One event in SESSION's live parent's log, naming SESSION as the child."""
    try:
        link = message_router._parent(session)
        parent = message_router._split(link)[0] if link else None
        if parent in rt.sessions:
            events.append(parent, type, child=session, **fields)
    except (OSError, ValueError) as exc:
        print("pr_watcher: %s: could not log %s to its parent: %s" % (session, type, exc), file=sys.stderr)


def _finished_head(pr):
    """The head SHA of PR while it is open, out of draft and green (or has no checks), else None. The child's work is
    then done from its side, so devbox reports it finished, once per head: the stored `finished` keeps the last one
    reported, so a re-run of the same commit says nothing. State stored before the field seeds it silently."""
    info = summary(pr)
    if info["state"] != "OPEN" or info["draft"] or info["checks"] not in (None, "SUCCESS"):
        return None
    return _head(pr).get("oid") or None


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


RELEASES_URL = "repos/%s/releases?per_page=%d&page=%d"
RELEASES_PER_PAGE, RELEASES_PAGES = 30, 4  # a backlog of up to 120 releases is read before a PR is given up on
RELEASES_BUDGET = 60  # seconds for all release reads of one pass
RELEASE_LINE_RE = re.compile(r"\(#(\d+)\)\s*$", re.M)
_attempted = {}  # repo -> when its releases were last read
_released = {}  # ref -> tag of the PRs journalled as released, merged into the stored state by the next cycle


def _uid(session):
    try:
        return store.read_meta(session).get("uid") or ""
    except (OSError, ValueError):
        return ""


async def _releases(repo, wanted):
    """The releases of REPO, newest first, read page by page until every PR number in WANTED is listed or the
    pages run out; what was read so far when a page cannot be read (retried next pass)."""
    found = []
    for page in range(1, RELEASES_PAGES + 1):
        try:
            out = await environments.run(["gh", "api", RELEASES_URL % (repo, RELEASES_PER_PAGE, page)],
                                         timeout=FETCH_TIMEOUT)
            page_items = json.loads(out)
            batch = [r for r in page_items if isinstance(r, dict) and not r.get("draft")]
        except (RuntimeError, OSError, ValueError, asyncio.TimeoutError):
            break
        found += batch
        if len(page_items) < RELEASES_PER_PAGE or wanted <= set().union(*(_release_prs(r) for r in found)):
            break
    return found


def _release_prs(release):
    """The PR numbers a release body lists: the "(#N)" that ends a line, as scripts/release.sh writes it, so a
    number inside a title (`Revert "Journal (#5)" (#6)`) is not a PR the release shipped."""
    return {int(n) for n in RELEASE_LINE_RE.findall(release.get("body") or "")}


def _unreleased(rt, now):
    """(ref, session, uid) of each stored PR merged within the window whose live session has no release for it yet."""
    return [(ref, st["session"], st.get("uid", "")) for ref, st in _load().items()
            if st.get("merged") and not st.get("released") and ref not in _released
            and st["session"] in rt.sessions and now - st.get("merged_at", 0) < MERGED_WINDOW]


def _journal_release(rt, session, uid, ref, release):
    """Add the release entry to SESSION's journal, once per release, naming the PR REF. False when the session
    is gone or its name now belongs to another session (UID differs), or the write failed."""
    if session not in rt.sessions or _uid(session) != uid:
        return False
    try:
        journal.sync_release(session, ref, release["tag_name"], release["html_url"])
        return True
    except (OSError, ValueError, KeyError) as exc:
        print("pr_watcher: %s: could not journal release %s: %s" % (session, release.get("tag_name"), exc),
              file=sys.stderr)
        return False


async def release_cycle(rt, now=None):
    """Give each session whose merged PR shipped in a GitHub release a `release` journal entry. Runs beside the
    poll loop, not in it: the repositories are read a few at a time within RELEASES_BUDGET, so a slow one
    delays neither the others nor the poll."""
    todo = {}
    for item in _unreleased(rt, now or time.time()):
        todo.setdefault(item[0].rsplit("#", 1)[0], []).append(item)
    gate = asyncio.Semaphore(FETCH_CONCURRENCY)
    order = sorted(todo, key=lambda repo: _attempted.get(repo, 0))  # least recently read first, so none starves

    async def one(repo, items):
        async with gate:
            _attempted[repo] = time.time()
            releases = await _releases(repo, {int(ref.rsplit("#", 1)[1]) for ref, _, _ in items})
        for ref, session, uid in items:
            number = int(ref.rsplit("#", 1)[1])
            release = next((r for r in releases if number in _release_prs(r)), None)
            if release and _journal_release(rt, session, uid, ref, release):
                _released[ref] = release["tag_name"]

    tasks = [asyncio.ensure_future(one(r, i)) for r, i in ((r, todo[r]) for r in order)]
    if tasks:
        await asyncio.wait(tasks, timeout=RELEASES_BUDGET)
    for task in tasks:
        if not task.done():
            task.cancel()


async def _handle(rt, pr, seen, session, fetched=None):
    """Send what is new about PR into SEEN (its stored state); returns the new state. FETCHED is when PR was read,
    so a told record made after that is not pruned by this older view."""
    ref = "%s#%d" % (pr["repository"]["nameWithOwner"], pr["number"])
    first = not seen
    reviews = [r for r in pr["reviews"]["nodes"] if r["state"] in REVIEW_STATES]
    oid, failed = _failed_checks(pr)
    stage = summary(pr)["lifecycle"]
    state = {"session": session, "merged": bool(pr["merged"]), "reviews": sorted(r["id"] for r in reviews),
             "failed": {"sha": oid, "names": failed}, "lifecycle": stage}
    # The UID of the session that first owned the PR stays, so a name reused later does not inherit its releases.
    keep = seen["uid"] if seen.get("session") == session and seen.get("uid") else live_uid(rt, session) or _uid(session)
    state["uid"], state["merged_at"] = keep, _epoch(pr["mergedAt"])
    if seen.get("released") or ref in _released:
        state["released"] = seen.get("released") or _released[ref]
    # A PR seen for the first time is news only when it was opened (or merged) after we started,
    # so a deploy or lost state file doesn't replay old transitions; state stored before
    # lifecycles were tracked seeds silently too.
    known = "lifecycle" in seen or (not seen and (_created_since_start(pr) or _merged_since_start(pr)))
    if known and seen.get("lifecycle") != stage:
        _log(rt, session, "pr", ref=ref, url=pr["url"], title=pr["title"],
             **_ok_event_fields(rt, session, ref, pr), **{"from": seen.get("lifecycle"), "to": stage})
    head = _finished_head(pr)
    state["finished"] = head or seen.get("finished")
    if known and (first or "finished" in seen) and head and head != seen.get("finished"):
        _log_to_parent(rt, session, "child_finished", child_uid=state["uid"], ref=ref, url=pr["url"], title=pr["title"], sha=head)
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
        ci_waits.settle_told(ref, oid, failed, fetched or time.time())
        old, told = seen.get("failed", {}), ci_waits.told(ref, oid)
        new = [n for n in failed if (old.get("sha") != oid or n not in old.get("names", [])) and n not in told]
        if new and ci_waits.waiting(session, ref):
            state["failed"]["names"] = [n for n in failed if n not in new]  # still news if the wait is cancelled
        elif new:
            await _send(rt, session, "blocker", "Failed checks on %s: %s (%s)" % (ref, ", ".join(new), pr["url"]))
    return state


# --- CI waits -----------------------------------------------------------------

def _check(node):
    """One check of the head commit: name, link, whether it is done and failed, and when it finished (0 if unknown)."""
    if node.get("__typename") == "StatusContext":
        state = node.get("state")
        return {"name": node.get("context", ""), "url": node.get("targetUrl") or "",
                "done": state not in PENDING_STATUSES, "failed": state in FAILED, "cancelled": False,
                "at": _epoch(node.get("createdAt"))}
    conclusion = node.get("conclusion")
    done = node.get("status") == "COMPLETED" if node.get("status") else conclusion is not None
    return {"name": node.get("name", ""), "url": node.get("detailsUrl") or "", "done": done,
            "failed": conclusion in FAILED, "cancelled": conclusion == CANCELLED,
            "at": _epoch(node.get("completedAt"))}


def _head(pr):
    return (pr["commits"]["nodes"] or [{}])[0].get("commit") or {}


def _rollup_failed(overall, cancelled):
    """True when the rollup's own state is a failure no listed cancelled check explains: GitHub rolls a cancelled
    check up as FAILURE, so it covers a failed check past the first 50 only while nothing listed was cancelled."""
    return overall == "ERROR" or (overall == "FAILURE" and not cancelled)


def ci_state(commit):
    """{sha, state, checks, failed, cancelled, running, finished_at} for COMMIT. FINISHED_AT is when the newest
    done check finished, 0 when unknown. STATE is failed as soon as one check fails, so
    a wait wakes the agent without the slower checks; cancelled once the rest is done and a check was cancelled
    but none failed; none while the commit has no checks yet. The rollup's own state covers checks past the first
    50 that the query lists."""
    rollup = commit.get("statusCheckRollup") or {}
    checks = [_check(n) for n in (rollup.get("contexts") or {}).get("nodes") or []]
    failed = [c for c in checks if c["failed"]]
    cancelled = [c for c in checks if c["cancelled"]]
    running = [c for c in checks if not c["done"]]
    overall = rollup.get("state")
    if failed or _rollup_failed(overall, cancelled):
        state = "failed"
    elif not checks:
        state = "none"
    elif running or overall in PENDING_STATUSES:
        state = "running"
    else:
        state = "cancelled" if cancelled else "passed"
    return {"sha": commit.get("oid", ""), "state": state, "checks": checks, "failed": failed,
            "cancelled": cancelled, "running": running,
            "finished_at": max((c["at"] for c in checks if c["done"]), default=0)}


def _settling(ci, now):
    """True when CI's pass or cancel is too fresh to trust: the newest check finished less than SETTLE ago, and
    GitHub creates some checks (a job that `needs` another, a second workflow) only after the first ones ran, so
    the ones not yet created cannot be seen. A failure is never held back; unknown times do not settle."""
    return (ci["state"] in ("passed", "cancelled") and 0 < ci["finished_at"]
            and now - ci["finished_at"] < ci_waits.SETTLE)


def _log_tail(text):
    """The lines of a job's raw log that say why it failed: up to its first ##[error] line, else its end."""
    lines = [ANSI_RE.sub("", LOG_STAMP_RE.sub("", line)).rstrip() for line in text.splitlines()]
    lines = [line for line in lines if line.strip() and not line.startswith(("##[group]", "##[endgroup]"))]
    first_error = next((i for i, line in enumerate(lines) if line.startswith("##[error]")), None)
    end = len(lines) if first_error is None else first_error + 1
    tail = "\n".join("  " + line[:LOG_LINE_CHARS] for line in lines[max(0, end - LOG_LINES):end])
    return tail[-LOG_JOB_CHARS:]


async def _job_log(url):
    """The failure lines of the GitHub Actions job at URL, read from the job's own log, which exists once the job
    finished even while the rest of its run goes on; "" for an unreadable log. A newer gh refuses to print the
    log's escape sequences without --allow-escape-sequences, an older one does not know the flag."""
    path = "repos/%s/actions/jobs/%s/logs" % JOB_URL_RE.match(url).groups()
    for argv in (["gh", "api", path, "--allow-escape-sequences"], ["gh", "api", path]):
        try:
            out = await environments.run_tail(argv, LOG_READ_BYTES, timeout=FETCH_TIMEOUT)
        except (RuntimeError, OSError, asyncio.TimeoutError):
            continue
        return await asyncio.to_thread(_log_tail, out.decode(errors="replace"))
    return ""


async def _failure_details(failed):
    """Each failed check's name and link, with the log tail of the first LOG_JOBS GitHub Actions jobs."""
    jobs = [c["url"] for c in failed if JOB_URL_RE.match(c["url"])][:LOG_JOBS]
    tails = dict(zip(jobs, await asyncio.gather(*(_job_log(url) for url in jobs))))
    blocks = []
    for check in failed:
        head = "%s: %s" % (check["name"], check["url"]) if check["url"] else check["name"]
        tail = tails.get(check["url"])
        blocks.append(head + ("\n" + tail if tail else ""))
    return "\n\n".join(blocks)


def _names(checks):
    return ", ".join(sorted({c["name"] for c in checks}))


def _canonical(pr):
    return "%s#%d" % (pr["repository"]["nameWithOwner"], pr["number"])


def _ended_text(ref, pr):
    """The message for a wait whose PR merged or closed. Sent to the owner too, though it gets the merged
    message: that may have gone out before the wait began."""
    return "%s was %s; stopped waiting for its CI (%s)" % (ref, "merged" if pr["merged"] else "closed", pr["url"])


def _merge_outcome(ref, wait, pr, now):
    """(ended, text) for a watch until PR merges: merged, closed without merging, or timed out."""
    if pr["merged"]:
        sha = (pr.get("mergeCommit") or {}).get("oid") or ""
        follow = "; `devbox wait-ci %s@%s` waits for the CI of its merge commit" % (ref.rsplit("#", 1)[0], sha) if sha else ""
        return True, "%s merged%s (%s)" % (ref, follow, pr["url"])
    if pr.get("state") == "CLOSED":
        return True, "%s was closed without merging (%s)" % (ref, pr["url"])
    return now >= wait["deadline"], _merge_timeout_text(ref, wait, pr["url"])


def _merge_timeout_text(ref, wait, url):
    hours = round((wait["deadline"] - wait["since"]) / 3600, 1)
    return "Stopped watching %s for a merge after %gh; it is still open (%s)" % (ref, hours, url)


async def _finished_text(ref, url, ci):
    """The message for a wait whose commit's CI passed, was cancelled or failed."""
    sha = ci["sha"][:7]
    if ci["state"] == "passed":
        return "CI passed on %s at %s: %d checks (%s)" % (ref, sha, len(ci["checks"]), url)
    if ci["state"] == "cancelled":
        return "CI cancelled on %s at %s: %s (%s)" % (ref, sha, _names(ci["cancelled"]), url)
    still = " (%d still running)" % len(ci["running"]) if ci["running"] else ""
    names = _names(ci["failed"]) or "a check past the first 50"
    head = "CI failed on %s at %s: %s%s (%s)" % (ref, sha, names, still, url)
    return head + ("\n\n" + await _failure_details(ci["failed"]) if ci["failed"] else "")


def _timeout_text(ref, wait, ci, url):
    hours = round((wait["deadline"] - wait["since"]) / 3600, 1)
    waited = WAITED_FOR[ci_waits.until(wait)]
    if _never_read(wait, ci):
        return "Stopped waiting for %s on %s after %gh: could not read it from GitHub (%s) (%s)" % (
            waited, ref, hours, wait["unread"], url)
    names = _names(ci["running"]) if ci and ci["running"] else (ci is None and wait.get("running")) or ""
    running = " with %s still running" % names if names else ""
    verdict = _verdict(ci) if ci else wait.get("verdict", "")
    return "Stopped waiting for %s on %s after %gh%s%s (%s)" % (waited, ref, hours, running, verdict, url)


def _verdict(ci):
    """What a green or red watch that timed out last read, when it was a verdict it was not waiting for."""
    if not ci or ci["state"] not in ("passed", "failed", "cancelled"):
        return ""
    return "; CI %s at %s" % (ci["state"], ci["sha"][:7]) + (": " + _names(ci["failed"]) if ci["failed"] else "")


def _never_read(wait, ci):
    """True when no read of WAIT's PR or commit worked in its whole life and one at least said why: the first
    read that works pins the wait's SHA."""
    return ci is None and not wait.get("sha") and bool(wait.get("unread"))


def _unreadable_text(ref, failure, url):
    """The message for a wait that gh cannot read and will not until someone acts: logged out, token refused,
    no gh."""
    return "Stopped waiting for CI on %s: %s (%s)" % (ref, github_health.advice(failure), url)


def _note_unread(session, wait, failure):
    """Keep why WAIT's last read failed, so a wait that never reads its PR can say why when it times out."""
    if not failure or wait.get("unread") == failure["reason"]:
        return wait
    wait = {**wait, "unread": failure["reason"]}
    ci_waits.update(session, wait)
    return wait


def _follow_head(session, wait, ci, now):
    """WAIT moved to the PR's current head commit, so a push while waiting waits for the new commit's CI.
    A commit wait is pinned here the first time: later fetches name its SHA, so it never moves."""
    if wait.get("sha") == ci["sha"]:
        return wait
    wait = {**wait, "sha": ci["sha"], "sha_since": now}
    ci_waits.update(session, wait)
    return wait


def _note_running(session, wait, ci):
    """Keep the names of the checks still running on WAIT, and for a green or red watch the verdict it is not
    waiting for, so a wait that times out before its next fetch can say what it was waiting for."""
    kept = {"running": _names(ci["running"]), **({"verdict": _verdict(ci)} if ci_waits.until(wait) != "ci" else {})}
    if all(wait.get(k, "") == v for k, v in kept.items()):
        return wait
    wait = {**wait, **kept}
    ci_waits.update(session, wait)
    return wait


async def _ci_outcome(ref, wait, ci, url, now):
    """(ended, text) once the wait's commit is known: CI reached a state the wait's `until` ends on (wait-ci: it
    passed, was cancelled or failed; green: passed; red: failed), no checks after the grace, or timed out."""
    if ci["state"] in CI_ENDS[ci_waits.until(wait)] and not _settling(ci, now):
        return True, await _finished_text(ref, url, ci)
    if ci["state"] == "none" and now - wait.get("sha_since", wait["since"]) >= ci_waits.NO_CHECKS_GRACE:
        return True, "No checks reported on %s at %s; nothing to wait for (%s)" % (ref, ci["sha"][:7], url)
    return now >= wait["deadline"], _timeout_text(ref, wait, ci, url)


def _web_url(ref, sha=""):
    """The GitHub page of a PR or commit wait."""
    repo, sep, rev = ref.partition("@")
    if sep:  # a branch like fix#12 is one path segment, not a fragment
        return "https://github.com/%s/commit/%s" % (repo, urllib.parse.quote(sha or rev, safe=""))
    return "https://github.com/" + ref.replace("#", "/pull/")


async def _wait_outcome(session, wait, node, now, failure=None):
    """(ended, text, wait) for one wait: whether it is over, the message to send, and the wait as now stored.
    NODE is the PR, or for a commit wait the commit; None when it could not be read (FAILURE says why, when gh
    did), MISSING when it does not exist."""
    ref = wait["ref"]
    if ci_waits.kind(wait) == "run":
        return _run_outcome(session, wait, node, now, failure)
    if node is MISSING:
        return True, "GitHub has no PR %s that devbox can read; stopped waiting for its CI (%s)" % (ref, _web_url(ref)), wait
    if node is None and github_health.fatal(failure):
        return True, _unreadable_text(ref, failure, _web_url(ref, wait.get("sha"))), wait
    if node is None:
        wait = _note_unread(session, wait, failure)
        if ci_waits.until(wait) == "merged" and not _never_read(wait, None):
            return now >= wait["deadline"], _merge_timeout_text(ref, wait, _web_url(ref)), wait
        return now >= wait["deadline"], _timeout_text(ref, wait, None, _web_url(ref, wait.get("sha"))), wait
    if ci_waits.is_commit(ref):
        ci = ci_state(node)
        wait = _note_running(session, _follow_head(session, wait, ci, now), ci)
        return (*await _ci_outcome(ref, wait, ci, _web_url(ref, ci["sha"]), now), wait)
    pr = node
    if ci_waits.until(wait) == "merged":
        return (*_merge_outcome(ref, wait, pr, now), wait)
    if pr["merged"] or pr.get("state") == "CLOSED":
        return True, _ended_text(ref, pr), wait
    ci = ci_state(_head(pr))
    wait = _note_running(session, _follow_head(session, wait, ci, now), ci)
    return (*await _ci_outcome(ref, wait, ci, pr["url"], now), wait)


def _run_label(wait):
    """"the release run on v1.4.0 in o/r", for a run watch's messages."""
    branch = " on %s" % wait["branch"] if wait.get("branch") else ""
    return "the %s run%s in %s" % (wait["workflow"], branch, wait["ref"])


def _pick_run(wait, runs):
    """The run WAIT follows among RUNS (newest first, as gh lists them): its pinned run, else the newest that is
    still going or was created at most RUN_LOOKBACK before the watch began; None while no such run exists."""
    if wait.get("run_id"):
        return next((r for r in runs if r.get("databaseId") == wait["run_id"]), None)
    fresh = [r for r in runs if r.get("status") != "completed" or _epoch(r.get("createdAt")) >= wait["since"] - RUN_LOOKBACK]
    return max(fresh, key=lambda r: _epoch(r.get("createdAt")), default=None)


def _pin_run(session, wait, run):
    """WAIT pinned to RUN, with its status kept for a timeout that comes before the next read."""
    pinned = {**wait, "run_id": run["databaseId"], "run_status": run.get("status") or "", "run_url": run.get("url") or ""}
    if pinned != wait:
        ci_waits.update(session, pinned)
    return pinned


def _duration(run):
    seconds = max(0, _epoch(run.get("updatedAt")) - _epoch(run.get("startedAt") or run.get("createdAt")))
    return "%dm" % round(seconds / 60) if seconds >= 60 else "%ds" % seconds


def _run_text(wait, run):
    """The message for a run that completed."""
    conclusion = run.get("conclusion") or ""
    head = "%s run %s on %s" % (run.get("workflowName") or wait["workflow"], run["databaseId"],
                                run.get("headBranch") or wait.get("branch") or wait["ref"])
    if conclusion == "success":
        return "%s succeeded in %s (%s)" % (head, _duration(run), run.get("url"))
    return "%s %s after %s (%s); `gh run view %s -R %s --log-failed` shows why" % (
        head, RUN_CONCLUSIONS.get(conclusion, conclusion or "ended"), _duration(run), run.get("url"),
        run["databaseId"], wait["ref"])


def _run_timeout_text(wait):
    hours = round((wait["deadline"] - wait["since"]) / 3600, 1)
    if wait.get("run_id"):
        return "Stopped watching %s after %gh: run %s is still %s (%s)" % (
            _run_label(wait), hours, wait["run_id"], wait.get("run_status") or "running", wait.get("run_url"))
    why = "could not read it from GitHub (%s)" % wait["unread"] if wait.get("unread") else "no run started"
    return "Stopped watching %s after %gh: %s (https://github.com/%s/actions)" % (_run_label(wait), hours, why, wait["ref"])


def _run_outcome(session, wait, runs, now, failure=None):
    """(ended, text, wait) for a run watch: its run completed, gh cannot read GitHub until someone acts, or it
    timed out. RUNS is gh's list of the workflow's newest runs, or the pinned run alone; None when unread."""
    if runs is None and github_health.fatal(failure):
        return True, "Stopped watching %s: %s" % (_run_label(wait), github_health.advice(failure)), wait
    if runs is None:
        wait = _note_unread(session, wait, failure)
        return now >= wait["deadline"], _run_timeout_text(wait), wait
    run = _pick_run(wait, runs)
    if run:
        wait = _pin_run(session, wait, run)
        if run.get("status") == "completed":
            return True, _run_text(wait, run), wait
    return now >= wait["deadline"], _run_timeout_text(wait), wait


def _told_record(session, wait, pr, text):
    """What the watcher must not repeat once TEXT reports PR's failed checks to its owner: {ref, sha, names,
    reported_at}, or
    None when TEXT reports no CI failure, WAIT is on a commit, or PR is another session's (its owner's blocker
    stays)."""
    if not text.startswith("CI failed on ") or ci_waits.is_commit(wait["ref"]) or not pr or pr is MISSING:
        return None
    if _load().get(_canonical(pr), {}).get("session") != session:
        return None
    ci = ci_state(_head(pr))
    return {"ref": _canonical(pr), "sha": ci["sha"], "names": [c["name"] for c in ci["failed"]], "reported_at": time.time()}


async def deliver(rt, session, text, pane, kind="github", refs=None):
    """Send one wait's message, always urgent: the agent ended its turn on the promise of a wake-up, whatever its
    session or the user config say about KIND messages. REFS is what it is about (ci_waits.message_refs). False
    when it could not be delivered, so the wait stays and is tried again."""
    try:
        pane = pane or message_router._primary_pane(rt, session)
        await message_router._route(rt, SENDER, session, pane, kind, text, "urgent", refs=refs)
        return True
    except (ValueError, OSError) as exc:
        print("pr_watcher: %s: could not deliver a wait's message: %s" % (session, exc), file=sys.stderr)
        return False


def live_uid(rt, name):
    """NAME's uid while it is a live session (a session without one gets it now); "" when it is not live; None
    when the uid cannot be read right now, which is no verdict on the session."""
    if name not in rt.sessions:
        return ""
    try:
        return store.ensure_uid(name, create=True)
    except (OSError, ValueError):
        return None


async def _settle(rt, session, wait, pr, now, failure=None):
    """End one wait whose outcome is in: send its message, then drop it, unless it was cancelled or restarted
    during the fetches or its session was replaced. The first decided text is kept on the wait, so a failed
    delivery retries that text, not a recomputed outcome."""
    if not ci_waits.current(session, wait):
        return
    if wait.get("outcome"):
        ended, text = True, wait["outcome"]
    else:
        ended, text, wait = await _wait_outcome(session, wait, pr, now, failure)
    if not ended or not ci_waits.current(session, wait):
        return
    if not ci_waits.owned_by(session, wait, live_uid(rt, session)):
        return  # killed or recreated under the same name during the fetches; drop_stale ends the wait
    if not wait.get("outcome"):
        wait = ci_waits.record_outcome(session, wait, text, _told_record(session, wait, pr, text))
    if await deliver(rt, session, text, wait.get("pane"), refs=ci_waits.message_refs(wait)):
        if wait.get("told"):
            ci_waits.mark_told(**wait["told"])
    elif now < wait["deadline"] + DELIVERY_GRACE:
        return
    ci_waits.finish(session, wait)


def live_uids(rt):
    """{session: uid} for the live sessions that have waits, so a wait never outlives its session. A uid that
    cannot be read now is None."""
    return {name: live_uid(rt, name) for name in {s for s, _ in ci_waits.all_waits()} & set(rt.sessions)}


def _target(wait):
    """What to fetch for WAIT: its PR, its commit by the pinned SHA once known (else the branch or tag), or its
    workflow's runs (the pinned run once known)."""
    kind = ci_waits.kind(wait)
    if kind == "run":
        return ("run", wait["ref"].lower(), wait["workflow"], wait.get("branch") or "", wait.get("run_id") or 0)
    if kind == "pr":
        return ("pr", ci_waits._key(wait["ref"]))
    repo, _, rev = wait["ref"].partition("@")
    return ("commit", repo.lower(), wait.get("sha") or rev)


async def fetch_runs(repo, workflow, branch=""):
    """(runs, failure) for REPO's newest runs of WORKFLOW (its name, file name or id), on BRANCH when given:
    gh's list, newest first, or None with why it could not be read."""
    argv = ["gh", "run", "list", "-R", repo, "--workflow", workflow, "--limit", "10", "--json", RUN_FIELDS]
    try:
        runs = await _gh_json(argv + (["--branch", branch] if branch else []), FETCH_TIMEOUT)
    except GH_ERRORS as exc:
        return None, github_health.classify(exc) or {"kind": "error", "reason": str(exc)[:300]}
    return (runs, None) if isinstance(runs, list) else (None, {"kind": "error", "reason": "unexpected answer from gh"})


async def _fetch_run(repo, run_id):
    """(runs, failure): the run RUN_ID of REPO alone, or None with why it could not be read."""
    try:
        run = await _gh_json(["gh", "run", "view", str(run_id), "-R", repo, "--json", RUN_FIELDS], FETCH_TIMEOUT)
    except GH_ERRORS as exc:
        return None, github_health.classify(exc) or {"kind": "error", "reason": str(exc)[:300]}
    return ([run], None) if isinstance(run, dict) else (None, {"kind": "error", "reason": "unexpected answer from gh"})


async def _fetch_target(target):
    """(node, failure) for one wait target (see _target)."""
    if target[0] == "pr":
        return await _fetch_pr(target[1], MISSING)
    if target[0] == "run":
        return await (_fetch_run(target[1], target[4]) if target[4] else fetch_runs(*target[1:4]))
    return await _fetch_commit(target[1], target[2])


async def _fetch_commit(repo, rev):
    """(node, failure) for REV (a SHA, branch or tag) in REPO: its commit node, or None, with why it could not be
    read when gh failed (none for a REV GitHub cannot resolve, which is retried until the timeout)."""
    owner_name, name = repo.split("/")
    try:
        data = await _gh_json(["gh", "api", "graphql", "-f", "query=" + COMMIT_QUERY, "-f", "owner=" + owner_name,
                               "-f", "name=" + name, "-f", "rev=%s^{commit}" % rev], FETCH_TIMEOUT)
        commit = data["data"]["repository"]["object"]
    except GH_ERRORS as exc:
        return _unread(exc, None)
    except (KeyError, TypeError):
        return None, None
    return (commit if commit and "oid" in commit else None), None


def _expired(wait, now):
    """True when WAIT needs no fetch: it ran out of time, or its outcome is decided and only awaits delivery."""
    return now >= wait["deadline"] or bool(wait.get("outcome"))


_polled = {}  # target -> when a fetch of it last started, so a cycle cut off by its budget resumes with the rest
_needs_poll = {}  # PR target -> True while its last read showed something push never reports (see _push_blind)


def push_refs():
    """{PR key: ref} of the PRs agents wait on, for pr_events to listen on; none while gh cannot read GitHub."""
    if github_health.blocked():
        return {}
    return {_target(w)[1]: w["ref"] for _, w in ci_waits.all_waits() if ci_waits.kind(w) == "pr"}


def _push_blind(node, now):
    """True when a PR's last read shows what no event will report: a commit status still pending (statuses are
    not check suites), no checks yet, which only a later read can turn into "no checks reported", or a pass
    still settling, which only the clock can end."""
    if node is MISSING:
        return False
    ci = ci_state(_head(node))
    contexts = ((_head(node).get("statusCheckRollup") or {}).get("contexts") or {}).get("nodes") or []
    pending_status = any(n.get("__typename") == "StatusContext" and n.get("state") in PENDING_STATUSES
                         for n in contexts)
    return pending_status or ci["state"] == "none" or _settling(ci, now)


def _read_now(rt, target, due, polling):
    """True when this pass reads TARGET: push said the PR has news (DUE), or, on a polling pass, its PR has no
    attached listener or its last read showed something push never reports."""
    if target[0] == "pr" and target[1] in due:
        rt.pr_events.counts["pushed_reads"] += 1
        return True
    if not polling:
        return False
    if target[0] == "pr" and rt.pr_events.pushed(target[1]) and not _needs_poll.get(target):
        rt.pr_events.counts["skipped_polls"] += 1
        return False
    return True


async def wait_cycle(rt, now=None, due=frozenset(), polling=True):
    """Read each PR and commit an agent waits on, a few at a time, and end the waits whose CI finished, failed
    or ran out of time. Each wait settles as its own fetch completes, so a budget that cuts the cycle short keeps
    what was settled; a wait past its deadline ends without a fetch. DUE is the PR keys push said have news; a
    polling pass also reads every target push does not cover, a push pass (POLLING false) only DUE. The runtime
    runs it in the background, one at a time, within WAIT_BUDGET."""
    ci_waits.drop_stale(live_uids(rt))
    now = now or time.time()
    waits = [(s, w) for s, w in ci_waits.all_waits() if ci_waits.kind(w) in ci_waits.GITHUB_KINDS]
    for session, wait in waits:
        if _expired(wait, now):
            await _settle(rt, session, wait, None, now)
    waits = [(s, w) for s, w in waits if not _expired(w, now)]
    by_target = {}
    for session, wait in waits:
        by_target.setdefault(_target(wait), []).append((session, wait))
    for gone in set(_needs_poll) - set(by_target):
        del _needs_poll[gone]
    by_target = {t: items for t, items in by_target.items() if _read_now(rt, t, due, polling)}
    gate = asyncio.Semaphore(FETCH_CONCURRENCY)

    async def one(target):
        async with gate:
            _polled[target] = time.time()
            node, failure = await _fetch_target(target)
            if target[0] == "pr" and node is not None:
                _needs_poll[target] = _push_blind(node, now)
            for session, wait in by_target[target]:  # under the gate: failed targets read their job logs too
                await _settle(rt, session, wait, node, now, failure)

    pending = [asyncio.ensure_future(one(t)) for t in sorted(by_target, key=lambda t: (_polled.get(t, 0), t))]
    try:
        await asyncio.gather(*pending)
    finally:
        for task in pending:
            task.cancel()


def _live_parent(rt, session):
    """The name of SESSION's live parent (its PM), or None."""
    link = message_router._parent(session)
    parent = message_router._split(link)[0] if link else None
    return parent if parent in rt.sessions else None


def merge_policy(rt, session):
    """The merge policy of SESSION's live parent (its PM), set on the PM page; "off" without one."""
    try:
        parent = _live_parent(rt, session)
        return store.read_meta(parent)["merge_policy"] if parent else "off"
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


def _standing_ok(rt, session, ref, pr):
    """The OK that lets devbox merge PR (REF), or None. It counts only for the head commit and base branch it was
    given on, so a push or a retarget ends it, and only while the PM who gave it is still SESSION's parent and both
    are the same sessions as then."""
    record = pr_approvals.get(ref)
    if not record or (record["sha"], record["base"]) != (_head(pr).get("oid"), pr.get("baseRefName")):
        return None
    try:
        parent = _live_parent(rt, session)
    except (OSError, ValueError):
        return None
    if not parent or (record["by"], record["by_uid"]) != (parent, live_uid(rt, parent)):
        return None
    return record if (record["child"], record["child_uid"]) == (session, live_uid(rt, session)) else None


def _checks_settled(pr, ok):
    """Whether the head's checks can be taken as they are: it has some, or the OK has outlived NO_CHECKS_GRACE."""
    return bool(_head(pr).get("statusCheckRollup")) or time.time() - ok["at"] >= NO_CHECKS_GRACE


def _merge_due(policy, stage, pr, ok):
    if policy == "auto-merge":
        return stage not in ("draft", "merged", "closed") and not pr.get("autoMergeRequest")
    if policy == "merge-when-ready":
        return stage == "merge_ready"
    return policy == OK_POLICY and stage == "merge_ready" and ok is not None and _checks_settled(pr, ok)


def _already_tried(record, sha, policy, ok):
    """One try per head commit and policy; a new OK from the PM earns one more."""
    tried = (record.get("sha"), record.get("policy"), record.get("ok_at")) if record else None
    return tried == (sha, policy, ok and ok["at"])


def _merge_argv(pr, policy, sha):
    argv = ["gh", "pr", "merge", pr["url"], *merge_args(pr)]
    if policy == "auto-merge":
        return argv + ["--auto"]
    if policy == OK_POLICY:  # GitHub refuses if a push landed since the read, so only the OK'd commit merges
        return argv + ["--match-head-commit", sha]
    return argv


def _ok_fields(ok):
    """What the merge's log says about the OK it rested on."""
    return {"approved_by": ok["by"], "approved_sha": ok["sha"], "approved_at": ok["at"]} if ok else {}


def _merged_summary(result, ok):
    if result == "enabled":
        return "auto-merge enabled"
    return "merged after %s's OK on %s" % (ok["by"], ok["sha"][:7]) if ok else "merged by the merge policy"


async def _apply_policy(rt, pr, state, seen, session):
    """Merge PR, or enable GitHub auto-merge, when its PM's policy says so. One try per head commit:
    a refusal (branch protection, a merge queue, missing rights) is logged for the digest and
    not tried again until the branch moves, the policy changes or the PM gives a new OK. Returns the merge record
    to keep."""
    record = seen.get("merge")
    policy, stage, sha = merge_policy(rt, session), state["lifecycle"], state["failed"]["sha"]
    ref = "%s#%d" % (pr["repository"]["nameWithOwner"], pr["number"])
    ok = _standing_ok(rt, session, ref, pr) if policy == OK_POLICY else None
    if not _merge_due(policy, stage, pr, ok) or _already_tried(record, sha, policy, ok):
        return record
    tried = {"sha": sha, "policy": policy, **({"ok_at": ok["at"]} if ok else {})}
    try:
        await environments.run(_merge_argv(pr, policy, sha), timeout=60)
    except (RuntimeError, OSError, asyncio.TimeoutError) as exc:
        reason = next((line.strip() for line in str(exc).splitlines() if line.strip()), "gh failed")[:300]
        _log(rt, session, "pr_merge", ref=ref, url=pr["url"], policy=policy, result="refused",
             summary="merge refused: " + reason, **_ok_fields(ok))
        return {**tried, "result": "refused", "error": reason}
    result = "enabled" if policy == "auto-merge" else "merged"
    _log(rt, session, "pr_merge", ref=ref, url=pr["url"], policy=policy, result=result,
         summary=_merged_summary(result, ok), **_ok_fields(ok))
    return {**tried, "result": result}


def _auto_merge_note(url):
    return ("has GitHub auto-merge on, so GitHub can merge it without the PM's OK; turn that off with "
            "`gh pr merge --disable-auto %s`" % url)


def _warn_auto_merge(rt, pr, state, seen, session):
    """Tell the PM, once, of an open PR under OK_POLICY that GitHub may merge by itself."""
    if merge_policy(rt, session) != OK_POLICY or not pr.get("autoMergeRequest") or state["lifecycle"] in ("merged", "closed"):
        return
    if not seen.get("auto_warned"):
        _log(rt, session, "pr_merge", ref=_canonical(pr), url=pr["url"], policy=OK_POLICY, result="auto_merge_on",
             summary=_auto_merge_note(pr["url"]))
    state["auto_warned"] = True


def _ok_event_fields(rt, session, ref, pr):
    """What a `pr` event tells the digest about the PM's OK: the head, whether an OK covers it, and whether
    GitHub could merge without one."""
    return {"sha": _head(pr).get("oid"), "ok": _standing_ok(rt, session, ref, pr) is not None,
            "auto_merge": bool(pr.get("autoMergeRequest"))}


def _tell_ok_wanted(rt, pr, state, seen, session):
    """Tell the PM that a PR which stayed merge-ready waits for an OK again: a retarget, a push without CI or a
    switch to OK_POLICY changes no lifecycle stage, so no other event would say it. Once per head and base."""
    ref = _canonical(pr)
    if merge_policy(rt, session) != OK_POLICY or state["lifecycle"] != "merge_ready" or _standing_ok(rt, session, ref, pr):
        return
    wanted = [_head(pr).get("oid"), pr.get("baseRefName")]
    if seen.get("lifecycle") == "merge_ready" and seen.get("ok_wanted") != wanted:  # else _handle logged the change
        _log(rt, session, "pr", ref=ref, url=pr["url"], title=pr["title"], **_ok_event_fields(rt, session, ref, pr),
             **{"from": "merge_ready", "to": "merge_ready"})
    state["ok_wanted"] = wanted


# --- the PM's OK ----------------------------------------------------------------

async def merge_ok(rt, caller, args):
    """`devbox merge-ok`: CALLER, a PM, OKs its child's PR at the head commit it reviewed, or takes the OK back.

    The commit is named by the caller: taking the current head would OK a push made during the review. Like kill's
    descendant check this guards against mistakes, not a hostile agent: the socket trusts the caller's name."""
    ref = _ok_ref(args.get("pr"))
    if args.get("revoke"):
        return _revoke_ok(rt, caller, ref)
    sha = str(args.get("sha") or "").strip().lower()
    if not SHA_RE.match(sha):
        raise ValueError("give the commit you reviewed as --sha (at least 7 hex characters)")
    _ok_child(rt, caller, ref)  # refuse before reading GitHub
    node, failure = await _fetch_pr(ref)
    _check_ok_pr(ref, node, failure, sha)
    child = _ok_child(rt, caller, ref)  # again: an adopt or a policy change may have landed during the read
    return _store_ok(rt, caller, child, node)


def _ok_ref(text):
    ref = ci_waits.parse_ref(str(text or ""))
    if "@" in ref:
        raise ValueError("give a PR as owner/repo#N or a PR URL, not a commit")
    return ref


def _ok_child(rt, caller, ref):
    """The child session that owns PR REF, if CALLER may OK it; else ValueError."""
    seen = next((state for known, state in _load().items() if known.lower() == ref.lower()), None)
    child = seen and seen.get("session")
    if child not in rt.sessions or seen.get("uid") != live_uid(rt, child):
        raise ValueError("devbox has not matched %s to a live session; if it was just opened, try again in a "
                         "minute" % ref)
    if _live_parent(rt, child) != caller:
        raise ValueError("%s belongs to %s, which is not your direct child; only its PM can OK it" % (ref, child))
    if store.read_meta(caller)["merge_policy"] != OK_POLICY:
        raise ValueError("your merge policy is not \"after the PM's OK\"; the user sets it on the PM page")
    return child


def _check_ok_pr(ref, node, failure, sha):
    if node is None or node is MISSING:
        raise ValueError("could not read %s from GitHub%s" % (ref, ": " + failure["reason"] if failure else ""))
    if node["merged"] or node.get("state") == "CLOSED":
        raise ValueError("%s is already %s" % (ref, "merged" if node["merged"] else "closed"))
    if not node.get("viewerDidAuthor"):
        raise ValueError("devbox merges only PRs opened by its own GitHub login, and %s is not one" % ref)
    head = _head(node).get("oid") or ""
    if not head.startswith(sha):
        raise ValueError("the head of %s is %s, not %s; review the new commits, then OK that one"
                         % (ref, head[:12] or "unknown", sha[:12]))


def _store_ok(rt, caller, child, node):
    ref, sha = _canonical(node), _head(node)["oid"]
    record = {"ref": ref, "sha": sha, "base": node["baseRefName"], "by": caller, "by_uid": live_uid(rt, caller), "child": child,
              "child_uid": live_uid(rt, child), "at": time.time()}
    pr_approvals.put(record, lambda kept: live_uid(rt, kept["child"]) != "")
    _log(rt, child, "pr_ok", ref=ref, url=node["url"], action="given", by=caller, sha=sha)
    warning = {"warning": "%s %s" % (ref, _auto_merge_note(node["url"]))} if node.get("autoMergeRequest") else {}
    return {"pr": ref, "sha": sha, "base": record["base"], "ok": True, **warning}


def _revoke_ok(rt, caller, ref):
    record = pr_approvals.get(ref)
    if not record or (record["by"], record["by_uid"]) != (caller, live_uid(rt, caller)):
        raise ValueError("you have no OK on %s to take back" % ref)
    pr_approvals.remove(ref)
    _log(rt, record["child"], "pr_ok", ref=record["ref"], action="revoked", by=caller, sha=record["sha"])
    return {"pr": record["ref"], "sha": record["sha"], "ok": False}


async def cycle(rt):
    """One watcher pass over the user's recent PRs, then the work items' cached titles and states."""
    try:
        await _cycle(rt)
    finally:
        await work_items.refresh()


def _searched_prs(data):
    """The PR nodes of every search in one answer to QUERY."""
    return [p for search in data["data"].values() for p in search["nodes"] if p]


async def _cycle(rt):
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - MERGED_WINDOW))
    fetched = time.time()
    try:
        data = await _gh_json(["gh", "api", "graphql", "-f", "query=" + QUERY,
                               "-f", "open=is:pr author:@me is:open sort:updated-desc",
                               "-f", "closed=is:pr author:@me closed:>=%s sort:updated-desc" % since], 30)  # merged or not
        prs = _searched_prs(data)
    except (*GH_ERRORS, KeyError, TypeError, AttributeError):
        return  # github_health logged it when the reads started failing
    stored = _load()
    result = dict(stored)
    matched, handled = {}, set()
    checkouts = await _checkouts(rt) if prs else {}
    for pr in prs:
        ref = "%s#%d" % (pr["repository"]["nameWithOwner"], pr["number"])
        session = owner(rt, pr, checkouts)
        if not session:
            continue
        matched.setdefault(session, []).append(summary(pr))
        handled.add(_key(ref))
        seen = stored.get(ref, {})
        result[ref] = await _handle(rt, pr, seen, session, fetched)
        _warn_auto_merge(rt, pr, result[ref], seen, session)
        _tell_ok_wanted(rt, pr, result[ref], seen, session)
        merge = await _apply_policy(rt, pr, result[ref], seen, session)
        if merge:
            result[ref]["merge"] = merge
    wanted, found = await _listed(rt, matched)
    await _handle_listed(rt, found, stored, result, handled, fetched)
    _write_status(rt, matched, wanted)
    if result != stored:
        store._atomic_write(str(_state_path()), json.dumps(result))
