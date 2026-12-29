import argparse
import importlib.machinery
import importlib.util
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "bin" / "cc-wez"
_loader = importlib.machinery.SourceFileLoader("cc_wez", str(SCRIPT))
_spec = importlib.util.spec_from_loader("cc_wez", _loader)
cc = importlib.util.module_from_spec(_spec)
_loader.exec_module(cc)


def ev(name, **kw):
    return {"hook_event_name": name, "session_id": "s1", "cwd": "/repo", **kw}


class ApplyEventTest(unittest.TestCase):
    def test_state_mapping(self):
        cases = {
            "SessionStart": "idle",
            "UserPromptSubmit": "working",
            "PreToolUse": "working",
            "PostToolUse": "working",
            "PermissionRequest": "needs_input",
            "Notification": "needs_input",
            "Stop": "done",
            "StopFailure": "error",
        }
        for name, state in cases.items():
            with self.subTest(name=name):
                self.assertEqual(cc.apply_event({}, ev(name), "3", 1000)["state"], state)

    def test_idle_prompt_notification_is_done(self):
        prev = {"state": "done", "last_prompt": "p"}
        rec = cc.apply_event(prev, ev("Notification", notification_type="idle_prompt", message="waiting"), "3", 1)
        self.assertEqual(rec["state"], "done")
        self.assertIsNone(rec["message"])
        self.assertEqual(rec["last_prompt"], "p")

    def test_session_end_deletes(self):
        self.assertIsNone(cc.apply_event({"state": "done"}, ev("SessionEnd"), "3", 1))

    def test_ignored_events_return_prev_identity(self):
        prev = {"state": "working"}
        self.assertIs(cc.apply_event(prev, ev("SubagentStop"), "3", 1), prev)
        self.assertIs(cc.apply_event(prev, ev("SomethingNew"), "3", 1), prev)

    def test_state_since_only_moves_on_change(self):
        rec = cc.apply_event({}, ev("UserPromptSubmit", prompt="hi"), "3", 100)
        rec = cc.apply_event(rec, ev("PreToolUse", tool_name="Bash"), "3", 200)
        self.assertEqual(rec["state_since"], 100)
        self.assertEqual(rec["updated_at"], 200)
        self.assertEqual(rec["tool"], "Bash")
        rec = cc.apply_event(rec, ev("Stop"), "3", 300)
        self.assertEqual(rec["state_since"], 300)
        self.assertIsNone(rec["tool"])

    def test_title_and_prompt_preserved(self):
        rec = cc.apply_event({"title": "probe"}, ev("UserPromptSubmit", prompt="do  the\nthing"), "3", 1)
        rec = cc.apply_event(rec, ev("Stop"), "3", 2)
        self.assertEqual(rec["title"], "probe")
        self.assertEqual(rec["last_prompt"], "do the thing")

    def test_prompt_truncated(self):
        rec = cc.apply_event({}, ev("UserPromptSubmit", prompt="x" * 1000), "3", 1)
        self.assertEqual(len(rec["last_prompt"]), cc.PROMPT_PREVIEW_LEN)

    def test_new_session_in_pane_resets_record(self):
        prev = {"session_id": "old", "title": "t", "last_prompt": "old prompt", "state": "done"}
        rec = cc.apply_event(prev, ev("SessionStart", session_id="new"), "3", 1)
        self.assertEqual(rec["title"], "t")
        self.assertNotIn("last_prompt", rec)
        self.assertEqual(rec["session_id"], "new")

    def test_spawn_seeded_record_adopts_session(self):
        # spawn writes a record before claude starts (no session_id yet).
        prev = {"pane_id": 3, "title": "probe", "state": "working", "state_since": 1, "last_prompt": "p"}
        rec = cc.apply_event(prev, ev("SessionStart"), "3", 5)
        self.assertEqual(rec["session_id"], "s1")
        self.assertEqual(rec["title"], "probe")

    def test_permission_request_message_fallback(self):
        rec = cc.apply_event({}, ev("PermissionRequest", tool_name="Bash"), "3", 1)
        self.assertEqual(rec["message"], "Permission requested: Bash")


class HookCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_hook(self, payload, pane="7"):
        env = {**os.environ, "CC_WEZ_STATE_DIR": self.tmp.name}
        env.pop("WEZTERM_PANE", None)
        if pane is not None:
            env["WEZTERM_PANE"] = pane
        return subprocess.run(
            [*([sys.executable] if os.name == "nt" else []), str(SCRIPT), "hook"], input=payload, env=env, capture_output=True, text=True, timeout=10
        )

    def test_writes_and_removes_state(self):
        p = self.run_hook(json.dumps(ev("UserPromptSubmit", prompt="hello")))
        self.assertEqual((p.returncode, p.stdout), (0, ""))
        data = json.loads((Path(self.tmp.name) / "7.json").read_text())
        self.assertEqual(data["state"], "working")
        self.assertEqual(data["pane_id"], 7)
        self.run_hook(json.dumps(ev("SessionEnd")))
        self.assertFalse((Path(self.tmp.name) / "7.json").exists())
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])  # no temp files left

    def test_noop_without_wezterm_pane(self):
        p = self.run_hook(json.dumps(ev("Stop")), pane=None)
        self.assertEqual((p.returncode, p.stdout), (0, ""))
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_garbage_input_never_fails(self):
        for payload in ["", "not json", "[1,2]", '{"hook_event_name": 5}']:
            with self.subTest(payload=payload):
                p = self.run_hook(payload)
                self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_bad_pane_id_ignored(self):
        p = self.run_hook(json.dumps(ev("Stop")), pane="../../etc")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])


