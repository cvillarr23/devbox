#!/usr/bin/env python3
"""Drives real Zellij the way devbox does: spawn, read the screen, answer a prompt, nudge, resume, kill.

    python3 tests/smoke/pane_check.py                                    # this checkout, the zellij on PATH
    docker exec -i devbox-ci python3 - --scroll-region < tests/smoke/pane_check.py    # inside the image

`--scroll-region` adds a sequence that ends the whole session on Zellij 0.41.2. Pass it only where the image's
own Zellij is under test: a target may keep an older one.

It calls the remote helper's operations in this process, which are the same functions the gateway runs
for local sessions. The agent is FAKE: a script called `claude` that shows the folder-trust dialog, then
echoes each line it gets. Home, state, config and Zellij's sockets are in a temporary directory, so real
sessions are neither seen nor touched.
"""
import collections
import fcntl
import os
import pty
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[2] / 'app' if '__file__' in globals() else None
APP = HERE if HERE and HERE.is_dir() else Path('/opt/devbox/app')
NAME = 'panecheck'
RESUMED = '0b7f3c52-8a1e-4d2b-9c61-5e4f7a8b9c10'
# A scroll region whose top is below its bottom, then a scroll up, a scroll down and a reverse index.
INVERTED_SCROLL_REGION = r"printf '\033[999;2r\033[S\033[T\033M'"

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import os, sys, tty

def show(cursor):
    rows = ['No, exit', 'Yes, I trust this folder']
    print('\x1b[2J\x1b[H Trust this folder?\r\n\r\n' + ''.join(
        ' %s %s\r\n' % ('❯' if i == cursor else ' ', row) for i, row in enumerate(rows)), flush=True)

def key():
    return os.read(0, 16).decode()

def trust():
    cursor = 0
    show(cursor)
    while (pressed := key()) != '\r':
        cursor = {'\x1b[B': 1, '\x1b[A': 0}.get(pressed, cursor)
        show(cursor)
    print('trusted=%s\r' % cursor, flush=True)

def echo():
    line = ''
    while True:
        for char in key():
            if char == '\r':
                print('agent got: %s\r' % line, flush=True)
                line = ''
            else:
                line += char

tty.setraw(0)
print('args: %s\r' % ' '.join(sys.argv[1:]), flush=True)
if '--resume' not in sys.argv:
    trust()
