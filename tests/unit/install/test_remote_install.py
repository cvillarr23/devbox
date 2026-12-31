"""app/remote_install.py, run as the gateway runs it: a program fed the bundle on stdin."""
import base64
import io
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from devbox.install import bootstrap

APP = Path(__file__).resolve().parents[3] / 'app'


def _tool(path, text='#!/bin/sh\n'):
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture
def target(tmp_path):
    """A target with a zellij, no codex, and an empty home."""
    tools = tmp_path / 'tools'
    tools.mkdir()
    _tool(tools / 'zellij')
    (tools / 'python3').symlink_to(sys.executable)
    home = tmp_path / 'home'
    home.mkdir()
    return {'PATH': f'{tools}:/usr/bin:/bin', 'HOME': str(home), 'DEVBOX_STATE_DIR': str(tmp_path / 'state')}


def _share(env):
    return Path(env['HOME']) / '.local/share'


def _install(env, payload=None):
    return subprocess.run([sys.executable, str(APP / 'remote_install.py'), '0', '0'], input=payload or bootstrap.archive(),
                          text=True, env=env, capture_output=True)


def _payload(*members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return base64.b64encode(buf.getvalue()).decode()


def _tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts}


def _siblings(env):
    return sorted(p.name for p in _share(env).iterdir() if p.name.startswith('devbox.') and p.name != 'devbox.lock')


def test_a_failed_unpack_leaves_the_installed_helper_as_it_was(target):
    assert _install(target).returncode == 0
    root = _share(target) / 'devbox'
    before = _tree(root)
    # `blocker/inner` can't be unpacked: `blocker` is already a file.
    broken = _payload(('cli.py', b'new'), ('blocker', b''), ('blocker/inner', b''))

    assert _install(target, broken).returncode != 0

    assert _tree(root) == before
    assert _siblings(target) == []


def test_an_upgrade_replaces_the_whole_tree(target):
    assert _install(target).returncode == 0
    root = _share(target) / 'devbox'
    (root / 'dropped_by_this_release.py').write_text('')

    assert _install(target).returncode == 0

    assert not (root / 'dropped_by_this_release.py').exists()
    assert (root / 'bin/devbox').is_file()
    assert _siblings(target) == []


def test_an_upgrade_that_finds_no_codex_keeps_the_codex_wrapper(target):
    assert _install(target).returncode == 0
    wrapper = _share(target) / 'devbox/bin/codex'
    _tool(wrapper, '#!/bin/sh\n# from an earlier install\n')

    assert _install(target).returncode == 0

    assert wrapper.read_text() == '#!/bin/sh\n# from an earlier install\n'
    assert os.access(wrapper, os.X_OK)


def test_the_helper_ships_a_pi_shim_and_never_writes_through_an_old_symlink(target):
    real = Path(target['HOME']) / 'real-pi'
    _tool(real, '#!/bin/sh\n# the user pi\n')
    assert _install(target).returncode == 0
    wrapper = _share(target) / 'devbox/bin/pi'
    assert wrapper.is_file() and not wrapper.is_symlink() and os.access(wrapper, os.X_OK)
    assert 'devbox-managed-pi-wrapper' in wrapper.read_text()
    before = real.read_text()
    wrapper.unlink()
    wrapper.symlink_to(real)

    assert _install(target).returncode == 0

    assert not wrapper.is_symlink() and 'devbox-managed-pi-wrapper' in wrapper.read_text()
    assert real.read_text() == before


def test_an_install_killed_mid_swap_is_recovered_and_cleaned_up(target):
    assert _install(target).returncode == 0
    root = _share(target) / 'devbox'
    _tool(root / 'bin/codex', '#!/bin/sh\n# survives the recovery\n')
    root.rename(_share(target) / 'devbox.old-1')
    (_share(target) / 'devbox.new-1').mkdir()

    assert _install(target).returncode == 0

    assert 'survives the recovery' in (root / 'bin/codex').read_text()
    assert _siblings(target) == []


def test_a_symlinked_helper_directory_stays_a_symlink(target, tmp_path):
    real = tmp_path / 'elsewhere/helper'
    real.mkdir(parents=True)
    _share(target).mkdir(parents=True)
    (_share(target) / 'devbox').symlink_to(real)

    for _ in range(2):
        assert _install(target).returncode == 0

    assert (_share(target) / 'devbox').is_symlink()
    assert (real / 'cli.py').is_file()
    assert [p.name for p in real.parent.iterdir() if p.name != 'devbox.lock'] == ['helper']
