"""The index of ended sessions, for the graph's History chip and GET /api/history.

Runtime.kill moves a session's folder to <state>/sessions/.archive/<name>-<ns> and appends one entry for it
to <state>/history.jsonl (record). rebuild() indexes the archives that have no entry yet, from their
meta.json and event log: the ones written before the index existed, or whose entry failed to write. It
adds only those, so running it on every start changes nothing the second time. Requests read the index,
which is parsed again only when the file changes, and never the archive.

An entry: {archive, uid, name, kind (pm|worker), parent, parent_uid, started_at, ended_at, work_item,
prs: [{ref, state}], epic}. query() adds `predecessor`, the uid of the PM this one took over from.
"""
import json
import os
import threading
import time

from devbox.store import devbox_store as store

FILE = "history.jsonl"
MAX_ENTRIES = 5000   # the index keeps the newest this many; the archive folders themselves stay
MAX_RESULTS = 500    # entries one query returns, newest first
MAX_QUERY = 200      # characters of `q` and `epic`
RANGES = {"7d": 7 * 86400, "30d": 30 * 86400, "all": None}
WORK_ITEM_FIELDS = ("provider", "key", "title", "state", "url", "links", "parent")
EPIC_FIELDS = ("provider", "key", "title", "url")

_lock = threading.Lock()  # record() runs on the event loop, rebuild() in a thread
_cache = {"stamp": None, "entries": []}


def _path():
    return os.path.join(store.state_dir(), FILE)


def archive_dir():
    return os.path.join(store.sessions_root(), ".archive")


def entries():
    """Every indexed entry, oldest first. A torn or non-JSON line is skipped."""
    path = _path()
    try:
        stat = os.stat(path)
    except OSError:
        return []
    stamp = (path, stat.st_ino, stat.st_mtime_ns, stat.st_size)  # a rewrite is a new inode, maybe in the same tick
    if _cache["stamp"] != stamp:
        _cache.update(stamp=stamp, entries=_parse(path))
    return _cache["entries"]


def _parse(path):
    found = {}
    try:
        with open(path) as f:
            lines = f.readlines()
    except OSError:
        return []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("archive"), str):
            found[entry["archive"]] = entry
    return list(found.values())


def record(entry):
    """Append ENTRY unless its archive is indexed already; True when it was added. Past MAX_ENTRIES the
    file is rewritten with the newest ones."""
    with _lock:
        known = entries()
        if any(e["archive"] == entry["archive"] for e in known):
            return False
        os.makedirs(store.state_dir(), exist_ok=True)
        if len(known) >= MAX_ENTRIES:
            kept = sorted(known + [entry], key=lambda e: e.get("ended_at") or 0)[-MAX_ENTRIES:]
            store._atomic_write(_path(), "".join(_line(e) for e in kept))
        else:
            with open(_path(), "a") as f:
                f.write(_line(entry))
        return True


def _line(entry):
    return json.dumps(entry, separators=(",", ":"), sort_keys=True) + "\n"


def entry(archive, name, meta, work_item, prs, had_children, started_at, ended_at):
    """The index entry of session NAME, archived as ARCHIVE. PRS are PR summaries or {ref, state}."""
    kind = "pm" if had_children else "worker"
    work = _work_item(work_item)
    parent_uid = meta.get("parent_uid") or ""
    return {"archive": archive, "uid": meta.get("uid") or "", "name": name, "kind": kind,
            "parent": store.parent_session(meta), "parent_uid": "" if parent_uid == store.GONE_UID else parent_uid,
            "started_at": started_at, "ended_at": ended_at, "work_item": work, "prs": _prs(prs, meta.get("prs")),
            "epic": _epic(work, kind)}


def _work_item(value):
    return {k: value[k] for k in WORK_ITEM_FIELDS if isinstance(value, dict) and value.get(k)}


