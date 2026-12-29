import os
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_WORKSPACE', str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def _gateway_machine(tmp_path, monkeypatch):
    """Each test starts on a gateway's machine, whatever runs the suite: in a workers pod the installed helper
    would make the CLI relay, or refuse its gateway-only commands."""
    from devbox.cli import cli
    monkeypatch.setenv('DEVBOX_REMOTE', '')  # also restores what the CLI sets
    monkeypatch.setattr(cli, 'HELPER', tmp_path / 'no-helper')


@pytest.fixture(autouse=True)
def _github_health():
    """github_health keeps its state in memory: each test starts with no reads noted."""
    from devbox.ci import github_health
    github_health.reset()
    yield
    github_health.reset()


@pytest.fixture(autouse=True)
def _no_provider_env(monkeypatch):
    """A provider session exports its provider's settings to the shell: each test starts without them; a test
    that needs one sets it itself."""
    from devbox.runtime.spawn import provider_env
    for name in provider_env({}, {'model': 'm', 'small_model': 's', 'base_url': 'https://example.com'}, ''):
        monkeypatch.delenv(name, raising=False)