echo()
'''


def isolate(root):
    """Point everything devbox and Zellij read or write into ROOT, before devbox is imported."""
    for key in [k for k in os.environ if k.startswith(('ZELLIJ', 'DEVBOX', 'CLAUDE'))]:
        del os.environ[key]
    for folder in ('home', 'state', 'bin', 'sock', 'work'):
        (root / folder).mkdir()
    agent = root / 'bin/claude'
    agent.write_text(FAKE_CLAUDE)
    agent.chmod(0o755)
    os.environ.update(HOME=str(root / 'home'), SHELL='/bin/sh', DEVBOX_STATE_DIR=str(root / 'state'),
                      DEVBOX_CONFIG=str(root / 'config.toml'), ZELLIJ_SOCKET_DIR=str(root / 'sock'),
                      XDG_CACHE_HOME=str(root / 'home/.cache'), XDG_CONFIG_HOME=str(root / 'home/.config'),
                      PATH='%s:%s' % (root / 'bin', os.environ['PATH']))


def record_zellij_calls(calls):
    """Keep what each `zellij` command devbox runs returned: devbox itself only sees that a read or a key failed."""
    run = subprocess.run

    def recorded(argv, *args, **kwargs):
        try:
            result = run(argv, *args, **kwargs)
        except subprocess.SubprocessError as exc:
            calls.append(repr(exc))
            raise
        if argv[0] == 'zellij':
            calls.append('exit %s: %s\n    stdout %r\n    stderr %r' % (
                result.returncode, ' '.join(argv), result.stdout, result.stderr))
        return result
    subprocess.run = recorded


def wait(what, condition, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = condition()
        if value:
            return value
        time.sleep(.3)
    raise SystemExit('FAILED: timed out waiting for ' + what)


def main(root, scroll_region=False):
    sys.path.insert(0, str(APP))
    from devbox.agents import agent_state, pane_input
    from devbox.remote import remote
    from devbox.runtime import spawn
    from devbox.store import devbox_store as store

    spawn.watch_trust = lambda name, cwd: None  # it looks at the same screen, and would move focus under the check

    def ask(operation, **request):
        return remote.rpc({'operation': operation, 'session': NAME, **request})

    def screen(pane, text):
        """Wait until PANE shows TEXT. A failed read is a failure at once, not a reason to look again."""
        def shown():
            unattended()
            seen = pane_input.dump_screen(NAME, pane)
            if seen is None:
                raise SystemExit('FAILED: could not read pane %s' % pane)
            return seen if text in seen else None
        return wait('%r in pane %s' % (text, pane), shown)

    def unattended():
        """Wait until the last call's short-lived client has left; a call that relied on it would fail."""
        wait('clients to leave', lambda: not pane_input.focused_panes(NAME))

    def type_line(pane, text):
        unattended()
        assert pane_input.type_line(NAME, pane, text), 'could not type into pane %s' % pane

    def survives_inverted_scroll_region():
        """Any program in a pane can send this. A Zellij server that panics on it takes the agent down too."""
        type_line('1', INVERTED_SCROLL_REGION + '; echo survived-$((40+2))')
        screen('1', 'survived-42')
        assert NAME in spawn.live_sessions(), 'the session ended'

    def viewers_on_different_panes():
        """Two clients, first both on pane 0. The step takes only the one Zellij acts through off it on 0.46
        (on 0.41 both), so pane 0 still looks focused when keys would go elsewhere."""
        unattended()
        clients = []
        for count in (1, 2):
            clients.append(pane_input.pty_client(['zellij', 'attach', NAME]))
            wait('client %s' % count, lambda: len(pane_input.focused_panes(NAME)) == count)
        subprocess.run(['zellij', '-s', NAME, 'action', 'focus-next-pane'], check=True)
        time.sleep(.5)
        return clients

    def watching_leaves_the_size_alone():
        """A narrow read-only viewer beside a wide one, opened as the helper's `watch` command does."""
        wide = pane_input.pty_client(['zellij', 'attach', NAME])
        wait('the wide client', lambda: pane_input.focused_panes(NAME))
        code = 'import sys; sys.path.insert(0, %r); from devbox.runtime import spawn; sys.exit(spawn.run_watcher(%r))' % (str(APP), NAME)
        try:
            def size():
                assert pane_input.type_line(NAME, '1', 'clear; echo size-$(stty size | tr " " x)-end')
                return wait('the size', lambda: re.findall(r'size-(\d+x\d+)-end', pane_input.dump_screen(NAME, '1') or ''))[-1]
            before = size()
            pid, terminal = pty.fork()
            if pid == 0:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 80, 0, 0))
                os.execv(sys.executable, [sys.executable, '-c', code])
            watchers = lambda: subprocess.run(['pgrep', '-f', 'zellij .*watch ' + NAME], capture_output=True, text=True).stdout.split()
            wait('the watcher', watchers)
            said = bytearray()

            def marked():
                said.extend(os.read(terminal, 65536))
                return b'\x1bP=1s\x1b' in said and b'\x1bP=2s\x1b' in said  # what the gateway paces by
            wait('a marked drawing', marked)
            threading.Thread(target=pane_input._drain, args=(terminal,), daemon=True).start()
            time.sleep(1)
            assert size() == before, 'the watcher changed the size'
            os.kill(pid, signal.SIGHUP)  # what ttyd sends when the page closes
            wait('the watcher to end', lambda: not watchers(), timeout=5)
            os.waitpid(pid, 0)
        finally:
            pane_input._detach(wide)

    print(subprocess.run(['zellij', '--version'], capture_output=True, text=True).stdout.strip())
    work = str(root / 'work')
    ask('spawn', cwd=work, prompt='hello', spec={'agent': 'claude', 'model': '', 'permission_mode': ''})
    assert spawn.live_sessions() == [NAME], spawn.live_sessions()
    try:
        screen('0', 'Trust this folder?')
        print('spawn and screen read: passed')

        record = agent_state.write_prompt(NAME, '0', 'claude', 'trust', source='screen', trust={'path': work})
        unattended()
        result = ask('answer', prompt_id=record['id'], answer={'choice': 'trust'})
        assert result['result'] == 'delivered', result
        screen('0', 'trusted=1')
        print('prompt answer: passed')

        type_line('1', 'echo shell-$ZELLIJ_SESSION_NAME-$((40+2))')
        screen('1', 'shell-%s-42' % NAME)
        type_line('0', 'a nudge')  # focus is on the shell now
        screen('0', 'agent got: a nudge')
        print('nudge into a pane without focus: passed')

        viewers = viewers_on_different_panes()
        try:
            assert pane_input.type_line(NAME, '0', 'a line past two viewers')
            wait('the line in pane 0',
                 lambda: 'agent got: a line past two viewers' in (pane_input.dump_screen(NAME, '0') or ''))
        finally:
            for viewer in viewers:
                pane_input._detach(viewer)
        print('two viewers on different panes: passed')

        assert spawn.terminal_command(NAME, spawn.default_layout())[-2:] == ['attach', NAME]
        ask('ensure-session', cwd=work)
        screen('0', 'agent got: a nudge')
        print('a live session is kept: passed')

        if spawn.can_watch():
            watching_leaves_the_size_alone()
            print('a watcher leaves the size alone and ends on hangup: passed')

        if scroll_region:
            survives_inverted_scroll_region()
            print('an inverted scroll region: passed')
    finally:
        ask('kill')
    wait('the session to end', lambda: NAME not in spawn.live_sessions())

    resume = Path(store.session_dir(NAME)) / 'resume.json'
    resume.write_text('{"agent": "claude", "session_id": "%s", "cwd": "%s"}' % (RESUMED, work))
    ask('ensure-session', cwd=work)
    try:
        screen('0', '--resume ' + RESUMED[:8])
        print('kill, then restore with the conversation resumed: passed')
    finally:
        ask('kill')
    wait('the session to end', lambda: NAME not in spawn.live_sessions())


if __name__ == '__main__':
    # Short and under /tmp: a Unix socket path has about 100 bytes, and macOS's own temp folder uses half.
    folder = Path(tempfile.mkdtemp(prefix='pc-', dir='/tmp'))
    last_calls = collections.deque(maxlen=40)
    record_zellij_calls(last_calls)
    try:
        isolate(folder)
        main(folder, scroll_region='--scroll-region' in sys.argv[1:])
    except BaseException:
        print('The last zellij commands, oldest first:', *last_calls, sep='\n', flush=True)
        raise
    finally:
        shutil.rmtree(folder, ignore_errors=True)
