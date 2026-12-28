"""A PM answering a descendant's plan prompt on the user's behalf (`devbox prompts answer`):
refused while pm.approve_child_plans is off, for anyone but an ancestor and for anything but a
plan; delivered through the same claim, look and type as the dashboard, and audited in both logs."""
import asyncio
import sys
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import agent_state  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import events  # noqa: E402
from devbox.messaging import messages  # noqa: E402
from devbox.agents import pane_input  # noqa: E402
from devbox.agents import prompt_answer  # noqa: E402
from devbox.runtime import runtime  # noqa: E402
from devbox.gateway import server  # noqa: E402
from devbox.widgets import widgets  # noqa: E402
from test_prompt_answer import ME, FakeTerm  # noqa: E402


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVBOX_ENVIRONMENTS", str(tmp_path / "environments.yaml"))
    monkeypatch.setenv("DEVBOX_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setenv("DEVBOX_SOCKET", str(tmp_path / "control.sock"))
    monkeypatch.delenv("DEVBOX_PM_APPROVE_CHILD_PLANS", raising=False)
    monkeypatch.setattr(prompt_answer, "SETTLE", 0)
    monkeypatch.setattr(prompt_answer, "LOOK_EVERY", 0)
    instance = runtime.Runtime()
    instance.published = []
    instance.hub.publish_action = instance.published.append
    for name, parent in (("pm", ""), ("child", "pm"), ("grandchild", "child"), ("sibling", ""), ("stranger", "")):
        instance.sessions[name] = {"name": name, "port": 7690, "connection": "connected", "environment": "local",
                                   "target": {"type": "local"}, "cwd": str(tmp_path), "started_at": 1}
        if parent:
            store.update_meta(name, {"parent": parent})
    return instance


@pytest.fixture
def term(monkeypatch):
    term = FakeTerm("plan", moves={("plan", "1"): "idle", ("plan", "3"): "plan-feedback"})
    monkeypatch.setattr(pane_input, "attached", term.attach)
    return term


def allow(monkeypatch, on=True):
    monkeypatch.setenv("DEVBOX_PM_APPROVE_CHILD_PLANS", "1" if on else "0")


async def pending(rt, name, kind="plan"):
    """A pending prompt of KIND in NAME's pane 0, as the hub sees it."""
    agent_state.record_agent_event(name, "0", "claude", {"hook_event_name": "UserPromptSubmit", "session_id": "x"}, ME)
    if kind == "plan":
        record = agent_state.write_prompt(name, "0", "claude", "plan", plan={"text": "Step 1: fix it", "path": ""})
    else:
        record = agent_state.write_prompt(name, "0", "claude", "permission",
                                    permission={"tool": "Bash", "summary": "x", "input": {"command": "ls"}})
    await rt.hub.tick()
    return record


def answers(name):
    return events.read(name, "user_action")


@pytest.mark.asyncio
async def test_refused_while_the_setting_is_off(rt, term):
    record = await pending(rt, "child")
    with pytest.raises(runtime.Refused, match="pm.approve_child_plans"):
        await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": record["id"], "choice": "yes_auto"})
    assert term.keys == [] and answers("child") == []
    assert answers("pm")[0]["result"].startswith("refused:")
    assert agent_state.read_prompt("child", "0")["status"] == "pending"
    with pytest.raises(runtime.Refused, match="pm.approve_child_plans"):  # a malformed id is refused the same way
        await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": "bad", "choice": "yes_auto"})


@pytest.mark.asyncio
async def test_an_ancestor_approves_a_descendants_plan(rt, term, monkeypatch):
    allow(monkeypatch)
    record = await pending(rt, "grandchild")
    result = await rt.operation("pm", "prompt-answer",
                                {"child": "grandchild", "prompt_id": record["id"], "choice": "yes_auto"})
    assert result == {"result": "delivered", "prompt_type": "plan"}
    assert term.keys == ["1"]  # "Yes, and use auto mode": the child goes on in the mode the PM chose
    for name in ("grandchild", "pm"):
        [entry] = answers(name)
        assert {k: entry[k] for k in ("actor", "via", "target", "prompt_id", "prompt_type", "action", "choice",
                                      "result")} == {
            "actor": "pm", "via": "delegated", "target": "grandchild:0", "prompt_id": record["id"],
            "prompt_type": "plan", "action": "answer", "choice": "yes_auto", "result": "delivered"}
    [entry] = widgets.read("grandchild", "journal", "plan")["items"]
    assert entry["text"].startswith("Plan approved by pm (yes_auto)") and "Step 1: fix it" in entry["text"]
    assert entry["added_by"]["session"] == "pm"
    assert rt.published == [{"target": "grandchild:0", "prompt_id": record["id"], "result": "delivered",
                             "via": "delegated:pm"}]


@pytest.mark.asyncio
async def test_feedback_sends_the_plan_back_with_text(rt, term, monkeypatch):
    allow(monkeypatch)
    record = await pending(rt, "child")
    result = await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": record["id"],
                                                        "choice": "feedback", "text": "cover the remote path too"})
    assert result["result"] == "delivered" and term.keys == ["3", "cover the remote path too", "ENTER"]
    assert widgets.read("child", "journal", "plan")["items"][0]["text"].startswith(
        "Plan sent back by pm: cover the remote path too")


