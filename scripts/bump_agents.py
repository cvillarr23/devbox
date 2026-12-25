#!/usr/bin/env python3
"""Bump the agent CLI pins in the Dockerfile to npm's latest release.

Usage: scripts/bump_agents.py [--body-file PATH] [--dry-run] [REPO_ROOT]

Compares CLAUDE_VERSION and CODEX_VERSION with the `latest` tag on npm. When one is
behind, rewrites its ARG line and writes a PR body: the version change, the hook
events the old and new binaries name, and what a human still does. Prints
`bumped=true|false`, and for a bump `branch=` and `title=`, one per line (the
workflow appends stdout to $GITHUB_OUTPUT). Progress goes to stderr.
--dry-run leaves the Dockerfile alone.
"""
import argparse
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Each pin: the Dockerfile ARG, the npm package, the platform package that holds the binary,
# the binary's path inside it and what the binary names (hook events).
AGENTS = {
    "CLAUDE_VERSION": {
        "name": "Claude Code",
        "package": "@anthropic-ai/claude-code",
        "binary_package": "@anthropic-ai/claude-code-linux-x64@%s",
        "binary": "package/claude",
        "events_note": "Newer builds keep no readable event list, so each event in `docs/reference/hooks.md` is "
                       "looked up in the binary; an event that was added can't be found this way.",
    },
    "CODEX_VERSION": {
        "name": "Codex",
        "package": "@openai/codex",
        "binary_package": "@openai/codex@%s-linux-x64",
        "binary": "package/vendor/x86_64-unknown-linux-musl/bin/codex",
        "events_note": "",
    },
}

CHECKLIST = """\
## Still to do by hand
This PR changes only the Dockerfile pin, so `tests/repo/test_hooks_doc.py` fails until the rest follows:
- [ ] Re-record the hook fixtures (`tests/fixtures/hooks/`, see its README) and move the version directory.
- [ ] Update `docs/reference/hooks.md`: versions, the Events table (new events are `offered`), delivery columns.
- [ ] Check `app/devbox/agents/prompt_templates.py` (`TEMPLATES`, `SIGNATURES`) against the new dialogs.
- [ ] Check the env vars and settings devbox sets (`CLAUDE_CODE_AUTO_COMPACT_WINDOW`, `DISABLE_AUTOUPDATER`) still exist.
- [ ] Run `pytest tests`, `node --test 'tests/web/**/*.test.{cjs,mjs}'` and `python scripts/check_skills.py`.

No auto-merge: this PR is a draft until the list above is done.
"""


def pins(dockerfile):
    """{ARG name: version} for each agent pin in DOCKERFILE (text)."""
    return {name: _pin(dockerfile, name) for name in AGENTS}


def _pin(dockerfile, name):
    match = re.search(r"^ARG %s=(\S+)$" % name, dockerfile, re.M)
    if not match:
        raise SystemExit("bump_agents: no 'ARG %s=' line in the Dockerfile" % name)
    return match[1]


def version_key(version):
    """(major, minor, patch) of a plain X.Y.Z release; ValueError for anything else."""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        raise ValueError("not a release version: %r" % version)
    return tuple(int(part) for part in match.groups())


def is_newer(candidate, current):
    return version_key(candidate) > version_key(current)


def set_pin(dockerfile, name, version):
    """DOCKERFILE with only the `ARG NAME=` line changed."""
    return re.sub(r"^(ARG %s=)\S+$" % name, lambda m: m[1] + version, dockerfile, count=1, flags=re.M)


def known_events(root):
    """The events with a Claude cell (not "—") in the Events table of docs/reference/hooks.md."""
    section = (root / "docs/reference/hooks.md").read_text().split("\n## Events\n", 1)[1].split("\n## ", 1)[0]
    return [event for event, claude in re.findall(r"^\| `(\w+)` \| ([^|]*?) \|", section, re.M) if claude != "—"]


def hook_events_claude(binary, known):
    """The hook event names the Claude binary (bytes) names.

    2.1.289 has the whole list as one array, in order. Later builds only keep the names scattered
    through the string table, so then it is the KNOWN events the binary still contains."""
    match = re.search(rb'\["PreToolUse"(?:,"[A-Za-z]+")+\]', binary)
    if match:
        return json.loads(match[0])
    return [event for event in known if event.encode() in binary]


def hook_events_codex(binary, known):
    """The hook event names behind the input schemas embedded in the Codex binary (bytes).

    Each schema is titled `<kebab-name>.command.input`; the event is that name in PascalCase.
    KNOWN is unused: the schemas list every event."""
    titles = set(re.findall(rb'"title": "([a-z]+(?:-[a-z]+)*)\.command\.input"', binary))
    return sorted("".join(word.capitalize() for word in t.decode().split("-")) for t in titles)


