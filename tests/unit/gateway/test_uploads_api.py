"""POST /api/sessions/{name}/uploads and its DELETE."""
import base64
from unittest.mock import AsyncMock

import pytest

from devbox.runtime import runtime, uploads
from devbox.store import events

pytestmark = pytest.mark.asyncio
ID = 'a' * 32
URL = '/api/sessions/one/uploads'


def body(data=b'hi', **change):
    return {'id': ID, 'name': 'a.log', 'size': 2, 'offset': 0, 'data': base64.b64encode(data).decode(), **change}


def origin(client):
    return {'Origin': 'http://%s:%s' % (client.server.host, client.server.port)}


async def test_a_file_lands_in_the_working_directory_with_one_audit_record(dashboard, tmp_path):
    client, _ = dashboard
    first = await client.post(URL, json=body(b'h'), headers=origin(client))
    assert first.status == 200 and await first.json() == {'received': 1}
    assert events.read('one', 'user_action') == []
    last = await client.post(URL, json=body(b'i', offset=1), headers=origin(client))
    path = tmp_path / '.devbox-uploads/one/a.log'
    assert await last.json() == {'received': 2, 'path': str(path), 'name': 'a.log'}
    assert path.read_bytes() == b'hi'
    [event] = events.read('one', 'user_action')
    assert (event['action'], event['text'], event['size'], event['actor']) == ('upload', str(path), 2, 'user')


async def test_the_caller_cannot_choose_the_folder(dashboard, tmp_path):
    client, rt = dashboard
    rt.upload = AsyncMock(return_value={'received': 2})
    await client.post(URL, json=body(cwd='/etc', session='two'), headers=origin(client))
    rt.upload.assert_awaited_once_with('one', {'upload_id': ID, 'name': 'a.log', 'size': 2, 'offset': 0, 'data': 'aGk='})


async def test_only_the_dashboard_may_upload(dashboard):
    client, rt = dashboard
    rt.upload, rt.cancel_upload = AsyncMock(), AsyncMock()
    assert (await client.post(URL, json=body())).status == 403  # no Origin: not a browser
    assert (await client.delete(URL + '/' + ID)).status == 403
    client.app['user_actions'] = 'access-only'
    assert (await client.post(URL, json=body(), headers=origin(client))).status == 403
    rt.upload.assert_not_awaited()
    rt.cancel_upload.assert_not_awaited()


async def test_a_file_over_the_limit_never_reaches_the_target(dashboard):
    client, rt = dashboard
    rt.upload = AsyncMock()
    response = await client.post(URL, json=body(size=uploads.MAX_BYTES + 1), headers=origin(client))
    assert response.status == 413 and '25 MiB' in (await response.json())['error']
    rt.upload.assert_not_awaited()


@pytest.mark.parametrize('failure,status', [(runtime.TargetOffline('target offline'), 503),
                                            (runtime.HelperTooOld('update the helper'), 501),
                                            (ValueError('no such folder'), 400)])
async def test_what_failed_is_named(dashboard, failure, status):
    client, rt = dashboard
    rt.upload = AsyncMock(side_effect=failure)
    response = await client.post(URL, json=body(), headers=origin(client))
    assert response.status == status and await response.json() == {'error': str(failure)}


async def test_an_unknown_session_or_a_partial_body_is_refused(dashboard):
    client, _ = dashboard
    assert (await client.post('/api/sessions/nope/uploads', json=body(), headers=origin(client))).status == 404
    assert (await client.post(URL, json={'id': ID}, headers=origin(client))).status == 400
    assert (await client.post(URL, json=[], headers=origin(client))).status == 400


async def test_cancelling_drops_the_unfinished_file(dashboard, tmp_path):
    client, _ = dashboard
    await client.post(URL, json=body(b'h'), headers=origin(client))
    assert (await client.delete(URL + '/' + ID, headers=origin(client))).status == 200
    assert list((tmp_path / '.devbox-uploads/one').iterdir()) == []
