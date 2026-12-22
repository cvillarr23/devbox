"""Adopt, detach and parent gone (#106)."""
import asyncio
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from devbox.store import devbox_store as store
from devbox.store import events
from devbox.messaging import message_router
from devbox.runtime import runtime
from devbox.gateway import server


def _runtime(state, *names, spawn_limit=None):
    rt = runtime.Runtime()
    for port, name in enumerate(names, 7690):
        rt.sessions[name] = {'name': name, 'port': port, 'connection': 'connected', 'environment': 'local',
                             'target': {'type': 'local'}, 'cwd': str(state), 'started_at': 1}
        store.update_meta(name, {})
    rt.save()
    return rt


def test_every_session_gets_one_uid_and_links_are_pinned_to_it(state):
    store.update_meta('pm', {})
    store.update_meta('kid', {'parent': 'pm'})
    uid = store.ensure_uid('pm')
    assert uid and store.ensure_uid('pm') == uid
    assert store.read_meta('kid')['parent_uid'] == uid
    assert store.children('pm') == ['kid']


def test_a_new_session_reusing_the_pms_name_does_not_inherit_its_children(state):
    store.update_meta('pm', {})
    store.update_meta('kid', {'parent': 'pm'})
    import shutil
    shutil.rmtree(store.session_dir('pm'))
    assert store.children('pm') == []
    store.update_meta('pm', {})  # a new session with the same name, and a new uid
    assert store.children('pm') == []
    assert not store.link_valid(store.read_meta('kid'))


def test_upgrade_stamps_links_of_running_parents_and_marks_the_rest_gone(state):
    import json, os
    for name, meta in (('pm', {}), ('live', {'parent': 'pm'}), ('orphan', {'parent': 'dead'})):
        store.update_meta(name, meta)
    for name in ('live', 'orphan'):  # a link as an old version wrote it
        path = os.path.join(store.session_dir(name), 'meta.json')
        data = json.load(open(path))
        data.pop('parent_uid')
        data.pop('uid', None)
        json.dump(data, open(path, 'w'))
    store.update_meta('dead', {})
    import shutil
    shutil.rmtree(store.session_dir('dead'))
    store.stamp_legacy_links({'pm', 'live', 'orphan'})
    assert store.children('pm') == ['live']
    assert store.read_meta('orphan')['parent_uid'] == store.GONE_UID
    store.update_meta('dead', {})  # a later session reusing the dead parent's name
    assert store.children('dead') == []
    assert store.read_meta('orphan')['uid']


def test_would_cycle(state):
    store.update_meta('a', {})
    store.update_meta('b', {'parent': 'a'})
    store.update_meta('c', {'parent': 'b'})
    assert store.would_cycle('a', 'c') and store.would_cycle('a', 'a')
    assert not store.would_cycle('c', 'a')


@pytest.mark.asyncio
async def test_adopt_and_detach_write_meta_and_log_membership_in_both_sessions(state):
    rt = _runtime(state, 'pm', 'kid')
    await rt.adopt('kid', 'pm')
    assert store.children('pm') == ['kid']
    assert [e['action'] for e in events.read('pm', 'membership')] == ['adopt']
    assert events.read('kid', 'membership')[0]['parent'] == 'pm'
    await rt.detach('kid')
    assert store.children('pm') == [] and store.read_meta('kid')['parent'] == ''
    assert [e['action'] for e in events.read('kid', 'membership')] == ['adopt', 'detach']
    with pytest.raises(ValueError, match='no parent'):
        await rt.detach('kid')


@pytest.mark.asyncio
async def test_adopt_refuses_self_cycles_shells_and_the_spawn_limit(state, monkeypatch):
    rt = _runtime(state, 'pm', 'a', 'b', 'sh')
    store.update_meta('sh', {'kind': 'shell'})
    with pytest.raises(ValueError, match='itself'):
        await rt.adopt('pm', 'pm')
    await rt.adopt('a', 'pm')
    with pytest.raises(ValueError, match='loop'):
        await rt.adopt('pm', 'a')
    with pytest.raises(ValueError, match='shell'):
        await rt.adopt('sh', 'pm')
    monkeypatch.setenv('DEVBOX_SPAWN_LIMIT', '1')
    with pytest.raises(ValueError, match='already has 1 child'):
        await rt.adopt('b', 'pm')


