"""Uploading into a remote session: the gateway relays chunks to the real helper (remote.rpc)."""
import asyncio
import base64
import json
import os
import sys

import pytest

from devbox.install import bootstrap, release
from devbox.remote import remote
from devbox.runtime import runtime, uploads

ID = 'a' * 32


class Helper:
    """A connected target that answers with the real helper."""

    def __init__(self):
        self.features = frozenset(release.FEATURES)
        self.requests = []

    async def call(self, request, timeout=15):
        self.requests.append(request)
        return remote.rpc(json.loads(json.dumps(request)))


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    rt = runtime.Runtime()
    rt.sessions['child'] = {'name': 'child', 'port': 7690, 'connection': 'connected', 'environment': 'remote',
                            'target': {'type': 'remote'}, 'cwd': str(tmp_path), 'started_at': 1}
    rt.remotes['child'] = Helper()
    return rt


def chunk(data=b'hi', size=2, offset=0):
    return {'upload_id': ID, 'name': 'a.log', 'size': size, 'offset': offset, 'data': base64.b64encode(data).decode()}


@pytest.mark.asyncio
async def test_chunks_reach_the_target_through_the_helper(rt, tmp_path):
    assert await rt.upload('child', chunk(b'h')) == {'received': 1}
    done = await rt.upload('child', chunk(b'i', offset=1))
    assert done['path'] == str(tmp_path / '.devbox-uploads/child/a.log')
    assert (tmp_path / '.devbox-uploads/child/a.log').read_bytes() == b'hi'
    assert {r['operation'] for r in rt.remotes['child'].requests} == {'upload'}


@pytest.mark.asyncio
async def test_cancelling_reaches_the_target(rt, tmp_path):
    await rt.upload('child', chunk(b'h'))
    await rt.cancel_upload('child', ID)
    assert list((tmp_path / '.devbox-uploads/child').iterdir()) == []


@pytest.mark.asyncio
async def test_offline_and_old_helpers_are_told_apart(rt):
    rt.remotes['child'].features = frozenset(release.FEATURES) - {'upload'}
    with pytest.raises(runtime.HelperTooOld, match='devbox env bootstrap'):
        await rt.upload('child', chunk())
    rt.sessions['child']['connection'] = 'disconnected'
    with pytest.raises(runtime.TargetOffline):
        await rt.upload('child', chunk())
    assert rt.remotes['child'].requests == []


@pytest.mark.parametrize('operation', ['upload', 'upload-cancel'])
def test_an_agent_cannot_queue_an_upload(rt, tmp_path, operation):
    queue = tmp_path / 'state' / 'requests'
    queue.mkdir(parents=True)
    (queue / (ID + '.json')).write_text(json.dumps({'operation': operation, 'session': 'child'}))
    assert remote.snapshot([], {})['requests'] == []


@pytest.mark.asyncio
async def test_a_file_at_the_limit_streams_past_the_status_poll(tmp_path, monkeypatch):
    """Through a real helper process: the largest chunk fits its request line, and snapshots sent meanwhile are answered."""
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    connection = runtime.Remote({'type': 'local'})
    connection.proc = await asyncio.create_subprocess_exec(
        sys.executable, str(bootstrap.ROOT / 'remote.py'), 'rpc', stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=2_000_000)
    data = os.urandom(uploads.MAX_CHUNK) * (uploads.MAX_BYTES // uploads.MAX_CHUNK)
    snapshots = []

    async def poll():
        while True:
            snapshots.append(await connection.call({'operation': 'snapshot', 'sessions': []}))
            await asyncio.sleep(.01)
    polling = asyncio.ensure_future(poll())
    try:
        for at in range(0, len(data), uploads.MAX_CHUNK):
            done = await connection.call({'operation': 'upload', 'session': 'child', 'cwd': str(tmp_path),
                                          **chunk(data[at:at + uploads.MAX_CHUNK], len(data), at)})
        assert not polling.done() and len(snapshots) > 5
    finally:
        polling.cancel()
        await asyncio.gather(polling, return_exceptions=True)
        await connection.close()
    with open(done['path'], 'rb') as saved:
        assert saved.read() == data
