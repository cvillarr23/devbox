"""The installed Pi harness and the managed extension devbox ships with it.

Devbox never writes to Pi's config or extension directory. The extension is a file in devbox's own
tree, loaded with Pi's --extension flag, and these checks report whether the installed Pi is new
enough to run it. Runs in the helper bundle, so Python 3.10 only.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

MIN_VERSION = (1, 12, 0)
EXTENSION_VERSION = 1
BRIDGE_VERSION = 1
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")
SHIM_MARKER = b"devbox-managed-pi-wrapper"


def extension_path():
    """The managed extension file in this devbox install."""
    return Path(__file__).resolve().with_name("pi_extension.js")


def agent_dir(env=None):
    """Pi's config directory for this user, as Pi resolves it."""
    env = os.environ if env is None else env
    moved = env.get("PI_CODING_AGENT_DIR")
    if moved:
        return Path(moved)
    home = env.get("HOME")
    return (Path(home) if home else Path.home()) / ".pi" / "agent"


def executable(env=None):
    """The pi executable, from PATH or Pi's default install location."""
    found = _on_path(env)
    if found:
        return found
    local = agent_dir(env) / "bin" / "pi"
    return str(local) if local.is_file() and os.access(local, os.X_OK) else None


def _on_path(env):
    """Pi on the PATH of ENV, or the process's PATH when ENV is None, skipping devbox's pi shim."""
    if env is None:
        raw = os.environ.get("PATH") or os.defpath
    else:
        if "PATH" not in env:
            return None
        raw = str(env.get("PATH") or "")
    for folder in raw.split(os.pathsep):
        candidate = os.path.join(folder or os.curdir, "pi")
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK) and not _is_shim(candidate):
            return candidate
    return None


def _is_shim(path):
    """Whether PATH is devbox's session pi wrapper, not the Pi executable."""
    try:
        with open(path, "rb") as f:
            return SHIM_MARKER in f.read(1024)
    except OSError:
        return False


def version_of(path):
    """The version `PATH --version` prints, or "" when it can't be read."""
    if not path:
        return ""
    try:
        done = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    output = (done.stdout or done.stderr).strip().splitlines()
    return output[0].strip() if done.returncode == 0 and output else ""


def parse_version(text):
    """(major, minor, patch) from TEXT, or None."""
    match = _VERSION.search(text or "")
    return tuple(int(part) for part in match.groups()) if match else None


def supported(version):
    parsed = parse_version(version)
    return bool(parsed and parsed >= MIN_VERSION)


def check(env=None):
    """What this machine has for Pi. Never reads credentials or writes Pi's config."""
    path = executable(env)
    version = version_of(path)
    extension = extension_path()
    problem = ""
    if not path:
        problem = "Pi is not installed (pi was not found on PATH)"
    elif not version:
        problem = "Pi's version could not be read from `pi --version`"
    elif not supported(version):
        problem = "Pi %s is older than %d.%d.%d" % ((version, *MIN_VERSION))
    elif not extension.is_file():
        problem = "devbox's managed Pi extension is missing from this install"
    return {
        "installed": bool(path),
        "executable": path or "",
        "version": version,
        "supported": not problem,
        "extension": str(extension),
        "extension_version": EXTENSION_VERSION,
        "problem": problem,
    }


def require(env=None):
    """The Pi check, raising ValueError with its problem when Pi cannot run a devbox session."""
    result = check(env)
    if result["problem"]:
        raise ValueError(result["problem"])
    return result
