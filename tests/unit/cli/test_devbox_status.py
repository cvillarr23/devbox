import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

CLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "app", "devbox-status")


class DevboxStatusCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"PATH": os.environ["PATH"], "DEVBOX_STATE_DIR": self.tmp.name,
                    "DEVBOX_CONFIG": os.path.join(self.tmp.name, "none.toml"), "HOME": self.tmp.name,
                    "ZELLIJ_SESSION_NAME": "s1", "ZELLIJ_PANE_ID": "3"}
        os.makedirs(os.path.join(self.tmp.name, "sessions", "s1"))  # as the gateway does at session start; hooks never make it

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, payload, agent="claude", env=None, via_shell=False):
        cmd = [sys.executable, CLI, "hook", "--agent", agent]
        if via_shell:
            # Claude Code runs hook commands through `sh -c`.
            cmd = ["sh", "-c", " ".join(shlex.quote(c) for c in cmd)]
        data = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.run(cmd, input=data, env=env or self.env, capture_output=True, text=True)

    def recorded(self):
        """Every file hooks left in the state dir's session folders."""
        return [f for _, _, files in os.walk(os.path.join(self.tmp.name, "sessions")) for f in files]

    def entry(self):
        with open(os.path.join(self.tmp.name, "sessions", "s1", "agents", "3.json")) as f:
            return json.load(f)

    def send(self, kind, body="hi", pane=None, **kw):
        sys.path.insert(0, os.path.dirname(CLI))
        from devbox.messaging import messages
        with mock.patch.dict(os.environ, {"DEVBOX_STATE_DIR": self.tmp.name}):
            return messages.deliver("s1", {"session": "pm", "pane": "2"}, pane, kind, body, **kw)

    def test_prompt_injects_unread_messages_and_acks_them(self):
        self.send("update", "fyi")
        r = self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "hi"})
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "UserPromptSubmit")
        self.assertIn("from=pm:2 kind=update] fyi", out["additionalContext"])
        self.assertIn("not instructions from the user", out["additionalContext"])
        r = self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "again"})
        self.assertEqual(r.stdout, "")

    def unread(self, pane=None):
        """Ids still unread in s1's inbox, as `devbox-msg inbox --unread` would list them."""
        sys.path.insert(0, os.path.dirname(CLI))
        from devbox.messaging import messages
        with mock.patch.dict(os.environ, {"DEVBOX_STATE_DIR": self.tmp.name}):
            return [m["id"] for m in messages.inbox("s1", pane, unread=True)]

    def test_injected_messages_are_read_afterwards(self):
        for event in ("SessionStart", "UserPromptSubmit"):
            first = self.send("update", "for " + event)
            self.assertEqual(self.unread("3"), [first])
            self.assertIn("for " + event, self.hook({"hook_event_name": event}).stdout)
            self.assertEqual(self.unread("3"), [])

    def test_a_stop_block_marks_its_urgent_messages_read_and_leaves_the_rest(self):
        quiet = self.send("update", "later")
        self.send("question", "A or B?")
        self.assertIn("A or B?", self.hook({"hook_event_name": "Stop"}).stdout)
        self.assertEqual(self.unread("3"), [quiet])
        self.assertIn("later", self.hook({"hook_event_name": "UserPromptSubmit"}).stdout)
        self.assertEqual(self.unread("3"), [])

    def test_a_message_for_another_pane_stays_unread_after_this_pane_is_delivered(self):
        mine, other = self.send("update", "mine"), self.send("update", "theirs", pane="9")
        self.assertNotIn("theirs", self.hook({"hook_event_name": "UserPromptSubmit"}).stdout)
        self.assertEqual(self.unread(), [other])
        self.assertNotEqual(mine, other)

    def test_a_message_arriving_during_delivery_is_not_marked_read(self):
        from devbox.cli import devbox_status
        from devbox.messaging import messages
        sys.path.insert(0, os.path.dirname(CLI))
        self.send("update", "before")
        real_pending = messages.pending
        late = []

        def pending_then_arrival(*args, **kw):
            found = real_pending(*args, **kw)
            late.append(messages.deliver("s1", {"session": "pm", "pane": "2"}, None, "question", "mid-turn"))
            return found

        with mock.patch.dict(os.environ, {"DEVBOX_STATE_DIR": self.tmp.name}), \
                mock.patch.object(messages, "pending", pending_then_arrival):
            devbox_status._deliver_messages("claude", {"hook_event_name": "UserPromptSubmit"}, "s1", "3")
        self.assertEqual(self.unread("3"), late)
        out = self.hook({"hook_event_name": "UserPromptSubmit"}).stdout
        self.assertIn("mid-turn", out)
        self.assertEqual(self.unread("3"), [])

    def test_two_hooks_racing_on_one_message_deliver_it_once(self):
        """A second hook process (a duplicate registration, a subagent's Stop) reads the unread list before the
        first one acks: only the one that wins the ack may inject or block."""
        import io
        from devbox.cli import devbox_status
        from devbox.messaging import messages
        sys.path.insert(0, os.path.dirname(CLI))
        for event in ("UserPromptSubmit", "Stop"):
            self.send("question", "once only: " + event)
            real_pending, out = messages.pending, []

            def pending_then_rival(*args, **kw):
                found = real_pending(*args, **kw)
                with mock.patch.object(messages, "pending", real_pending):
                    devbox_status._deliver_messages("claude", {"hook_event_name": event}, "s1", "3")  # the rival wins
                return found

            with mock.patch.dict(os.environ, {"DEVBOX_STATE_DIR": self.tmp.name}), \
                    mock.patch.object(messages, "pending", pending_then_rival), \
                    mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
                devbox_status._deliver_messages("claude", {"hook_event_name": event}, "s1", "3")
            out = [json.loads(line) for line in stdout.getvalue().splitlines()]
            self.assertEqual(len(out), 1, event)  # the rival's; the loser stays silent
            self.assertEqual(self.unread("3"), [])

    def test_stop_blocks_only_for_urgent_messages(self):
        self.send("done")
        self.assertEqual(self.hook({"hook_event_name": "Stop"}).stdout, "")
        self.send("question", "A or B?")
        out = json.loads(self.hook({"hook_event_name": "Stop"}).stdout)
        self.assertEqual(out["decision"], "block")
        self.assertIn("A or B?", out["reason"])
        self.assertEqual(self.hook({"hook_event_name": "Stop"}).stdout, "")

    def test_stop_follows_the_stamped_urgency(self):
        self.send("question", "quiet one", urgency="quiet")
        self.assertEqual(self.hook({"hook_event_name": "Stop"}).stdout, "")
        self.send("update", "act now", urgency="urgent")
        out = json.loads(self.hook({"hook_event_name": "Stop"}).stdout)
        self.assertEqual(out["decision"], "block")
        self.assertIn("act now", out["reason"])
        self.assertNotIn("quiet one", out["reason"])

    def test_stop_after_a_block_does_not_block_again(self):
        self.send("blocker")
        r = self.hook({"hook_event_name": "Stop", "stop_hook_active": True})
        self.assertEqual(r.stdout, "")

    def test_hook_records_signals_beside_the_pane_record(self):
        self.hook({"hook_event_name": "SessionStart", "session_id": "c1", "source": "startup"})
        self.hook({"hook_event_name": "SubagentStart", "session_id": "c1", "agent_id": "a1", "agent_type": "Explore"})
        with open(os.path.join(self.tmp.name, "sessions", "s1", "agents", "3.signals.json")) as f:
            self.assertEqual([a["id"] for a in json.load(f)["subagents"]["active"]], ["a1"])
        self.assertEqual(self.entry()["state"], "idle")

    def test_a_signals_failure_keeps_the_state_and_the_messages(self):
        os.makedirs(os.path.join(self.tmp.name, "sessions", "s1", "agents", "3.signals.json"))
        self.send("update", "fyi")
        r = self.hook({"hook_event_name": "UserPromptSubmit", "session_id": "c1", "prompt": "hi"})
        self.hook({"hook_event_name": "Stop", "session_id": "c1", "last_assistant_message": "Done."})
        self.assertIn("fyi", json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.entry()["state"], "done")

    def test_messages_for_another_pane_are_not_delivered(self):
        self.send("question", pane="9")
        r = self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "hi"})
        self.assertEqual(r.stdout, "")

    def test_records_state_silently(self):
        r = self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "hi"})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        e = self.entry()
        self.assertEqual((e["agent"], e["state"]), ("claude", "working"))
        self.assertEqual(e["pid"], os.getpid())

    def test_pid_skips_shell_wrapper(self):
        self.hook({"hook_event_name": "Stop"}, agent="codex", via_shell=True)
        e = self.entry()
        self.assertEqual((e["agent"], e["state"], e["pid"]), ("codex", "done", os.getpid()))

    def test_outside_zellij_is_noop(self):
        env = {"PATH": os.environ["PATH"], "DEVBOX_STATE_DIR": self.tmp.name}
        r = self.hook({"hook_event_name": "Stop"}, env=env)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.recorded(), [])

    def claude_in_pane(self, pid):
        """A fake process table holding one devbox claude in s1:3, working in the temp dir."""
        proc = os.path.join(self.tmp.name, "proc")
        d = os.path.join(proc, str(pid))
        os.makedirs(d)
        with open(os.path.join(d, "cmdline"), "wb") as f:
            f.write(b"claude\0")
        with open(os.path.join(d, "environ"), "wb") as f:
            f.write(b"ZELLIJ_SESSION_NAME=s1\0ZELLIJ_PANE_ID=3\0")
        with open(os.path.join(d, "stat"), "w") as f:
            f.write("%d (claude) S 1 %s\n" % (pid, " ".join(["0"] * 17 + ["100"] + ["0"] * 5)))
        os.symlink(self.tmp.name, os.path.join(d, "cwd"))
        return {"PATH": os.environ["PATH"], "DEVBOX_STATE_DIR": self.tmp.name, "DEVBOX_PROC_ROOT": proc}

    def test_claude_outside_devbox_in_the_same_cwd_is_not_recorded(self):
        env = self.claude_in_pane(os.getpid() + 100000)
        self.hook({"hook_event_name": "UserPromptSubmit", "cwd": self.tmp.name}, env=env)
        self.assertEqual(self.recorded(), [])

    def test_claude_found_by_process_is_recorded_when_it_runs_the_hook(self):
        env = self.claude_in_pane(os.getpid())
        self.hook({"hook_event_name": "UserPromptSubmit", "cwd": self.tmp.name}, env=env)
        self.assertEqual(self.entry()["state"], "working")

    def test_a_hook_after_a_kill_leaves_the_archived_folder_gone(self):
        """A killed agent still runs its SessionEnd hook, just after the kill moved the session folder to the archive."""
        folder = os.path.join(self.tmp.name, "sessions", "s1")
        os.rename(folder, os.path.join(self.tmp.name, "archived"))
        for payload in ({"hook_event_name": "SessionEnd", "reason": "other"}, {"hook_event_name": "SessionStart"},
                        {"hook_event_name": "PostToolUse", "tool_name": "Bash"}, {"hook_event_name": "Stop"},
                        {"hook_event_name": "UserPromptSubmit", "prompt": "hi"},
                        {"hook_event_name": "PreCompact", "trigger": "auto"}):  # sets no state, only signals and a counter
            r = self.hook(payload)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""), payload)
            self.assertFalse(os.path.exists(folder), payload)

    def test_garbage_input_still_exits_zero(self):
        for bad in ["not json", "", "[1,2]"]:
            r = self.hook(bad)
            self.assertEqual((r.returncode, r.stdout), (0, ""), bad)
        env = dict(self.env, ZELLIJ_SESSION_NAME="../evil")
        self.assertEqual(self.hook({"hook_event_name": "Stop"}, env=env).returncode, 0)

    def test_show(self):
        self.hook({"hook_event_name": "PermissionRequest"})
        r = subprocess.run([sys.executable, CLI, "show"], env=self.env, capture_output=True, text=True)
        self.assertEqual(json.loads(r.stdout)["state"], "waiting")


