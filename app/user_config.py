"""User config for devbox itself: $DEVBOX_CONFIG or ~/.config/devbox/config.toml,
with a machine-local local.toml in the same directory over it.

Only the devbox server reads it. A missing or broken file means defaults,
never an error, so a typo can't stop message delivery.
"""
import os
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.10 on a remote target, which never reads the file
    tomllib = None

_cache = {}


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


def load():
    """config.toml with local.toml over it, re-read when either file changes."""
    if tomllib is None:
        return {}
    files = (path(), local_path())
    key = tuple((file, _stamp(file)) for file in files)
    if _cache.get("key") != key:
        _cache.update(key=key, data=_overlay(_parse(files[0]), _parse(files[1])))
    return _cache["data"]


def section(name):
    value = load().get(name)
    return value if isinstance(value, dict) else {}
