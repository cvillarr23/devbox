import os

from devbox.runtime.browser import clear_foreign_lock


def lock(profile, owner):
    profile.mkdir(exist_ok=True)
    os.symlink(owner, profile / 'SingletonLock')
    os.symlink('123', profile / 'SingletonCookie')
    os.symlink('/tmp/x/SingletonSocket', profile / 'SingletonSocket')


def names(profile):
    return sorted(p.name for p in profile.iterdir())


def test_lock_from_replaced_pod_is_removed(tmp_path):
    lock(tmp_path / 'p', 'devbox-64f5648b7-ztnz2-135')
    (tmp_path / 'p/Default').mkdir()
    assert clear_foreign_lock(tmp_path / 'p', 'devbox-64f5648b7-abcde') is True
    assert names(tmp_path / 'p') == ['Default']


def test_lock_for_this_host_is_kept(tmp_path):
    lock(tmp_path / 'p', 'devbox-64f5648b7-abcde-77')
    assert clear_foreign_lock(tmp_path / 'p', 'devbox-64f5648b7-abcde') is False
    assert names(tmp_path / 'p') == ['SingletonCookie', 'SingletonLock', 'SingletonSocket']


def test_missing_profile_or_lock_is_a_no_op(tmp_path):
    assert clear_foreign_lock(tmp_path / 'none', 'h') is False
    (tmp_path / 'p').mkdir()
    (tmp_path / 'p/SingletonLock').write_text('not a link')
    assert clear_foreign_lock(tmp_path / 'p', 'h') is False
