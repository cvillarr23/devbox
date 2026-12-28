"""Progress signals from hook payloads (hook_signals) and their pane file (devbox_store)."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import hook_signals  # noqa: E402
from devbox.agents import agent_state  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "hooks"
ME = os.getpid()
SID = "98dbc0af-2413-431b-82e2-cc1781cc59fd"


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path))
    (tmp_path / "sessions/s1").mkdir(parents=True)  # as the gateway does at session start; hooks never make it
    return tmp_path


def event(name, **fields):
    return {"hook_event_name": name, "session_id": SID, **fields}


def bash(command, **response):
    return event("PostToolUse", tool_name="Bash", tool_input={"command": command}, tool_response=response)


def run(*payloads, start=None):
    """Signals after feeding PAYLOADS to update, one second apart."""
    signals = start or {}
    for i, payload in enumerate(payloads):
        signals = hook_signals.update(signals, payload, 1000.0 + i) or signals
    return signals


def test_subagents_are_tracked_from_start_to_stop():
    signals = run(event("SubagentStart", agent_id="a1", agent_type="Explore"),
                  event("SubagentStart", agent_id="a2", agent_type="Plan"),
                  event("SubagentStop", agent_id="a1", agent_type="Explore"))
    assert signals["subagents"] == {"active": [{"id": "a2", "type": "Plan", "started": 1001.0}], "done": 1, "seconds": 2.0}


def test_a_subagent_stop_without_a_start_counts_for_nothing():
    """Claude 2.1.358 fires one for its prompt suggestion, with an empty agent_type."""
    stop = event("SubagentStop", agent_id="ghost", agent_type="")
    assert "subagents" not in run(stop)
    signals = run(event("SubagentStart", agent_id="a1", agent_type="Explore"), stop)
    assert signals["subagents"] == {"active": [{"id": "a1", "type": "Explore", "started": 1000.0}], "done": 0, "seconds": 0}


def test_the_recorded_suggestion_stop_leaves_the_subagent_counts_alone():
    recorded = [json.loads(line) for line in (FIXTURES / "claude-2.1.358/extra-events.jsonl").read_text().splitlines() if line]
    stop = next(p for p in recorded if p["hook_event_name"] == "SubagentStop")
    assert stop["agent_type"] == "" and "subagents" not in run(stop)


def test_active_subagents_are_capped():
    signals = run(*(event("SubagentStart", agent_id="a%d" % i) for i in range(40)))
    assert len(signals["subagents"]["active"]) == hook_signals.MAX_SUBAGENTS
    assert signals["subagents"]["active"][-1]["id"] == "a39"


def test_compactions_are_counted():
    signals = run(event("PreCompact", trigger="auto"), event("PreCompact", trigger="manual"))
    assert signals["compact"] == {"at": 1001.0, "trigger": "manual", "count": 2}


def test_tool_failures_keep_the_first_error_line_but_not_interrupts():
    signals = run(event("PostToolUseFailure", tool_name="Bash", error="\nExit code 1\nlong trace", is_interrupt=False),
                  event("PostToolUseFailure", tool_name="Bash", error="Interrupted", is_interrupt=True))
    assert signals["failures"] == {"count": 1, "last": {"at": 1000.0, "tool": "Bash", "error": "Exit code 1"},
                                   "by": {"bash/exit_nonzero": 1}}


def test_a_commit_is_a_checkpoint_only_when_git_says_it_made_one():
    made = bash("git add -A && git commit -m 'Fix it'", stdout="[feat/x 1a2b3c4d] Fix the widget\n 1 file changed")
    nothing = bash("git commit -m 'again'", stdout="nothing to commit, working tree clean")
    signals = run(made, nothing, bash("git -C repo commit --amend", stdout="[main (root-commit) abcdef0] First"))
    assert [c["text"] for c in signals["checkpoints"]] == ["1a2b3c4d Fix the widget", "abcdef0 First"]
    assert {c["kind"] for c in signals["checkpoints"]} == {"commit"}


def test_a_new_pr_is_a_checkpoint_from_claude_or_codex_output():
    claude = bash("gh pr create --draft --fill", stdout="https://github.com/o/r/pull/12\n")
    codex = bash("gh pr create --fill", output="Creating pull request\nhttps://github.com/o/r/pull/13", exit_code=0)
    signals = run(claude, codex)
    assert signals["checkpoints"] == [{"at": 1000.0, "kind": "pr", "text": "https://github.com/o/r/pull/12"},
                                      {"at": 1001.0, "kind": "pr", "text": "https://github.com/o/r/pull/13"}]


def probe(monkeypatch, **by_tool):
    """Answer the hook's git/gh probes with BY_TOOL[argv[0]] (None: the tool fails)."""
    def fake(argv, **kwargs):
        out = by_tool.get(argv[0])
        return subprocess.CompletedProcess(argv, 0 if out is not None else 1, out or "", "")
    monkeypatch.setattr(hook_signals.subprocess, "run", fake)