class SpawnCommandTest(unittest.TestCase):
    def test_round_trips_through_shell(self):
        prompts = [
            "plain",
            "it's \"quoted\" $HOME `whoami` $(id)",
            "multi\nline\nprompt",
            "-starts with dash",
        ]
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                argv = cc.build_claude_command(prompt, "acceptEdits", "opus")
                self.assertEqual(argv[:2], ["zsh", "-lic"])
                script = argv[2]
                claude_part = script.split("; exec ")[0]
                self.assertEqual(
                    shlex.split(claude_part),
                    ["claude", "--permission-mode", "acceptEdits", "--model", "opus", "--", prompt],
                )
                # And the real shell agrees: replace claude with printf.
                out = subprocess.run(
                    ["sh", "-c", "claude() { shift 5; printf %s \"$1\"; }; " + claude_part],
                    capture_output=True,
                    text=True,
                ).stdout
                self.assertEqual(out, prompt)

    def test_no_prompt(self):
        self.assertTrue(cc.build_claude_command("")[2].startswith("claude; exec"))

    def test_clean_spawn_env_strips_parent_claude_identity(self):
        env = {
            "PATH": "/bin",
            "HOME": "/h",
            "WEZTERM_UNIX_SOCKET": "/s",
            "CLAUDECODE": "1",
            "CLAUDE_CODE_SESSION_ID": "x",
            "CLAUDE_CODE_CHILD_SESSION": "1",
            "CLAUDE_CODE_MESSAGING_TOKEN": "t",
            "CLAUDE_PID": "1",
            "AI_AGENT": "a",
            "GIT_EDITOR": "true",
        }
        self.assertEqual(
            cc.clean_spawn_env(env), {"PATH": "/bin", "HOME": "/h", "WEZTERM_UNIX_SOCKET": "/s"}
        )

    def test_windows_run_passes_arguments_unchanged(self):
        prompts = ["it's \"quoted\" $HOME %PATH% `whoami` \\", "multi\nline\n\u26a0 prompt", "-dash", "/slash command"]
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "argv.json"
            fake = Path(d) / "fake.py"
            fake.write_text(f"import json, sys; json.dump(sys.argv[1:], open({str(out)!r}, 'w'))")
            for prompt in prompts:
                with self.subTest(prompt=prompt):
                    spec = cc.build_windows_command(prompt, "acceptEdits", "opus")[-1]
                    # Stand in for claude with a script that records its arguments
                    argv = json.loads(Path(spec).read_text(encoding="utf-8"))
                    self.assertEqual(argv[0], "claude")
                    Path(spec).write_text(json.dumps(["claude", str(fake), *argv[1:]]), encoding="utf-8")
                    real_call, calls = subprocess.call, []

                    def call(cmd, **kw):
                        calls.append(cmd)
                        return real_call(cmd, **kw) if len(calls) == 1 else 0

                    with mock.patch.object(cc.shutil, "which", return_value=sys.executable), \
                            mock.patch.object(cc, "find_git_bash", return_value="bash"), \
                            mock.patch.object(cc.subprocess, "call", side_effect=call):
                        cc.cmd_run(argparse.Namespace(spec=spec))
                    self.assertEqual(
                        json.loads(out.read_text()),
                        ["--permission-mode", "acceptEdits", "--model", "opus", "--", prompt],
                    )
                    self.assertEqual(calls[1][0], "bash")
                    self.assertFalse(Path(spec).exists())

    def test_native_path(self):
        with mock.patch.object(cc, "IS_WINDOWS", True):
            self.assertEqual(cc.native_path("/c/repos/x"), "C:/repos/x")
            self.assertEqual(cc.native_path("/e"), "E:/")
            self.assertEqual(cc.native_path("C:/repos"), "C:/repos")
            self.assertEqual(cc.native_path("/code/x"), "/code/x")
        with mock.patch.object(cc, "IS_WINDOWS", False):
            self.assertEqual(cc.native_path("/c/repos/x"), "/c/repos/x")

    def test_worktree_path(self):
        self.assertEqual(cc.worktree_path("/r", "feat/x"), Path("/r/worktrees/feat-x"))


class WorktreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        git = ["git", "-C", str(self.repo)]
        subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
        subprocess.run(
            [*git, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "i"],
            check=True,
        )

    def test_creates_then_reuses(self):
        wt = cc.ensure_worktree(self.repo, "feat")
        self.assertEqual(wt, self.repo.resolve() / "worktrees" / "feat")
        self.assertTrue((wt / ".git").exists())
        self.assertEqual(cc.ensure_worktree(self.repo, "feat"), wt)

    def test_from_inside_worktree_goes_to_main_checkout(self):
        wt = cc.ensure_worktree(self.repo, "a")
        wt2 = cc.ensure_worktree(wt, "b")
        self.assertEqual(wt2, self.repo.resolve() / "worktrees" / "b")

    def test_not_a_repo(self):
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            cc.ensure_worktree(Path(self.tmp.name), "x")


if __name__ == "__main__":
    unittest.main()