@pytest.mark.asyncio
async def test_spawn_limit_comes_from_user_config_when_the_env_var_is_unset(state, monkeypatch, tmp_path):
    rt = _runtime(state, 'pm', 'a', 'b')
    monkeypatch.delenv('DEVBOX_SPAWN_LIMIT', raising=False)
    config = tmp_path / 'config.toml'
    config.write_text('[spawn]\nlimit = 1\n')
    monkeypatch.setenv('DEVBOX_CONFIG', str(config))
    await rt.adopt('a', 'pm')
    with pytest.raises(ValueError, match='already has 1 child'):
        await rt.adopt('b', 'pm')
    config.write_text('[spawn]\nlimit = 0\n')  # 0 = unlimited, re-read without a restart
    await rt.adopt('b', 'pm')


@pytest.mark.asyncio
async def test_the_env_var_beats_the_config_and_bad_config_values_mean_the_default(state, monkeypatch, tmp_path):
    config = tmp_path / 'config.toml'
    monkeypatch.setenv('DEVBOX_CONFIG', str(config))
    config.write_text('[spawn]\nlimit = 1\n')
    monkeypatch.setenv('DEVBOX_SPAWN_LIMIT', '3')
    assert runtime.spawn_limit() == 3
    monkeypatch.delenv('DEVBOX_SPAWN_LIMIT')
    for bad in ('"ten"', '-2', 'true', '2.5'):
        config.write_text('[spawn]\nlimit = %s\n' % bad)
        assert runtime.spawn_limit() == 5, bad


@pytest.mark.asyncio
async def test_self_adopt_and_detach_over_the_agent_operation(state):
    rt = _runtime(state, 'pm', 'kid')
    assert (await rt.operation('kid', 'membership', {'action': 'adopt', 'parent': 'pm'}))['parent'] == 'pm'
    with pytest.raises(ValueError, match='not a child'):
        await rt.operation('kid', 'membership', {'action': 'detach', 'session': 'pm'})
    await rt.operation('pm', 'membership', {'action': 'detach', 'session': 'kid'})  # the parent may detach its child
    assert store.children('pm') == []


@pytest.mark.asyncio
async def test_a_pm_adopting_a_child_files_a_request_only_the_user_accepts(state):
    rt = _runtime(state, 'pm', 'kid')
    result = await rt.operation('pm', 'membership', {'action': 'adopt', 'session': 'kid'})
    assert result['requested'] and store.children('pm') == []
    assert [r['child'] for r in rt.membership_requests.values()] == ['kid']
    app = server.create_app(rt)
    async with TestClient(TestServer(app)) as client:
        auth = {'Authorization': 'Bearer ' + app['token'], 'Origin': str(client.make_url('')).rstrip('/')}
        body = {'id': result['requested']}
        assert (await client.post('/api/sessions/pm/membership/accept', headers={'Authorization': auth['Authorization']}, json=body)).status == 403  # no Origin
        assert (await client.post('/api/sessions/pm/membership/accept', headers=auth, json={'id': 'nope'})).status == 400
        assert (await client.post('/api/sessions/pm/membership/accept', headers=auth, json=body)).status == 200
        assert store.children('pm') == ['kid']
        assert [e['action'] for e in events.read('kid', 'user_action')] == ['accept_adoption']
        r = await client.post('/api/sessions/kid/detach', headers=auth, json={})
        assert r.status == 200 and store.children('pm') == []


def test_user_routes_are_not_agent_operations(state):
    rt = _runtime(state, 'pm', 'kid')
    assert 'adopt' not in rt.OPERATIONS and 'detach' not in rt.OPERATIONS
    assert not any('accept' in op for op in rt.OPERATIONS)


