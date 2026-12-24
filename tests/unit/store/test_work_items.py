import sys

import unittest

import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))

from devbox.store import devbox_store as store
from devbox.runtime import spawn
from devbox.store import work_items

PR = {"ref": "acme/billing#44", "issue": {"ref": "acme/billing#12", "url": "https://github.com/acme/billing/issues/12",
                                          "title": "Fix totals", "state": "OPEN"}}


class FakeTracker:
    name = "fake"

    def from_pr(self, pr):
        return None

    def parse_branch(self, branch):
        return work_items.item("fake", "FAKE-7", "Seven", "todo", "https://fake.example/FAKE-7") if branch == "fake-7" else None


class WorkItemTests(unittest.TestCase):
    def test_pr_closing_reference(self):
        found = work_items.resolve({}, PR, "feat/12-x")
        self.assertEqual((found["key"], found["title"], found["state"]), ("acme/billing#12", "Fix totals", "open"))

    def test_branch_name_fallback(self):
        self.assertEqual(work_items.resolve({}, None, "feat/186-work-items")["key"], "#186")
        self.assertIsNone(work_items.resolve({}, None, "main"))

    def test_stored_wins_but_is_filled_from_the_same_issue(self):
        stored = work_items.item("github", "#12")
        self.assertEqual(work_items.resolve(stored, PR, "")["title"], "Fix totals")
        other = work_items.item("github", "#99")
        self.assertEqual(work_items.resolve(other, PR, ""), other)

    def test_second_provider_resolves_through_the_same_shape(self):
        work_items.PROVIDERS["fake"] = FakeTracker()
        try:
            found = work_items.resolve({}, None, "fake-7")
        finally:
            del work_items.PROVIDERS["fake"]
        self.assertEqual(sorted(found), sorted(work_items.FIELDS))
        self.assertEqual(found["key"], "FAKE-7")

    def test_validate(self):
        self.assertIsNone(work_items.validate({}))
        self.assertIsNone(work_items.validate(work_items.item("github", "#1", url="https://x/1")))
        self.assertTrue(work_items.validate({"provider": "g", "key": "1", "url": "javascript:1"}))
        self.assertTrue(work_items.validate({"key": "1"}))
        self.assertTrue(work_items.validate({"provider": "g", "key": "1", "bogus": "x"}))
        with self.assertRaises(store.InvalidMeta):
            store._validate({"work_item": "nope"})

    def test_spawn_issue(self):
        self.assertEqual(spawn.plan({"issue": "12"})["issue"]["key"], "#12")
        found = spawn.plan({"issue": "acme/billing#12"})["issue"]
        self.assertEqual(found["url"], "https://github.com/acme/billing/issues/12")
        self.assertIsNone(spawn.plan({})["issue"])
        with self.assertRaises(ValueError):
            spawn.plan({"issue": "not an issue"})


if __name__ == "__main__":
    unittest.main()


def test_session_patch_sets_title_issue_and_prs():
    meta = {"prs": ["acme/web#12"]}
    patch = work_items.session_patch(meta, {"title": " Billing ", "issue": "acme/web#9", "add_pr": ["acme/api#7", "acme/web#12"],
                                            "remove_pr": []})
    assert patch["title"] == "Billing" and patch["work_item"]["key"] == "acme/web#9"
    assert patch["prs"] == ["acme/web#12", "acme/api#7"]
    assert work_items.session_patch(meta, {"remove_pr": ["acme/web#12"]}) == {"prs": []}
    assert work_items.session_patch(meta, {"issue": ""}) == {"work_item": {}}
    assert work_items.session_patch(meta, {}) == {}
    with pytest.raises(ValueError):
        work_items.session_patch(meta, {"issue": "not an issue"})


def test_session_patch_compares_pr_refs_without_regard_to_case_and_adds_each_once():
    meta = {"prs": ["acme/web#12"]}
    assert work_items.session_patch(meta, {"remove_pr": ["Acme/Web#12"]}) == {"prs": []}
    assert work_items.session_patch(meta, {"add_pr": ["Acme/Web#12", "acme/api#1", "acme/api#1"]}) == {"prs": ["acme/web#12", "acme/api#1"]}


def test_qualified_work_item_keys_of_different_repos_are_not_the_same_issue():
    a, b = work_items.item("github", "acme/web#9"), work_items.item("github", "acme/api#9")
    assert not work_items._same(a, b)
    assert work_items._same(a, work_items.item("github", "#9"))


def test_session_patch_takes_the_auto_settings_as_booleans():
    assert work_items.session_patch({}, {"auto_nudge": False, "auto_approve_plans": True}) == {"auto_nudge": False, "auto_approve_plans": True}
    with pytest.raises(ValueError):
        work_items.session_patch({}, {"auto_nudge": "yes"})
