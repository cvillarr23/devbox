"""Process metadata for the host devbox sessions run on: Linux (/proc) or macOS
(sysctl and libproc). Standard library only; this ships in the helper bundle.

Every reader raises OSError for a process that is gone or not readable, except
start(), which returns None. Start identities only need to be comparable on one
host: clock ticks since boot on Linux, microseconds since the epoch on macOS.
"""
import os
import subprocess
import sys


def root():
    return os.environ.get("DEVBOX_PROC_ROOT", "/proc")


def faked():
    """A test /proc tree stands in for the real process table."""
    return root() != "/proc"


def _darwin():
    return sys.platform == "darwin" and "DEVBOX_PROC_ROOT" not in os.environ


def _env(raw):
    return dict(kv.split("=", 1) for kv in raw if "=" in kv)


# Linux

def _read(pid, name, mode="r"):
    with open(os.path.join(root(), str(pid), name), mode) as f:
        return f.read()


def _stat_fields(pid):
    """(comm, fields after the comm); comm may itself contain spaces or parens."""
    raw = _read(pid, "stat")
    return raw[raw.index("(") + 1:raw.rindex(")")], raw[raw.rindex(")") + 2:].split()


def _linux_start(pid):
    try:
        fields = _stat_fields(pid)[1]
        if fields[0] == "Z":
            return None
        ticks = int(fields[19])
    except (OSError, ValueError, IndexError):
        return None
    try:
        with open(os.path.join(root(), "stat")) as f:
            boot = next(int(line.split()[1]) for line in f if line.startswith("btime "))
    except (OSError, StopIteration, ValueError):
        return ticks, None
    return ticks, boot + ticks / os.sysconf("SC_CLK_TCK")


# macOS

_PROC_PIDTBSDINFO, _BSDINFO_SIZE = 3, 136
_PROC_PIDVNODEPATHINFO, _VNODEPATHINFO_SIZE, _VNODE_INFO_SIZE = 9, 2352, 152
_SZOMB = 5
_libc = None


def _lib():
    global _libc
    if _libc is None:
        import ctypes
        import ctypes.util
        _libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    return _libc


def _errno():
    import ctypes
    err = ctypes.get_errno()
    return OSError(err, os.strerror(err))


def _sysctl(mib, size):
    import ctypes
    name = (ctypes.c_int * len(mib))(*mib)
    buf = ctypes.create_string_buffer(size)
    length = ctypes.c_size_t(size)
    if _lib().sysctl(name, len(mib), buf, ctypes.byref(length), None, ctypes.c_size_t(0)) != 0:
        raise _errno()
    return buf.raw[:length.value]


def _pidinfo(pid, flavor, size):
    import ctypes
    buf = ctypes.create_string_buffer(size)
    got = _lib().proc_pidinfo(ctypes.c_int(pid), ctypes.c_int(flavor), ctypes.c_uint64(0), buf, ctypes.c_int(size))
    if got <= 0:
        raise _errno()
    if got < size:
        raise OSError("short proc_pidinfo for pid %d" % pid)
    return buf.raw


_argmax = None


def _arg_max():
    """KERN_ARGMAX, read once: it is fixed at boot, and _procargs runs for every process on every snapshot."""
    global _argmax
    if _argmax is None:
        import struct
        _argmax = struct.unpack("i", _sysctl([1, 8], 4))[0]  # CTL_KERN, KERN_ARGMAX
    return _argmax


def _procargs(pid):
    """(argv, environment strings) from KERN_PROCARGS2: argc, the exec path,
    NUL padding, then argv and environ as NUL-terminated strings."""
    import struct
    raw = _sysctl([1, 49, pid], _arg_max())  # CTL_KERN, KERN_PROCARGS2
    argc = struct.unpack("i", raw[:4])[0]
    end = raw.index(b"\0", 4)
    while end < len(raw) and raw[end:end + 1] == b"\0":
        end += 1
    strings = raw[end:].split(b"\0")
    argv = [s.decode(errors="replace") for s in strings[:argc]]
    env = []
    for s in strings[argc:]:
        if not s:
            break
        env.append(s.decode(errors="replace"))
    return argv, env


def _bsdinfo(pid):
    import struct
    raw = _pidinfo(pid, _PROC_PIDTBSDINFO, _BSDINFO_SIZE)
    status, ppid = struct.unpack_from("I", raw, 4)[0], struct.unpack_from("I", raw, 16)[0]
    comm = raw[48:64].split(b"\0", 1)[0].decode(errors="replace")
    sec, usec = struct.unpack_from("QQ", raw, 120)
    return comm, ppid, status, sec, usec


# Public

def pids():
    if not _darwin():
        return [int(p) for p in os.listdir(root()) if p.isdigit()]
    import ctypes
    count = _lib().proc_listallpids(None, 0)
    if count <= 0:
        raise _errno()
    buf = (ctypes.c_int * (count + 64))()
    count = _lib().proc_listallpids(buf, ctypes.sizeof(buf))
    if count <= 0:
        raise _errno()
    return [p for p in buf[:count] if p > 0]


def argv(pid):
    if _darwin():
        return _procargs(pid)[0]
    return _read(pid, "cmdline", "rb").decode(errors="replace").rstrip("\0").split("\0")


def environ(pid):
    if _darwin():
        return _env(_procargs(pid)[1])
    return _env(_read(pid, "environ", "rb").decode(errors="replace").split("\0"))


def cwd(pid):
    if _darwin():
        raw = _pidinfo(pid, _PROC_PIDVNODEPATHINFO, _VNODEPATHINFO_SIZE)
        return raw[_VNODE_INFO_SIZE:_VNODE_INFO_SIZE + 1024].split(b"\0", 1)[0].decode(errors="replace")
    return os.readlink(os.path.join(root(), str(pid), "cwd"))


def parent(pid):
    """(comm, ppid)."""
    if _darwin():
        comm, ppid = _bsdinfo(pid)[:2]
        return comm, ppid
    comm, fields = _stat_fields(pid)
    return comm, int(fields[1])


def start(pid):
    """(identity, wall-clock start or None), or None for a zombie or missing process."""
    if not _darwin():
        return _linux_start(pid)
    try:
        _, _, status, sec, usec = _bsdinfo(pid)
    except OSError:
        return None
    if status == _SZOMB:
        return None
    return sec * 1000000 + usec, sec + usec / 1e6


def table():
    """{pid: (ppid, state letter)} for every process, in one pass. The state is `D` (Linux) or `U`
    (macOS) for a process in an uninterruptible wait."""
    if _darwin():
        return _ps_table()
    rows = {}
    for pid in pids():
        try:
            fields = _stat_fields(pid)[1]
            rows[pid] = (int(fields[1]), fields[0])
        except (OSError, ValueError, IndexError):
            continue  # gone since the listing
    return rows


def _ps_table():
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,stat="], capture_output=True, text=True, timeout=5, check=True).stdout
    rows = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
            rows[int(parts[0])] = (int(parts[1]), parts[2][0])
    return rows
