"""Server-side addressing: primary agents, parent links and remote delivery."""
import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.store import events
from devbox.store import message_edges
from devbox.messaging import message_router
from devbox.messaging import messages
from devbox.runtime import runtime
from devbox.gateway import server


def session(name, kind="local"):
    return {"name": name, "port": 7690, "connection": "connected", "environment": "local",
            "target": {"type": kind}, "cwd": "/", "started_at": 1}


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVBOX_ENVIRONMENTS", str(tmp_path / "environments.yaml"))
    r = runtime.Runtime()
    for name in ("pm", "c1", "c2", "solo", "multi", "remote"):
        r.sessions[name] = session(name, "ssh" if name == "remote" else "local")
    agents = {"pm": ["2", "5"], "c1": ["0"], "c2": ["0"], "solo": ["4"], "multi": ["3", "7"]}
    monkeypatch.setattr(agent_state, "session_status", lambda n: {"state": "idle", "agents": [
        {"pane": p, "agent": "claude", "state": "idle"} for p in agents.get(n, [])]})
    return r


def link(name, parent):
    path = Path(store.session_dir(name)) / "meta.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"title": "", "parent": parent}))


async def send(rt, sender, to, kind="question", body="hi", pane="0", **extra):
    return (await rt.operation(sender, "msg-send", {"from_pane": pane, "to": to, "kind": kind, "body": body,
                                                    **extra}))["delivered"]


@pytest.mark.asyncio
async def test_session_goes_to_its_only_agent(rt):
    [item] = await send(rt, "c1", "solo")
    assert item == {"to": "solo:4", "id": 1, "delivery": "inbox"}
    [message] = messages.inbox("solo")
    assert message["from"] == {"session": "c1", "pane": "0"}
    assert message["to"] == {"session": "solo", "pane": "4"}


@pytest.mark.asyncio
async def test_several_agents_is_refused_with_the_candidates(rt):
    with pytest.raises(ValueError, match=r"ambiguous: multi has agents in panes 3 \(claude\), 7 \(claude\); use multi:<pane>"):
        await send(rt, "c1", "multi")
    assert messages.inbox("multi") == []
    [item] = await send(rt, "c1", "multi:7")
    assert item["to"] == "multi:7"


@pytest.mark.asyncio
async def test_parent_children_and_siblings_follow_the_link(rt):
    link("c1", "pm:2")
    link("c2", "pm:2")
    assert [i["to"] for i in await send(rt, "c1", "parent")] == ["pm:2"]
    assert [i["to"] for i in await send(rt, "c1", "siblings")] == ["c2:0"]
    assert [i["to"] for i in await send(rt, "pm", "children", pane="2")] == ["c1:0", "c2:0"]
    with pytest.raises(ValueError, match="no children recorded for pm"):
        await send(rt, "pm", "children", pane="5")


@pytest.mark.asyncio
async def test_missing_parent_and_unknown_sessions_are_errors(rt):
    with pytest.raises(ValueError, match="no parent recorded for solo"):
        await send(rt, "solo", "parent")
    with pytest.raises(ValueError, match="unknown session: nope"):
        await send(rt, "solo", "nope")
    with pytest.raises(ValueError, match="kind must be one of"):
        await send(rt, "solo", "c1", kind="chat")


def helper(*features):
    remote = AsyncMock()
    remote.call.return_value = {"id": 1}
    remote.features = frozenset(features)
    return remote


ENVELOPE = {"refs": {"pr": "o/r#12"}, "rollup": [3]}


@pytest.mark.asyncio
async def test_a_local_message_keeps_its_refs_and_rollup(rt):
    await runtime.message_router._route(rt, {"session": "devbox"}, "solo", "4", "update", "hi", **ENVELOPE)
    [message] = messages.inbox("solo")
    assert messages.envelope(message)["refs"] == {"pr": "o/r#12"} and message["rollup"] == [3]


@pytest.mark.asyncio
async def test_bad_refs_are_refused_before_anything_is_stored(rt):
    with pytest.raises(ValueError, match="refs may only have"):
        await runtime.message_router._route(rt, {"session": "devbox"}, "remote", None, "update", "hi", refs={"x": 1})
    assert runtime.message_router.queued_count("remote") == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("features, sent", [((), {}), (("envelope",), ENVELOPE)])
async def test_a_helper_gets_refs_and_rollup_only_when_it_announces_envelope(rt, monkeypatch, features, sent):
    monkeypatch.setattr(runtime.message_router, "_remote_connected", lambda rt_, name: True)
    rt.remotes["remote"] = helper(*features)
    await runtime.message_router._route(rt, {"session": "devbox"}, "remote", None, "update", "hi", **ENVELOPE)
    call = rt.remotes["remote"].call.call_args.args[0]
    assert {k: call[k] for k in ENVELOPE if k in call} == sent


