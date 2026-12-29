---
name: wezterm-round-robin
description: Run this session as the orchestrator for several cc-wez worker tabs - spawn one Claude session per task, watch them in the background, relay each worker's questions to the user one at a time as multiple choice, type the answers back into the right tab, and rotate through the tabs round robin. Use when the user says "round robin", "orchestrate these", "farm these tickets out and relay their questions", "supervise the tabs", "keep the workers moving", or hands over several tasks to run in parallel tabs while they answer questions from the main session. Builds on the wezterm-sessions skill; only works inside WezTerm ($WEZTERM_PANE set).
---

# WezTerm round robin (orchestrator)

You are the **main session**. Workers are Claude Code sessions in their own
WezTerm tabs, launched and tracked with `cc-wez` (see the `wezterm-sessions`
skill for the basic CLI). You don't do the workers' tasks. You keep them
moving: launch them, notice when one needs something, get the user's decision,
and deliver it to the right tab.

Project specifics (repos, ticket system, standing rules, QA steps, what "done"
means) come from the user or the project's own docs and memory. Put them in
the standing-rules brief; this skill stays generic.

**Project rules win.** Wherever the repo or project has its own guidelines
(CLAUDE.md, task-completion or close-out docs, runbooks, memory, the user's
standing rules), follow them over this skill's defaults. That applies to every
step, including spawning, merging and close-out. Read them before spawning the
first worker, and point each worker at them in the brief. This skill only fills
in where the project says nothing.

## Setup (every Bash call)

```bash
export PATH="$HOME/.local/bin:$PATH"   # cc-wez and the wezterm wrapper often live here and the Bash tool's PATH may lack it
[ -n "$WEZTERM_PANE" ] || { echo "not inside WezTerm"; exit 1; }
RR=~/.claude/skills/wezterm-round-robin/scripts
SCRATCH=<your session scratchpad directory>   # shell vars don't persist between Bash calls; repeat as needed
```

If `wezterm` is still not found, use the app binary directly:
`/Applications/WezTerm.app/Contents/MacOS/wezterm` (macOS). Don't symlink it
onto PATH; that breaks its GUI subcommands. On Windows, read "Windows notes" below
first.

Keep a roster in your scratchpad (`$SCRATCH/round-robin.md`): one line per tab
with pane id, title/ticket, what it's doing, open question, last decision
relayed. Update it on every rotation. It's what lets you pick up again after
a context compaction.

## 1. Spawn

Write the **standing rules once** to a file in your scratchpad, then pipe each
task brief plus the rules into `cc-wez spawn`:

```bash
cat > "$SCRATCH/common.md" <<'EOF'

Standing rules for this session (from the main session):
- You were launched by a main session that relays your questions to <user>. <user> may
  also answer in this tab directly. Answers arrive either typed into your question
  dialog or as a message starting "From <user> (relayed by the main session)".
- Create your own git worktree/branch for any code change; never edit the main checkout.
- Before writing code, post a short plan in this tab.
- When you need a decision, ASK with AskUserQuestion (multiple choice, one question per
  decision, mark one option "(Recommended)", make each question stand alone) and wait.
  Don't guess on product, scope, destructive or irreversible choices.
- <project rules: docs to read first, test/QA steps, PR and merge rules, ticket updates>
- When finished, end with a short summary: what changed, links (PR, report), and
  anything left for <user>. Then stop and wait.
EOF

cat - "$SCRATCH/common.md" <<'EOF' | cc-wez spawn --title <TICKET-or-slug> --cwd <workspace root>
<Self-contained brief: goal, ticket/link, relevant paths, constraints, what's been
ruled out, what "done" looks like. No "as discussed" - the worker has none of your context.>
EOF
```

- `cat -` puts the task brief first and the standing rules after it.
- Use an **already trusted** directory for `--cwd` (the workspace or repo root) and
  **don't pass `--worktree`**. A brand-new worktree folder is untrusted, so the
  worker would stall on Claude Code's "trust this folder?" prompt. Tell the worker
  to make its own worktree instead.
- Title the tab with the ticket key or a short slug; you and the user will refer to
  tabs as "tab <pane> (<title>)".
- Record each pane id from the JSON output in your roster.

## 2. Watch (background, never foreground sleep)

Foreground `sleep` is blocked, and polling in the foreground wastes the user's
time. Arm the watcher as a **background** Bash command (`run_in_background: true`).
You get re-invoked when it exits:

```bash
export PATH="$HOME/.local/bin:$PATH"; ~/.claude/skills/wezterm-round-robin/scripts/rr-watch 92 93 94
# or: rr-watch --all          (every tracked tab except this one, incl. ones spawned later)
# options: --interval 20 (secs between polls), --max-wait 3600 (then prints "timeout")
```

It exits when a watched pane **changes after arming** into `needs_input`,
`error`, `done` or `idle`, or disappears. Each line reads
`<pane>  <state>  [QUESTION | PERMISSION(<tool>)]  <title>  | <message>`.
Panes already parked in one of those states when it starts are listed as
"already waiting" and don't fire until they change again. Otherwise one tab
sitting on a question would make the loop return immediately, forever.

