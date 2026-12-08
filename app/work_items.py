"""One provider-neutral work item per session: {provider, key, title, state, url}.

An explicit item (spawn --issue, adopt, the UI) is stored in meta.json. Otherwise the item comes from the
PR watcher's closing reference, then from the branch name. Nothing here calls out: titles and states
arrive with the watcher's existing query. A tracker other than GitHub is one more Provider in PROVIDERS."""
import re

FIELDS = ("provider", "key", "title", "state", "url")
MAX_LEN = {"provider": 32, "key": 128, "title": 300, "state": 32, "url": 2048}
ISSUE_RE = re.compile(r"^(?:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#?(\d+)$")
BRANCH_RE = re.compile(r"^(?:[A-Za-z0-9_.-]+/)?(\d+)(?:[-_/]|$)")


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
        return item(self.name, issue["ref"], issue.get("title") or "", (issue.get("state") or "").lower(), issue.get("url") or "")


PROVIDERS = {p.name: p for p in (GithubProvider(),)}


def _number(work_item):
    found = re.search(r"#(\d+)$", work_item.get("key", ""))
    return found.group(1) if found else None


def resolve(stored, pr, branch):
    """The work item of a session: its stored one, else the PR's closing reference, else the branch's.
    A stored GitHub item for the same issue as the PR's is filled in from the PR's richer data."""
    stored = stored if isinstance(stored, dict) and stored.get("key") else None
    linked = next((i for p in PROVIDERS.values() if hasattr(p, "from_pr") for i in [p.from_pr(pr)] if i), None)
    if stored and linked and stored["provider"] == linked["provider"] and _number(stored) == _number(linked):
        return {**stored, **{k: v for k, v in linked.items() if v}}
    if stored:
        return stored
    if linked:
        return linked
    return next((i for p in PROVIDERS.values() if hasattr(p, "parse_branch") for i in [p.parse_branch(branch)] if i), None)
