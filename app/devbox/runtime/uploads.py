"""Files the user uploads into a session, written a chunk at a time to
<cwd>/.devbox-uploads/<session>/.

Runs in the gateway for a local session and in the remote helper for a remote one. The checkout belongs
to the session's agent, so nothing in it is trusted: every step is relative to an open folder and
follows no symlink."""
import base64
import binascii
import contextlib
import fcntl
import os
import re
import time

from devbox.store import devbox_store as store

FOLDER = '.devbox-uploads'
MAX_BYTES = 25 * 1024 * 1024
MAX_CHUNK = 512 * 1024
MAX_NAME = 120
STALE = 24 * 3600  # seconds after which an unfinished upload is dropped
PARTIAL = '.part-'  # no finished file starts with a dot (_safe_name)


class TooLarge(ValueError):
    """The file is over MAX_BYTES."""


def write_chunk(session, cwd, upload_id, name, size, offset, data):
    """Add DATA (base64) at OFFSET to upload UPLOAD_ID of a file of SIZE bytes called NAME.

    Answers {'received': bytes so far}, with the file's `path` and `name` once it is complete. A chunk that
    doesn't continue what arrived writes nothing, so a client whose answer got lost resumes at `received`."""
    _check_upload(session, upload_id)
    check_size(size)
    chunk = _decoded(data)
    _check_range(size, offset, chunk)
    safe = _safe_name(name)
    with _session_folder(session, cwd) as folder:
        if offset == 0:
            _drop_stale(folder)
        with _partial(folder, upload_id, create=offset == 0) as part:
            received = _append(part, offset, chunk)
            if received < size or offset + len(chunk) != size:
                return {'received': received}
            saved = _finish(folder, upload_id, safe)
    return {'received': received, 'path': os.path.join(cwd, FOLDER, session, saved), 'name': saved}


def cancel(session, cwd, upload_id):
    """Remove the unfinished upload UPLOAD_ID; one that is already gone is fine."""
    _check_upload(session, upload_id)
    with _session_folder(session, cwd) as folder, contextlib.suppress(FileNotFoundError):
        os.unlink(PARTIAL + upload_id, dir_fd=folder)
    return {'cancelled': True}


def check_size(size):
    if type(size) is not int or size < 0:
        raise ValueError('size must be a whole number of bytes')
    if size > MAX_BYTES:
        raise TooLarge('The file is larger than %d MiB' % (MAX_BYTES // (1024 * 1024)))


def _check_upload(session, upload_id):
    if not store.valid_name(session):
        raise ValueError('Invalid session')
    if not isinstance(upload_id, str) or not re.fullmatch('[0-9a-f]{32}', upload_id):
        raise ValueError('Invalid upload id')


def _decoded(data):
    if not isinstance(data, str):
        raise ValueError('data must be base64')
    try:
        chunk = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError('data must be base64') from None
    if len(chunk) > MAX_CHUNK:
        raise ValueError('A chunk may hold at most %d KiB' % (MAX_CHUNK // 1024))
    return chunk


def _check_range(size, offset, chunk):
    if type(offset) is not int or offset < 0:
        raise ValueError('offset must be a whole number of bytes')
    if offset + len(chunk) > size:
        raise ValueError('The chunk goes past the end of the file')


def _safe_name(name):
    """NAME as one plain file name: no folder, no leading dot or dash, only characters that need no quoting."""
    if not isinstance(name, str):
        raise ValueError('name must be text')
    last = re.split(r'[/\\]', name)[-1]
    stem, ext = os.path.splitext(re.sub(r'[^A-Za-z0-9._-]+', '-', last))
    stem = stem.strip('.-') or 'file'
    ext = ext[:20] if ext != '.' else ''
    return stem[:MAX_NAME - len(ext)] + ext


@contextlib.contextmanager
def _session_folder(session, cwd):
    """SESSION's upload folder in CWD, created when missing, as an open directory."""
    with _closing(_open_cwd(cwd)) as work, _closing(_subfolder(work, FOLDER)) as uploads:
        _ignore_in_git(uploads)
        with _closing(_subfolder(uploads, session)) as folder:
            yield folder


@contextlib.contextmanager
def _closing(fd):
    try:
        yield fd
    finally:
        os.close(fd)


def _open_cwd(cwd):
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        raise ValueError('The session has no working directory')
    try:
        return os.open(cwd, os.O_RDONLY | os.O_DIRECTORY)
    except (FileNotFoundError, NotADirectoryError):
        raise ValueError('The working directory no longer exists: %s' % cwd) from None


def _subfolder(parent, name):
    try:
        os.mkdir(name, 0o700, dir_fd=parent)
        created = True
    except FileExistsError:
        created = False
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except OSError as exc:
        raise ValueError('%s in the working directory is not a plain folder: %s' % (name, exc.strerror)) from None
    if created:
        _hand_to_user(fd)
    return fd


def _ignore_in_git(uploads):
    """Keep uploads out of `git status` and commits, and out of the way of `git worktree remove`."""
    with contextlib.suppress(FileExistsError), _closing(_create(uploads, '.gitignore')) as fd:
        os.write(fd, b'*\n')


def _create(folder, name):
    """A new file NAME in FOLDER, open for writing. Raises FileExistsError for anything there, a symlink included."""
    fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    _hand_to_user(fd)
    return fd


def _hand_to_user(fd):
    """A gateway running as root gives what it creates to the session's user, who owns sessions/."""
    if os.geteuid() == 0:
        owner = os.stat(store.sessions_root())
        os.fchown(fd, owner.st_uid, owner.st_gid)


@contextlib.contextmanager
def _partial(folder, upload_id, create):
    """The unfinished upload, open and locked: a client may send a chunk again while the first is still written."""
    with _closing(_open_partial(folder, PARTIAL + upload_id, create)) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield fd


def _open_partial(folder, name, create):
    if create:
        with contextlib.suppress(FileExistsError):
            return _create(folder, name)
    try:
        return os.open(name, os.O_RDWR | os.O_NOFOLLOW, dir_fd=folder)
    except FileNotFoundError:
        raise ValueError('The unfinished upload is gone; upload the file again') from None


def _append(part, offset, chunk):
    """Write CHUNK at OFFSET when that is where PART ends. Returns PART's size after it."""
    if os.fstat(part).st_size == offset:
        written = 0
        while written < len(chunk):
            written += os.pwrite(part, chunk[written:], offset + written)
    return os.fstat(part).st_size


def _finish(folder, upload_id, name):
    """Give the complete upload its final name, or the next free one; reserving it first overwrites nothing."""
    stem, ext = os.path.splitext(name)
    for n in range(1, 10000):
        free = name if n == 1 else '%s-%d%s' % (stem, n, ext)
        try:
            os.close(_create(folder, free))
        except FileExistsError:
            continue
        try:
            os.replace(PARTIAL + upload_id, free, src_dir_fd=folder, dst_dir_fd=folder)
        except OSError:
            os.unlink(free, dir_fd=folder)
            raise
        return free
    raise ValueError('Too many files called %s' % name)


def _drop_stale(folder):
    for name in os.listdir(folder):
        if name.startswith(PARTIAL):
            with contextlib.suppress(OSError):
                if time.time() - os.stat(name, dir_fd=folder, follow_symlinks=False).st_mtime > STALE:
                    os.unlink(name, dir_fd=folder)