@pytest.mark.asyncio
@pytest.mark.parametrize("caller,target", [("sibling", "child"), ("stranger", "child"), ("child", "pm"),
                                           ("child", "child")])
async def test_a_non_ancestor_is_refused(rt, term, monkeypatch, caller, target):
    allow(monkeypatch)
    record = await pending(rt, target)
    with pytest.raises(runtime.Refused, match="not a descendant"):
        await rt.operation(caller, "prompt-answer", {"child": target, "prompt_id": record["id"], "choice": "yes_auto"})
    assert term.keys == [] and not any(e["result"] == "delivered" for e in answers(target))
    assert answers(caller)[-1]["result"].startswith("refused:")


@pytest.mark.asyncio
async def test_permission_prompts_and_other_choices_stay_the_users(rt, term, monkeypatch):
    allow(monkeypatch)
    record = await pending(rt, "child", "permission")
    with pytest.raises(runtime.Refused, match="Only plan prompts"):
        await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": record["id"], "choice": "yes_auto"})
    agent_state.clear_prompt("child", "0", record["id"])
    record = await pending(rt, "child")
    with pytest.raises(runtime.Refused, match="Only plan prompts"):
        await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": record["id"], "choice": "yes"})
    with pytest.raises(runtime.Refused, match="no pending prompt"):
        await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": "0-99", "choice": "yes_auto"})
    with pytest.raises(runtime.Refused, match="no pending prompt"):
        await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": "bad", "choice": "yes_auto"})
    assert answers("pm")[-1]["target"] == "child:?"
    assert term.keys == [] and answers("child") == []


@pytest.mark.asyncio
async def test_a_stale_answer_is_logged_in_both_sessions(rt, term, monkeypatch):
    allow(monkeypatch)
    record = await pending(rt, "child")
    term.current = "idle"  # the dialog closed before the answer arrived
    result = await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": record["id"], "choice": "yes_auto"})
    assert result["result"] == "stale" and term.keys == []
    assert [e["result"] for e in answers("child")] == [e["result"] for e in answers("pm")] == ["stale"]
    assert widgets.read("child", "journal", "plan")["items"] == [] and rt.published == []


@pytest.mark.asyncio
async def test_the_socket_route_answers_403_when_refused(rt, term, tmp_path):
    record = await pending(rt, "child")
    app = server.create_app(rt)
    async with TestClient(TestServer(app)) as client:
        site = web.UnixSite(client.server.runner, app["socket"])
        await site.start()
        try:
            async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=app["socket"])) as unix:
                async with unix.post("http://devbox/api/sessions/pm/prompt-answer",
                                     json={"child": "child", "prompt_id": record["id"], "choice": "yes_auto"}) as r:
                    assert r.status == 403 and "pm.approve_child_plans" in (await r.json())["error"]
        finally:
            await site.stop()
    assert term.keys == []


