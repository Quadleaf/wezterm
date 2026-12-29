---
name: wezterm-sessions
description: Launch, monitor and message other Claude Code sessions in WezTerm tabs via the cc-wez CLI. Use when the user asks to "spin up / launch / start a session (or tab, or agent) to do X", "farm this out", "run these in parallel in new tabs", "what are my sessions doing", "which sessions need me", "check on tab/pane N", or "tell session N to ...". Only works when running inside WezTerm ($WEZTERM_PANE is set).
---

# WezTerm sessions (cc-wez)

`cc-wez` drives Claude Code sessions that each live in their own WezTerm tab.
State comes from Claude Code hooks, so it is live: `working`, `needs_input`,
`done`, `error`, `idle`.

If `$WEZTERM_PANE` is empty you are not inside WezTerm; say so and stop.

On Windows, run `cc-wez` from the Bash tool (Git Bash), after
`export PATH="$HOME/.local/bin:$PATH"`. Use `cc-wez send` for slash commands such as
`/compact`; Git Bash turns them into file paths if you use `wezterm cli send-text`.

## Launch a session

```bash
cc-wez spawn --title <short-title> --cwd <dir> [--worktree <branch>] \
  [--permission-mode <mode>] [--model <model>] --prompt "<instruction>"
```

- Prints `{"pane_id": N, "tab_title": ..., "cwd": ...}`. Report the pane id and
  title back to the user.
- `--cwd` defaults to your current directory. Use the directory the task belongs in.
- Use `--worktree <branch>` when the new session will **edit files in a repo
  that another session (or you) is also editing**. It creates (or reuses)
  `<repo>/worktrees/<branch>` on a branch of that name. Read-only tasks
  (research, review, answering a question) don't need one.
- Only pass `--permission-mode` if the user asked for one; otherwise the new
  session uses their defaults.
- For long or multi-line prompts, pipe via stdin instead of `--prompt`:
  `cc-wez spawn --title x <<'EOF' ... EOF`.

### Writing the prompt

The new session starts with **none of your context**. Write a self-contained
brief: the goal, the relevant paths, constraints, what you've ruled out, and
what "done" looks like (e.g. "open a PR", "report findings and stop"). Don't
reference "the above" or "what we discussed".

## Check on sessions

```bash
cc-wez list          # table: pane, state, age, title, latest prompt/message
cc-wez list --json   # full records
```

`needs_input` means the session is blocked on a permission prompt or a
question; its `message` says what. Tell the user which tab to look at. Do not
answer permission prompts on their behalf.

## Send a follow-up

```bash
cc-wez send --pane-id N "message"
```

This types the message into that session's prompt and presses Enter. Only
send when the session is `done` or `idle`. Sending while it is `working` queues
the text behind the current turn, and while it is `needs_input` it may land in
a permission dialog. Check `cc-wez list` first.
