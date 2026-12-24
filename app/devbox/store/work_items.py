"""One provider-neutral work item per session: {provider, key, title, state, url}, plus the derived `links`
(blocks / blocked_by) and `parent` (its epic: {provider, key, title, url}) when the provider knows them.

An explicit item (spawn --issue, adopt, the UI) is stored in meta.json. Otherwise the item comes from the
PR watcher's closing reference, then from the branch name. GitHub titles and states arrive with the
watcher's existing query. Jira is the second provider, on only when `[jira] base_url` is configured: keys
like ACME-123 come from `spawn --issue`, the PR title or the branch, and titles and states come from a
read-only lookup by key that the watcher's cycle refreshes (refresh()), so building a tree never calls out.
A tracker other than these is one more Provider in PROVIDERS."""
import asyncio
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from devbox.store import user_config

FIELDS = ("provider", "key", "title", "state", "url")
MAX_LEN = {"provider": 32, "key": 128, "title": 300, "state": 32, "url": 2048}
ISSUE_RE = re.compile(r"^(?:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#?(\d+)$")
BRANCH_RE = re.compile(r"^(?:[A-Za-z0-9_.-]+/)?(\d+)(?:[-_/]|$)")
JIRA_KEY_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]+-\d+)(?![A-Za-z0-9])")


def item(provider, key, title="", state="", url=""):
    return {"provider": provider, "key": key, "title": title, "state": state, "url": url}


def validate(value):
    """Return the problem with VALUE as a stored work item, or None. {} clears it."""
    if not isinstance(value, dict):
        return "work_item must be an object"
    for field, text in value.items():
        if field not in FIELDS:
            return "unknown work_item field: %s" % field
        if not isinstance(text, str) or len(text) > MAX_LEN[field]:
            return "work_item.%s must be a string of at most %d characters" % (field, MAX_LEN[field])
    if value and not (value.get("provider") and value.get("key")):
        return "work_item needs a provider and a key"
    if value.get("url") and not re.match(r"^https?://", value["url"]):
        return "work_item.url must be an http(s) URL"
    return None


class GithubProvider:
    name = "github"

    def parse_key(self, text):
        """`12`, `#12` or `owner/repo#12` -> the key, else None."""
        found = ISSUE_RE.match((text or "").strip())
        return None if not found else "%s#%s" % (found.group(1) or "", found.group(2))

    def parse_branch(self, branch):
        found = BRANCH_RE.match(branch or "")
        return item(self.name, "#" + found.group(1)) if found else None

    def from_pr(self, pr):
        issue = (pr or {}).get("issue")
        if not isinstance(issue, dict) or not issue.get("ref"):
            return None
        found = item(self.name, issue["ref"], issue.get("title") or "", (issue.get("state") or "").lower(), issue.get("url") or "")
        return {**found, **{k: issue[k] for k in ("links", "parent") if issue.get(k)}}


MAX_LINKS = 20


def _jira_links(issuelinks):
    """Jira's issuelinks as [{type: blocks|blocked_by|relates, key}]. A "Blocks" link reads by its direction
    (outward: this issue blocks the other); every other link type shows as relates."""
    links = []
    for link in issuelinks if isinstance(issuelinks, list) else []:
        if not isinstance(link, dict):
            continue
        blocks = str((link.get("type") or {}).get("name") or "").lower() == "blocks"
        for side, kind in (("outwardIssue", "blocks"), ("inwardIssue", "blocked_by")):
            key = (link.get(side) or {}).get("key")
            if isinstance(key, str) and JIRA_KEY_RE.fullmatch(key):
                links.append({"type": kind if blocks else "relates", "key": key})
    return links[:MAX_LINKS]


def _jira_parent(fields, epic_field, url):
    """The issue's epic as a work item: Jira's `parent` (an epic or, for a sub-task, its parent issue), else
    the key in EPIC_FIELD (Data Center's Epic Link custom field, set by `[jira] epic_link_field`). URL maps a key
    to its link. None when it has neither."""
    parent = fields.get("parent") if isinstance(fields.get("parent"), dict) else {}
    key, title = parent.get("key"), str((parent.get("fields") or {}).get("summary") or "")
    if not (isinstance(key, str) and JIRA_KEY_RE.fullmatch(key)):
        key, title = fields.get(epic_field) if epic_field else None, ""
    if not (isinstance(key, str) and JIRA_KEY_RE.fullmatch(key)):
        return None
    return {"provider": "jira", "key": key, "title": title[:MAX_LEN["title"]], "url": url(key)}