def test_a_pr_whose_url_was_cut_by_tail_is_read_from_gh(monkeypatch):
    probe(monkeypatch, gh='{"url": "https://github.com/o/r/pull/12", "createdAt": "1970-01-01T00:16:40Z"}')
    cut = bash("gh pr create --fill 2>&1 | tail -2", stdout="\nRun `gh event listen` to follow it\n")
    assert run(cut)["checkpoints"] == [{"at": 1000.0, "kind": "pr", "text": "https://github.com/o/r/pull/12"}]


def test_an_old_pr_on_the_branch_is_not_a_new_checkpoint(monkeypatch):
    probe(monkeypatch, gh='{"url": "https://github.com/o/r/pull/12", "createdAt": "1970-01-01T00:00:00Z"}')
    assert "checkpoints" not in run(bash("gh pr create --fill | tail -2", stdout="already exists"))


def test_a_quiet_commit_is_read_from_git_log(monkeypatch):
    probe(monkeypatch, git="999 abc1234 Fix it\n")
    assert run(bash("git commit -q -m x", stdout=""))["checkpoints"] == [
        {"at": 1000.0, "kind": "commit", "text": "abc1234 Fix it"}]


def test_a_commit_that_made_nothing_or_left_an_old_head_is_not_a_checkpoint(monkeypatch):
    probe(monkeypatch, git="999 abc1234 Fix it\n")
    assert "checkpoints" not in run(bash("git commit -m x | tail -1", stdout="nothing to commit, working tree clean"))
    probe(monkeypatch, git="1 abc1234 Old\n")
    assert "checkpoints" not in run(bash("git commit -q -m x", stdout=""))


def test_a_repeat_read_of_the_same_commit_or_pr_is_not_a_second_checkpoint(monkeypatch):
    probe(monkeypatch, git="999 abc1234 Fix it\n",
          gh='{"url": "https://github.com/o/r/pull/12", "createdAt": "1970-01-01T00:16:40Z"}')
    commit, pr = bash("git commit -q -m x | tail -1", stdout=""), bash("gh pr create | tail -2", stdout="")
    assert len(run(commit, commit)["checkpoints"]) == 1
    assert len(run(pr, pr)["checkpoints"]) == 1


def test_failing_probes_never_raise(monkeypatch):
    def boom(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 3)
    monkeypatch.setattr(hook_signals.subprocess, "run", boom)
    assert "checkpoints" not in run(bash("git commit -q -m x", stdout=""), bash("gh pr create | tail -1", stdout=""))


def test_other_commands_and_lookalike_output_are_not_checkpoints():
    signals = {"session_id": SID}
    assert hook_signals.update(signals, bash("cat notes.txt", stdout="[main abc1234] not a commit"), 1.0) is None
    assert hook_signals.update(signals, bash("git log -1", stdout="https://github.com/o/r/pull/1"), 1.0) is None


