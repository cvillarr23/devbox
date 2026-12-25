"""Listening TCP ports per session, read from a fake /proc tree and, at the end, from the real one."""
import os
import socket
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import listen_ports

HEADER = '  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n'
LISTEN, ESTABLISHED = '0A', '01'


def _hex(address):
    family = socket.AF_INET6 if ':' in address else socket.AF_INET
    raw = socket.inet_pton(family, address)
    return ''.join('%08X' % int.from_bytes(raw[i:i + 4], sys.byteorder) for i in range(0, len(raw), 4))


class Proc:
    def __init__(self, root):
        self.root = root
        (root / 'net').mkdir(parents=True)
        self.sockets([])

    def sockets(self, rows):
        """ROWS of (address, port, inode[, state])."""
        tables = {'tcp': [], 'tcp6': []}
        for i, (address, port, inode, *state) in enumerate(rows):
            tables['tcp6' if ':' in address else 'tcp'].append(
                '%4d: %s:%04X %s:0000 %s 00000000:00000000 00:00000000 00000000  1000        0 %d 1\n'
                % (i, _hex(address), port, _hex('::' if ':' in address else '0.0.0.0'),
                   state[0] if state else LISTEN, inode))
        for name, lines in tables.items():
            (self.root / 'net' / name).write_text(HEADER + ''.join(lines))

    def process(self, pid, inodes=(), session='work', argv=('python', '-m', 'http.server'), ppid=1, start=100):
        root = self.root / str(pid)
        (root / 'fd').mkdir(parents=True)
        (root / 'cmdline').write_bytes(('\0'.join(argv) + '\0').encode())
        env = f'ZELLIJ_SESSION_NAME={session}\0' if session else 'HOME=/home/dev\0'
        (root / 'environ').write_bytes(env.encode())
        fields = ['S', str(ppid)] + ['0'] * 17 + [str(start)]
        (root / 'stat').write_text(f'{pid} ({argv[0]}) ' + ' '.join(fields))
        for fd, inode in enumerate(inodes, 3):
            (root / 'fd' / str(fd)).symlink_to(f'socket:[{inode}]')

    def exit(self, pid):
        root = self.root / str(pid)
        for path in (root / 'fd').iterdir():
            path.unlink()
        (root / 'fd').rmdir()
        for path in root.iterdir():
            path.unlink()
        root.rmdir()


