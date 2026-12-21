import os
import shutil
import tempfile

import pytest


@pytest.fixture
def short_dir():
    """A directory with a short path: macOS limits an AF_UNIX path to 104 bytes, which tmp_path exceeds."""
    path = tempfile.mkdtemp(dir='/tmp', prefix='dbx')
    yield path
    shutil.rmtree(path, ignore_errors=True)


# Variables a devbox session exports to its shell. Run from inside a session (native Mac or
# container), they would reach the code under test: DEVBOX_NATIVE=1 makes Browser.open run the
# real macOS `open` (a browser tab per test), DEVBOX_SOCKET points CLIs at the live gateway.
_LEAKED = ('BROWSER',)


@pytest.fixture(autouse=True)
def _no_devbox_session_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith('DEVBOX_') or name in _LEAKED:
            monkeypatch.delenv(name)
