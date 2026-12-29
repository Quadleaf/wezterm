# cc-wez

Claude Code session status and orchestration for WezTerm.

- **Tab icons**: each tab shows the state of the Claude session(s) in it:
  `⚠` needs input, `✗` error, `●` working, `✓` done, `○` idle. Tabs with a
  working session also get a green background.
- **Right status**: counts across all sessions, e.g. `⚠ 1  ● 3  ✓ 2`.
- **Toasts**: a notification when a session you aren't looking at finishes or needs input.
- **Picker** (`CMD+SHIFT+J`): a fuzzy list of every session, most urgent first, with
  state, age, tab, title and latest prompt or message. Enter jumps to it.
- **Main tab** (`CMD+SHIFT+M`): jumps to the tab titled "Main". On GUI startup, the
  first tab gets that title.
- **`cc-wez` CLI + skill**: lets a Claude session (e.g. the one in Main) spawn new
  tabs running `claude "<prompt>"`, list session states, and send follow-ups.
- **Round-robin skill**: the main session supervises several worker tabs: it spawns
  them from a shared standing-rules brief, watches them in the background, relays
  each worker's questions to you one at a time as multiple choice, types your
  answers back into the right tab, and closes tabs as they finish.

## How it works

```
claude (pane N) --hooks--> cc-wez hook --> ~/.local/state/cc-wez/panes/N.json
                                                  |
plugin/init.lua (update-status, every 1s) <-------+
cc-wez spawn|list|send --> wezterm cli spawn / set-tab-title / send-text
```

Claude Code inherits `$WEZTERM_PANE`, so its hooks know which pane they belong
to. The hook does no work outside WezTerm, always exits 0 and never prints
anything.

## Install

1. `bin/cc-wez` on PATH: `ln -s $PWD/bin/cc-wez ~/.local/bin/cc-wez`.
   `cc-wez` finds `wezterm` on PATH or in `/Applications/WezTerm.app`. If you put
   `wezterm` on PATH, use a wrapper script rather than a symlink: a symlink
   breaks `wezterm`'s GUI subcommands, which look for `wezterm-gui` next to it.
   ```sh
   printf '#!/bin/sh\nexec /Applications/WezTerm.app/Contents/MacOS/wezterm "$@"\n' > ~/.local/bin/wezterm
   ```
2. Claude Code hooks in `~/.claude/settings.json`: for each of `SessionStart`,
   `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `PermissionRequest`,
   `Notification`, `Stop`, `StopFailure` and `SessionEnd`, add:
   ```json
   { "hooks": [{ "type": "command", "command": "/path/to/cc-wez hook", "timeout": 5 }] }
   ```
   Optionally allow `Bash(cc-wez:*)`.
3. WezTerm config (`~/.wezterm.lua`):
   ```lua
   -- local checkout:
   package.path = '/path/to/repo/?.lua;' .. package.path
   local cc_wez = require 'plugin.init'
   -- or, once published:
   -- local cc_wez = wezterm.plugin.require 'https://github.com/<you>/cc-wez'
   cc_wez.apply_to_config(config, {
     -- key = { key = 'J', mods = 'CMD|SHIFT' },
     -- main_key = { key = 'M', mods = 'CMD|SHIFT' },
     -- main_tab_title = 'Main',   -- false disables the gui-startup title
     -- working_bg = '#2e7d32',    -- false disables the green working tab
     -- notify = true,
     -- (turn options off with false, not nil: a nil key reads as "use the default")
   })
   ```
4. Skills:
   ```sh
   ln -s $PWD/skills/wezterm-sessions ~/.claude/skills/wezterm-sessions
   ln -s $PWD/skills/wezterm-round-robin ~/.claude/skills/wezterm-round-robin
   ```

### Install on Windows

Needs Python 3, Git for Windows and WezTerm. From this repo, in PowerShell or Git Bash:

```sh
python install-windows.py --dry-run
python install-windows.py
```

It writes launchers to `~/.local/bin`, links the skills and adds the Claude Code hooks.
Sessions that are already open appear after their next hook event; restart any that don't.
Then add this to
`wezterm.lua`, before `return config`:

```lua
package.path = wezterm.home_dir .. '/source/wezterm/?.lua;' .. package.path
require('plugin.init').apply_to_config(config, {})
```

Differences from macOS: the shortcuts are `CTRL+ALT+J` and `CTRL+ALT+M`, and spawned tabs
end in Git Bash instead of zsh. If claude dies without ending its session, its status stays
until the tab closes.

## CLI

```sh
cc-wez spawn --title fix-login --cwd ~/src/app --worktree fix-login --prompt "..."
cc-wez list [--json]
cc-wez send --pane-id 5 "also add a test"
```

`spawn` runs `claude` in a login `zsh`, so your PATH applies and the tab stays
open after claude exits. It strips Claude Code's own environment variables
(`CLAUDE_*`, `CLAUDECODE`, ...), because `wezterm cli spawn` forwards the
caller's environment and the child would otherwise inherit the parent session's
identity. `--worktree BRANCH` creates or reuses `<repo>/worktrees/BRANCH`.

## Round robin (orchestrator)

`skills/wezterm-round-robin/SKILL.md` describes the workflow; its scripts:

```sh
# Background watcher: exits when a watched pane changes (after arming) into
# needs_input / error / done / idle, or goes away. Labels QUESTION vs PERMISSION.
skills/wezterm-round-robin/scripts/rr-watch 92 93 94     # or --all
# What is tab N asking, is it still pending, did a human type in the tab since?
skills/wezterm-round-robin/scripts/rr-question 94 --screen 30
```

A worker blocked on AskUserQuestion and one blocked on a permission prompt both
show `needs_input` with "Claude needs your permission"; the record's `tool`
field (`AskUserQuestion` vs. the tool asking) tells them apart.

## Tests

```sh
python3 -m unittest discover tests   # `python` on Windows
```

## Limitations

- State files are keyed by pane id, which assumes a single WezTerm GUI instance.
- Sessions started before the hooks were installed appear after their next hook event.
- If claude dies without a `SessionEnd`, its state file remains. The plugin hides it
  once the pane's foreground process is no longer claude, and `cc-wez list` prunes
  files for panes that no longer exist.
