import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "app"))
from devbox.agents import agent_state  # noqa: E402

SID = "0ed0a90c-e81c-424d-ae00-3e89adf4fbeb"


def fake_proc(root, pid, argv, env, start=100):
    d = os.path.join(root, str(pid))
    os.makedirs(d)
    with open(os.path.join(d, "cmdline"), "wb") as f:
        f.write(b"\0".join(a.encode() for a in argv) + b"\0")
    with open(os.path.join(d, "environ"), "wb") as f:
        f.write(b"\0".join(("%s=%s" % kv).encode() for kv in env.items()) + b"\0")
    # comm with a space to make sure stat parsing splits after the last ")".
    fields = ["S", "1"] + ["0"] * 17 + [str(start)] + ["0"] * 5
    with open(os.path.join(d, "stat"), "w") as f:
        f.write("%d (claude x) %s\n" % (pid, " ".join(fields)))


def make_folders(state):
    """The session folders, as the gateway makes them at session start; hooks never do."""
    for name in ("devbox", "fantasy-pm"):
        os.makedirs(os.path.join(state, "sessions", name))


class AttachedPaneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proc = os.path.join(self.tmp.name, "proc")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.proc)
        os.environ["DEVBOX_PROC_ROOT"] = self.proc
        os.environ["DEVBOX_STATE_DIR"] = self.state
        make_folders(self.state)

    def tearDown(self):
        self.tmp.cleanup()
        del os.environ["DEVBOX_PROC_ROOT"]
        del os.environ["DEVBOX_STATE_DIR"]

    def attach(self, pid, ident, session, pane, start=100, argv0="/home/developer/.local/bin/claude"):
        fake_proc(self.proc, pid, [argv0, "attach", ident],
                  {"ZELLIJ_SESSION_NAME": session, "ZELLIJ_PANE_ID": pane}, start)

    def test_matches_attach_client_by_id_prefix(self):
        self.attach(10, "0ed0a90c", "devbox", "0")
        self.assertEqual(agent_state.attached_pane(SID), ("devbox", "0"))

    def test_newest_client_wins(self):
        self.attach(10, "0ed0a90c", "devbox", "0", start=100)
        self.attach(11, SID, "fantasy-1", "4", start=200)
        self.assertEqual(agent_state.attached_pane(SID), ("fantasy-1", "4"))

    def test_no_match(self):
        self.attach(10, "deadbeef", "devbox", "0")
        fake_proc(self.proc, 12, ["/usr/bin/vim", "attach", "0ed0a90c"],
                  {"ZELLIJ_SESSION_NAME": "x", "ZELLIJ_PANE_ID": "1"})
        self.attach(13, "0ed0", "short", "1")  # too short to trust as a prefix
        fake_proc(self.proc, 14, ["/home/developer/.local/bin/claude", "attach", "0ed0a90c"], {})
        self.assertIsNone(agent_state.attached_pane(SID))
        self.assertIsNone(agent_state.attached_pane(""))
        self.assertIsNone(agent_state.attached_pane(None))

    def test_unreadable_entries_skipped(self):
        os.makedirs(os.path.join(self.proc, "99"))  # vanished / no files
        os.makedirs(os.path.join(self.proc, "self"))
        self.attach(10, "0ed0a90c", "devbox", "2")
        self.assertEqual(agent_state.attached_pane(SID), ("devbox", "2"))

    def test_moving_panes_drops_old_entry(self):
        me = os.getpid()
        agent_state.record_agent_event("fantasy-pm", "0", "claude",
                                 {"hook_event_name": "UserPromptSubmit", "session_id": SID}, me)
        agent_state.record_agent_event("devbox", "0", "claude",
                                 {"hook_event_name": "PreToolUse", "session_id": SID}, me)
        self.assertEqual(agent_state.session_status("fantasy-pm")["agents"], [])
        self.assertEqual(agent_state.session_status("devbox")["agents"][0]["state"], "working")
        # A different agent session in another pane is left alone.
        agent_state.record_agent_event("fantasy-pm", "1", "codex",
                                 {"hook_event_name": "Stop", "session_id": "other"}, me)
        agent_state.record_agent_event("devbox", "0", "claude",
                                 {"hook_event_name": "Stop", "session_id": SID}, me)
        self.assertEqual(len(agent_state.session_status("fantasy-pm")["agents"]), 1)


class CliRoutingTest(unittest.TestCase):
    """Both CLIs report to the pane a background job is attached from."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proc = os.path.join(self.tmp.name, "proc")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.proc)
        make_folders(self.state)
        fake_proc(self.proc, 10, ["/home/developer/.local/bin/claude", "attach", "0ed0a90c"],
                  {"ZELLIJ_SESSION_NAME": "devbox", "ZELLIJ_PANE_ID": "0"})
        # The job itself was launched from fantasy-pm.
        self.env = {"PATH": os.environ["PATH"], "DEVBOX_STATE_DIR": self.state,
                    "DEVBOX_PROC_ROOT": self.proc, "HOME": self.tmp.name,  # not this machine's remote helper
                    "ZELLIJ_SESSION_NAME": "fantasy-pm", "ZELLIJ_PANE_ID": "0"}

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, name, *args, stdin="", env=None):
        return subprocess.run([sys.executable, os.path.join(HERE, "..", "..", "..", "app", name), *args],
                              input=stdin, env=env or self.env, capture_output=True, text=True)

    def agents_file(self, session, pane="0"):
        return os.path.join(self.state, "sessions", session, "agents", pane + ".json")

    def test_status_follows_attach_client(self):
        r = self.run_cli("devbox-status", "hook", "--agent", "claude",
                         stdin=json.dumps({"hook_event_name": "Stop", "session_id": SID}))
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertTrue(os.path.exists(self.agents_file("devbox")))
        self.assertFalse(os.path.exists(self.agents_file("fantasy-pm")))

    def test_status_falls_back_to_own_pane(self):
        self.run_cli("devbox-status", "hook", "--agent", "codex",
                     stdin=json.dumps({"hook_event_name": "Stop", "session_id": "unrelated-codex-id"}))
        self.assertTrue(os.path.exists(self.agents_file("fantasy-pm")))

    def notes_session(self, *args, env=None):
        """The session whose notes `devbox-notes` picks: `path` is answered without a gateway."""
        r = self.run_cli("cli.py", "devbox-notes", *args, "path", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return os.path.basename(os.path.dirname(r.stdout.strip()))

    def test_notes_follow_attach_client(self):
        self.assertEqual(self.notes_session(env=dict(self.env, CLAUDE_CODE_SESSION_ID=SID)), "devbox")

    def test_notes_session_flag_still_wins(self):
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=SID)
        self.assertEqual(self.notes_session("--session", "fantasy-1", env=env), "fantasy-1")

    def test_notes_without_attach_use_zellij_env(self):
        self.assertEqual(self.notes_session(), "fantasy-pm")


if __name__ == "__main__":
    unittest.main()
