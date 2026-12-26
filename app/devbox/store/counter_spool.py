"""Counters from code that runs inside a session, handed to the gateway: sessions/<name>/telemetry.jsonl.

Hooks and other in-session code `append` a compact counter and send nothing: the gateway reads the file
(`take`) on a status tick for a local session, and a remote helper returns it in its snapshot under the
`telemetry` feature, so only the gateway ever counts or sends. The files are written whatever the user
consented to, because they never leave the machine.

Standard library and `devbox_store` only, so a hook and a remote helper can import it. It knows nothing of
the catalog: the gateway checks each counter against it when it counts it.
"""
import hashlib
import json
import os

from devbox.store import devbox_store as store

FILE = "telemetry.jsonl"
MAX_BYTES = 256 * 1024  # as the event log: more is dropped until the gateway has read it
MAX_TAKEN = 500  # counters one `take` returns


def _path(name):
    return os.path.join(store.session_dir(name), FILE)


def append(name, event, value=1, **fields):
    """Add one counter, EVENT with FIELDS, to session NAME's spool. Does nothing once the file is full.
    Never raises: a counter must not break the hook that counts it. A session folder that is gone stays gone."""
    line = json.dumps({"n": event, "f": fields, "v": value}, separators=(",", ":"), default=str) + "\n"
    try:
        with store._locked(name, create=False):
            if os.path.exists(_path(name)) and os.path.getsize(_path(name)) >= MAX_BYTES:
                return
            created = not os.path.exists(_path(name))
            fd = os.open(_path(name), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a") as f:
                f.write(line)
            if created:
                store._hand_to_owner(_path(name))
    except (OSError, ValueError, TypeError):
        pass


def exception_type(exc):
    """The lowercased name of the first built-in exception class in EXC's MRO, else `other`. A third-party
    class (aiohttp's ClientConnectorError) reports as its built-in base, never by its own name."""
    for cls in type(exc).__mro__:
        if cls.__module__ == "builtins" and issubclass(cls, BaseException):
            return cls.__name__.lower()
    return "other"


def innermost_location(tb):
    """`module:function` of the innermost devbox frame of traceback TB, else `<external>`. No path, line,
    message or local is read."""
    location = "<external>"
    while tb is not None:
        module = tb.tb_frame.f_globals.get("__name__", "")
        if module == "devbox" or module.startswith("devbox."):
            location = "%s:%s" % (module, tb.tb_frame.f_code.co_name)
        tb = tb.tb_next
    return location


def location_hash(location):
    return hashlib.sha256(location.encode()).hexdigest()[:8]


def exception_fields(source, exc):
    """The `error.exception` fields for EXC caught in SOURCE: type and code location, nothing of the message."""
    return {"source": source, "exc_type": exception_type(exc), "frame": location_hash(innermost_location(exc.__traceback__))}


def exception_record(source, exc):
    """The counter `take` returns for EXC caught in SOURCE, for a caller that has no session spool."""
    return {"n": "error.exception", "f": exception_fields(source, exc), "v": 1}


def append_exception(name, source, exc):
    """Spool one `error.exception` for EXC, caught in code that runs inside session NAME. Never raises."""
    try:
        append(name, "error.exception", **exception_fields(source, exc))
    except Exception:
        pass


def take(name):
    """The counters in session NAME's spool, oldest first, as [{"n", "f", "v"}]. The file is emptied, so
    each counter is handed over once. At most MAX_TAKEN; a torn line is skipped. A session that has
    ended has none, and its folder is not brought back."""
    path = _path(name)
    try:
        with store._locked(name, create=False):
            with open(path) as f:
                lines = f.readlines()
            os.truncate(path, 0)
    except OSError:
        return []
    found = []
    for line in lines[:MAX_TAKEN]:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and isinstance(record.get("n"), str) and isinstance(record.get("f"), dict):
            found.append({"n": record["n"], "f": record["f"], "v": record.get("v", 1)})
    return found