def _prs(summaries, listed):
    """[{ref, state}] from the watcher's PR summaries (their lifecycle), then any listed ref they lack."""
    prs, seen = [], set()
    for pr in summaries or []:
        if isinstance(pr, dict) and pr.get("ref") and pr["ref"].lower() not in seen:
            seen.add(pr["ref"].lower())
            prs.append({"ref": pr["ref"], "state": pr.get("lifecycle") or str(pr.get("state") or "").lower()})
    for ref in listed or []:
        if isinstance(ref, str) and ref.lower() not in seen:
            seen.add(ref.lower())
            prs.append({"ref": ref, "state": ""})
    return prs


def _epic(work, kind):
    """A worker's epic is its work item's parent. A PM works the epic itself, so its own item is the epic."""
    epic = work.get("parent") if kind == "worker" else work
    return {k: epic[k] for k in EPIC_FIELDS if epic.get(k)} if isinstance(epic, dict) and epic.get("key") else None


def rebuild():
    """Index every archive folder that has no entry, except those archived after this call started (their
    kill records them with richer data). Returns how many were added."""
    started = time.time_ns()
    try:
        names = sorted(os.listdir(archive_dir()))
    except OSError:
        return 0
    known = {e["archive"] for e in entries()}
    added = 0
    for archive in names:
        ns = archive.rpartition("-")[2]
        if archive in known or not ns.isdigit() or int(ns) >= started:
            continue
        found = _from_archive(archive)
        if found and record(found):
            added += 1
    return added


def _from_archive(archive):
    """The entry of one archive folder, or None for a scratch shell or a folder that is not a session's."""
    name = archive.rpartition("-")[0]
    folder = os.path.join(archive_dir(), archive)
    meta = _archived_meta(folder)
    if not store.valid_name(name) or meta is None or meta.get("kind") == "shell":
        return None
    return from_folder(folder, name, meta, meta.get("work_item"), [])


def from_folder(folder, name, meta, work_item, prs, had_children=False, started_at=None):
    """The entry of session NAME archived at FOLDER (`<name>-<ns>`, so it ended at ns). Its event log adds the
    PRs it saw and whether it had children, and the first event dates its start when STARTED_AT is later."""
    records = _archived_events(folder)
    had_children = had_children or any(r.get("child") and r.get("child") != name for r in records)
    starts = [s for s in (started_at, _started_at(records, folder)) if s]
    archive = os.path.basename(folder)
    return entry(archive, name, meta, work_item, list(prs) + _event_prs(records), had_children,
                 min(starts) if starts else None, int(archive.rpartition("-")[2]) / 1e9)


def _archived_meta(folder):
    try:
        with open(os.path.join(folder, "meta.json")) as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def _archived_events(folder):
    records = []
    for path in ("events.jsonl.1", "events.jsonl"):
        try:
            with open(os.path.join(folder, path)) as f:
                lines = f.readlines()
        except OSError:
            continue
        for line in lines:
            try:
                found = json.loads(line)
            except ValueError:
                continue
            if isinstance(found, dict):
                records.append(found)
    return records


def _event_prs(records):
    """The session's own PRs, each with the last state its `pr` events reached (a child's PR in a parent's
    log carries `child` and is the child's)."""
    latest = {}
    for r in records:
        if r.get("type") == "pr" and isinstance(r.get("ref"), str) and not r.get("child"):
            latest[r["ref"].lower()] = {"ref": r["ref"], "lifecycle": r.get("to") or ""}
    return list(latest.values())


def _started_at(records, folder):
    """The first event's time, else the oldest file in the folder."""
    stamps = [r["at"] for r in records if isinstance(r.get("at"), (int, float))]
    if stamps:
        return min(stamps)
    try:
        return min(os.stat(e.path).st_mtime for e in os.scandir(folder))
    except (OSError, ValueError):
        return None