def test_the_pm_digest_names_the_pm_that_approved(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path))
    prompt = {"prompt_id": "0-2", "prompt_type": "plan", "labels": {"choices": {"yes_auto": "Yes, and use auto mode"}}}
    events.append("ui", "user_action", actor="user", via="dashboard", target="ui:0", choice="yes_manual",
                  prompt_id="0-2", result="delivered")
    # ui is itself a PM: its log also holds the plan it approved for its own child, under the same id
    events.append("ui", "user_action", actor="ui", via="delegated", target="worker:0", choice="yes_auto",
                  prompt_id="0-2", result="delivered")
    assert messages._answer_of("ui", prompt) == "the user approved the plan"
    events.append("worker", "user_action", actor="ui", via="delegated", target="worker:0", choice="yes_auto",
                  prompt_id="0-2", result="delivered")
    assert messages._answer_of("worker", prompt) == "ui approved the plan (Yes, and use auto mode)"


@pytest.mark.asyncio
async def test_a_user_typing_lease_makes_it_busy_even_for_a_helper_without_typing(rt, term, monkeypatch):
    allow(monkeypatch)
    record = await pending(rt, "child")
    store.take_typing("child", "tab-a")
    result = await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": record["id"], "choice": "yes_auto"})
    assert result["result"] == "busy" and term.keys == []
    assert [e["result"] for e in answers("child")] == [e["result"] for e in answers("pm")] == ["busy"]


@pytest.mark.asyncio
async def test_a_long_plan_is_journaled_whole_across_entries(rt, term, monkeypatch):
    allow(monkeypatch)
    agent_state.record_agent_event("child", "0", "claude", {"hook_event_name": "UserPromptSubmit", "session_id": "x"}, ME)
    plan = "".join("line %05d\n" % i for i in range(1500))  # 16500 characters
    record = agent_state.write_prompt("child", "0", "claude", "plan", plan={"text": plan, "path": ""})
    await rt.hub.tick()
    await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": record["id"], "choice": "yes_manual"})
    items = widgets.read("child", "journal", "plan")["items"]
    assert [i["text"][:6] for i in items] == ["[1/3] ", "[2/3] ", "[3/3] "]
    assert "".join(i["text"][6:] for i in items) == "Plan approved by pm (yes_manual)\n\n" + plan


@pytest.mark.asyncio
async def test_a_failed_child_log_still_writes_the_pms_copy_and_the_journal(rt, term, monkeypatch):
    allow(monkeypatch)
    record = await pending(rt, "child")
    real = events.append

    def append(name, type, **fields):
        if name == "child":
            raise OSError("disk full")
        return real(name, type, **fields)
    monkeypatch.setattr(events, "append", append)
    result = await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": record["id"], "choice": "yes_auto"})
    assert result["result"] == "delivered" and answers("pm")[0]["result"] == "delivered"
    assert widgets.read("child", "journal", "plan")["items"]


@pytest.mark.asyncio
async def test_a_child_that_ended_during_the_answer_gets_no_records(rt, term, monkeypatch):
    allow(monkeypatch)
    record = await pending(rt, "child")
    real = rt.user_action

    async def user_action(name, operation, args):
        result = await real(name, operation, args)
        del rt.sessions["child"]  # killed while the answer was on its way
        return result
    monkeypatch.setattr(rt, "user_action", user_action)
    result = await rt.operation("pm", "prompt-answer", {"child": "child", "prompt_id": record["id"], "choice": "yes_auto"})
    assert result["result"] == "delivered" and answers("child") == []
    assert widgets.read("child", "journal", "plan")["items"] == [] and answers("pm")[0]["result"] == "delivered"


@pytest.mark.asyncio
async def test_a_relay_that_gives_up_still_gets_the_answer_audited(rt, term, monkeypatch):
    allow(monkeypatch)
    record = await pending(rt, "child")
    real, release = rt.user_action, asyncio.Event()

    async def user_action(name, operation, args):
        await release.wait()  # the thread still typing when _relay's timeout cancels the request
        return await real(name, operation, args)
    monkeypatch.setattr(rt, "user_action", user_action)
    request = asyncio.ensure_future(rt.operation("pm", "prompt-answer",
                                                 {"child": "child", "prompt_id": record["id"], "choice": "yes_auto"}))
    await asyncio.sleep(0)
    request.cancel()
    release.set()
    for _ in range(50):
        if answers("pm"):
            break
        await asyncio.sleep(0.01)
    assert request.cancelled() and term.keys == ["1"]
    assert [e["result"] for e in answers("child")] == [e["result"] for e in answers("pm")] == ["delivered"]
    assert widgets.read("child", "journal", "plan")["items"]
