import asyncio
import resource
import subprocess
from unittest.mock import AsyncMock, Mock

import pytest

from devbox.runtime import browser

UNLIMITED = resource.RLIM_INFINITY


def child_open_files():
    return int(subprocess.check_output(['sh', '-c', 'ulimit -Sn'], preexec_fn=browser._cap_open_files))


@pytest.mark.parametrize('above_cap', [True, False])
def test_child_limit_is_lowered_only_when_above_the_cap(monkeypatch, above_cap):
    before = resource.getrlimit(resource.RLIMIT_NOFILE)
    inherited = int(subprocess.check_output(['sh', '-c', 'ulimit -Sn']))
    cap = inherited - 1 if above_cap else inherited + 1
    monkeypatch.setattr(browser, 'X11VNC_OPEN_FILES', cap)
    assert child_open_files() == (cap if above_cap else inherited)
    assert resource.getrlimit(resource.RLIMIT_NOFILE) == before


@pytest.mark.parametrize('soft, expected', [(UNLIMITED, 65536), (2147483584, 65536), (65536, None), (1024, None)])
def test_soft_limit_is_never_raised_and_hard_limit_is_kept(monkeypatch, soft, expected):
    setrlimit = Mock()
    monkeypatch.setattr(resource, 'getrlimit', lambda _: (soft, UNLIMITED))
    monkeypatch.setattr(resource, 'setrlimit', setrlimit)
    browser._cap_open_files()
    if expected is None:
        setrlimit.assert_not_called()
    else:
        setrlimit.assert_called_once_with(resource.RLIMIT_NOFILE, (expected, UNLIMITED))


@pytest.mark.asyncio
async def test_only_x11vnc_starts_with_the_cap(monkeypatch, tmp_path):
    hooks = {}

    async def spawn(*cmd, preexec_fn=None, **_):
        hooks[cmd[0]] = preexec_fn
        return Mock(returncode=None)

    monkeypatch.setattr(browser, 'panel_available', lambda: True)
    monkeypatch.setattr(browser.Browser, 'profile', staticmethod(lambda: tmp_path))
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', spawn)
    monkeypatch.setattr(asyncio, 'sleep', AsyncMock())
    await browser.Browser().start()
    assert hooks.pop('x11vnc') is browser._cap_open_files
    assert len(hooks) == 4 and set(hooks.values()) == {None}
