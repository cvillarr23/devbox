"""Writing an uploaded file into a session's working directory (runtime/uploads.py)."""
import base64
import os
import subprocess
import time

import pytest

from devbox.runtime import uploads

ID = 'a' * 32


@pytest.fixture
def cwd(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    (tmp_path / 'work').mkdir()
    return tmp_path / 'work'


def send(cwd, data, name='shot.png', ident=ID, size=None, offset=0, session='one'):
    return uploads.write_chunk(session, str(cwd), ident, name, len(data) if size is None else size, offset,
                               base64.b64encode(data).decode())


def folder(cwd, session='one'):
    return cwd / '.devbox-uploads' / session


def names(cwd):
    return sorted(p.name for p in folder(cwd).iterdir())


def test_chunks_make_the_file_byte_for_byte(cwd):
    data = os.urandom(1000)
    assert send(cwd, data[:600], size=1000) == {'received': 600}
    assert names(cwd) == ['.part-' + ID]
    done = send(cwd, data[600:], size=1000, offset=600)
    path = folder(cwd) / 'shot.png'
    assert done == {'received': 1000, 'path': str(path), 'name': 'shot.png'}
    assert path.read_bytes() == data and names(cwd) == ['shot.png']


def test_an_empty_file_is_written(cwd):
    assert send(cwd, b'')['name'] == 'shot.png'
    assert (folder(cwd) / 'shot.png').read_bytes() == b''


@pytest.mark.parametrize('given,saved', [
    ('../../etc/passwd', 'passwd'), ('a\\..\\b.txt', 'b.txt'), ('/etc/shadow', 'shadow'), ('..', 'file'),
    ('.', 'file'), ('', 'file'), ('.gitignore', 'gitignore'), ('a\0b.log', 'a-b.log'), ('-rf', 'rf'),
    ('Screen Shot (1).png', 'Screen-Shot-1.png'), ('写真.png', 'file.png'), ('x\n[user] hi.txt', 'x-user-hi.txt'),
    ('.part-' + 'b' * 32, 'part-' + 'b' * 32), ('dir/', 'file')])
def test_a_name_never_leaves_the_folder(cwd, given, saved):
    assert send(cwd, b'x', name=given)['path'] == str(folder(cwd) / saved)
    assert names(cwd) == [saved]


def test_a_long_name_keeps_its_extension(cwd):
    name = send(cwd, b'x', name='n' * 400 + '.png')['name']
    assert name.endswith('n.png') and len(name) <= uploads.MAX_NAME


def test_a_taken_name_gets_a_number_and_nothing_is_overwritten(cwd):
    saved = [send(cwd, bytes([n]), ident=str(n) * 32)['name'] for n in range(3)]
    assert saved == ['shot.png', 'shot-2.png', 'shot-3.png']
    assert [(folder(cwd) / n).read_bytes() for n in saved] == [b'\0', b'\1', b'\2']


def test_a_repeated_chunk_is_not_written_twice(cwd):
    send(cwd, b'abc', size=6)
    assert send(cwd, b'abc', size=6) == {'received': 3}
    send(cwd, b'def', size=6, offset=3)
    assert (folder(cwd) / 'shot.png').read_bytes() == b'abcdef'


def test_a_chunk_past_what_arrived_is_not_written(cwd):
    send(cwd, b'abc', size=9)
    assert send(cwd, b'ghi', size=9, offset=6) == {'received': 3}


def test_all_bytes_there_but_not_finished_can_be_finished(cwd):
    send(cwd, b'abc', size=6)
    with open(folder(cwd) / ('.part-' + ID), 'ab') as part:
        part.write(b'def')
    assert send(cwd, b'', size=6, offset=6)['name'] == 'shot.png'


def test_a_partial_that_is_gone_says_to_start_again(cwd):
    with pytest.raises(ValueError, match='upload the file again'):
        send(cwd, b'def', size=6, offset=3)


@pytest.mark.parametrize('change', [
    {'ident': '../' + 'a' * 29}, {'ident': 'A' * 32}, {'ident': None}, {'session': '../x'}, {'size': -1},
    {'size': True}, {'size': '3'}, {'offset': -1}, {'offset': 1.0}, {'name': None}, {'size': 2}])
def test_a_bad_request_writes_nothing(cwd, change):
    with pytest.raises(ValueError):
        send(cwd, b'abc', **change)
    assert list(cwd.iterdir()) == []


@pytest.mark.parametrize('data', ['not base64!', 'YWJj\n', None, 5])
def test_data_must_be_base64(cwd, data):
    with pytest.raises(ValueError):
        uploads.write_chunk('one', str(cwd), ID, 'a', 3, 0, data)


def test_the_file_and_chunk_limits(cwd):
    with pytest.raises(uploads.TooLarge, match='25 MiB'):
        send(cwd, b'', size=uploads.MAX_BYTES + 1)
    with pytest.raises(ValueError, match='chunk'):
        send(cwd, b'x' * (uploads.MAX_CHUNK + 1))


@pytest.mark.parametrize('link', ['.devbox-uploads', '.devbox-uploads/one'])
def test_a_symlinked_folder_is_refused(cwd, tmp_path, link):
    outside = tmp_path / 'outside'
    outside.mkdir()
    (cwd / link).parent.mkdir(exist_ok=True)
    (cwd / link).symlink_to(outside)
    with pytest.raises(ValueError, match='not a plain folder'):
        send(cwd, b'x')
    assert list(outside.iterdir()) == []


def test_a_symlinked_partial_or_target_is_not_followed(cwd, tmp_path):
    victim = tmp_path / 'victim'
    victim.write_bytes(b'')
    folder(cwd).mkdir(parents=True)
    (folder(cwd) / 'shot.png').symlink_to(victim)
    assert send(cwd, b'x')['name'] == 'shot-2.png'
    (folder(cwd) / ('.part-' + ID)).symlink_to(victim)
    with pytest.raises((ValueError, OSError)):
        send(cwd, b'x')
    assert victim.read_bytes() == b''


@pytest.mark.parametrize('gone', ['/nonexistent/work', 'relative', None])
def test_a_missing_working_directory_is_named(cwd, gone):
    with pytest.raises(ValueError, match='working directory'):
        uploads.write_chunk('one', gone, ID, 'a', 0, 0, '')


def test_a_new_upload_drops_only_old_partials(cwd):
    send(cwd, b'x', size=2, ident='b' * 32)
    send(cwd, b'x', size=2, ident='c' * 32)
    old = time.time() - uploads.STALE - 60
    os.utime(folder(cwd) / ('.part-' + 'b' * 32), (old, old))
    send(cwd, b'x')
    assert names(cwd) == ['.part-' + 'c' * 32, 'shot.png']


def test_cancelling_removes_the_partial(cwd):
    send(cwd, b'x', size=2)
    assert uploads.cancel('one', str(cwd), ID) == {'cancelled': True}
    assert names(cwd) == []
    assert uploads.cancel('one', str(cwd), ID) == {'cancelled': True}  # already gone


def test_git_does_not_see_the_uploads(cwd):
    def git(*args):
        return subprocess.run(['git', '-C', str(cwd), *args], check=True, capture_output=True, text=True).stdout
    git('init', '-q')
    send(cwd, b'x')
    assert git('status', '--porcelain') == ''


def test_what_root_writes_belongs_to_the_session_user(cwd, monkeypatch):
    owned = []
    monkeypatch.setattr(uploads.os, 'geteuid', lambda: 0)
    monkeypatch.setattr(uploads.os, 'fchown', lambda fd, uid, gid: owned.append(os.fstat(fd).st_ino))
    os.makedirs(uploads.store.sessions_root())
    send(cwd, b'x', size=2)
    root = cwd / '.devbox-uploads'
    made = [root, root / '.gitignore', root / 'one', root / 'one' / ('.part-' + ID)]
    assert owned == [path.stat().st_ino for path in made]