HOOK_EVENTS = {"CLAUDE_VERSION": hook_events_claude, "CODEX_VERSION": hook_events_codex}


def event_diff(old, new):
    """(added, removed) between two event lists, each in NEW's or OLD's order."""
    return [e for e in new if e not in old], [e for e in old if e not in new]


def pr_body(changes):
    """The PR body for CHANGES: [{arg, name, old, new, date, events}], events = (added, removed) or None."""
    out = ["Bumps the pinned agent CLIs to npm's latest release.\n"]
    for c in changes:
        date = " (released %s)" % c["date"] if c["date"] else ""
        out.append("## %s %s → %s%s" % (c["name"], c["old"], c["new"], date))
        out.append(_event_lines(c["events"], AGENTS[c["arg"]]["events_note"]))
    out.append(CHECKLIST)
    return "\n".join(out)


def _event_lines(events, note):
    if events is None:
        return "Hook events: not compared (the binary could not be read).\n"
    added, removed = events
    if not added and not removed:
        lines = ["Hook events: unchanged."]
    else:
        lines = ["Hook events changed:"]
        lines += ["- added `%s`" % e for e in added] + ["- removed `%s`" % e for e in removed]
    return "\n".join(lines + ([note] if note else [])) + "\n"


def branch_name(changes):
    return "bump/agents-" + "-".join("%s-%s" % (c["name"].split()[0].lower(), c["new"]) for c in changes)


def title(changes):
    return "Bump " + " and ".join("%s to %s" % (c["name"], c["new"]) for c in changes)


def npm_latest(package):
    return _npm("view", package, "dist-tags.latest")


def npm_release_date(package, version):
    """The YYYY-MM-DD npm published PACKAGE@VERSION, or "" when npm doesn't say."""
    try:
        stamp = json.loads(_npm("view", package, "time", "--json", check=False)).get(version, "")
    except ValueError:
        return ""
    return stamp[:10] if re.match(r"\d{4}-\d{2}-\d{2}", stamp) else ""


def _npm(*args, check=True):
    done = subprocess.run(["npm", *args], capture_output=True, text=True)
    if check and done.returncode:
        raise SystemExit("bump_agents: npm %s failed: %s" % (" ".join(args), done.stderr.strip()))
    return done.stdout.strip()


def binary_events(arg, version, work, known):
    """The hook events the platform package for ARG's VERSION names, or None when it can't be read."""
    spec = AGENTS[arg]
    done = subprocess.run(["npm", "pack", spec["binary_package"] % version, "--silent"],
                          cwd=work, capture_output=True, text=True)
    if done.returncode:
        print("bump_agents: npm pack failed for %s: %s" % (spec["binary_package"] % version, done.stderr.strip()),
              file=sys.stderr)
        return None
    try:
        with tarfile.open(Path(work) / done.stdout.strip().splitlines()[-1]) as tar:
            binary = tar.extractfile(spec["binary"]).read()
    except (OSError, KeyError, tarfile.TarError) as err:
        print("bump_agents: cannot read %s: %s" % (spec["binary"], err), file=sys.stderr)
        return None
    return HOOK_EVENTS[arg](binary, known) or None


def plan(dockerfile, latest, work, known, events=None, date=None):
    """[{arg, name, old, new, date, events}] for each pin behind LATEST ({ARG name: version}).

    EVENTS and DATE default to the npm lookups; a test passes fakes."""
    events, date = events or binary_events, date or npm_release_date
    changes = []
    for arg, current in pins(dockerfile).items():
        new = latest[arg]
        if not is_newer(new, current):
            continue
        old_events, new_events = events(arg, current, work, known), events(arg, new, work, known)
        diff = event_diff(old_events, new_events) if old_events and new_events else None
        changes.append({"arg": arg, "name": AGENTS[arg]["name"], "old": current, "new": new,
                        "date": date(AGENTS[arg]["package"], new), "events": diff})
    return changes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("root", nargs="?", type=Path, default=ROOT)
    parser.add_argument("--body-file", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    path = args.root / "Dockerfile"
    dockerfile = path.read_text()
    latest = {arg: npm_latest(spec["package"]) for arg, spec in AGENTS.items()}
    with tempfile.TemporaryDirectory() as work:
        changes = plan(dockerfile, latest, work, known_events(args.root))
    if not changes:
        print("bump_agents: both pins are current", file=sys.stderr)
        print("bumped=false")
        return
    for change in changes:
        dockerfile = set_pin(dockerfile, change["arg"], change["new"])
    if not args.dry_run:
        path.write_text(dockerfile)
    if args.body_file:
        args.body_file.write_text(pr_body(changes))
    print("bumped=true")
    print("branch=%s" % branch_name(changes))
    print("title=%s" % title(changes))


if __name__ == "__main__":
    main()