- Arm it right after spawning, and **re-arm it every time you finish handling**
  a wake-up (including after "timeout"). If no watcher is running, nothing will
  wake you.
- A quick worker can finish before the watcher is armed. It is then listed as
  "already waiting" and won't fire. Read the armed output, and handle any tab
  listed there that you haven't dealt with yet.
- Only one watcher at a time. If you spawn a new tab, stop the old watcher
  (TaskStop) and re-arm with the new pane list, or use `--all`.
- While it runs you can keep talking with the user; when it fires, handle it.
- `stuck: ...` (exit 1) means `cc-wez list` failed or hung for 5 minutes (each
  call is capped at 30s). `wezterm cli` sometimes wedges for a few minutes. Tell
  the user, check `cc-wez list` by hand, and re-arm once it answers. Never
  restart WezTerm yourself; that kills every tab.

## 3. Read the tab

```bash
$RR/rr-question <pane> --screen 30
```

This prints the pane's state, whether it is blocked on a **QUESTION** or a
**PERMISSION** prompt, the worker's latest AskUserQuestion (every question,
single/multi-select, options in order with descriptions and "(Recommended)"),
whether it is still **PENDING** or already **ANSWERED**/**RESOLVED**, any human
input in that tab since the question, and the last 30 lines of the screen.

How to tell them apart:

| What the tab shows | `cc-wez list` | Screen footer |
|---|---|---|
| Worker QUESTION | `needs_input`, `tool == "AskUserQuestion"` | `Enter to select · ↑/↓ to navigate · Esc to cancel` (wording and order vary by version; multi-question: `Tab/Arrow keys to navigate`, header row `← ☐ A  ☐ B  ✔ Submit →`) |
| PERMISSION prompt | `needs_input`, `tool` = the tool asking (Bash, Edit, an MCP tool...) | `Do you want to ...?` with `1. Yes` / `2. Yes, and don't ask again...` / `3. No` |
| Finished turn | `done` | empty `❯` prompt box |

Both can show a permission message ("Claude needs your permission" or
"Permission requested: AskUserQuestion"); the `tool` field is what distinguishes
them. For a `done` tab, read its final summary from the
transcript instead of the screen (the screen truncates):

```bash
$RR/rr-question <pane> --final
```

The first "human input" in every worker transcript is the spawn brief itself.

## 4. Relay to the user

Put each worker question to the user with **AskUserQuestion, one question at a
time**. Even if the worker asked three questions in one dialog, relay them as
three separate calls.

- Restate it so it stands alone: start with `Tab <pane> (<title>):`, then the
  decision in plain language with the context the user needs. Don't say "the
  worker asks about the thing above".
- Keep the worker's options, in order, with the same labels (including which
  one is "(Recommended)"), and carry the descriptions over, tightened if long.
  Keep the order so you can map the answer back to the dialog position.
- Header: the tab, e.g. `Tab 94`.
- Fall back to free text only when the choices genuinely can't capture it
  (e.g. the worker needs a login, a URL, wording). The user can always pick
  "Other".
- Several tabs waiting: go oldest first; finish one tab's questions before
  starting the next.
- Don't answer a worker's question yourself, unless the user already decided
  exactly that earlier in this conversation. In that case, say so when you
  report it.

## 5. Re-check before typing

**Right before you type anything into a tab**, run `rr-question <pane>` again:

- Status `ANSWERED`/`RESOLVED`: the user answered in the tab (or dismissed the
  dialog) while you were relaying. Don't answer again. Tell the user what was
  recorded and move on.
- Human input since the question (`typed` or `queued`): the user typed
  instructions into that tab. Read them; don't send something that contradicts
  them without asking.
- Text pre-filled in a tab's `❯` prompt box is usually Claude Code's own
  suggested reply (ghost text), not the user's. It isn't an instruction.

## 6. Answer

Use `wezterm cli send-text --no-paste` for keystrokes. Re-read the screen after
each step (`$RR/rr-question <pane> --screen 15`, or `wezterm cli get-text`):

```bash
W=wezterm   # or /Applications/WezTerm.app/Contents/MacOS/wezterm
DOWN=$'\x1b[B'; RIGHT=$'\x1b[C'; LEFT=$'\x1b[D'; ENTER=$'\r'; ESC=$'\x1b'
# option 3 of a single question: cursor starts on 1
for i in 1 2; do $W cli send-text --no-paste --pane-id 94 "$DOWN"; sleep 0.3; done
$W cli send-text --no-paste --pane-id 94 "$ENTER"
```

- **Single question:** the cursor starts on option 1. Press Down (N-1) times, then Enter.
- **Multi-question dialog** (tab row `← ☐ A ☐ B ✔ Submit →`): Enter on an option
  answers that question and moves to the next one. After the last one a
  **"Review your answers"** screen appears; check it on screen, then Enter to
  submit. Right/Left move between questions without answering (to read them).
- **Multi-select:** keys differ from single-select. Read the footer hint and
  confirm the checked boxes on screen before submitting.
- **Free text, or answers that don't map to an option:** press Esc to dismiss the
  dialog, wait about 2 seconds for the turn to end, then send one message
  covering everything:
  `cc-wez send --pane-id N "From <user> (relayed by the main session): 1) ... 2) ..."`.
  Say you dismissed the dialog to relay the answers together.
- **Tab is `done`/`idle`** (follow-ups, go-aheads, corrections):
  `cc-wez send --pane-id N "From <user> (relayed by the main session): ..."`.
- **Never** send a side note or follow-up into a tab that is showing a dialog.
  The text goes into the dialog and becomes the answer. Wait until the dialog is
  resolved and the tab is `done`, or deliver it as part of the answer.
- `cc-wez send` to a `working` tab queues the text behind the current turn. Use
  that only for something that should wait for the current step (e.g. "after
  this, also ...").
- **Permission prompts:** tell the user which tab and what the tool wants. Don't
  approve on their behalf unless they told you to (for that tab or that kind of
  action). If they say approve, select `1. Yes` with Enter.

After typing, confirm it landed: `cc-wez list` should show the tab back to
`working`, and the screen should no longer show the dialog. Then record the
decision in your roster.

## 7. Rotate

After each answer:

1. Move to the next tab that needs input (round robin; oldest waiting first).
2. When nothing is waiting, give the user a one-line status per tab:
   `Tab 92 ABC-101 - working (QA in browser), 12m` /
   `Tab 94 ABC-102 - waiting on you: permission for Bash (git push)` /
   `Tab 93 ABC-103 - done: PR #123 open, CI green`.
3. **Close finished tabs** once their work is wrapped (see Close-out below).
4. Keep notes current: the roster in your scratchpad, and durable facts (decisions,
   PR numbers, follow-ups) in the project's memory or notes, wherever that project
   keeps them.
5. Re-arm the watcher.

## Close-out

If the project has its own close-out or post-merge steps (task-completion
docs, CLAUDE.md, standing rules), they define what "wrapped" means. Follow
them, and make sure the worker's brief told it to. The defaults below apply
only where the project is silent.

1. **Confirm it's really finished.** Read the worker's final summary (from the
   transcript, see step 3). Its deliverable should be done: PR merged (or
   opened, if merging isn't its job), report delivered, or the user said to stop.
   Nothing should be waiting on a follow-up the worker said it would do.
2. **Confirm it cleaned up after itself.** Any worktree or branch it created is
   removed or intentionally kept, any local services or background jobs it
   started are stopped, and no uncommitted work is left behind. If not, ask the
   worker to do it (`cc-wez send` while it's `done`), then wait for it to finish.
3. **Record the outcome.** Update your roster, and write durable facts (PR
   numbers, decisions, follow-ups, anything still owed) to the project's notes
   or memory.
4. **Close the tab**, only when it's `done` with no open question or permission
   prompt: `wezterm cli kill-pane --pane-id N`. If you're unsure whether the user
   still wants it open, ask first.
5. Tell the user in one line: `Closed tab 93 (ABC-103): PR #123 merged, worktree removed.`

## Windows notes

Set up with `python install-windows.py` from the `wezterm` repo. Everything above
works the same, except:

- **Use the Bash tool (Git Bash), not PowerShell**, for every command here. `wezterm`
  is on PATH. Keep the `export PATH=...` line from Setup: it finds `cc-wez` and a
  `python3` launcher, which Windows itself doesn't have.
- **Send slash commands with `cc-wez send`**, e.g. `cc-wez send --pane-id N "/compact"`.
  Git Bash turns `/compact` into `C:/Program Files/Git/compact` if you pass it to
  `wezterm cli send-text`. Arrow keys, Enter and Esc are fine with `send-text`.
- **Paths:** `--cwd` accepts both `/c/repos/app` and `C:/repos/app`. Output shows
  `C:\...` paths.
- **Don't rely on `jq`**; it may not be installed. Use `rr-question --json` or
  `--final`, or parse `cc-wez list --json` with `python`.
- **A folder can't be deleted while a process is using it as its current folder.**
  Removing a worktree fails with "Device or resource busy" or "Permission denied"
  while a tab, dev server or build process started there is still running. Have the
  worker stop its services and leave the folder, or close the tab, then remove the
  worktree from elsewhere.
- **Stale status:** if claude crashes, the tab keeps its last state until the tab
  closes. If a tab looks stuck on `working`, check with `rr-question N --screen 15`.
- After claude exits normally, the tab stays open in Git Bash and disappears from
  `cc-wez list`.
- The user's shortcuts are `CTRL+ALT+J` (picker) and `CTRL+ALT+M` (Main tab).

## Pitfalls (learned the hard way)

- Watch loops that fire on any `done` tab return instantly once one tab is parked.
  Use `rr-watch`, which only fires on changes after arming.
- Relaying an answer the user already gave in the tab confuses the worker. Always
  do step 5.
- Esc dismisses the whole dialog, not one question. Use it only when you'll send
  all the answers as a message.
- `cc-wez list` shows `tool` from the last tool event. Trust it for a
  `needs_input` tab, but confirm on screen before pressing keys.
- Panes are identified by number only within one WezTerm GUI instance.
