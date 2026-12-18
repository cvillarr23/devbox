import shutil
import tempfile

import pytest


@pytest.fixture
def short_dir():
    """A directory with a short path: macOS limits an AF_UNIX path to 104 bytes, which tmp_path exceeds."""
    path = tempfile.mkdtemp(dir='/tmp', prefix='dbx')
    yield path
    shutil.rmtree(path, ignore_errors=True)
