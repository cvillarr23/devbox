"""Attention actions over HTTP (the dashboard), the `attention` operation (agents, local and relayed), the CLI
and the MCP tool: dismiss, snooze, seen, unseen and workflow, with base_rev and the access rules."""
import io
import os
import json
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.cli import cli
from devbox.cli import mcp_server
from devbox.runtime import attention
from devbox.runtime import runtime
from devbox.runtime import spawn
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.gateway import server


def _local(name, cwd):
    return {'name': name, 'port': 7697, 'connection': 'connected', 'environment': 'local',
            'target': {'type': 'local'}, 'cwd': cwd, 'started_at': 123}


@pytest_asyncio.fixture
async def dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 'control.sock'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    rt = runtime.Runtime()
    for name in ('pm', 'worker', 'other'):
        rt.sessions[name] = _local(name, str(tmp_path))
    rt.ensure = AsyncMock(side_effect=AssertionError('no terminals here'))
    rt.save()
    store.set_parent('worker', 'pm:0')
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        yield client, rt


async def _json(response, status=200):
    assert response.status == status, await response.text()
    return await response.json()


def done(name):
    agent_state.record_agent_event(name, '0', 'claude', {'hook_event_name': 'Stop'}, os.getpid())


async def ticked(rt):
    await rt.hub.tick()
    return rt.hub.nodes


@pytest.mark.asyncio
async def test_dismissing_a_done_clears_attention_and_the_done(dashboard):
    client, rt = dashboard
    done('worker')
    nodes = await ticked(rt)
    assert nodes['worker']['attention']['reason'] == 'done' and nodes['pm']['rollup']['check'] == 1
    result = await _json(await client.post('/api/sessions/worker/attention', json={'action': 'dismiss', 'base_rev': 0}))
    assert result['session'] == 'worker' and result['attention']['level'] == 'idle' and result['attention']['rev'] == 1
    nodes = await ticked(rt)
    assert rt.status('worker')['state'] == 'idle' and nodes['worker']['attention']['level'] == 'idle'
    assert nodes['pm']['rollup']['check'] == 0


@pytest.mark.asyncio
async def test_a_stale_base_rev_is_409_with_the_current_record(dashboard):
    client, rt = dashboard
    done('worker')
    await ticked(rt)
    await _json(await client.post('/api/sessions/worker/attention', json={'action': 'seen', 'base_rev': 0}))
    conflict = await _json(await client.post('/api/sessions/worker/attention', json={'action': 'dismiss', 'base_rev': 0}), 409)
    assert conflict['rev'] == 1 and conflict['seen']['keys']
    assert store.read_attention('worker')['dismissed'] == []


@pytest.mark.asyncio
async def test_snooze_for_an_hour_and_until_the_next_event(dashboard):
    client, rt = dashboard
    done('worker')
    await ticked(rt)
    hour = await _json(await client.post('/api/sessions/worker/attention', json={'action': 'snooze', 'for': '1h'}))
    assert hour['attention']['level'] == 'idle' and hour['attention']['snoozed_until'] > time.time() + 3500
    assert rt.status('worker')['state'] == 'done'  # a snooze hides attention; the done stays
    nxt = await _json(await client.post('/api/sessions/worker/attention', json={'action': 'snooze', 'next_event': True}))
    assert nxt['attention']['snooze_next_event'] is True
    bad = await _json(await client.post('/api/sessions/worker/attention', json={'action': 'snooze'}), 400)
    assert 'next_event' in bad['error']


@pytest.mark.asyncio
async def test_seen_and_unseen(dashboard):
    client, rt = dashboard
    done('worker')
    await ticked(rt)
    seen = await _json(await client.post('/api/sessions/worker/attention', json={'action': 'seen'}))
    assert seen['attention']['level'] == 'check' and seen['attention']['seen_at']
    unseen = await _json(await client.post('/api/sessions/worker/attention', json={'action': 'unseen'}))
    assert 'seen_at' not in unseen['attention']


@pytest.mark.asyncio
async def test_workflow_is_set_and_auto_infers_it_again(dashboard):
    client, rt = dashboard
    await ticked(rt)
    spike = await _json(await client.post('/api/sessions/worker/attention', json={'action': 'workflow', 'workflow': 'spike'}))
    assert spike['attention']['workflow'] == 'spike' and len(spike['attention']['steps']) == 5
    auto = await _json(await client.post('/api/sessions/worker/attention', json={'action': 'workflow', 'workflow': 'auto'}))
    assert auto['attention']['workflow'] == 'none'
    await _json(await client.post('/api/sessions/worker/attention', json={'action': 'workflow', 'workflow': 'waterfall'}), 400)


