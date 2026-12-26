"""Per-session event log: <state>/sessions/<name>/events.jsonl.

One JSON object per line, append-only. When the file passes MAX_BYTES it is
renamed to events.jsonl.1 (replacing any older rotation), so a session keeps
at most about two files of history. Appends take the session lock, so
concurrent writers never interleave lines.

Records are summaries, never raw hook payloads. Every record has `at` (unix
seconds, set here) and `type`; the remaining fields depend on the type:

    user_action  actor, via, viewer, target, prompt_id, prompt_type, action,
                 choice, text (capped at MAX_TEXT bytes), result; actor is `user`,
                 or the PM session when via is `delegated` (a plan it approved); via is
                 `auto` for a plan the session's auto_approve_plans setting answered; client is
                 `desktop/<version>` when the desktop app said so, else absent
    auto_nudge   stalled_since; the session's auto_nudge setting messaged a stalled agent
    membership   actor, action, child, parent
    child_ended  child, pr
    pr           ref, url, title, from, to (lifecycle states; from is None on
                 first sight); the parent's copy adds child
    prompt       child, action (opened|ended), prompt_id, prompt_type, labels
                 ({choices: {id: label}, options: [label]}); in the parent's log
    pr_merge     ref, url, policy, result (merged|enabled|refused), summary;
                 the parent's copy adds child
    child_done   child, child_uid, message_id (None while queued for an offline target); in the
                 parent's log when a child reports done
    child_started  child, child_uid; in the parent's log when the child's agent runs its first hook
    child_finished child, child_uid, ref, url, title, sha; in the parent's log when the child's PR is
                 open, out of draft and green (or has no checks), once per head sha
    stalled      child, action (opened|cleared), reason (working|draft_idle), since; in the parent's log
    ci_gave_up   child, ref, since (when its checks were first seen failing; a run that was only
                 cancelled does not count); in the parent's log
    digest       woke, reasons ([{type, at}] of the records that woke the PM), needs, finished,
                 quiet (line counts), held_min; in a PM's log for each wake its digest sent
    context_high child, pct; in the parent's log when a child's context crosses
                 sessions.context_high_tokens
    subagent     pane, action (started|stopped), id, agent_type
    compact      pane, trigger (manual|auto)
    checkpoint   pane, kind (commit|pr|issue|artifact), text (short sha and subject, the PR or
                 issue URL, or `published` for an artifact)
    summary      pane, text (the first line of the agent's last message)
    stop_failure pane, error (the API error type that ended the turn)
                 The last five come from the session's own hook signals
                 (hook_signals), logged by the status hub when they change.

The PM digest (messages.digest_due) reads pr, pr_merge, prompt, child_ended, child_done,
child_started, child_finished, membership, context_high, stuck, stalled and ci_gave_up records
from a parent's log.
"""
import json
import os
import time

from devbox.store import devbox_store as store

FILE = "events.jsonl"
MAX_BYTES = 1024 * 1024
MAX_TEXT = 2048
DEFAULT_LIMIT = 100


def _path(name):
    return os.path.join(store.session_dir(name), FILE)


def _cap_text(value):
    """Cap free text at MAX_TEXT bytes without splitting a character."""
    if isinstance(value, str) and len(value.encode()) > MAX_TEXT:
        return value.encode()[:MAX_TEXT].decode(errors="ignore")
    return value


def append(name, type, create=True, **fields):
    """Append one event to session NAME's log and return the record.

    `type` is the record type and `fields` its payload (see the module
    docstring). `at` is stamped here, and `text` is capped. Rotates first when
    the file is already over MAX_BYTES. Safe to call from any thread or
    process; the session lock serializes writers. With CREATE False a session
    folder that is gone stays gone: FileNotFoundError.
    """
    if not isinstance(type, str) or not type:
        raise ValueError("event type is required")
    record = {"at": time.time(), "type": type, **fields}
    if "text" in record:
        record["text"] = _cap_text(record["text"])
    line = json.dumps(record, separators=(",", ":")) + "\n"
    path = _path(name)
    with store._locked(name, create):
        try:
            if os.path.getsize(path) >= MAX_BYTES:
                os.replace(path, path + ".1")
        except FileNotFoundError:
            pass
        created = not os.path.exists(path)
        with open(path, "a") as f:
            f.write(line)
        if created:
            store._hand_to_owner(path)
    return record


def read(name, type=None, limit=DEFAULT_LIMIT):
    """Newest-last list of the most recent LIMIT events, optionally of one type.

    Reads the previous file too. A torn or non-JSON line is skipped. A session
    that ended has no events here, and reading does not bring its folder back.
    """
    try:
        with store._locked(name, create=False):
            records = _records(name, type)
    except FileNotFoundError:
        return []
    return records[-limit:] if limit else records


def _records(name, type):
    """Every event of NAME (of TYPE, if given), oldest first; caller holds the lock."""
    path, records = _path(name), []
    for p in (path + ".1", path):
        try:
            with open(p) as f:
                lines = f.readlines()
        except FileNotFoundError:
            continue
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and (type is None or record.get("type") == type):
                records.append(record)
    return records
