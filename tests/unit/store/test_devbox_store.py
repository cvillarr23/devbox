import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "app"))
from devbox.store import devbox_store as store  # noqa: E402


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DEVBOX_STATE_DIR"] = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()
        del os.environ["DEVBOX_STATE_DIR"]

    def test_valid_name(self):
        self.assertTrue(store.valid_name("fantasy-1"))
        self.assertTrue(store.valid_name("dev_workspace"))
        for bad in ["", "..", "a/b", "a b", "x" * 200]:
            self.assertFalse(store.valid_name(bad), bad)

    def test_session_dir_rejects_bad_name(self):
        with self.assertRaises(ValueError):
            store.session_dir("../etc")

    def test_meta_defaults(self):
        self.assertEqual(store.read_meta("s1"), {"title": "", "description": "", "cwd": "", "color": "", "parent": "", "kind": "", "messages": {}, "uid": "", "parent_uid": "",
                                                  "merge_policy": "off", "work_item": {}, "handoff": "on", "prs": [], "layout": {},
                                                  "auto_nudge": False, "auto_approve_plans": False})

    def test_auto_settings_must_be_booleans(self):
        store.update_meta("s1", {"auto_nudge": True, "auto_approve_plans": True})
        self.assertIs(store.read_meta("s1")["auto_approve_plans"], True)
        with self.assertRaises(store.InvalidMeta):
            store.update_meta("s1", {"auto_nudge": "yes"})

    def test_prs_are_a_list_of_distinct_refs(self):
        store.update_meta("s1", {"prs": ["acme/web#12", "acme/api#7"]})
        self.assertEqual(store.read_meta("s1")["prs"], ["acme/web#12", "acme/api#7"])
        for bad in ("acme/web#12", ["web#12"], ["acme/web#1", "acme/web#1"], ["acme/web#1"] * 21, [3]):
            with self.assertRaises(store.InvalidMeta):
                store.update_meta("s1", {"prs": bad})

    def test_update_meta_merges_and_persists(self):
        store.update_meta("s1", {"title": "Fantasy PM"})
        m = store.update_meta("s1", {"color": "#3b82f6"})
        self.assertEqual(m["title"], "Fantasy PM")
        self.assertEqual(store.read_meta("s1")["color"], "#3b82f6")

    def test_messages_setting_validation_and_reset(self):
        store.update_meta("s1", {"messages": {"nudge": ["done"], "quiet": ["question"]}})
        self.assertEqual(store.read_meta("s1")["messages"], {"nudge": ["done"], "quiet": ["question"]})
        for bad in ({"nudge": ["chat"]}, {"nudge": "done"}, {"loud": []}, "done"):
            with self.assertRaises(store.InvalidMeta):
                store.update_meta("s1", {"messages": bad})
        store.update_meta("s1", {"messages": {}})
        self.assertEqual(store.read_meta("s1")["messages"], {})

    def test_layout_round_trips_and_is_validated(self):
        layout = {"order": ["needs", "notes"], "hidden": ["usage"], "closed": {"notes": True}}
        store.update_meta("s1", {"layout": layout})
        self.assertEqual(store.read_meta("s1")["layout"], layout)
        bad = ["x", {"order": "needs"}, {"order": ["a", "a"]}, {"hidden": ["Bad Id"]}, {"closed": {"notes": "yes"}}, {"sort": []}]
        for value in bad:
            with self.assertRaises(store.InvalidMeta, msg=value):
                store.update_meta("s1", {"layout": value})
        store.update_meta("s1", {"layout": {}})
        self.assertEqual(store.read_meta("s1")["layout"], {})

    def test_update_meta_validation(self):
        bad = [
            {"color": "red"},
            {"color": "#12345"},
            {"cwd": "relative/path"},
            {"cwd": "/definitely/not/a/dir"},
            {"title": "x" * 81},
            {"description": "x" * 501},
            {"nope": "x"},
            {"parent": "a b"},
            {"parent": "p:x"},
            {"title": 5},
        ]
        for patch in bad:
            with self.assertRaises(store.InvalidMeta, msg=patch):
                store.update_meta("s1", patch)
        store.update_meta("s1", {"cwd": self.tmp.name, "color": ""})
        self.assertEqual(store.read_meta("s1")["cwd"], self.tmp.name)

    def test_parent_link_and_children(self):
        store.update_meta("kid1", {"parent": "boss:3"})
        store.update_meta("kid2", {"parent": "boss"})
        store.update_meta("other", {"parent": "bossy"})
        self.assertEqual(store.children("boss"), ["kid1", "kid2"])
        self.assertEqual(store.parent_session(store.read_meta("kid1")), "boss")
        self.assertEqual(store.child_links("boss"), {"kid1": "boss:3", "kid2": "boss"})
        self.assertEqual(store.children("nobody"), [])

    def test_notes_empty_then_write(self):
        content, version = store.read_notes("s1")
        self.assertEqual(content, "")
        new_version = store.write_notes("s1", "hello\n", base_version=version)
        self.assertEqual(store.read_notes("s1"), ("hello\n", new_version))

    def test_notes_conflict(self):
        _, v0 = store.read_notes("s1")
        store.append_notes("s1", "agent line")
        with self.assertRaises(store.Conflict) as cm:
            store.write_notes("s1", "browser edit", base_version=v0)
        self.assertEqual(cm.exception.content, "agent line\n")
        self.assertEqual(cm.exception.version, store.read_notes("s1")[1])

    def test_write_without_base_version_forces(self):
        store.append_notes("s1", "a")
        store.write_notes("s1", "b\n")
        self.assertEqual(store.read_notes("s1")[0], "b\n")

    def test_append_adds_separating_newline(self):
        store.write_notes("s1", "no trailing newline")
        store.append_notes("s1", "next")
        self.assertEqual(store.read_notes("s1")[0], "no trailing newline\nnext\n")

    def test_handoff_append_keeps_existing_notes(self):
        before = "# mine\n- typed by the user"  # no trailing newline
        store.write_notes("s1", before)
        store.append_notes("s1", "## Hand-off 2026-12-09 10:00\n- did x")
        store.append_notes("s1", "## Hand-off 2026-12-09 11:00\n- did y")
        notes = store.read_notes("s1")[0]
        self.assertTrue(notes.startswith(before + "\n## Hand-off 2026-12-09 10:00\n"))
        self.assertIn("## Hand-off 2026-12-09 11:00", notes)

    def test_handoff_flag(self):
        self.assertEqual(store.read_meta("s1")["handoff"], "on")
        store.update_meta("s1", {"handoff": "off"})
        self.assertEqual(store.read_meta("s1")["handoff"], "off")
        with self.assertRaises(store.InvalidMeta):
            store.update_meta("s1", {"handoff": "maybe"})

    def test_no_temp_files_left(self):
        store.write_notes("s1", "x")
        store.update_meta("s1", {"title": "t"})
        names = sorted(os.listdir(store.session_dir("s1")))
        self.assertEqual(names, [".lock", "meta.json", "notes.md"])


if __name__ == "__main__":
    unittest.main()