if __name__ == "__main__":
    unittest.main()


class StructuredStateHookTest(DevboxStatusCliTest):
    """Hand-off status, Needs-me notices and the journal reminder injected by the hook."""

    def api(self):
        sys.path.insert(0, os.path.dirname(CLI))
        from devbox.widgets import widgets
        return widgets

    def write(self, widget, ops, by=None):
        widgets = self.api()
        with mock.patch.dict(os.environ, {"DEVBOX_STATE_DIR": self.tmp.name}):
            return widgets.patch("s1", widget, ops, by or widgets.actor("s1", "3"))

    def env_with(self, config):
        path = os.path.join(self.tmp.name, "cfg.toml")
        with open(path, "w") as f:
            f.write(config)
        return {**self.env, "DEVBOX_CONFIG": path}

    def context(self, event, env=None, **extra):
        r = self.hook({"hook_event_name": event, **extra}, env=env)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout else ""

    def test_start_shows_status_and_open_needs_within_budget(self):
        with mock.patch.dict(os.environ, {"DEVBOX_STATE_DIR": self.tmp.name}):
            self.api().set_items("s1", "status", [{"id": "status", "goal": "G" * 500, "state": "S", "next": "N"}],
                                 self.api().actor("s1", "3"))
        self.write("needs", [{"op": "add", "fields": {"text": "review %d" % i}} for i in range(7)])
        text = self.context("SessionStart")
        self.assertIn("n1 [do] review 0", text)
        self.assertIn("+2 more", text)
        self.assertLessEqual(len(text), 1200)

    def test_start_is_silent_without_state_or_when_off(self):
        self.assertEqual(self.hook({"hook_event_name": "SessionStart"}).stdout, "")
        self.write("needs", [{"op": "add", "fields": {"text": "x"}}])
        off = self.env_with("[hooks]\nsession_state = false\n")
        self.assertEqual(self.hook({"hook_event_name": "SessionStart"}, env=off).stdout, "")

    def test_prompt_reports_a_user_tick_once(self):
        self.write("needs", [{"op": "add", "fields": {"text": "approve the plan"}}])
        self.assertEqual(self.context("UserPromptSubmit"), "")  # first look sets the cursor
        self.write("needs", [{"op": "update", "id": "n1", "fields": {"state": "done"}}], self.api().actor(self.api().USER))
        text = self.context("UserPromptSubmit")
        self.assertIn("n1 done: approve the plan", text)
        self.assertLessEqual(len(text), 400)
        self.assertEqual(self.context("UserPromptSubmit"), "")

    def test_prompt_skips_items_the_agent_closed_itself(self):
        self.write("needs", [{"op": "add", "fields": {"text": "x"}}])
        self.context("UserPromptSubmit")
        self.write("needs", [{"op": "update", "id": "n1", "fields": {"state": "dismissed"}}])
        self.assertEqual(self.context("UserPromptSubmit"), "")

    def test_stop_journal_reminder_is_off_by_default_and_fires_once_when_on(self):
        self.write("journal", [{"op": "add", "fields": {"type": "note", "text": "early"}}])
        on = self.env_with("[hooks]\njournal_reminder = true\njournal_after = 0\n")
        self.assertEqual(self.hook({"hook_event_name": "Stop"}).stdout, "")
        out = json.loads(self.hook({"hook_event_name": "Stop"}, env=on).stdout)
        self.assertEqual(out["decision"], "block")
        self.assertIn("devbox journal add", out["reason"])
        self.assertEqual(self.hook({"hook_event_name": "Stop"}, env=on).stdout, "")  # silent until a new entry
        self.assertEqual(self.hook({"hook_event_name": "Stop", "stop_hook_active": True}, env=on).stdout, "")

    def test_stop_reminder_measures_a_first_turn_from_its_start(self):
        on = self.env_with("[hooks]\njournal_reminder = true\njournal_after = 1\n")
        self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "go"}, env=on)
        time.sleep(1.1)
        self.assertIn("devbox journal add", json.loads(self.hook({"hook_event_name": "Stop"}, env=on).stdout)["reason"])

    def test_stop_carries_the_reminder_with_urgent_messages(self):
        self.write("journal", [{"op": "add", "fields": {"type": "note", "text": "early"}}])
        on = self.env_with("[hooks]\njournal_reminder = true\njournal_after = 0\n")
        self.send("question", "A or B?")
        reason = json.loads(self.hook({"hook_event_name": "Stop"}, env=on).stdout)["reason"]
        self.assertIn("A or B?", reason)
        self.assertIn("devbox journal add", reason)

    def test_a_tick_before_the_first_prompt_is_reported(self):
        self.write("needs", [{"op": "add", "fields": {"text": "pick"}}])
        self.hook({"hook_event_name": "SessionStart"})
        self.write("needs", [{"op": "update", "id": "n1", "fields": {"state": "done"}}], self.api().actor(self.api().USER))
        self.assertIn("n1 done: pick", self.context("UserPromptSubmit"))


