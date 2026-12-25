"""User config for devbox itself: $DEVBOX_CONFIG or ~/.config/devbox/config.toml,
with a machine-local local.toml in the same directory over it.

Only the devbox server reads it. A missing or broken file means defaults,
never an error, so a typo can't stop message delivery.
"""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.10 on a remote target, which never reads the file
    tomllib = None

_cache = {}
# Settings and providers both rewrite local.toml; one read-modify-write at a time keeps either from dropping the other's change.
_writing = threading.Lock()


def path():
    return Path(os.environ.get("DEVBOX_CONFIG") or Path.home() / ".config/devbox/config.toml")


def local_path():
    return path().with_name("local.toml")


def _stamp(file):
    try:
        info = file.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _parse(file):
    """One file's tables; a missing or broken file is empty."""
    if _stamp(file) is None:
        return {}
    try:
        return tomllib.loads(file.read_text())
    except (OSError, ValueError) as exc:
        print("devbox: ignoring %s: %s" % (file, exc), file=sys.stderr)
        return {}


def _overlay(base, top):
    """`top` over `base`, merging one level: a table's keys, not whole tables."""
    merged = dict(base)
    for name, value in top.items():
        if isinstance(value, dict) and isinstance(merged.get(name), dict):
            merged[name] = {**merged[name], **value}
        else:
            merged[name] = value
    return merged


def _layers():
    """(config.toml, local.toml) as parsed tables, re-read when either file changes."""
    if tomllib is None:
        return {}, {}
    files = (path(), local_path())
    key = tuple((file, _stamp(file)) for file in files)
    if _cache.get("key") != key:
        layers = _parse(files[0]), _parse(files[1])
        _cache.update(key=key, layers=layers, data=_overlay(*layers))
    return _cache["layers"]


def load():
    """config.toml with local.toml over it, re-read when either file changes."""
    _layers()
    return _cache.get("data", {})


def lookup(table, key):
    """(value, file name) for each file that sets the key, local.toml first."""
    for name, layer in zip(("local.toml", "config.toml"), reversed(_layers())):
        value = layer.get(table)
        if isinstance(value, dict) and key in value:
            yield value[key], name


def section(name):
    value = load().get(name)
    return value if isinstance(value, dict) else {}


def write_local(changes):
    """Set or remove keys in local.toml. CHANGES maps table -> {key: value, or None to remove}.

    Refuses to touch a local.toml it can't parse or can't write back whole, so a hand-edited
    file is never clobbered. Replaced atomically, mode 0600.
    """
    with _writing:
        _write_local(changes)
        _cache.clear()  # file timestamps are coarse: a same-size rewrite within one tick would look unchanged


def _write_local(changes):
    file = local_path()
    current = _parse_strict(file)
    for table, keys in changes.items():
        merged = dict(current.get(table) or {})
        for key, value in keys.items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = value
        if merged:
            current[table] = merged
        else:
            current.pop(table, None)
    text = _dumps(current)
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=file.parent, prefix=".local.toml.")
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
        os.replace(temp, file)
    except BaseException:
        os.unlink(temp)
        raise


def _parse_strict(file):
    if tomllib is None:
        raise ValueError("TOML is not supported on this Python")
    if _stamp(file) is None:
        return {}
    try:
        return tomllib.loads(file.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError("%s is not valid TOML, fix or remove it first: %s" % (file, exc))


# Tables whose entries are tables keyed by id, such as [providers."opencode-go"]. Any other nested
# table is one devbox didn't write, so saving refuses it rather than guess at its shape.
TABLES_OF_TABLES = ("providers",)


def _dumps(data):
    """Top-level scalars, then one `[table]` per table of scalars and string lists, and one
    `[table."id"]` per entry of a table in TABLES_OF_TABLES."""
    lines = ["%s = %s" % (key, _value(value)) for key, value in data.items() if not isinstance(value, dict)]
    for name, table in data.items():
        if not isinstance(table, dict):
            continue
        if name in TABLES_OF_TABLES:
            for entry, fields in table.items():
                lines += ["", "[%s.%s]" % (_key(name), _key(entry))] + _assignments(fields)
        else:
            lines += ["", "[%s]" % _key(name)] + _assignments(table)
    return "\n".join(lines).lstrip("\n") + "\n"


def _assignments(table):
    if not isinstance(table, dict):
        raise ValueError("local.toml holds a value devbox can't rewrite safely: %r" % (table,))
    return ["%s = %s" % (_key(key), _value(value)) for key, value in table.items()]


def _key(key):
    return key if key.replace("_", "").replace("-", "").isalnum() else json.dumps(key)


def _value(value):
    """A TOML literal, or a ValueError for a shape this writer doesn't cover (nested tables, floats of inf)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and value == value and abs(value) != float("inf"):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return "[" + ", ".join(json.dumps(item) for item in value) + "]"
    raise ValueError("local.toml holds a value devbox can't rewrite safely: %r" % (value,))