def query(range_="7d", q="", epic="", live=None, now=None):
    """Ended sessions in RANGE (7d, 30d or all) matching Q and EPIC, newest first and at most MAX_RESULTS,
    grouped by epic and then PM. LIVE is {uid: name} of the running sessions, so a group whose PM is still
    running names it."""
    if range_ not in RANGES:
        raise ValueError("range must be one of: " + ", ".join(RANGES))
    live = live or {}
    annotated = _annotated(entries())
    by_uid = {e["uid"]: e for e in annotated if e["uid"]}
    since = None if RANGES[range_] is None else (now or time.time()) - RANGES[range_]
    found = [e for e in annotated if (since is None or (e.get("ended_at") or 0) >= since) and _matches(e, q, epic)]
    found.sort(key=lambda e: e.get("ended_at") or 0, reverse=True)
    shown = found[:MAX_RESULTS]
    return {"range": range_, "total": len(found), "truncated": len(found) > len(shown),
            "epics": _grouped(shown, by_uid, live)}


def _annotated(found):
    """Copies of FOUND with what only the whole index shows: a session some other entry names as its parent
    is a PM (children re-homed before its kill still count), and each PM's predecessor."""
    parents = {e.get("parent_uid") for e in found if e.get("parent_uid")}
    copies = []
    for e in found:
        copy = dict(e)
        if copy.get("kind") != "pm" and copy.get("uid") in parents:
            copy["kind"] = "pm"
            copy["epic"] = _epic(copy.get("work_item") or {}, "pm")
        copies.append(copy)
    _link_predecessors([e for e in copies if e["kind"] == "pm"])
    return copies


def _link_predecessors(pms):
    """Set `predecessor` on each PM: the session it took over from by `devbox succeed`, else the last PM on
    the same epic that had ended by the time it started."""
    handed = {hop.get("to_uid"): hop.get("from_uid") for hop in store.successions().values() if isinstance(hop, dict)}
    for pm in sorted(pms, key=lambda e: e.get("started_at") or 0):
        pm["predecessor"] = handed.get(pm["uid"]) or _earlier_pm(pm, pms)


def _earlier_pm(pm, pms):
    key = _epic_key(pm)
    earlier = [o for o in pms if key and o is not pm and _epic_key(o) == key
               and (o.get("ended_at") or 0) <= (pm.get("started_at") or 0)]
    return max(earlier, key=lambda o: o.get("ended_at") or 0)["uid"] if earlier else None


def _epic_key(e):
    return ((e.get("epic") or {}).get("key") or "").lower()


def _matches(e, q, epic):
    if epic and _epic_key(e) != epic.strip().lower():
        return False
    q = (q or "").strip().lower()
    return not q or q in _haystack(e)


def _haystack(e):
    """The text `q` searches: name, work item, epic and PR refs."""
    work, epic = e.get("work_item") or {}, e.get("epic") or {}
    parts = [e.get("name"), work.get("key"), work.get("title"), epic.get("key"), epic.get("title"),
             *(p.get("ref") for p in e.get("prs") or [])]
    return "\n".join(str(p) for p in parts if p).lower()


def _grouped(shown, by_uid, live):
    """[{epic, pms: [{pm, sessions}]}]: epics in the order of their newest ending, the one with no epic
    last. A PM entry heads its own group rather than sitting in it."""
    epics = {}
    for e in shown:
        group = epics.setdefault(_epic_key(e), {"epic": e.get("epic"), "pms": {}})
        if e["kind"] == "pm":
            group["pms"].setdefault(e["uid"] or e["archive"], {"pm": e, "sessions": []})["pm"] = e
            continue
        pm_uid = e.get("parent_uid") or ""
        group["pms"].setdefault(pm_uid, {"pm": _pm(pm_uid, by_uid, live), "sessions": []})["sessions"].append(e)
    ordered = sorted(epics.items(), key=lambda kv: kv[0] == "")
    return [{"epic": g["epic"], "pms": list(g["pms"].values())} for _, g in ordered]


def _pm(uid, by_uid, live):
    """The PM of a group: its entry, a stub for a PM still running, or None for sessions with no PM."""
    if not uid:
        return None
    if uid in by_uid:
        return by_uid[uid]
    return {"uid": uid, "name": live[uid], "live": True} if uid in live else {"uid": uid, "name": "", "live": False}
