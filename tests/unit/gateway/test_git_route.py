from unittest.mock import AsyncMock

import pytest

from devbox.agents import git_status
from devbox.runtime import runtime

pytestmark = pytest.mark.asyncio


async def test_git_route_answers_with_the_state(dashboard):
    client, rt = dashboard
    rt.git_status = AsyncMock(return_value={'state': 'none', 'cwd': '/w'})
    response = await client.get('/api/sessions/one/git')
    assert response.status == 200 and await response.json() == {'state': 'none', 'cwd': '/w'}


@pytest.mark.parametrize('failure,status', [(runtime.TargetOffline('target offline'), 503),
                                            (runtime.HelperTooOld('update the helper'), 501),
                                            (git_status.GitError('git timed out'), 502)])
async def test_git_route_names_what_failed(dashboard, failure, status):
    client, rt = dashboard
    rt.git_status = AsyncMock(side_effect=failure)
    response = await client.get('/api/sessions/one/git')
    assert response.status == status and await response.json() == {'error': str(failure)}


async def test_git_route_is_get_only_and_needs_a_session(dashboard):
    client, rt = dashboard
    rt.git_status = AsyncMock()
    assert (await client.post('/api/sessions/one/git', json={})).status == 404
    assert (await client.get('/api/sessions/nope/git')).status == 404
    rt.git_status.assert_not_awaited()