def test_an_issue_write_and_an_artifact_publish_are_checkpoints():
    issue = bash("gh issue edit 12 --body-file spec.md", stdout="https://github.com/o/r/issues/12\n")
    published = event("PostToolUse", tool_name="Artifact", tool_input={"file_path": "spike.html"},
                      tool_response=[{"type": "text", "text": "Published https://claude.ai/artifact/8fqWP8Fg8Z"}])
    read = event("PostToolUse", tool_name="Artifact", tool_input={"action": "read", "url": "https://claude.ai/artifact/x"},
                 tool_response="https://claude.ai/artifact/x")
    upload = event("PostToolUse", tool_name="Artifact", tool_input={"asset": True, "url": "https://claude.ai/artifact/y"},
                   tool_response="https://claude.ai/artifact/y")
    signals = run(issue, published, read, upload)
    assert signals["checkpoints"] == [{"at": 1000.0, "kind": "issue", "text": "https://github.com/o/r/issues/12"},
                                      {"at": 1001.0, "kind": "artifact", "text": "published"}]
    assert hook_signals.update({"session_id": SID}, bash("gh issue view 12", stdout="https://github.com/o/r/issues/12"), 1.0) is None


def test_checkpoints_are_capped_newest_last():
    signals = run(*(bash("git commit -m x", stdout="[main %07x] c%d" % (i, i)) for i in range(20)))
    assert len(signals["checkpoints"]) == hook_signals.MAX_CHECKPOINTS
    assert signals["checkpoints"][-1]["text"].endswith("c19")


def test_todo_counts():
    todos = [{"content": "a", "status": "completed"}, {"content": "b", "status": "in_progress"}, {"content": "c", "status": "pending"}]
    signals = run(event("PostToolUse", tool_name="TodoWrite", tool_input={"todos": todos}))
    assert signals["todos"] == {"done": 1, "total": 3}


def codex_flow(name):
    return [json.loads(line) for line in (FIXTURES / "codex-0.180" / name).read_text().splitlines() if line]


def test_codex_plan_updates_are_counted_from_the_recorded_payloads():
    signals = run(*codex_flow("plan-compact.jsonl"))
    assert signals["todos"] == {"done": 1, "total": 3}


def test_codex_compaction_is_counted_from_the_recorded_payloads():
    signals = run(*codex_flow("plan-compact.jsonl"))
    assert signals["compact"]["trigger"] == "auto" and signals["compact"]["count"] == 1
    assert "subagents" not in signals


def test_codex_subagents_are_tracked_and_their_own_plan_is_not_the_sessions():
    start, plan, stop = codex_flow("subagent.jsonl")
    parent = run(start, start={"session_id": start["session_id"], "todos": {"done": 2, "total": 5}})
    assert [a["id"] for a in parent["subagents"]["active"]] == [start["agent_id"]]
    assert hook_signals.update(parent, plan, 2000.0) is None
    done = run(plan, stop, start=parent)
    assert done["subagents"]["active"] == [] and done["subagents"]["done"] == 1
    assert done["todos"] == {"done": 2, "total": 5}


def test_a_subagents_tool_events_do_not_restart_the_session_whatever_thread_id_they_carry():
    old = run(event("PreCompact", trigger="auto"), event("SubagentStart", agent_id="a1", agent_type="explorer"))
    from_inside = {**bash("cat x", stdout=""), "session_id": "the-subagents-thread", "agent_id": "a1", "agent_type": "explorer"}
    failure = {**event("PostToolUseFailure", tool_name="Bash", error="boom"), "session_id": "the-subagents-thread", "agent_id": "a1"}
    after = hook_signals.update(old, failure, 2000.0)
    assert after["session_id"] == SID and after["compact"]["count"] == 1 and after["failures"]["count"] == 1
    assert hook_signals.update(old, from_inside, 2000.0) is None


@pytest.mark.parametrize("tool_input", [None, "x", {}, {"plan": "x"}, {"plan": [None, 3]}])
def test_malformed_codex_plans_never_raise(tool_input):
    hook_signals.update({}, event("PostToolUse", tool_name="update_plan", tool_input=tool_input), 1.0)