@pytest.mark.asyncio
async def test_an_ancestor_acts_on_a_descendant_but_not_the_other_way(dashboard):
    _, rt = dashboard
    done('worker')
    await ticked(rt)
    result = await rt.operation('pm', 'attention', {'action': 'seen', 'session': 'worker'})
    assert result['session'] == 'worker' and result['attention']['seen_at']
    with pytest.raises(Exception, match='descendants'):
        await rt.operation('worker', 'attention', {'action': 'dismiss', 'session': 'pm'})
    with pytest.raises(Exception, match='neither'):
        await rt.operation('other', 'attention', {'action': 'dismiss', 'session': 'worker'})


@pytest.mark.asyncio
async def test_a_relayed_request_runs_the_same_operation(dashboard):
    _, rt = dashboard
    done('worker')
    await ticked(rt)
    await rt._relay('worker', {'id': 'r1', 'operation': 'attention', 'args': {'action': 'seen'}})
    assert rt.responses['worker']['r1']['attention']['seen_at']


@pytest.mark.asyncio
async def test_before_the_first_tick_there_is_nothing_to_act_on(dashboard):
    client, _ = dashboard
    busy = await _json(await client.post('/api/sessions/worker/attention', json={'action': 'dismiss'}), 503)
    assert 'no status yet' in busy['error']


@pytest.mark.asyncio
async def test_a_spawn_records_its_workflow(dashboard, monkeypatch):
    assert spawn.WORKFLOWS == attention.WORKFLOWS
    assert spawn.plan({'workflow': 'spike'})['workflow'] == 'spike'
    with pytest.raises(ValueError, match='--workflow'):
        spawn.plan({'workflow': 'waterfall'})


# --- CLI and MCP ---------------------------------------------------------------

@pytest.fixture
def invoked(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'pm', 'pane': '0'})
    monkeypatch.setattr(cli, 'invoke', lambda session, op, args: calls.append((session, op, args)) or {'ok': True})
    return calls


def run_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, 'argv', ['cli.py', 'devbox', *argv])
    monkeypatch.setattr(sys, 'stdin', io.StringIO(''))
    cli.main()


def test_cli_sends_each_action_as_the_detected_session(monkeypatch, invoked, capsys):
    run_cli(monkeypatch, 'attention', 'dismiss', '--session', 'worker', '--base-rev', '2')
    run_cli(monkeypatch, 'attention', 'snooze', '--for', '1h')
    run_cli(monkeypatch, 'attention', 'snooze', '--until', 'tomorrow', '--session', 'worker')
    run_cli(monkeypatch, 'attention', 'snooze', '--next-event')
    run_cli(monkeypatch, 'attention', 'seen')
    run_cli(monkeypatch, 'attention', 'workflow', 'ticket')
    assert invoked == [
        ('pm', 'attention', {'action': 'dismiss', 'session': 'worker', 'base_rev': 2}),
        ('pm', 'attention', {'action': 'snooze', 'session': 'pm', 'for': '1h'}),
        ('pm', 'attention', {'action': 'snooze', 'session': 'worker', 'for': 'tomorrow'}),
        ('pm', 'attention', {'action': 'snooze', 'session': 'pm', 'next_event': True}),
        ('pm', 'attention', {'action': 'seen', 'session': 'pm'}),
        ('pm', 'attention', {'action': 'workflow', 'session': 'pm', 'workflow': 'ticket'})]
    assert json.loads(capsys.readouterr().out.splitlines()[0]) == {'ok': True}


def test_cli_snooze_needs_a_time(monkeypatch, invoked):
    with pytest.raises(SystemExit):
        run_cli(monkeypatch, 'attention', 'snooze')


def test_cli_outside_a_session_acts_on_the_named_one(monkeypatch):
    calls = []

    def undetected(explicit=None):
        raise ValueError('cannot detect')
    monkeypatch.setattr(cli, 'current_session', undetected)
    monkeypatch.setattr(cli, 'invoke', lambda s, op, args: calls.append((s, args['session'])) or {})
    run_cli(monkeypatch, 'attention', 'unseen', '--session', 'worker')
    assert calls == [('worker', 'worker')]
    with pytest.raises(ValueError, match='--session'):
        run_cli(monkeypatch, 'attention', 'unseen')


def test_cli_spawn_passes_the_workflow(monkeypatch):
    sent = []
    monkeypatch.setattr(cli, 'spawn_session', lambda data: sent.append(data) or {'name': 'kid', 'url': 'u'})
    run_cli(monkeypatch, 'spawn', '--workflow', 'spike', '--json')
    assert sent[0]['workflow'] == 'spike'


def test_mcp_tool_sends_only_what_was_given(monkeypatch, invoked):
    mcp_server.session_attention({'action': 'snooze', 'for': '30m', 'session': 'worker', 'next_event': False})
    assert invoked == [('pm', 'attention', {'action': 'snooze', 'for': '30m', 'session': 'worker'})]
    with pytest.raises(ValueError, match='action must be a string'):
        mcp_server.session_attention({'action': 3})
    tools = {t[0]: t for t in mcp_server._tools()}
    assert tools['session_attention'][2]['required'] == ['action']
    assert 'workflow' in tools['session_spawn'][2]['properties']
