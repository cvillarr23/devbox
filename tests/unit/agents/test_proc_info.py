import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import pane_input  # noqa: E402
from devbox.agents import proc_info  # noqa: E402

CHILD = '''
import os, sys, time
os.chdir(sys.argv[1])
print("ready", flush=True)
time.sleep(30)
'''


@pytest.fixture
def child(tmp_path, monkeypatch):
    """A live process with known argv, environment and cwd, on the real process table."""
    monkeypatch.delenv('DEVBOX_PROC_ROOT', raising=False)
    env = {**os.environ, 'ZELLIJ_SESSION_NAME': 'probe', 'ZELLIJ_PANE_ID': '7'}
    proc = subprocess.Popen([sys.executable, '-c', CHILD, str(tmp_path), 'marker arg'],
                            env=env, stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == 'ready'
    yield proc
    proc.kill()
    proc.wait()


def test_live_process(child, tmp_path):
    pid = child.pid
    assert pid in proc_info.pids()
    argv = proc_info.argv(pid)
    assert argv[-2:] == [str(tmp_path), 'marker arg']
    env = proc_info.environ(pid)
    assert (env['ZELLIJ_SESSION_NAME'], env['ZELLIJ_PANE_ID']) == ('probe', '7')
    assert os.path.realpath(proc_info.cwd(pid)) == os.path.realpath(tmp_path)
    assert proc_info.parent(pid)[1] == os.getpid()
    ident, started_at = proc_info.start(pid)
    assert ident == proc_info.start(pid)[0]
    assert started_at is None or abs(started_at - time.time()) < 60


def test_gone_process(child):
    pid = child.pid
    child.kill()
    child.wait()
    assert proc_info.start(pid) is None
    for read in (proc_info.argv, proc_info.environ, proc_info.cwd, proc_info.parent):
        with pytest.raises(OSError):
            read(pid)


def test_zombie_has_no_start(monkeypatch):
    monkeypatch.delenv('DEVBOX_PROC_ROOT', raising=False)
    proc = subprocess.Popen([sys.executable, '-c', 'pass'])
    deadline = time.monotonic() + 10
    while proc_info.start(proc.pid) is not None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert proc_info.start(proc.pid) is None
    proc.wait()


def test_fake_proc_tree(tmp_path, monkeypatch):
    root = tmp_path / 'proc'
    (root / '42').mkdir(parents=True)
    (root / '42' / 'cmdline').write_bytes(b'claude\0--resume\0x\0')
    (root / '42' / 'environ').write_bytes(b'A=1\0B=x=y\0junk\0')
    (root / '42' / 'cwd').symlink_to('/workspace')
    fields = ['S', '7'] + ['0'] * 17 + ['250']
    (root / '42' / 'stat').write_text('42 (claude (x)) ' + ' '.join(fields))
    (root / 'stat').write_text('cpu 1 2 3\nbtime 1000\n')
    (root / 'self').mkdir()
    monkeypatch.setenv('DEVBOX_PROC_ROOT', str(root))
    assert proc_info.faked()
    assert proc_info.pids() == [42]
    assert proc_info.argv(42) == ['claude', '--resume', 'x']
    assert proc_info.environ(42) == {'A': '1', 'B': 'x=y'}
    assert proc_info.cwd(42) == '/workspace'
    assert proc_info.parent(42) == ('claude (x)', 7)
    assert proc_info.start(42) == (250, 1000 + 250 / os.sysconf('SC_CLK_TCK'))
    (root / '42' / 'stat').write_text('42 (claude) Z' + ' 0' * 20)
    assert proc_info.start(42) is None


def test_pty_client_gives_a_controlling_terminal(tmp_path):
    out = tmp_path / 'out'
    probe = ('import fcntl, os, struct, sys, termios\n'
             'rows, cols = struct.unpack("HHHH", fcntl.ioctl(0, termios.TIOCGWINSZ, bytes(8)))[:2]\n'
             'os.close(os.open("/dev/tty", os.O_RDWR))\n'
             'print("x" * 200000)\n'
             'open(sys.argv[1], "w").write("%s %d %d" % (os.isatty(0), rows, cols))\n')
    client = pane_input.pty_client([sys.executable, '-c', probe, str(out)], cwd=str(tmp_path))
    assert client.wait(timeout=20) == 0
    assert out.read_text() == 'True 50 200'