def test_stop_keeps_a_summary_and_clears_a_stop_failure():
    failed = run(event("StopFailure", error="rate_limit", last_assistant_message=""))
    assert failed["stop_failure"] == {"at": 1000.0, "error": "rate_limit"}
    signals = run(event("Stop", last_assistant_message="\n\nOpened PR #12 for the fix.\n\nDetails..."), start=failed)
    assert signals["summary"] == {"at": 1000.0, "text": "Opened PR #12 for the fix."}
    assert "stop_failure" not in signals


def test_kept_text_is_redacted_and_capped():
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3"
    signals = run(bash("git commit -m x", stdout="[main abc1234] rotate %s for user@example.com" % token),
                  event("Stop", last_assistant_message="x" * 1000))
    text = signals["checkpoints"][0]["text"]
    assert token not in text and "user@" not in text and "<redacted>" in text
    assert len(signals["summary"]["text"].encode()) <= hook_signals.TEXT_MAX + len("…".encode())


def test_a_new_conversation_starts_from_nothing():
    old = run(event("PreCompact", trigger="auto"))
    fresh = hook_signals.update(old, {**event("SessionStart", source="clear"), "session_id": "new"}, 2000.0)
    assert fresh == {"session_id": "new"}
    from_a_subagent = hook_signals.update(old, {**event("SubagentStart", agent_id="a1"), "session_id": "new"}, 2000.0)
    assert from_a_subagent["session_id"] == "new" and "compact" not in from_a_subagent


def test_events_without_signals_change_nothing():
    old = run(event("PreCompact", trigger="auto"))
    assert hook_signals.update(old, event("UserPromptSubmit", prompt="secret plan"), 2000.0) == {**old, "turns": {
        "prompts": 1, "answers": 0, "idle_seconds": 0, "waiting_seconds": 0, "stopped_at": None, "asked_at": None}}
    assert hook_signals.update(old, event("PostToolUse", tool_name="Read", tool_input={"file_path": "/x"}), 2000.0) is None


