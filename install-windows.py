#!/usr/bin/env python3
"""Set up cc-wez on Windows. Safe to run again. Use --dry-run to preview.

- ~/.local/bin/cc-wez and python3: launchers for Git Bash (Windows has no python3 command)
- ~/.claude/skills: directory junctions to this repo's skills (no special rights needed)
- ~/.claude/settings.json: the cc-wez hooks, after a backup. Existing hooks are kept.
"""

import json
import os
import shutil
import sys
import time
from pathlib import Path

if os.name != "nt":
    sys.exit("This script is for Windows. See README.md for other systems.")

import _winapi  # noqa: E402  (exists only on Windows)

REPO = Path(__file__).resolve().parent
CLAUDE = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
BIN = Path.home() / ".local" / "bin"
EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PermissionRequest",
          "Notification", "Stop", "StopFailure", "SessionEnd"]
DRY = "--dry-run" in sys.argv


def step(text, action):
    print(("would " if DRY else "") + text)
    if not DRY:
        action()


def write_launcher(name, content):
    path = BIN / name
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return print(f"ok    {path}")
    if path.exists() and "cc-wez" not in path.read_text(encoding="utf-8", errors="replace"):
        return print(f"SKIP  {path} exists and is not ours")
    BIN.mkdir(parents=True, exist_ok=True)
    step(f"write {path}", lambda: path.write_text(content, encoding="utf-8", newline="\n"))


def link_skill(name):
    src, dst = REPO / "skills" / name, CLAUDE / "skills" / name
    if dst.exists() and dst.resolve() == src.resolve():
        return print(f"ok    {dst}")
    if os.path.lexists(dst):
        return print(f"SKIP  {dst} exists and points elsewhere")
    dst.parent.mkdir(parents=True, exist_ok=True)
    step(f"link  {dst} -> {src}", lambda: _winapi.CreateJunction(str(src), str(dst)))


def add_hooks():
    path = CLAUDE / "settings.json"
    settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    command = f'"{Path(sys.executable).as_posix()}" "{(REPO / "bin" / "cc-wez").as_posix()}" hook'
    hooks = settings.setdefault("hooks", {})
    missing = [e for e in EVENTS if command not in json.dumps(hooks.get(e, []), ensure_ascii=False).replace('\\"', '"')]
    if not missing:
        return print(f"ok    hooks in {path}")
    for event in missing:
        hooks.setdefault(event, []).append({"hooks": [{"type": "command", "command": command, "timeout": 5}]})

    def save():
        if path.exists():
            shutil.copy2(path, path.with_name(f"settings.json.{time.strftime('%Y%m%d-%H%M%S')}.bak"))
        tmp = path.with_name("settings.json.cc-wez.tmp")
        tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    step(f"add   hooks to {path}: {', '.join(missing)}", save)


python = Path(sys.executable).as_posix()
# MSYS_NO_PATHCONV stops Git Bash rewriting arguments like "/compact" into Windows paths
write_launcher("cc-wez", f'#!/bin/sh\nMSYS_NO_PATHCONV=1 exec "{python}" "{(REPO / "bin" / "cc-wez").as_posix()}" "$@"\n')
write_launcher("python3", f'#!/bin/sh\n# Written by cc-wez install-windows.py: Windows Python has no python3 command\nexec "{python}" "$@"\n')
link_skill("wezterm-sessions")
link_skill("wezterm-round-robin")
add_hooks()
print("\nNow load the plugin in wezterm.lua; see README.md, Install on Windows.")