@pytest.fixture
def proc(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_PROC_ROOT', str(tmp_path / 'proc'))
    return Proc(tmp_path / 'proc')


def ports(found, session='work'):
    return [(p['port'], p['address']) for p in found.get(session, [])]


def test_a_listener_is_reported_with_its_process(proc):
    proc.sockets([('127.0.0.1', 8123, 11)])
    proc.process(40, [11], argv=('python', '-m', 'http.server', '8123'))
    assert listen_ports.Scanner().scan() == {
        'work': [{'port': 8123, 'address': '127.0.0.1', 'pid': 40, 'command': 'python -m http.server 8123'}]}


def test_only_listening_loopback_and_wildcard_sockets_count(proc):
    proc.sockets([('0.0.0.0', 1001, 1), ('127.0.0.53', 1002, 2), ('::', 1003, 3), ('::1', 1004, 4),
                  ('::ffff:127.0.0.1', 1005, 5), ('10.1.2.3', 1006, 6), ('fe80::1', 1007, 7),
                  ('127.0.0.1', 1008, 8, ESTABLISHED)])
    proc.process(40, range(1, 9))
    assert ports(listen_ports.Scanner().scan()) == [
        (1001, '0.0.0.0'), (1002, '127.0.0.53'), (1003, '::'), (1004, '::1'), (1005, '::ffff:127.0.0.1')]


def test_each_session_sees_only_its_own_ports(proc):
    proc.sockets([('127.0.0.1', 3000, 1), ('127.0.0.1', 4000, 2), ('127.0.0.1', 5000, 3)])
    proc.process(40, [1], session='one')
    proc.process(41, [2], session='two')
    proc.process(42, [3], session='')
    found = listen_ports.Scanner().scan()
    assert set(found) == {'one', 'two'}
    assert ports(found, 'one') == [(3000, '127.0.0.1')] and ports(found, 'two') == [(4000, '127.0.0.1')]


@pytest.mark.parametrize('argv', [('/usr/bin/ttyd', '-p', '7690'), ('/usr/local/bin/zellij', '--server', '/tmp/z')])
def test_devbox_terminal_sockets_are_left_out_even_when_a_shell_inherited_them(proc, argv):
    proc.sockets([('0.0.0.0', 7690, 1)])
    proc.process(30, [1], session='', argv=argv)
    proc.process(40, [1], argv=('zsh',))
    assert listen_ports.Scanner().scan() == {}


def test_the_scanning_process_is_left_out(proc):
    proc.sockets([('127.0.0.1', 7681, 1)])
    proc.process(os.getpid(), [1])
    assert listen_ports.Scanner().scan() == {}


def test_commands_under_a_shared_agent_daemon_are_left_out(proc):
    """The daemon carries the environment of whoever started it, not of the session whose command it runs."""
    proc.sockets([('127.0.0.1', 3000, 1)])
    proc.process(30, argv=('codex', 'app-server', '--managed-daemon'))
    proc.process(31, ppid=30, argv=('bash', '-lc', 'npm start'))
    proc.process(32, [1], ppid=31, argv=('node', 'server.js'))
    assert listen_ports.Scanner().scan() == {}


def test_a_shared_socket_is_reported_once_for_its_lowest_pid(proc):
    proc.sockets([('0.0.0.0', 8000, 1), ('0.0.0.0', 8000, 2)])
    proc.process(52, [1, 2])
    proc.process(41, [1])
    assert [p['pid'] for p in listen_ports.Scanner().scan()['work']] == [41]


def test_at_most_twenty_ports_lowest_first(proc):
    proc.sockets([('127.0.0.1', 9000 - i, i) for i in range(1, 31)])
    proc.process(40, range(1, 31))
    found = listen_ports.Scanner().scan()['work']
    assert [p['port'] for p in found] == list(range(8970, 8990))


def test_secrets_are_removed_from_the_command_and_it_is_capped(proc):
    proc.sockets([('127.0.0.1', 3000, 1)])
    proc.process(40, [1], argv=('serve', '--api-key', 'hunter2', 'TOKEN=abc123',
                                'postgres://admin:pa55@db/app', 'x' * 500))
    command = listen_ports.Scanner().scan()['work'][0]['command']
    assert command.startswith('serve --api-key <redacted> TOKEN=<redacted> postgres://<redacted>@db/app x')
    assert len(command) == listen_ports.COMMAND_MAX


def test_owners_are_looked_up_again_only_for_new_sockets_and_exited_owners(proc, monkeypatch):
    walks = []
    real = listen_ports._holders
    monkeypatch.setattr(listen_ports, '_holders', lambda inodes: walks.append(set(inodes)) or real(inodes))
    proc.sockets([('127.0.0.1', 3000, 1), ('127.0.0.1', 22, 9)])  # 9 belongs to no readable process
    proc.process(40, [1])
    scanner = listen_ports.Scanner()
    assert ports(scanner.scan()) == ports(scanner.scan()) == [(3000, '127.0.0.1')]
    assert walks == [{1, 9}]
    proc.process(41, [1], start=200)
    proc.exit(40)  # a server that daemonized: the child keeps the socket
    assert [p['pid'] for p in scanner.scan()['work']] == [41]
    assert walks == [{1, 9}, {1}]
    proc.sockets([])
    assert scanner.scan() == {}


def test_a_holder_that_exited_during_the_lookup_is_passed_over(proc):
    proc.sockets([('127.0.0.1', 3000, 1)])
    proc.process(40, [1])
    proc.process(41, [1])
    stat = proc.root / '40' / 'stat'
    stat.write_text(stat.read_text().replace(') S ', ') Z '))  # no start identity any more
    assert [p['pid'] for p in listen_ports.Scanner().scan()['work']] == [41]


def test_an_unreadable_process_list_is_unknown_not_a_failed_tick(proc, monkeypatch):
    def unreadable():
        raise PermissionError('/proc')
    monkeypatch.setattr(listen_ports.proc_info, 'pids', unreadable)
    proc.sockets([('127.0.0.1', 3000, 1)])
    assert listen_ports.Scanner().scan() is None


def test_an_unreadable_socket_table_is_unknown_not_empty(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_PROC_ROOT', str(tmp_path / 'nowhere'))
    assert listen_ports.Scanner().scan() is None


def test_a_host_without_ipv6_still_reports_ipv4(proc):
    proc.sockets([('127.0.0.1', 3000, 1)])
    (proc.root / 'net' / 'tcp6').unlink()
    proc.process(40, [1])
    assert ports(listen_ports.Scanner().scan()) == [(3000, '127.0.0.1')]


def test_clean_keeps_only_well_formed_entries():
    good = {'port': 3000, 'address': '::1', 'pid': 4, 'command': 'node'}
    assert listen_ports.clean([good, {**good, 'port': '3000'}, {**good, 'port': 70000}, {**good, 'pid': True},
                               {**good, 'command': None}, 'x', {**good, 'extra': 1}]) == [good, good]
    assert listen_ports.clean([{**good, 'command': 'y' * 500}])[0]['command'] == 'y' * listen_ports.COMMAND_MAX
    assert len(listen_ports.clean([good] * 50)) == listen_ports.LIMIT
    assert listen_ports.clean([]) == []
    assert listen_ports.clean(None) is None and listen_ports.clean({'port': 1}) is None


@pytest.mark.skipif(not os.path.exists('/proc/net/tcp'), reason='needs Linux /proc')
def test_a_real_server_appears_and_goes_away_with_its_process():
    session = 'ports-' + uuid.uuid4().hex[:8]
    code = ('import socket, sys\n'
            's = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen()\n'
            'print(s.getsockname()[1], flush=True); sys.stdin.read()\n')
    child = subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                             env={**os.environ, 'ZELLIJ_SESSION_NAME': session})
    scanner = listen_ports.Scanner()
    try:
        port = int(child.stdout.readline())
        assert [(p['port'], p['pid']) for p in scanner.scan()[session]] == [(port, child.pid)]
    finally:
        child.communicate('')
    assert session not in scanner.scan()