@pytest.mark.parametrize("payload", [{}, {"hook_event_name": "PostToolUse", "tool_input": "x"},
                                     {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": 1}},
                                     {"hook_event_name": "SubagentStop", "agent_id": None},
                                     {"hook_event_name": "PostToolUseFailure", "error": ["x"]}])
def test_malformed_payloads_never_raise(payload):
    hook_signals.update({}, payload, 1.0)


def test_claude_version_comes_from_the_transcript():
    transcript = FIXTURES / "claude-2.1.358/transcript-question.jsonl"
    assert hook_signals.harness_version("claude", str(transcript)) == "2.1.358"


def test_codex_version_comes_from_the_rollouts_session_meta(tmp_path):
    rollout = tmp_path / "rollout.jsonl"
    rollout.write_text(json.dumps({"type": "session_meta", "payload": {"id": "t", "cli_version": "0.160.0"}}) + "\n")
    assert hook_signals.harness_version("codex", str(rollout)) == "0.160.0"


@pytest.mark.parametrize("content", [None, "", "not json\n", '{"version": "rm -rf /"}\n', '[1, 2]\n'])
def test_no_version_when_the_transcript_doesnt_say(tmp_path, content):
    path = tmp_path / "t.jsonl"
    if content is not None:
        path.write_text(content)
    assert hook_signals.harness_version("claude", str(path)) == ""
    assert hook_signals.harness_version("claude", None) == ""


# --- the pane file -----------------------------------------------------------

def signals_file(state, pane="0"):
    return state / ("sessions/s1/agents/%s.signals.json" % pane)


def test_store_writes_and_drops_the_signals_file(state):
    agent_state.record_hook_signal("s1", "0", "claude", event("PreCompact", trigger="auto"))
    assert json.loads(signals_file(state).read_text())["compact"]["count"] == 1
    agent_state.record_hook_signal("s1", "0", "claude", event("UserPromptSubmit"))
    assert json.loads(signals_file(state).read_text())["compact"]["count"] == 1
    agent_state.record_hook_signal("s1", "0", "claude", event("SessionEnd", reason="other"))
    assert not signals_file(state).exists()


def test_a_dead_agents_signals_go_with_its_pane_record(state, monkeypatch):
    agent_state.record_agent_event("s1", "0", "claude", event("SessionStart", source="startup"), ME)
    agent_state.record_hook_signal("s1", "0", "claude", event("PreCompact", trigger="auto"))
    monkeypatch.setattr(agent_state, "_pid_alive", lambda pid: False)
    assert agent_state.session_status("s1", [])["agents"] == []
    assert not signals_file(state).exists()


def test_pane_record_carries_the_version_read_once_per_conversation(state, monkeypatch):
    transcript = str(FIXTURES / "claude-2.1.358/transcript-question.jsonl")
    agent_state.record_agent_event("s1", "0", "claude", event("SessionStart", transcript_path=transcript), ME)
    monkeypatch.setattr(hook_signals, "harness_version", lambda *a: pytest.fail("read again"))
    agent_state.record_agent_event("s1", "0", "claude", event("UserPromptSubmit", transcript_path=transcript), ME)
    assert agent_state.session_status("s1", [])["agents"][0]["version"] == "2.1.358"


def test_the_helper_bundle_alone_records_signals(tmp_path):
    """A target runs the hook from the bundle, so everything it imports must be in BUNDLE_APP_FILES."""
    from devbox.install import bootstrap
    app = tmp_path / "bundle"
    for name in bootstrap.BUNDLE_APP_FILES:
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(bootstrap.ROOT / name, app / name)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "DEVBOX_STATE_DIR": str(tmp_path / "state"),
           "DEVBOX_CONFIG": str(tmp_path / "none.toml"), "ZELLIJ_SESSION_NAME": "s1", "ZELLIJ_PANE_ID": "3",
           "DEVBOX_STATUS_DEBUG": "1"}
    (tmp_path / "state/sessions/s1").mkdir(parents=True)
    payload = json.dumps(event("PreCompact", trigger="auto"))
    done = subprocess.run([sys.executable, "-I", str(app / "devbox-status"), "hook", "--agent", "claude"],
                          input=payload, env=env, capture_output=True, text=True, cwd=tmp_path)
    assert done.stderr == ""
    assert json.loads((tmp_path / "state/sessions/s1/agents/3.signals.json").read_text())["compact"]["count"] == 1


def timed(*steps):
    """Signals after feeding (time, payload) STEPS to update."""
    signals = {}
    for at, payload in steps:
        signals = hook_signals.update(signals, payload, float(at)) or signals
    return signals


def test_turns_count_prompts_answers_idle_and_waiting_time():
    turns = timed((0, event("UserPromptSubmit", prompt="go")),
                  (10, event("PermissionRequest", tool_name="Bash")),
                  (12, event("PermissionRequest", tool_name="Bash")),  # the same wait, asked again
                  (40, event("PostToolUse", tool_name="Bash", tool_input={"command": "ls"})),
                  (50, event("PostToolUse", tool_name="Read")),  # nothing was asked: no wait
                  (60, event("Stop")),
                  (61, event("Stop", stop_hook_active=True)),  # a stop hook held the same answer back
                  (360, event("UserPromptSubmit", prompt="more")),
                  (370, event("PermissionRequest", tool_name="Edit")),
                  (375, event("PostToolUseFailure", tool_name="Edit", error="denied")),
                  (380, event("Stop")))["turns"]
    assert turns == {"prompts": 2, "answers": 2, "idle_seconds": 299.0, "waiting_seconds": 35.0, "stopped_at": 380.0,
                     "asked_at": None}


def test_a_gap_counts_for_at_most_a_day_and_a_new_conversation_starts_from_nothing():
    turns = timed((0, event("Stop")), (3 * 86400, event("UserPromptSubmit")))["turns"]
    assert (turns["idle_seconds"], turns["answers"], turns["prompts"]) == (86400, 1, 1)
    asked = timed((0, event("PermissionRequest")), (2 * 86400, event("Stop")))["turns"]
    assert asked["waiting_seconds"] == 86400 and asked["asked_at"] is None
    fresh = hook_signals.update(timed((0, event("Stop"))), {**event("UserPromptSubmit"), "session_id": "other"}, 5.0)
    assert fresh["session_id"] == "other" and fresh["turns"]["idle_seconds"] == 0 and fresh["turns"]["answers"] == 0