@pytest.mark.asyncio
@pytest.mark.parametrize("features, sent", [((), {}), (("envelope",), ENVELOPE)])
async def test_a_queued_message_keeps_refs_and_rollup_for_a_helper_that_reads_them(rt, features, sent):
    await runtime.message_router._route(rt, {"session": "devbox"}, "remote", None, "update", "hi", **ENVELOPE)
    rt.remotes["remote"] = helper(*features)
    await runtime.message_router.flush_outbox(rt, "remote")
    call = rt.remotes["remote"].call.call_args.args[0]
    assert {k: call[k] for k in ENVELOPE if k in call} == sent


@pytest.mark.asyncio
async def test_a_forwarded_message_keeps_its_refs_but_not_the_old_inboxs_rollup(rt):
    await runtime.message_router._route(rt, {"session": "devbox"}, "solo", "4", "update", "hi", **ENVELOPE)
    await runtime.message_router._route(rt, {"session": "devbox"}, "remote", None, "update", "queued", **ENVELOPE)
    records = runtime.message_router.take_undelivered("solo") + runtime.message_router.take_undelivered("remote")
    assert await runtime.message_router.forward(rt, records, "old", "c1") == 2
    assert [(m["refs"], "rollup" in m) for m in messages.inbox("c1")] == [({"pr": "o/r#12"}, False)] * 2


@pytest.mark.asyncio
async def test_remote_recipient_is_queued_while_offline_then_flushed(rt):
    [item] = await send(rt, "c1", "remote")
    assert item["delivery"] == "queued until remote reconnects"
    assert rt.status("remote")["unread"] == 1
    remote = AsyncMock()
    remote.call.return_value = {"id": 1}
    rt.remotes["remote"] = remote
    await runtime.message_router.flush_outbox(rt, "remote")
    call = remote.call.call_args.args[0]
    assert (call["operation"], call["session"], call["from"]["session"], call["body"]) == ("deliver", "remote", "c1", "hi")
    assert rt.status("remote")["unread"] == 0


@pytest.mark.asyncio
async def test_connected_remote_recipient_gets_it_directly(rt):
    remote = AsyncMock()
    remote.call.return_value = {"id": 7}
    rt.remotes["remote"] = remote
    [item] = await send(rt, "c1", "remote")
    assert item == {"to": "remote", "id": 7, "delivery": "inbox"}


