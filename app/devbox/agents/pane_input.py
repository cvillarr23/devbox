"""Type into a specific Zellij pane, or read what it shows.

Zellij before 0.44 can only type into, and read, the focused pane of an
attached client, and a remote target may still have one. So on every version
this attaches a short-lived client when none is attached, moves focus until
the target pane has it, then types the line and presses Enter.

Typing takes the session's typing lock (devbox_store.typing_lock), the same
one a prompt answer holds for its whole claim, look and type sequence.
"""
import contextlib
import fcntl
import functools
import json
import os
import pty
import re
import shutil
import struct
import subprocess
import tempfile
import termios
import threading
import time

from devbox.store import devbox_store as store
from devbox.agents import prompt_templates

# Panes per tab in a devbox session are few; this bounds the focus search.
MAX_FOCUS_STEPS = 8


def _action(session, *args):
    try:
        result = subprocess.run(["zellij", "-s", session, "action", *args],
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _zellij_version():
    """(major, minor) of the zellij on PATH, or None when it doesn't say."""
    try:
        result = subprocess.run(["zellij", "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r"(\d+)\.(\d+)", result.stdout)
    return (int(found[1]), int(found[2])) if found else None


def _dump_args(version, path):
    """`dump-screen` into PATH. Zellij 0.44 replaced the positional path with --path and refuses the old form.
    An unknown VERSION is taken for a current one."""
    return ["dump-screen", path] if version and version < (0, 44) else ["dump-screen", "--path", path]


def _focus_by_client(session):
    """{client id: the pane it is focused on} for each attached client.

    `terminal_3` becomes "3", the id hooks report. `plugin_3` is another pane and stays whole."""
    out = _action(session, "list-clients") or ""
    rows = [row.split(None, 2) for row in out.splitlines()[1:]]
    return {cols[0]: cols[1].removeprefix("terminal_") for cols in rows if len(cols) >= 2}


def focused_panes(session):
    """Pane id focused by each attached client."""
    return list(_focus_by_client(session).values())


def _controlling_tty():
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def _drain(fd):
    try:
        while os.read(fd, 65536):
            pass
    except OSError:
        pass
    finally:
        os.close(fd)


def pty_client(argv, cwd=None, env=None):
    """Run a terminal client on a throwaway pty, like `script -q /dev/null`
    but without the flags that differ between util-linux and BSD `script`."""
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 0, 0))
        client = subprocess.Popen(argv, cwd=cwd, env=env, stdin=slave, stdout=slave, stderr=slave,
                                  preexec_fn=_controlling_tty)
    except BaseException:
        os.close(master)
        raise
    finally:
        os.close(slave)
    # Nobody reads the output, but a full pty buffer would stall the client.
    threading.Thread(target=_drain, args=(master,), daemon=True).start()
    return client


def _attach_temporary_client(session):
    """A detached session silently drops typed text; a pty client makes it attached."""
    # The remote helper runs without a terminal, so TERM may be unset; zellij won't start without one.
    env = {**os.environ, "TERM": os.environ.get("TERM") or "xterm-256color"}
    try:
        client = pty_client(["zellij", "attach", session], env=env)
    except OSError:
        return None
    for _ in range(20):
        if focused_panes(session):
            return client
        time.sleep(0.25)
    _detach(client)
    return None


def _detach(client):
    client.terminate()
    try:
        client.wait(timeout=5)
    except subprocess.TimeoutExpired:
        client.kill()


def _detach_later(client):
    """Detach without waiting: a Zellij client takes about 2s to exit after SIGTERM, and the
    keys are already typed, so an answer or nudge shouldn't wait for it."""
    client.terminate()
    threading.Thread(target=_detach, args=(client,), daemon=True).start()


def _focus(session, pane):
    """Focus PANE in the client Zellij acts through; False when that can't be shown.

    Zellij types and reads through one attached client and doesn't say which: one fixed
    client on 0.41, the last one to press a key on 0.46. While viewers look at different
    panes, a client on PANE may be another one, and keys would land elsewhere. The acting
    client is known once every client is on PANE, or once a step has moved one onto it."""
    before = _focus_by_client(session)
    if _all_on(pane, before):
        return True
    for _ in range(MAX_FOCUS_STEPS):
        _action(session, "focus-next-pane")
        time.sleep(0.2)
        after = _focus_by_client(session)
        if _all_on(pane, after) or _moved_onto(pane, before, after):
            return True
        before = after
    return False


def _all_on(pane, focus):
    return bool(focus) and set(focus.values()) == {pane}


def _moved_onto(pane, before, after):
    """Whether a client that was attached BEFORE has stepped onto PANE."""
    return any(after.get(client) == pane != was for client, was in before.items())


def type_line(session, pane, text):
    """Type TEXT plus Enter into SESSION's PANE; False when the pane can't be focused.

    Waits for the typing lock, and refuses (False) while the user holds the
    user-typing lease, so the line is tried again later."""
    text = " ".join(text.split())
    try:
        with store.typing_lock(session):
            if store.typing_held(session):
                return False
            with attached(session) as pane_io:
                if not pane_io.press(pane, [text]):
                    return False
                time.sleep(0.3)
                return pane_io.press(pane, ["ENTER"])
    except OSError:
        return False


class _Pane:
    """dump/press on one session's panes through the client `attached` keeps."""

    def __init__(self, session):
        self.session = session

    @functools.cached_property
    def _version(self):
        """Read once per attachment, not per process: Zellij can be upgraded under a running helper."""
        return _zellij_version()

    def dump(self, pane):
        """The visible text of PANE, or None when it can't be focused or read."""
        folder = tempfile.mkdtemp(prefix="devbox-screen-")
        try:
            if not _focus(self.session, str(pane)):
                return None
            path = os.path.join(folder, "screen.txt")
            if _action(self.session, *_dump_args(self._version, path)) is None:
                return None
            with open(path, errors="replace") as f:
                return f.read()
        except OSError:
            return None
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def size(self, pane):
        """[columns, rows] of PANE's text, or None: Zellij before 0.44 doesn't list panes."""
        try:
            panes = json.loads(_action(self.session, "list-panes", "--json") or "[]")
            return next(([p["pane_content_columns"], p["pane_content_rows"]] for p in panes
                         if not p["is_plugin"] and str(p["id"]) == str(pane)), None)
        except (ValueError, KeyError, TypeError):
            return None

    def press(self, pane, keys):
        """Send KEYS to PANE, in order: names from prompt_templates.KEYS, or literal text.
        False when the pane can't be focused or a key isn't taken."""
        for key in keys:
            if not _focus(self.session, str(pane)):
                return False
            if key in prompt_templates.KEYS:
                ok = _action(self.session, "write", *[str(b) for b in prompt_templates.KEYS[key].encode()])
            else:
                ok = _action(self.session, "write-chars", key)
            if ok is None:
                return False
        return True


@contextlib.contextmanager
def attached(session):
    """A _Pane for SESSION, with a short-lived client attached for the duration
    when no client is attached (a detached session drops typed text)."""
    client = None if focused_panes(session) else _attach_temporary_client(session)
    try:
        yield _Pane(session)
    finally:
        if client:
            _detach_later(client)


def dump_screen(session, pane):
    """The visible text of SESSION's PANE, or None when it can't be focused or read."""
    with attached(session) as pane_io:
        return pane_io.dump(pane)


def press(session, pane, keys):
    """Send KEYS (see _Pane.press) to SESSION's PANE; the caller holds the typing lock."""
    with attached(session) as pane_io:
        return pane_io.press(pane, keys)