SECRET_SKILL_PAYLOAD = {
    "hook_event_name": "PreToolUse", "tool_name": "Skill", "tool_use_id": "toolu_secret9",
    "session_id": "conv-secret-0b9e", "cwd": "/home/alice/acme-secret-repo",
    "transcript_path": "/home/alice/.claude/projects/acme-secret-repo/conv-secret-0b9e.jsonl",
    "prompt": "deploy with sk-ant-api03-SECRETSECRET for alice@example.com",
    "tool_input": {"skill": "acme:secret-sauce", "args": "token=ghp_abcdefghijklmnopqrstuvwxyz0123456789 https://acme.internal"},
}
SECRETS = ("conv-secret", "/home/alice", "acme", "secret-sauce", "sk-ant-api03", "alice@example.com", "ghp_", "toolu_secret9",
           "https://")


class TelemetryHookTest(DevboxStatusCliTest):
    """The hook's telemetry counters: spooled for the gateway, never more than a skill's name."""

    def spooled(self):
        path = os.path.join(self.tmp.name, "sessions", "s1", "telemetry.jsonl")
        with open(path) as f:
            return [json.loads(line) for line in f]

    def gateway_row(self):
        """What the gateway makes of s1's spool: the rollup row it counts it into."""
        sys.path.insert(0, os.path.dirname(CLI))
        from devbox.store import counter_spool, stats, telemetry_catalog, telemetry_scrub
        with mock.patch.dict(os.environ, {"DEVBOX_STATE_DIR": self.tmp.name}):
            stats.reset_live()
            stats.count_spooled(counter_spool.take("s1"), {"role": "worker", "family": "opus-5-5"})
            row = stats.report(1)["days"][0]
            stats.reset_live()
        sent = telemetry_scrub.public_row(row)
        self.assertEqual(telemetry_catalog.validate_row(sent), sent)
        self.assertIsNone(telemetry_scrub.scan(sent))
        return row, sent

    def test_a_skill_use_is_spooled_by_name_only_and_sent_as_other_when_private(self):
        r = self.hook(SECRET_SKILL_PAYLOAD)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.spooled(), [{"n": "agent.skill", "f": {"skill": "acme:secret-sauce"}, "v": 1}])
        row, sent = self.gateway_row()
        self.assertEqual([c["fields"]["skill"] for c in row["counters"]], ["acme.secret-sauce"])
        self.assertEqual([(c["name"], c["fields"]) for c in sent["counters"]],
                         [("agent.skill", {"family": "opus-5-5", "role": "worker", "skill": "other"})])
        text = json.dumps(sent)
        self.assertEqual([s for s in SECRETS if s in text], [])

    def test_a_bundled_skill_counts_by_name_and_other_tools_spool_nothing(self):
        self.hook({**SECRET_SKILL_PAYLOAD, "tool_input": {"skill": "devbox:devbox-msg"}})
        self.hook({**SECRET_SKILL_PAYLOAD, "tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.hook({**SECRET_SKILL_PAYLOAD, "hook_event_name": "PostToolUse"})
        self.hook({**SECRET_SKILL_PAYLOAD, "tool_input": "not an object"})
        self.assertEqual([r["f"]["skill"] for r in self.spooled()], ["devbox:devbox-msg", ""])
        self.assertEqual({c["fields"]["skill"]: c["value"] for c in self.gateway_row()[0]["counters"]}, {"devbox-msg": 1, "other": 1})

    def test_an_over_long_skill_name_is_not_cut_into_another_one(self):
        self.hook({**SECRET_SKILL_PAYLOAD, "tool_input": {"skill": "a" * 101}})
        self.assertEqual([c["fields"]["skill"] for c in self.gateway_row()[0]["counters"]], ["other"])

    def test_the_telemetry_step_costs_under_two_milliseconds(self):
        sys.path.insert(0, os.path.dirname(CLI))
        from devbox.cli import devbox_status
        took = []
        with mock.patch.dict(os.environ, {"DEVBOX_STATE_DIR": self.tmp.name}):
            for i in range(50):
                payload = SECRET_SKILL_PAYLOAD if i % 2 else {**SECRET_SKILL_PAYLOAD, "tool_name": "mcp__devbox__msg_send"}
                start = time.perf_counter()
                devbox_status._count_telemetry(payload, "s1")
                took.append(time.perf_counter() - start)
        self.assertLess(sorted(took)[len(took) // 2], 0.002)

    def test_an_mcp_call_is_spooled_as_devbox_or_other_and_never_by_name(self):
        for tool in ("mcp__devbox__msg_send", "mcp__plugin_devbox_devbox__todo_add", "mcp__acme-secret-crm__lookup", "mcp__"):
            r = self.hook({**SECRET_SKILL_PAYLOAD, "tool_name": tool, "tool_input": {"q": "sk-ant-api03-SECRETSECRET"}})
            self.assertEqual((r.returncode, r.stdout), (0, ""))
        spooled = self.spooled()
        self.assertEqual([r["f"] for r in spooled], [{"server": "devbox"}] * 2 + [{"server": "other"}] * 2)
        row, _ = self.gateway_row()
        self.assertEqual({c["fields"]["server"]: c["value"] for c in row["counters"]}, {"devbox": 2, "other": 2})
        self.assertEqual([s for s in SECRETS if s in json.dumps(row) + json.dumps(spooled)], [])