@pytest.mark.asyncio
async def test_killing_a_pm_marks_children_parent_gone_and_blocks_msg_to_parent(state, monkeypatch):
    rt = _runtime(state, 'pm', 'kid')
    await rt.adopt('kid', 'pm')

    async def fake_run(*a, **k): return ''
    monkeypatch.setattr(runtime.environments, 'run', fake_run)
    await rt.kill('pm')
    assert events.read('kid', 'membership')[-1]['action'] == 'parent_gone'
    rt.hub._update(rt.sessions, {'kid': {'state': 'idle', 'agents': []}}, {'kid': store.read_meta('kid')}, {}, {})
    assert rt.hub.nodes['kid']['parent_gone'] is True
    with pytest.raises(ValueError, match='parent pm has ended'):
        message_router._addresses(rt, 'kid', None, 'parent')


@pytest.mark.asyncio
async def test_killing_a_pm_reparents_live_children_to_the_nearest_live_ancestor(state, monkeypatch):
    rt = _runtime(state, 'wm', 'pm', 'kid')
    await rt.adopt('pm', 'wm')
    await rt.adopt('kid', 'pm')

    async def fake_run(*a, **k): return ''
    monkeypatch.setattr(runtime.environments, 'run', fake_run)
    await rt.kill('pm')
    assert store.parent_session(store.read_meta('kid')) == 'wm' and store.children('wm') == ['kid']
    [event] = [e for e in events.read('kid', 'membership') if e['action'] == 'reparented']
    assert (event['from'], event['to'], event['actor']) == ('pm', 'wm', 'system')
    assert events.read('wm', 'membership')[-1]['action'] == 'reparented'
    assert message_router._addresses(rt, 'kid', None, 'parent')  # a worker's `msg send parent` reaches wm
    rt.hub._update(rt.sessions, {'kid': {'state': 'idle', 'agents': []}}, {'kid': store.read_meta('kid')}, {}, {})
    assert rt.hub.nodes['kid']['parent'] == 'wm' and rt.hub.nodes['kid']['parent_gone'] is False


@pytest.mark.asyncio
async def test_a_reparent_is_never_refused_by_the_spawn_limit(state, monkeypatch):
    monkeypatch.setenv('DEVBOX_SPAWN_LIMIT', '1')
    rt = _runtime(state, 'wm', 'pm', 'kid')
    store.set_parent('pm', 'wm')
    store.set_parent('kid', 'pm')

    async def fake_run(*a, **k): return ''
    monkeypatch.setattr(runtime.environments, 'run', fake_run)
    await rt.kill('pm')
    assert store.children('wm') == ['kid']


@pytest.mark.asyncio
async def test_adopting_a_remote_child_updates_the_mirrored_meta(state):
    rt = _runtime(state, 'pm', 'kid')
    sent = []

    class Remote:
        async def call(self, data, timeout=None):
            sent.append(data)
            return {'ok': True}
    rt.remotes['kid'] = Remote()
    await rt.adopt('kid', 'pm')
    [meta] = [m['meta'] for m in sent if m['operation'] == 'meta' and m['session'] == 'kid']
    assert meta['parent'] == 'pm' and meta['parent_uid'] == store.ensure_uid('pm')
    store.replace_meta('kid', meta)  # the helper's side of the mirror
    assert store.children('pm') == ['kid']


def test_a_legacy_link_without_uids_keeps_working_by_name(state):
    import json, os
    store.update_meta('pm', {})
    store.update_meta('kid', {})
    path = os.path.join(store.session_dir('kid'), 'meta.json')
    json.dump({'parent': 'pm'}, open(path, 'w'))
    assert store.children('pm') == ['kid'] and store.link_valid(store.read_meta('kid'))
    store.update_meta('kid', {'parent_uid': store.GONE_UID})
    assert store.children('pm') == []