def failure(tool, error):
    return event("PostToolUseFailure", tool_name=tool, error=error, is_interrupt=False)


@pytest.mark.parametrize("tool,error,key", [
    ("Bash", "Exit code 1\nFile does not exist: the command's own output is never read", "bash/exit_nonzero"),
    ("Bash", "Exit code 124", "bash/exit_nonzero"),
    ("Bash", "Exit code 143\nCommand timed out after 2m 0.0s", "bash/timeout"),
    ("PowerShell", "Command timed out after 2m 0.0s", "powershell/timeout"),
    ("Bash", "Permission to use Bash with command ls has been denied.", "bash/denied"),
    ("Read", "EACCES: permission denied, open '/srv/x'", "read/denied"),
    ("Write", "EPERM: operation not permitted", "write/denied"),
    ("WebFetch", "Request failed with status code 403", "webfetch/denied"),
    ("Bash", "The user doesn't want to proceed with this tool use.", "bash/denied"),
    ("Read", "File does not exist. Note: your current working directory is /srv.", "read/not_found"),
    ("Glob", "ENOENT: no such file or directory", "glob/not_found"),
    ("Edit", "<tool_use_error>String to replace not found in file.</tool_use_error>", "edit/not_found"),
    ("WebFetch", "Request failed with status code 404", "webfetch/not_found"),
    ("Monitor", "<tool_use_error>InputValidationError: Monitor failed", "monitor/invalid_input"),
    ("mcp__docs__get", "Input validation error: Invalid arguments for tool get", "mcp_other/invalid_input"),
    ("mcp__devbox__msg_send", "MCP error -32602: bad params", "mcp_devbox/invalid_input"),
    ("mcp__plugin_devbox_devbox__msg_send", "MCP error -32001: Request timed out", "mcp_devbox/timeout"),
    ("WebSearch", "timeout of 30000ms exceeded", "websearch/timeout"),
    ("Read", "something nobody has seen: permission denied", "read/other"),
    ("my_private_tool", "boom", "other/other"),
    ("Bash", None, "bash/other"),
])
def test_a_tool_failure_is_counted_by_tool_and_cause(tool, error, key):
    assert run(failure(tool, error))["failures"]["by"] == {key: 1}


def test_failures_add_up_per_tool_and_cause():
    signals = run(failure("Bash", "Exit code 1"), failure("Bash", "Exit code 2"), failure("Read", "boom"))
    assert signals["failures"]["count"] == 3
    assert signals["failures"]["by"] == {"bash/exit_nonzero": 2, "read/other": 1}


def refusal(tool):
    return event("PermissionDenied", tool_name=tool, tool_input={"command": "curl https://acme.example/secret"},
                 tool_use_id="toolu_refused", reason="[Data Exfiltration] to acme.example")


def test_refused_calls_are_counted_by_tool_and_not_as_failures():
    signals = run(refusal("Bash"), refusal("Bash"), refusal("mcp__docs__get"), refusal("my_private_tool"))
    assert signals["refusals"] == {"count": 4, "by": {"bash": 2, "mcp_other": 1, "other": 1}}
    assert "failures" not in signals


def test_nothing_of_a_refused_call_is_kept_but_its_tool():
    stored = json.dumps(run(refusal("Bash")))
    assert "acme" not in stored and "curl" not in stored and "Exfiltration" not in stored


def test_the_recorded_auto_mode_denial_is_one_refusal():
    recorded = (FIXTURES / "claude-2.1.358/permission-denied-auto.jsonl").read_text().splitlines()
    signals = run(*(json.loads(line) for line in recorded))
    assert signals["refusals"] == {"count": 1, "by": {"bash": 1}} and "failures" not in signals
