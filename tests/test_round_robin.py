import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "wezterm-round-robin" / "scripts"


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(SCRIPTS / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


watch = load("rr-watch")
question = load("rr-question")

ARMED = 1_000_000


def rec(pane, state, since, tool=None, title="t", message=None):
    return {"pane_id": pane, "state": state, "state_since": since, "tool": tool,
            "title": title, "message": message}


class WatchCheckTest(unittest.TestCase):
    def test_parked_panes_do_not_fire(self):
        records = {5: rec(5, "needs_input", ARMED - 1, "AskUserQuestion"), 6: rec(6, "done", ARMED - 5)}
        known = {5, 6}
        self.assertEqual(watch.check(records, [5, 6], 0, ARMED, known), [])

    def test_fires_on_change_after_arming(self):
        records = {5: rec(5, "needs_input", ARMED + 10, "AskUserQuestion"), 6: rec(6, "working", ARMED + 1)}
        hits = watch.check(records, [5, 6], 0, ARMED, {5, 6})
        self.assertEqual(len(hits), 1)
        self.assertTrue(hits[0].startswith("5  needs_input  QUESTION"))

    def test_permission_is_labelled_with_tool(self):
        records = {7: rec(7, "needs_input", ARMED, "Bash", message="Claude needs your permission")}
        hits = watch.check(records, [7], 0, ARMED, {7})
        self.assertIn("PERMISSION(Bash)", hits[0])
        self.assertIn("Claude needs your permission", hits[0])

    def test_working_never_fires(self):
        records = {5: rec(5, "working", ARMED + 99)}
        self.assertEqual(watch.check(records, [5], 0, ARMED, {5}), [])

    def test_vanished_pane_fires_once(self):
        known = {5}
        self.assertEqual(watch.check({}, [5], 0, ARMED, known), ["5  gone  (session ended or tab closed)"])
        self.assertEqual(watch.check({}, [5], 0, ARMED, known), [])

    def test_all_skips_self_and_includes_new_panes(self):
        records = {0: rec(0, "needs_input", ARMED + 1), 9: rec(9, "done", ARMED + 1)}
        hits = watch.check(records, None, 0, ARMED, set())
        self.assertEqual(len(hits), 1)
        self.assertTrue(hits[0].startswith("9  done"))

    def test_all_reports_vanished(self):
        known = {3, 9}
        hits = watch.check({9: rec(9, "working", 1)}, None, 0, ARMED, known)
        self.assertEqual(hits, ["3  gone  (session ended or tab closed)"])


class RunTimeoutTest(unittest.TestCase):
    def test_timeout_kills_grandchildren(self):
        with tempfile.TemporaryDirectory() as d:
            marker = Path(d) / "marker"
            # The child's own child stands in for cc-wez's `wezterm cli` grandchild.
            late = f"import time; time.sleep(3); open({str(marker)!r}, 'w').close()"
            parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {late!r}])"
            rc, _out, err = watch.run([sys.executable, "-c", parent], timeout=1)
            self.assertIsNone(rc)
            self.assertIn("timed out", err)
            time.sleep(3)
            self.assertFalse(marker.exists(), "grandchild was left running")

    def test_final_message(self):
        def msg(text, **kw):
            return json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}, **kw})
        lines = [msg("first"), msg("the summary"), msg("side", isSidechain=True), msg(""), "not json"]
        self.assertEqual(question.final_message(lines), "the summary")

    def test_ok(self):
        self.assertEqual(question.run(["sh", "-c", "echo hi"]), (0, "hi\n", ""))


def line(**entry):
    return json.dumps(entry)


def ask(tool_id, ts="t1"):
    return line(type="assistant", timestamp=ts, message={"content": [{
        "type": "tool_use", "id": tool_id, "name": "AskUserQuestion",
        "input": {"questions": [{"header": "Scope", "question": "Fix here?", "multiSelect": False,
                                 "options": [{"label": "Yes (Recommended)", "description": "d"},
                                             {"label": "No", "description": "e"}]}]}}]})


def result(tool_id, text, answers=None, is_error=False):
    entry = {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": tool_id, "content": text, "is_error": is_error}]}}
    if answers is not None:
        entry["toolUseResult"] = {"questions": [], "answers": answers}
    return json.dumps(entry)


def typed(text, source="typed", ts="t9"):
    return line(type="user", timestamp=ts, origin={"kind": "human"}, promptSource=source,
                message={"role": "user", "content": text})


def queued(text):
    return line(type="attachment", timestamp="t8", attachment={
        "type": "queued_command", "prompt": text, "origin": {"kind": "human"}})


class ScanTest(unittest.TestCase):
    def test_pending(self):
        info = question.scan([typed("brief", ts="t0"), ask("a")])
        self.assertEqual(info["status"], "PENDING")
        self.assertEqual(info["question"]["questions"][0]["options"][0]["label"], "Yes (Recommended)")
        self.assertEqual(info["human_input"], [])

    def test_answered_in_tab(self):
        info = question.scan([ask("a"), result("a", 'Your questions have been answered: "Fix here?"="No"',
                                                answers={"Fix here?": "No"})])
        self.assertEqual(info["status"], "ANSWERED")
        self.assertEqual(info["resolution"]["answers"], {"Fix here?": "No"})

    def test_dismissed(self):
        info = question.scan([ask("a"), result("a", "User declined to answer", is_error=True)])
        self.assertEqual(info["status"], "RESOLVED")

    def test_only_latest_question_counts(self):
        info = question.scan([ask("a"), result("a", "x", answers={"q": "y"}), ask("b")])
        self.assertEqual(info["question"]["id"], "b")
        self.assertEqual(info["status"], "PENDING")

    def test_human_input_after_question(self):
        lines = [typed("brief", ts="t0"), ask("a"), queued("use Fleet everywhere"), typed("also merge", "queued")]
        info = question.scan(lines)
        self.assertEqual([h["text"] for h in info["human_input"]], ["use Fleet everywhere", "also merge"])
        self.assertEqual(info["human_input"][0]["source"], "queued")

    def test_ignores_non_human_and_sidechain(self):
        lines = [ask("a"),
                 line(type="user", origin={"kind": "task-notification"}, message={"content": "bg done"}),
                 line(type="attachment", attachment={"type": "queued_command", "prompt": "peer",
                                                     "origin": {"kind": "peer"}}),
                 line(type="assistant", isSidechain=True, message={"content": [
                     {"type": "tool_use", "id": "z", "name": "AskUserQuestion", "input": {}}]}),
                 "not json"]
        info = question.scan(lines)
        self.assertEqual(info["question"]["id"], "a")
        self.assertEqual(info["human_input"], [])

    def test_no_question(self):
        info = question.scan([typed("one"), typed("two")])
        self.assertIsNone(info["question"])
        self.assertEqual(info["status"], "none")
        self.assertEqual(len(info["human_input"]), 2)


if __name__ == "__main__":
    unittest.main()
