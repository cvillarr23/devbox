"""The normalized lifecycle event a managed agent extension reports.

The extension sends one small envelope per event. This module validates it and maps it to the
pane state and progress-signal shapes devbox already stores, so dashboards and telemetry never
need to know the harness's own event names. Runs in the helper bundle, so Python 3.10 only.
"""
import re

from devbox import redact

VERSION = 1
KINDS = ("session_start", "turn_start", "tool_start", "tool_end", "compact", "model", "turn_end", "session_end")
OUTCOMES = ("completed", "aborted", "error")
_REASONS = ("manual", "threshold", "overflow")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$")
_TOOL = re.compile(r"^[A-Za-z0-9_.:/@+-]{1,80}$")
_MAX_TEXT = 2048
_MAX_SUMMARY = 500

_STATES = {
    "session_start": "idle",
    "turn_start": "working",
    "tool_start": "working",
    "tool_end": "working",
    "turn_end": "done",
    "session_end": "end",
}


class InvalidEvent(ValueError):
    """An event the bridge refuses: unknown version/kind or a field of the wrong shape."""


def parse(raw):
    """The checked, bounded event record from RAW, or raise InvalidEvent."""
    if not isinstance(raw, dict):
        raise InvalidEvent("event must be an object")
    if raw.get("v") != VERSION:
        raise InvalidEvent("unsupported event version")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise InvalidEvent("unknown event kind")
    event = {"v": VERSION, "kind": kind}
    for key, value in (("session_id", _SAFE_ID), ("model", _MODEL), ("provider", _MODEL)):
        item = raw.get(key)
        if item:
            event[key] = _check(item, value, key)
    transcription = raw.get("transcript_path")
    if isinstance(transcription, str) and transcription and "\0" not in transcription:
        event["transcript_path"] = transcription[:4096]
    cwd = raw.get("cwd")
    if isinstance(cwd, str) and cwd and "\0" not in cwd:
        event["cwd"] = cwd[:4096]
    tool = raw.get("tool")
    if tool:
        event["tool"] = _check(tool, _TOOL, "tool")
    if "failed" in raw:
        if not isinstance(raw["failed"], bool):
            raise InvalidEvent("failed must be a boolean")
        event["failed"] = raw["failed"]
    if raw.get("outcome") is not None:
        if raw["outcome"] not in OUTCOMES:
            raise InvalidEvent("unknown outcome")
        event["outcome"] = raw["outcome"]
    if raw.get("reason") is not None:
        if raw["reason"] not in _REASONS:
            raise InvalidEvent("unknown compaction reason")
        event["reason"] = raw["reason"]
    for key, limit in (("error", _MAX_TEXT), ("summary", _MAX_SUMMARY)):
        value = raw.get(key)
        if isinstance(value, str) and value:
            event[key] = _bounded(value, limit)
    return event


def _check(value, pattern, name):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise InvalidEvent("invalid " + name)
    return value


def _bounded(value, limit):
    line = value.strip().splitlines()[0] if value.strip() else ""
    return redact.redact(line)[:limit]


def state(event):
    """The pane state EVENT reports, or None when it leaves the state alone."""
    kind = event["kind"]
    if kind == "turn_end" and event.get("outcome") == "aborted":
        return "idle"
    if kind == "turn_end" and event.get("outcome") == "error":
        return "done"
    return _STATES.get(kind)


def signal_payload(event):
    """The hook-signal payload for EVENT, or None when it says nothing about progress."""
    kind = event["kind"]
    common = {"session_id": event.get("session_id", "")}
    if kind == "session_start":
        return {"hook_event_name": "SessionStart", **common}
    if kind == "turn_start":
        return {"hook_event_name": "UserPromptSubmit", **common}
    if kind == "compact":
        return {"hook_event_name": "PreCompact", "trigger": event.get("reason", ""), **common}
    if kind == "turn_end" and event.get("outcome") != "aborted":
        return {"hook_event_name": "Stop", "last_assistant_message": event.get("summary", ""), **common}
    if kind == "tool_end" and event.get("failed"):
        return {"hook_event_name": "PostToolUseFailure", "tool_name": event.get("tool", ""),
                "error": event.get("error", ""), **common}
    if kind == "session_end":
        return {"hook_event_name": "SessionEnd", **common}
    return None