class JiraProvider:
    """Jira issues by key. Off (no keys parsed, nothing fetched) until `[jira] base_url` is set, so a
    GitHub-only setup sees no change and a branch like `utf-8-fix` never becomes a work item."""
    name = "jira"
    FRESH = 300       # seconds a fetched title and state stay fresh
    FORGET = 3600     # a key no tree has shown for this long is no longer refreshed
    MAX_KEYS = 50     # keys looked up in one cycle
    TIMEOUT = 10

    def __init__(self):
        self.cache = {}    # key -> {"title", "state", "at"}
        self.wanted = {}   # key -> when a tree last showed it
        self._warned = set()

    @staticmethod
    def config():
        section = user_config.section("jira")
        base = section.get("base_url")
        base = base.rstrip("/") if isinstance(base, str) and re.match(r"^https?://", base) else ""
        api = section.get("api_url")
        api = api.rstrip("/") if isinstance(api, str) and re.match(r"^https?://", api) else base
        email = section.get("email") if isinstance(section.get("email"), str) else ""
        epic_field = section.get("epic_link_field")
        epic_field = epic_field if isinstance(epic_field, str) and re.fullmatch(r"customfield_\d+", epic_field) else ""
        token_file = os.environ.get("DEVBOX_JIRA_TOKEN_FILE") or section.get("token_file") or ""
        if not isinstance(token_file, str) or not token_file:
            token_file = str(user_config.path().with_name("jira-token"))
        return {"base_url": base, "api_url": api, "email": email, "token_file": os.path.expanduser(token_file),
                "epic_link_field": epic_field}

    def enabled(self):
        return bool(self.config()["base_url"])

    def url(self, key):
        base = self.config()["base_url"]
        return "%s/browse/%s" % (base, key) if base else ""

    def parse_key(self, text):
        """`ACME-123` (any case) -> `ACME-123`, else None. Works without config, for `spawn --issue`."""
        text = (text or "").strip().upper()
        return text if JIRA_KEY_RE.fullmatch(text) else None

    def _find(self, text):
        found = JIRA_KEY_RE.search(text or "") if self.enabled() else None
        return item(self.name, found.group(1), url=self.url(found.group(1))) if found else None

    def parse_branch(self, branch):
        return self._find(branch)

    def from_pr(self, pr):
        return self._find((pr or {}).get("title"))

    def enrich(self, work_item):
        """WORK_ITEM with the cached title, state, links and parent, and a URL if it had none. Marks the key wanted,
        so the next refresh() looks it up. Never calls out."""
        key = work_item["key"]
        self.wanted[key] = time.time()
        cached = self.cache.get(key) or {}
        filled = {"title": cached.get("title", ""), "state": cached.get("state", ""), "links": cached.get("links") or [],
                  "parent": cached.get("parent") and {**cached["parent"], "url": self.url(cached["parent"]["key"])}}
        # The link follows the current `jira.base_url`: a stored one may name a site since changed or cleared.
        return {**work_item, **{k: v for k, v in filled.items() if v and not work_item.get(k)}, "url": self.url(key)}

    def _warn(self, what, message):
        if what not in self._warned:
            self._warned.add(what)
            print("work_items: jira: %s" % message, file=sys.stderr)

    def _token(self, path):
        try:
            return Path(path).read_text().strip()
        except OSError:
            return ""

    def fetch(self, key, config, token):
        """(title, state, links, parent) of KEY, or None when Jira has no such issue. Raises on any other failure.
        The links and the parent come in the same request (fields=issuelinks,parent), so they cost no extra call."""
        epic_field = config.get("epic_link_field") or ""
        url = "%s/rest/api/3/issue/%s?fields=summary,status,issuelinks,parent%s" % (
            config["api_url"], key, "," + epic_field if epic_field else "")
        auth = base64.b64encode(("%s:%s" % (config["email"], token)).encode()).decode()
        request = urllib.request.Request(url, headers={"Authorization": "Basic " + auth, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.TIMEOUT) as response:
                fields = json.loads(response.read().decode()).get("fields") or {}
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        status = fields.get("status") if isinstance(fields.get("status"), dict) else {}
        return (str(fields.get("summary") or "")[:MAX_LEN["title"]], str(status.get("name") or "").lower()[:MAX_LEN["state"]],
                _jira_links(fields.get("issuelinks")), _jira_parent(fields, epic_field, self.url))

    def refresh_now(self):
        """Look up the wanted keys whose cache is stale. Blocking; refresh() runs it off the event loop.
        Fails quietly: one log line per kind of problem, never the token."""
        now = time.time()
        self.wanted = {k: t for k, t in list(self.wanted.items()) if now - t < self.FORGET}
        stale = [k for k in list(self.wanted) if now - (self.cache.get(k) or {}).get("at", 0) >= self.FRESH][:self.MAX_KEYS]
        config = self.config()
        if not stale or not config["base_url"]:
            return
        if not config["api_url"].startswith("https://"):
            # The lookup sends the API token as Basic auth, so never over plain HTTP.
            self._warn("config", "[jira] api_url (or base_url) must be https:// to look up titles and states")
            return
        token = self._token(config["token_file"])
        if not (config["email"] and token):
            self._warn("config", "set [jira] email and put an API token in %s to show titles and states" % config["token_file"])
            return
        for key in stale:
            try:
                found = self.fetch(key, config, token)
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    self._warn("auth", "lookup refused (HTTP %d): check [jira] email and the token" % exc.code)
                    return
                self._warn("http-%d" % exc.code, "lookup of %s failed: HTTP %d" % (key, exc.code))
                continue
            except (OSError, ValueError) as exc:
                self._warn("network", "lookup failed: %s" % exc.__class__.__name__)
                return
            if found is None:
                self._warn("missing-" + key, "no issue %s (or no access to it)" % key)
                found = ("", "", [], None)
            self.cache[key] = {"title": found[0], "state": found[1], "links": found[2], "parent": found[3], "at": now}


PROVIDERS = {p.name: p for p in (GithubProvider(), JiraProvider())}


async def refresh():
    """Refresh every provider's cached titles and states. Called on the PR watcher's cycle."""
    for provider in PROVIDERS.values():
        if hasattr(provider, "refresh_now"):
            await asyncio.to_thread(provider.refresh_now)


def parse_issue(text):
    """`spawn --issue` TEXT -> a work item: a GitHub issue (`12`, `owner/repo#12`) or a Jira key."""
    key = PROVIDERS["github"].parse_key(str(text))
    if key:
        number = key.rsplit("#", 1)[1]
        repo = key.split("#")[0]
        return item("github", key, url="https://github.com/%s/issues/%s" % (repo, number) if repo else "")
    key = PROVIDERS["jira"].parse_key(str(text))
    return item("jira", key, url=PROVIDERS["jira"].url(key)) if key else None


def session_patch(meta, args):
    """The meta patch for `devbox session set`: a title, a work item (`issue`, "" clears it), PRs to add or remove and the auto settings."""
    patch = {}
    for field in ("title", "issue"):
        if args.get(field) is not None and not isinstance(args[field], str):
            raise ValueError("%s must be a string" % field)
    for field in ("add_pr", "remove_pr"):
        refs = args.get(field)
        if refs is not None and not (isinstance(refs, list) and all(isinstance(r, str) for r in refs)):
            raise ValueError("%s must be a list of strings" % field)
    for field in ("auto_nudge", "auto_approve_plans"):
        if args.get(field) is not None:
            if not isinstance(args[field], bool):
                raise ValueError("%s must be true or false" % field)
            patch[field] = args[field]
    if args.get("title") is not None:
        patch["title"] = str(args["title"]).strip()
    if args.get("issue") is not None:
        text = str(args["issue"]).strip()
        found = parse_issue(text) if text else {}
        if found is None:
            raise ValueError("issue must look like 12, owner/repo#12 or a Jira key like ACME-123")
        patch["work_item"] = found
    if args.get("add_pr") or args.get("remove_pr"):
        gone = {ref.lower() for ref in args.get("remove_pr") or []}
        prs = [ref for ref in meta.get("prs") or [] if ref.lower() not in gone]
        seen = {ref.lower() for ref in prs}
        for ref in args.get("add_pr") or []:
            if ref.lower() not in seen:
                seen.add(ref.lower())
                prs.append(ref)
        patch["prs"] = prs
    return patch


def _number(work_item):
    found = re.search(r"#(\d+)$", work_item.get("key", ""))
    return found.group(1) if found else None


def _same(a, b):
    """Whether two items of one provider name the same issue: equal keys, or a GitHub number that matches."""
    repos = {a["key"].partition("#")[0].lower(), b["key"].partition("#")[0].lower()}
    if len(repos - {""}) > 1:  # two different repositories name different issues, whatever the numbers
        return False
    return a["key"] == b["key"] or (_number(a) is not None and _number(a) == _number(b))


def resolve(stored, pr, branch):
    """The work item of a session, filled in by its provider when it has a cache (enrich)."""
    found = _resolve(stored, pr, branch)
    provider = PROVIDERS.get(found["provider"]) if found else None
    return provider.enrich(found) if hasattr(provider, "enrich") else found


def _resolve(stored, pr, branch):
    """Its stored item, else one linked from the PR (GitHub's closing reference, then a Jira key in the
    title), else one from the branch (a GitHub number, then a Jira key).
    A stored GitHub item for the same issue as the PR's is filled in from the PR's richer data."""
    stored = stored if isinstance(stored, dict) and stored.get("key") else None
    linked = next((i for p in PROVIDERS.values() if hasattr(p, "from_pr") for i in [p.from_pr(pr)] if i), None)
    if stored and linked and stored["provider"] == linked["provider"] and _same(stored, linked):
        return {**stored, **{k: v for k, v in linked.items() if v}}
    if stored:
        return stored
    if linked:
        return linked
    return next((i for p in PROVIDERS.values() if hasattr(p, "parse_branch") for i in [p.parse_branch(branch)] if i), None)