@pytest.mark.asyncio
async def test_relay_request_sender_is_the_relay_session(rt, monkeypatch):
    """A managed target can only send as the session its relay serves."""
    request = {"id": "a" * 32, "session": "remote", "operation": "msg-send",
               "args": {"from_pane": "1", "to": "solo", "kind": "update", "body": "from afar",
                        "from": {"session": "pm", "pane": "2"}}}
    rt.remotes["remote"] = AsyncMock()
    rt.remotes["remote"].call.return_value = {"states": {"remote": {"state": "idle", "agents": []}},
                                              "requests": [request]}
    monkeypatch.setattr(runtime.asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await rt.poll()
    [message] = messages.inbox("solo")
    assert message["from"] == {"session": "remote", "pane": "1"}


@pytest.mark.asyncio
async def test_who_and_unread_in_listing(rt, tmp_path):
    link("c1", "pm:2")
    await send(rt, "pm", "c1", pane="2")
    result = await rt.operation("c1", "msg-who", {"from_pane": "0"})
    assert (result["me"], result["parent"], result["children"]) == ("c1:0", "pm:2", [])
    row = next(r for r in result["sessions"] if r["name"] == "c1")
    assert (row["unread"], row["parent"]) == (1, "pm:2")
    app = server.create_app(rt)
    rt.poll = AsyncMock()
    async with TestClient(TestServer(app), headers={"Authorization": "Bearer " + app["token"]}) as client:
        entry = await (await client.get("/api/sessions/c1")).json()
        assert entry["unread"] == 1
        sent = await client.post("/api/sessions/c1/msg-send", json={"from_pane": "0", "to": "parent", "kind": "done", "body": "shipped"})
        assert (await sent.json())["delivered"][0]["to"] == "pm:2"


@pytest.mark.asyncio
async def test_urgency_flag_is_stamped_on_local_delivery(rt):
    await send(rt, "c1", "solo", kind="update", urgency="urgent")
    await send(rt, "c1", "solo", kind="question", urgency="quiet")
    await send(rt, "c1", "solo", kind="question")
    assert [m["urgent"] for m in messages.inbox("solo")] == [True, False, True]
    with pytest.raises(ValueError, match="urgency must be"):
        await send(rt, "c1", "solo", urgency="loud")


@pytest.mark.asyncio
async def test_remote_delivery_carries_the_resolved_urgency(rt):
    link("c1", "remote")
    remote = AsyncMock()
    remote.call.return_value = {"id": 1}
    rt.remotes["remote"] = remote
    store.update_meta("remote", {"messages": {"nudge": ["done"]}})
    await send(rt, "c1", "remote", kind="done")           # the server's copy of the setting: done is urgent
    await send(rt, "c1", "remote", kind="question", urgency="quiet")
    assert [c.args[0]["urgent"] for c in remote.call.call_args_list] == [True, False]


@pytest.mark.asyncio
async def test_a_childs_done_waits_for_its_pm_digest(rt):
    link("c1", "pm:2")
    await send(rt, "c1", "parent", kind="done")
    assert [m["urgent"] for m in messages.inbox("pm")] == [False]  # the digest rolls it up into one wake
    [record] = events.read("pm", "child_done", 0)
    assert record["message_id"] == messages.inbox("pm")[0]["id"]
    await send(rt, "c1", "solo", kind="done")
    assert [m["urgent"] for m in messages.inbox("solo")] == [False]


@pytest.mark.asyncio
async def test_msg_config_sets_shows_and_resets_a_session_setting(rt):
    shown = await rt.operation("c1", "msg-config", {"session": "solo"})
    assert shown["nudges"] == ["question", "blocker", "contract", "review", "github"]
    result = await rt.operation("c1", "msg-config", {"session": "solo", "nudge": ["done", "update"], "quiet": ["github"]})
    assert result["setting"] == {"nudge": ["done", "update"], "quiet": ["github"]}
    assert "done" in result["nudges"] and "github" not in result["nudges"]
    assert store.read_meta("solo")["messages"] == result["setting"]
    reset = await rt.operation("c1", "msg-config", {"session": "solo", "reset": True})
    assert reset["setting"] == {}
    with pytest.raises(ValueError, match="kind must be"):
        await rt.operation("c1", "msg-config", {"session": "solo", "nudge": ["chat"]})
    with pytest.raises(ValueError, match="unknown session"):
        await rt.operation("c1", "msg-config", {"session": "nope"})


@pytest.mark.asyncio
async def test_three_agent_session_pane_and_parent_pane_isolation(rt, monkeypatch):
    """#58: a pm session with three agent panes; SESSION:PANE reaches only that pane, bare SESSION is refused,
    and a child linked to one pane writes to and is addressed by that pane only."""
    monkeypatch.setattr(agent_state, "session_status", lambda n: {"state": "idle", "agents": [
        {"pane": p, "agent": "claude", "state": "idle"} for p in (["0", "1", "2"] if n == "pm" else ["0"])]})
    link("c1", "pm:2")
    with pytest.raises(ValueError, match=r"ambiguous: pm has agents in panes 0 \(claude\), 1 \(claude\), 2 \(claude\)"):
        await send(rt, "c1", "pm")
    await send(rt, "c1", "pm:1", body="one")
    await send(rt, "c1", "parent", body="parent")
    assert [m["body"] for m in messages.inbox("pm", "1")] == ["one"]
    assert [m["body"] for m in messages.inbox("pm", "2")] == ["parent"]
    assert messages.inbox("pm", "0") == []
    for pane in ("0", "1"):
        with pytest.raises(ValueError, match="no children recorded for pm"):
            await send(rt, "pm", "children", pane=pane)
    assert [i["to"] for i in await send(rt, "pm", "children", pane="2")] == ["c1:0"]


# --- messages as the user (#104) ---------------------------------------------

@pytest.mark.asyncio
async def test_an_agent_cannot_send_as_user(rt):
    rt.sessions["user"] = session("user")  # even a stale session named user
    with pytest.raises(ValueError, match="invalid sender"):
        await send(rt, "user", "solo")
    with pytest.raises(ValueError, match="invalid sender"):
        messages.deliver("solo", {"session": "user"}, None, "update", "x")
    assert messages.inbox("solo") == []


def test_user_is_not_a_session_name_for_new_sessions():
    assert store.valid_name("user") and not store.valid_new_name("user")
    assert store.valid_new_name("users")


@pytest.mark.asyncio
async def test_send_as_user_to_children_and_thread(rt):
    link("c1", "pm")
    link("c2", "pm")
    sent = await server.message_router.send_as_user(rt, [("c1", "0"), ("c2", "0")], "review", "ship it")
    assert [s["delivery"] for s in sent] == ["inbox", "inbox"]
    [m] = messages.inbox("c1")
    assert m["from"] == {"session": "user", "pane": None} and m["urgent"] is True
    assert "from the user" in messages.TRUST_NOTE and "reply:" not in messages.render(messages.envelope(m))
    await send(rt, "c1", "pm:2", kind="question", body="why?")
    thread = messages.thread("pm", "c1")
    assert [(t["from"]["session"], t["direction"]) for t in thread] == [("c1", "in")]
    assert [t["body"] for t in messages.thread("c1", "user")] == ["ship it"]


@pytest.mark.asyncio
async def test_user_message_urgency_follows_the_rules(rt):
    [sent] = await server.message_router.send_as_user(rt, [("solo", "4")], "update", "fyi")
    assert messages.inbox("solo")[0]["urgent"] is False
    await server.message_router.send_as_user(rt, [("solo", "4")], "update", "now", "urgent")
    assert messages.inbox("solo")[1]["urgent"] is True


def edges(rt):
    return [(e["from_uid"], e["to_uid"], e["count"]) for e in message_edges.edges(message_router.live_uids(rt.sessions))]


def uid(name):
    return store.ensure_uid(name, create=True)


@pytest.mark.asyncio
async def test_each_agent_send_counts_on_the_edge_between_the_two_uids(rt):
    for name in ("c1", "solo"):
        uid(name)
    await send(rt, "c1", "solo")
    await send(rt, "c1", "solo")
    await send(rt, "solo", "c1", pane="4")
    assert sorted(edges(rt)) == sorted([(uid("c1"), uid("solo"), 2), (uid("solo"), uid("c1"), 1)])


@pytest.mark.asyncio
async def test_the_edge_index_holds_no_text_or_names(rt):
    uid("c1"), uid("solo")
    await send(rt, "c1", "solo", body="the secret plan", kind="blocker")
    [row] = message_edges.edges(message_router.live_uids(rt.sessions))
    assert set(row) == {"from_uid", "to_uid", "count", "last_at"}
    raw = (Path(store.state_dir()) / "message_edges.json").read_text()
    assert "secret" not in raw and "blocker" not in raw and "solo" not in raw


@pytest.mark.asyncio
async def test_a_session_reusing_a_name_inherits_no_edge(rt):
    uid("c1"), uid("solo")
    await send(rt, "c1", "solo")
    store.update_meta("solo", {"uid": "another-session"})
    assert edges(rt) == []


@pytest.mark.asyncio
async def test_a_send_queued_for_an_offline_target_counts(rt):
    uid("c1"), uid("remote")
    rt.sessions["remote"]["connection"] = "disconnected"
    await send(rt, "c1", "remote:0")
    assert edges(rt) == [(uid("c1"), uid("remote"), 1)]
    rt.remotes["remote"] = helper()
    await message_router.flush_outbox(rt, "remote")
    assert edges(rt) == [(uid("c1"), uid("remote"), 1)]  # the delivery is not a second message


@pytest.mark.asyncio
async def test_user_messages_notices_and_self_sends_are_not_edges(rt):
    uid("c1"), uid("multi")
    await message_router.send_as_user(rt, [("c1", "0")], "update", "hi")
    await message_router._route(rt, messages.DIGEST_SENDER, "c1", None, "update", "digest")
    await send(rt, "multi", "multi:7", pane="3")
    assert edges(rt) == []


@pytest.mark.asyncio
async def test_a_failed_edge_write_does_not_fail_the_send(rt, monkeypatch):
    uid("c1"), uid("solo")

    def full(*_):
        raise OSError("disk full")
    monkeypatch.setattr(message_edges, "record", full)
    [item] = await send(rt, "c1", "solo")
    assert item["delivery"] == "inbox"


@pytest.mark.asyncio
async def test_sends_in_flight_together_are_all_counted(rt):
    uid("c1"), uid("remote")

    async def slow(_):
        await asyncio.sleep(0.01)
        return {"id": 1}
    rt.remotes["remote"] = helper()
    rt.remotes["remote"].call.side_effect = slow
    await asyncio.gather(*(send(rt, "c1", "remote") for _ in range(20)))
    assert edges(rt) == [(uid("c1"), uid("remote"), 20)]


@pytest.mark.parametrize("damage", [
    b"not json", b"\xff\xfe", b'{"a": 1}', b'[{"from_uid": "a"}]',
    b'[{"from_uid": "C1", "to_uid": "SOLO", "count": "3", "last_at": 0}]',
])
@pytest.mark.asyncio
async def test_a_damaged_edge_file_starts_empty(rt, damage):
    damage = damage.replace(b"C1", uid("c1").encode()).replace(b"SOLO", uid("solo").encode())
    (Path(store.state_dir()) / "message_edges.json").write_bytes(damage)
    assert edges(rt) == []
    await send(rt, "c1", "solo")
    assert edges(rt) == [(uid("c1"), uid("solo"), 1)]


@pytest.mark.asyncio
async def test_counting_never_brings_back_the_folder_of_an_ended_session(rt):
    uid("solo")  # c1 ended: still listed for a moment, its folder already archived
    await send(rt, "c1", "solo")
    assert not Path(store.session_dir("c1")).exists()
    assert edges(rt) == []
