"""What attaching a terminal to a Zellij session needs, kept apart from `spawn` so that it imports little.

`cli.terminal` runs for every terminal that opens, and each import there delays the first screen. Import only
the standard library's small modules, `devbox.paths` and `devbox.store.user_config` here. It runs on Python
3.10: a remote helper uses it too.
"""
import os
import signal
import subprocess
from pathlib import Path

from devbox.paths import APP_ROOT
from devbox.store import user_config

ROOT = APP_ROOT
TELEMETRY_ENV_PREFIX = "DEVBOX_TELEMETRY"


def existing_dir(cwd):
    """(cwd as given, cwd or its nearest existing parent, else $HOME)."""
    cwd = os.path.expanduser(cwd) if cwd else str(Path.home())
    target = Path(cwd)
    while not target.is_dir() and target != target.parent:
        target = target.parent
    if not target.is_absolute() or not target.is_dir():
        target = Path.home()
    return cwd, target


def enter_cwd(cwd):
    """chdir to cwd, or its nearest existing parent, else $HOME, with a one-line notice."""
    cwd, target = existing_dir(cwd)
    os.chdir(target)
    if str(target) != cwd:
        print(f'devbox: {cwd} no longer exists; starting in {target}', flush=True)


def color_env(env):
    """Default TERM/COLORTERM for zellij and its panes; a value the operator set wins.

    Nothing in the pod sets them and the zellij server (and every pane) inherits the
    environment of whoever created the session. xterm.js in ttyd handles 24-bit color.
    """
    for key, value in (("TERM", "xterm-256color"), ("COLORTERM", "truecolor")):
        if not env.get(key):
            env[key] = value
    return env


def chrome_device_env(env):
    """Pin Claude in Chrome to the browser chosen in devbox config; a value already in env wins.

    `DEVBOX_CHROME_DEVICE` or `[browser]` in config.toml: `paired_device`, else
    `remote_device` / `local_device` following DEVBOX_OPEN_TARGET. Unset pins nothing.
    """
    if env.get("CLAUDE_CHROME_PAIRED_DEVICE_ID"):
        return env
    browser = user_config.section("browser")
    target = env.get("DEVBOX_OPEN_TARGET", "auto")
    device = env.get("DEVBOX_CHROME_DEVICE") or browser.get("paired_device") \
        or (browser.get(target + "_device") if target in ("local", "remote") else None)
    if isinstance(device, str) and device.strip():
        env["CLAUDE_CHROME_PAIRED_DEVICE_ID"] = device.strip()
    return env


def zellij_config():
    bundled = ROOT / "zellij.kdl"  # remote helper bundle keeps config beside the code
    return str(bundled if bundled.is_file() else ROOT.parent / "config/zellij.kdl")


def zellij_command():
    """`zellij` with devbox's config, and the config dir named explicitly.

    In a home without ~/.config/zellij/config.kdl (a fresh Homebrew install, a CI runner),
    Zellij 0.46 ignores --new-session-with-layout and starts its default single-shell layout,
    so a spawned agent never starts. Naming the config dir, even one that doesn't exist,
    avoids that. It is the dir Zellij would use anyway, so the user's themes and layouts stay.
    """
    config_dir = os.environ.get("ZELLIJ_CONFIG_DIR") or os.path.expanduser("~/.config/zellij")
    return ["zellij", "--config", zellij_config(), "--config-dir", config_dir]


def live_sessions(env=None, timeout=None):
    """Names of running Zellij sessions; EXITED (resurrectable) ones are left out."""
    listed = subprocess.run(["zellij", "list-sessions", "-n"], env=env, timeout=timeout,
                            capture_output=True, text=True).stdout.splitlines()
    return [line.split()[0] for line in listed if line.strip() and "(EXITED" not in line]


def run_watcher(name):
    """Show session NAME read-only on this terminal until either ends; returns the exit code. It never creates
    the session.

    `zellij watch` ignores the hangup of a closed terminal, so it runs as a child that this process kills.

    With TERM=alacritty Zellij puts each drawing between synchronized-output markers, so the gateway can pace
    them (`gateway/watch_pacer.py`)."""
    child, hung_up = None, False

    def end(*_):
        nonlocal hung_up
        hung_up = True
        if child:
            child.kill()

    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, end)
    child = subprocess.Popen(zellij_command() + ["watch", name], env={**os.environ, "TERM": "alacritty"})
    if hung_up:  # before CHILD was set
        child.kill()
    return child.wait()


def default_layout():
    bundled = ROOT / "layout.kdl"  # remote helper bundle keeps the layout beside the code
    return bundled if bundled.is_file() else ROOT.parent / "config/layout.kdl"


def bin_dir():
    """The CLI shims sessions get on PATH: DEVBOX_BIN_DIR (a native install's, which outlives
    an upgrade), beside the code in the helper bundle, the repo's bin/ in the image."""
    if os.environ.get("DEVBOX_BIN_DIR"):
        return Path(os.environ["DEVBOX_BIN_DIR"])
    bundled = ROOT / "bin"
    return bundled if bundled.is_dir() else ROOT.parent / "bin"


def devbox_open():
    return str(bin_dir() / "devbox-open")
