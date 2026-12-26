"""The TCP ports each devbox session's processes listen on, read from Linux /proc.

A process belongs to the session named by the ZELLIJ_SESSION_NAME it inherited, which it keeps when it
daemonizes. Standard library only; this ships in the helper bundle.
"""
import ipaddress
import os
import re
import socket
import struct
import threading

from devbox.agents import agent_process, proc_info
from devbox.redact import REDACTED, SECRET_NAME, redact

LIMIT = 20          # ports reported per session
COMMAND_MAX = 200
_LISTEN = '0A'
_DEVBOX_TERMINALS = ('ttyd', 'zellij')
_USERINFO = re.compile(r'(\b[a-z][a-z0-9+.-]*://)[^/@\s]+@', re.IGNORECASE)


class Scanner:
    """Remembers who owns each listening socket, so the walk over every process's descriptors happens only
    when a socket is new or its owner has exited."""

    def __init__(self):
        self._owners = {}  # inode -> (session, pid, start identity, command), or None when no session owns it
        self._lock = threading.Lock()  # the status hub's worker thread and a preview's read share one

    def scan(self):
        """{session: [{port, address, pid, command}]}, lowest ports first, or None when the sockets can't be read."""
        try:
            with self._lock:
                return self._scan()
        except (OSError, ValueError, IndexError):
            return None

    def _scan(self):
        listeners = _listeners()
        self._owners = {i: o for i, o in self._owners.items() if i in listeners}
        unknown = {i for i in listeners if self._needs_lookup(i)}
        if unknown:
            self._owners.update(self._find_owners(unknown))
        return _by_session(listeners, self._owners)

    def _needs_lookup(self, inode):
        if inode not in self._owners:
            return True
        owner = self._owners[inode]
        return owner is not None and agent_process.identity(owner[1]) != owner[2]

    @staticmethod
    def _find_owners(inodes):
        holders = _holders(inodes)
        return {inode: _owner(holders.get(inode, ())) for inode in inodes}


def scan():
    """This process's shared Scanner's answer."""
    return _scanner.scan()


def clean(value):
    """A port list as a helper sent it, with only well-formed entries, or None when it sent no list."""
    if not isinstance(value, list):
        return None
    return [_entry(v['port'], v['address'], v['pid'], v['command']) for v in value if _well_formed(v)][:LIMIT]


def _well_formed(value):
    return (isinstance(value, dict) and all(type(value.get(k)) is int for k in ('port', 'pid'))
            and all(isinstance(value.get(k), str) for k in ('address', 'command'))
            and 0 < value['port'] < 65536)


def _entry(port, address, pid, command):
    return {'port': port, 'address': address[:45], 'pid': pid, 'command': command[:COMMAND_MAX]}


def _listeners():
    """{socket inode: (address, port)} of the sockets listening on loopback or every address."""
    found = _table('tcp', socket.AF_INET)
    try:
        found.update(_table('tcp6', socket.AF_INET6))
    except FileNotFoundError:
        pass  # IPv6 is off
    return found


def _table(name, family):
    with open(os.path.join(proc_info.root(), 'net', name)) as f:
        rows = [line.split() for line in f.readlines()[1:]]
    found = {}
    for row in rows:
        if row[3] != _LISTEN:
            continue
        raw, port = row[1].split(':')
        address = _address(raw, family)
        if _local(address):
            found[int(row[9])] = (address, int(port, 16))
    return found


def _address(raw, family):
    """/proc/net prints an address as 32-bit words in the host's byte order."""
    packed = b''.join(struct.pack('=I', int(raw[i:i + 8], 16)) for i in range(0, len(raw), 8))
    return socket.inet_ntop(family, packed)


def _local(address):
    ip = ipaddress.ip_address(address)
    ip = getattr(ip, 'ipv4_mapped', None) or ip
    return ip.is_loopback or ip.is_unspecified


def _holders(inodes):
    """{inode: [pid]} over every process whose descriptors can be read."""
    wanted = {'socket:[%d]' % i: i for i in inodes}
    found = {}
    for pid in sorted(proc_info.pids()):
        folder = os.path.join(proc_info.root(), str(pid), 'fd')
        try:
            descriptors = os.listdir(folder)
        except OSError:
            continue  # gone, or another user's
        for descriptor in descriptors:
            try:
                inode = wanted.get(os.readlink(os.path.join(folder, descriptor)))
            except OSError:
                continue
            if inode is not None:
                found.setdefault(inode, []).append(pid)
    return found


def _owner(pids):
    """(session, pid, start identity, command) of the lowest of PIDS that runs in a session, or None when none
    does, or when devbox itself holds the socket: a shell can inherit a terminal server's."""
    if any(_devbox_terminal(pid) for pid in pids):
        return None
    for pid in pids:
        try:
            session = proc_info.environ(pid).get('ZELLIJ_SESSION_NAME')
            if not session or _under_shared_daemon(pid):
                continue
            started = agent_process.identity(pid)
            if started is None:
                continue  # exited since the walk: a cached None would match it for ever
            return session, pid, started, _command(proc_info.argv(pid))
        except (OSError, ValueError, IndexError):
            continue
    return None


def _devbox_terminal(pid):
    if pid == os.getpid():
        return True
    try:
        return os.path.basename(proc_info.argv(pid)[0]) in _DEVBOX_TERMINALS
    except (OSError, ValueError, IndexError):
        return False


def _under_shared_daemon(pid):
    """Whether PID or an ancestor is a shared Codex daemon, whose environment names the session that started
    it, not the one whose command it runs."""
    seen = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        try:
            if '--managed-daemon' in proc_info.argv(pid):
                return True
            pid = proc_info.parent(pid)[1]
        except (OSError, ValueError, IndexError):
            return False
    return False


def _command(argv):
    """ARGV as one line, without the secrets a command line can carry."""
    words, secret = [], False
    for word in argv:
        words.append(REDACTED if secret else word)
        secret = word.startswith('-') and '=' not in word and bool(SECRET_NAME.search(word))
    line = _USERINFO.sub(r'\1%s@' % REDACTED, ' '.join(' '.join(words).split()))
    return redact(line)[:COMMAND_MAX]


def _by_session(listeners, owners):
    """One entry per (port, address) of each session, held by its lowest pid."""
    found = {}
    for inode, (address, port) in listeners.items():
        owner = owners.get(inode)
        if not owner:
            continue
        session, pid, _, command = owner
        entries = found.setdefault(session, {})
        if (port, address) not in entries or pid < entries[port, address]['pid']:
            entries[port, address] = _entry(port, address, pid, command)
    return {session: [entries[key] for key in sorted(entries)][:LIMIT] for session, entries in found.items()}


_scanner = Scanner()
