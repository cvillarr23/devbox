"""The devbox-status bridge behind the managed Pi extension: lifecycle events and boundary delivery."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
CLI = os.path.join(ROOT, "app", "devbox-status")
sys.path.insert(0, os.path.join(ROOT, "app"))


class PiBridgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {
            "PATH": os.environ["PATH"],
            "DEVBOX_STATE_DIR": self.tmp.name,
            "DEVBOX_CONFIG": os.path.join(self.tmp.name, "none.toml"),
            "HOME": os.path.join(self.tmp.name, "home"),
            "PI_CODING_AGENT_DIR": os.path.join(self.tmp.name, "pi-agent"),
            "ZELLIJ_SESSION_NAME": "s1",
            "ZELLIJ_PANE_ID": "3",
        }
        os.makedirs(os.path.join(self.tmp.name, "sessions", "s1"))

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, args, payload, env=None):
        return subprocess.run([sys.executable, CLI, *args], input=json.dumps(payload), env=env or self.env,
                              capture_output=True, text=True)

    def event(self, payload, env=None):
        return self.run_cli(["pi-event"], payload, env)

    def boundary(self, kind, payload=None, env=None):
        result = self.run_cli(["pi-boundary", "--boundary", kind], payload or {}, env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def entry(self):
        with open(os.path.join(self.tmp.name, "sessions", "s1", "agents", "3.json")) as f:
            return json.load(f)

    def resume(self):
        with open(os.path.join(self.tmp.name, "sessions", "s1", "resume.json")) as f:
            return json.load(f)

    def send(self, kind, body="hi", pane=None, **kw):
        from devbox.messaging import messages
        with mock.patch.dict(os.environ, {"DEVBOX_STATE_DIR": self.tmp.name}):
            return messages.deliver("s1", {"session": "pm", "pane": "2"}, pane, kind, body, **kw)

    def unread(self, pane=None):
        from devbox.messaging import messages
        with mock.patch.dict(os.environ, {"DEVBOX_STATE_DIR": self.tmp.name}):
            return [m["id"] for m in messages.inbox("s1", pane, unread=True)]

    def start(self, **extra):
        payload = {"v": 1, "kind": "session_start", "session_id": "abc-123", "cwd": "/repo",
                   "transcript_path": "/tmp/pi.jsonl", "model": "openrouter/model-a", **extra}
        return self.event(payload)

    def test_lifecycle_events_update_state_resume_and_signals(self):
        r = self.start()
        self.assertEqual((r.returncode, json.loads(r.stdout)), (0, {"ok": True}))
        self.assertEqual(self.entry()["state"], "idle")
        self.assertEqual(self.entry()["source"], "extension")
        self.assertEqual(self.entry()["session_id"], "abc-123")
        self.assertEqual(self.resume()["agent"], "pi")
        self.assertEqual(self.resume()["session_id"], "abc-123")
        self.assertEqual(self.resume()["model"], "openrouter/model-a")

        self.assertEqual(self.event({"v": 1, "kind": "turn_start", "session_id": "abc-123"}).returncode, 0)
        self.assertEqual(self.entry()["state"], "working")
        self.assertEqual(self.event({"v": 1, "kind": "tool_end", "session_id": "abc-123", "tool": "bash",
                                     "failed": True, "error": "exit 1"}).returncode, 0)
        with open(os.path.join(self.tmp.name, "sessions", "s1", "agents", "3.signals.json")) as f:
            signals = json.load(f)
        self.assertEqual(signals["session_id"], "abc-123")
        self.assertEqual(signals["failures"]["count"], 1)
        self.assertEqual(self.event({"v": 1, "kind": "turn_end", "session_id": "abc-123",
                                     "outcome": "completed", "summary": "done"}).returncode, 0)
        self.assertEqual(self.entry()["state"], "done")
        self.assertEqual(self.event({"v": 1, "kind": "session_end", "session_id": "abc-123"}).returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "sessions", "s1", "agents", "3.json")))

    def test_invalid_and_out_of_session_events(self):
        r = self.run_cli(["pi-event"], {"v": 2, "kind": "turn_start"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("invalid pi event", r.stderr)
        self.assertEqual(self.event({"v": 1, "kind": "unknown"}).returncode, 2)
        self.assertEqual(self.event({"v": 1, "kind": "turn_start", "session_id": "../bad"}).returncode, 2)
        env = {k: v for k, v in self.env.items() if not k.startswith("ZELLIJ_")}
        r = self.event({"v": 1, "kind": "turn_start"}, env)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "sessions", "s1", "agents", "3.json")))

    def test_start_and_prompt_inject_and_ack_messages(self):
        for kind in ("start", "prompt"):
            first = self.send("update", "hello at " + kind)
            answer = self.boundary(kind, {"session_id": "abc-123", "cwd": "/repo"})
            self.assertIn("hello at " + kind, answer["text"])
            self.assertEqual(answer["delivered"], [first])
            self.assertFalse(answer["hold"])
            self.assertEqual(self.unread("3"), [])
            self.assertEqual(self.boundary(kind)["delivered"], [])

    def test_settle_holds_only_for_urgent_messages_and_leaves_quiet_ones(self):
        quiet = self.send("update", "later")
        answer = self.boundary("settle")
        self.assertEqual((answer["text"], answer["hold"], answer["delivered"]), ("", False, []))
        self.assertEqual(self.unread("3"), [quiet])

        urgent = self.send("question", "A or B?")
        later = self.send("update", "also later")
        answer = self.boundary("settle")
        self.assertTrue(answer["hold"])
        self.assertIn("A or B?", answer["text"])
        self.assertIn("Unread urgent devbox messages", answer["text"])
        self.assertEqual(answer["delivered"], [urgent])
        self.assertEqual(self.unread("3"), [quiet, later])
        self.assertEqual(self.boundary("settle")["hold"], False)

    def test_settle_delivers_a_journal_reminder_without_holding_for_quiet_messages(self):
        from devbox.cli import devbox_status
        from devbox.messaging import hook_context, messages
        self.send("update", "later")
        with mock.patch.object(hook_context, "journal_reminder", return_value="write your journal"), \
                mock.patch.dict(os.environ, self.env), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps({}))), \
                mock.patch.object(sys, "stdout", io.StringIO()) as out, \
                mock.patch.object(messages, "pending", messages.pending):
            devbox_status.cmd_pi_boundary("settle")
        answer = json.loads(out.getvalue())
        self.assertIn("write your journal", answer["text"])
        self.assertTrue(answer["hold"])
        self.assertEqual(answer["delivered"], [])

    def test_a_racing_boundary_delivers_once(self):
        from devbox.cli import devbox_status
        from devbox.messaging import messages
        first = self.send("question", "only once")
        real_pending = messages.pending

        def pending_then_rival(*args, **kw):
            found = real_pending(*args, **kw)
            with mock.patch.object(messages, "pending", real_pending), \
                    mock.patch.object(sys, "stdin", io.StringIO(json.dumps({}))), \
                    mock.patch.object(sys, "stdout", io.StringIO()) as rival_out, \
                    mock.patch.dict(os.environ, self.env):
                devbox_status.cmd_pi_boundary("prompt")
            return found

        with mock.patch.dict(os.environ, self.env), \
                mock.patch.object(messages, "pending", pending_then_rival), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps({}))), \
                mock.patch.object(sys, "stdout", io.StringIO()) as outer_out:
            devbox_status.cmd_pi_boundary("prompt")
        outer = json.loads(outer_out.getvalue())
        self.assertEqual(outer["delivered"], [])
        self.assertNotIn("only once", outer["text"])
        self.assertEqual(self.unread("3"), [])

    def test_bad_and_missing_requests_are_safe(self):
        from devbox.cli import devbox_status
        r = subprocess.run([sys.executable, CLI, "pi-boundary", "--boundary", "start"], input="not json",
                           env=self.env, capture_output=True, text=True)
        self.assertEqual((r.returncode, json.loads(r.stdout)), (0, {"text": "", "hold": False, "delivered": []}))
        env = {k: v for k, v in self.env.items() if not k.startswith("ZELLIJ_")}
        r = self.boundary("prompt", env=env)
        self.assertEqual(r, {"text": "", "hold": False, "delivered": []})
        first = self.send("question", "keep unread")
        with mock.patch.dict(os.environ, self.env), \
                mock.patch.object(devbox_status.messages, "ack", side_effect=OSError("disk")), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps({}))), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            with self.assertRaises(OSError):
                devbox_status.cmd_pi_boundary("prompt")
        self.assertEqual(self.unread("3"), [first])

    def test_other_panes_messages_stay_unread(self):
        other = self.send("question", "theirs", pane="9")
        answer = self.boundary("prompt")
        self.assertEqual((answer["text"], answer["delivered"], answer["hold"]), ("", [], False))
        self.assertEqual(self.unread(), [other])


if __name__ == "__main__":
    unittest.main()
