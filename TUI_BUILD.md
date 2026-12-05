# TUI build — issue log

A running log of every problem found while building and trying the redesigned Fox TUI (branch `tui-redesign`), and what was done about it.

Each issue has:
- **What happened**: what you saw, in plain English.
- **Why**: the actual cause.
- **Fix**: what changed, in plain English.
- **Spec**: the exact change (files, functions, behaviour), so the fix can be checked or redone.
- **Status**: `fixed`, `fixed, not verified live` (tests pass, not yet seen working in a real terminal), `open` or `not a bug`.

Newest issues go at the bottom. File paths are relative to the repo root.

---

## Summary

| # | Issue | Status |
|---|---|---|
| 1 | Server wouldn't start with `py -m loom.server` | fixed |
| 2 | Server said port 8765 was already in use | fixed |
| 3 | "hello" seemed to get no reply | fixed, not verified live (server retry event still open) |
| 4 | Clicking a model in the picker didn't select it | fixed, not verified live |
| 5 | Picking a model didn't change the current session | open (server can't switch models mid-session) |
| 6 | An expired API key killed the session; had to ctrl+n | fixed, not verified live |
| 7 | Key looked "expired again" though set to never expire | fixed, not verified live |
| 8 | Replies showed raw `**` and backticks | fixed, not verified live |
| 9 | Sidebar width couldn't be changed | fixed, not verified live |
| 10 | Side threads needed you to type the question before ctrl+t | fixed, not verified live |
| 11 | The agent said it can't spawn subagents | not a bug; mode toggle added, not verified live |
| 12 | Couldn't talk to a subagent directly | fixed, not verified live |
| 13 | Dragging a session to pop it out did nothing | fixed, not verified live |
| 14 | Session ended while I was still typing a follow-up | fixed, not verified live |
| 15 | Agent forgot its own last reply on every follow-up | fixed, not verified live |
| 16 | Executor chat opened, but couldn't send it anything | open (option C chosen, built after pivot A with Phase 4) |
| 17 | The look was tacky (bright red on black); wanted a clean, pi-like theme | fixed, not verified live |
| 18 | "Project" vs "session" unclear; "new session" sat in the list like a project | open (definitions proposed; most of it needs pivot A) |
| 19 | Tool-call traces cluttered the conversation | fixed, not verified live |
| 20 | The model ran POSIX commands (`pwd`, `ls -la`) that fail in Windows `cmd` | open (agent side) |
| 21 | A session started in one TUI window didn't show up in another | fixed, not verified live |
| B1–B5 | Bugs caught by the render test before the first run | fixed |
| B6 | Splash hint too wide pushed the composer's hint/chip row off screen | fixed |

---

## 1. Server wouldn't start with `py -m loom.server`

**What happened:** starting the server failed straight away with `ModuleNotFoundError: No module named 'agent'`.

**Why:** the Python code in `loom/` imports its sibling files directly (`import agent`, `from config import …`). That only works when `server.py` is run as a script, because Python then puts `loom/` on its import path. Running it as a package module (`-m loom.server`) from the repo root doesn't, so the imports fail. The command I gave was wrong.

**Fix:** run the server as a script from the repo root. The "is the server running?" hint printed by `fox` now shows the right command.

**Spec:**
- Start command, from the repo root: `py loom\server.py --workspace <folder>`
- `tui/cmd/fox/main.go`: the dial error ends with `(is the server running? from the repo root: py loom\server.py)` instead of `python -m loom.server`.

**Status:** fixed.

---

## 2. Server said port 8765 was already in use

**What happened:** the server crashed with `[Errno 10048] … only one usage of each socket address`.

**Why:** a Fox server started on Oct 30 was still running (PID 22532), holding port 8765.

**Fix:** stop the old server, then start the new one. Nothing in the code changed.

**Spec:** `Stop-Process -Id <pid>`. Find the pid with `Get-NetTCPConnection -LocalPort 8765 -State Listen`.

**Status:** fixed.

---

## 3. "hello" seemed to get no reply

**What happened:** you sent "hello" and nothing seemed to happen.

**Why:** the reply did arrive, after 36 seconds. The session was on gemini-lite (free tier), and that one call took 36 s. The TUI shows nothing while a model is thinking, apart from a small ● in the sidebar, so a slow model looks broken. The same happens during rate-limit backoff: the server prints "Rate limited, waiting 4s" only in its own terminal.

**Fix:** while the open session is working, the last line of the conversation now shows a spinner and a timer, e.g. `◓ working · 1m05s · 1 executor running`. It disappears when the session goes idle, needs you, or ends. A slow model now looks busy, not broken.

**Spec:**
- `tui/internal/ui/app/app.go`:
  - `working map[sessionID]time.Time`. `sync()` adds a session the moment its status becomes `Working` and removes it when it stops, so the timer counts from when this stretch of work began. The store stays clock-free.
  - `statusLine()` returns the spinner (`◐◓◑◒`, one frame per second), `clock()` (`12s`, `1m05s`) and the number of running/needs-approval executors. It's hidden in side-chat drafts and executor views.
  - The transcript gets one row less when the line shows, so nothing is pushed off.
  - `Update` schedules a 1-second `tea.Tick` (`tickMsg`) only while some session is working. When everything is idle, no ticks run.
- Verified by a throwaway flow test: after 65 s with one executor running it showed `◓ working · 1m05s · 1 executor running` on the last body row, and it was gone after `session_ended`.
- Still open (server): a `model_retry {task_id, model_key, reason, wait_s, attempt}` event from each provider's `_create_with_retry`, so the line can say "rate limited, retrying in 4s" instead of only "working".

**Status:** fixed, not verified live (server retry event still open).

---

## 4. Clicking a model in the picker didn't select it

**What happened:** in the model picker (ctrl+p), clicking a model did nothing.

**Why:** the picker only handled the keyboard (↑/↓ then enter). A click inside the box was ignored, and a click outside just closed it.

**Fix:** clicking a model now picks it. Clicking a model with no key opens the vault, the same as pressing enter on it.

**Spec:**
- `tui/internal/ui/modelpicker/modelpicker.go`: the lines are now built by `body(models) ([]string, []int)`, which returns every screen line plus which model row (or -1) each line belongs to. Each element is split on `\n` first, because the 3-line filter box is a single string.
- New `Press(y, models)`: subtracts 1 for the top border, looks up the row and calls `choose()`, which is shared with enter.
- `tui/internal/ui/app/app.go` `click()`: a click inside the picker is passed to `picker.Press` with box-local coordinates.
- Verified by a throwaway test: clicking each of 3 rows returned the right model, or the vault for the no-key model.

**Status:** fixed, not verified live.

---

## 5. Picking a model didn't change the current session

**What happened:** you picked nemotron-super while in a gemini-lite session, and the chip still said gemini-lite.

**Why:** the server fixes a session's model when the session starts (`run_agent` takes `model_key` once; `agent.py` even says so), and there's no command to change it afterwards. The pick was silently saved for the *next* session only.

**Fix:** the TUI now says what happens: "this session stays on gemini-lite · ctrl+n starts one on nemotron-super". Actually switching a running session's model is not done.

**Spec:**
- `app.go`: `pickResult()` sets that message when the active session's model differs from the pick.
- Proposed server change: a `set_session_model {session_id, model_key}` command. The agent loop would swap providers before its next call, rebuilding the system prompt (it names the model) and checking the history works with the new provider.

**Status:** open (server change needed).

---

## 6. An expired API key killed the session; had to ctrl+n

**What happened:** OpenRouter answered `401 API key expired`, and the session ended as failed. Even after fixing the key you had to start a new session and lost the conversation.

**Why:** providers retry only temporary errors (429/502/503). Anything else was passed up out of the agent loop, `server.py` caught it, and the session ended. The conversation exists only in memory inside the loop, so it was lost.

**Fix:** if a model call fails with something you can fix (bad key, no credits, model removed, rate limit, provider down), the session now pauses and tells you what to do. When you send any message it builds the provider again (so a key you just fixed is used) and retries the same call, keeping the history.

**Spec:**
- `loom/calls.py`:
  - `model_error_kind(error)` reads `status_code` (OpenAI/Anthropic) or `code` (Gemini): 401/403 → `key`, 402 → `credits`, 404 → `model`, 429 → `rate_limit`, ≥500 → `provider`, anything else → none.
  - `generate_or_pause(...)` wraps `timed_generate`. On a fixable error it emits `model_error {task_id, model_key, kind, message}`, waits on `injection_queue.wait_for_message(task_id)`, adds your message to history, rebuilds the provider with `get_provider(model_key)` and retries. It returns `(provider, response)`. With no queue, an unfixable error, or the session closed while waiting, it raises the original error as before.
- `loom/agent.py`: uses it, with the queue only when `keep_alive` (top-level chat). Executors still fail fast so the orchestrator can retry or reassign them.
- `loom/orchestration/orchestrator.py`: uses it for the orchestrator's own calls.
- `loom/events.py`: `model_error` added to `EVENTS`.
- TUI: `protocol.ModelError` and `ModelErrorPayload`. `state` adds an error entry with recovery steps (e.g. "nemotron-super rejected the API key. Fix it in the vault (ctrl+k), then send any message to retry.") and sets the session to needs-you. `human_message_injected` sets it back to working.
- Tests:
  - `tests/test_calls.py`: 7 new tests (error kinds; pause, then retry with a fresh provider; no queue; unfixable error; closed while paused).
  - `TestModelErrorPausesUntilAMessageArrives` in `tui/internal/state/store_test.go`.
  - Python: 259 pass.
- **Needs a server restart to take effect.**

**Status:** fixed, not verified live.

---

## 7. Key looked "expired again" though it was set to never expire

**What happened:** after you put in a new never-expiring key, two orchestrator sessions failed with `401 API key expired` again.

**Why (most likely):**
- The key in `.env` is fine. OpenRouter's key-info call reports it valid with `expires_at: null`, and a 1-token test request with it succeeded.
- It worked at 21:13, the server was restarted at 21:23, and it failed at 21:24. So the restarted server was sending a different, older key.
- `providers/__init__.py` called `load_dotenv()` with defaults, which never overrides a variable that already exists in the environment. A stale `OPENROUTER_API_KEY` in the terminal that launched the server would win over `.env`.
- Not confirmed: reading the server's environment needs `psutil`, which isn't installed. No profile or Windows setting sets the variable.

**Fix:** the server now always takes keys from `FOX_HOME/.env`, overriding anything already in the environment, which matches the rule that keys live in `.env`.

**Spec:**
- `loom/providers/__init__.py`: `load_dotenv(FOX_HOME / ".env", override=True)` (imports `FOX_HOME` from `paths`).
- Tests patch `os.environ` after import, so they're unaffected (259 pass).

**Status:** fixed, not verified live.

---

## 8. Replies showed raw `**` and backticks

**What happened:** agent replies showed markdown symbols literally: `**Root files:**`, `` `README.md` ``.

**Why:** the transcript printed the reply text as plain text.

**Fix:** agent replies are now drawn as markdown: bold is bold, code is amber, bullets are red dots with aligned wrapping, and so on. It's a small renderer written for this, not a library, so it keeps the Fox colours.

**Spec:**
- New `tui/internal/ui/transcript/markdown.go`, `markdown(theme, text, width)`:
  - `**bold**`
  - `` `code` `` → new `theme.Code` (amber `#e8a87c`)
  - `*italic*`, only when the `*` isn't right after a letter or number, so `2*3*4` is untouched
  - `[text](url)` → the text, underlined
  - `#` headings → bold red
  - `-`/`*`/`+` bullets → red `•`, with wrapped lines aligned under the text
  - `1.` numbered lists
  - `>` quotes → grey with a `│` gutter
  - `---` rules
  - fenced code blocks → amber with a `│` gutter, tabs as spaces, long lines cut with `…` rather than wrapped
- `__bold__` is deliberately not supported, so `__init__.py` keeps its underscores.
- Used for `AgentEntry` in `transcript.go`.
- Not handled: markdown tables.

**Status:** fixed, not verified live.

---

## 9. Sidebar width couldn't be changed

**What happened:** the sidebar was a fixed width.

**Fix:** drag the `│` divider between the sidebar and the conversation. It turns red while you drag, and the width is remembered.

**Spec:**
- `tui/internal/ui/layout/layout.go`:
  - `Compute(width, height, sidebarPreferred, composerHeight)`.
  - New `SidebarWidth(width, preferred)`: 0 means automatic (width/4, between 24 and 34). The sidebar is at least 20 wide, the conversation keeps at least 40, and the sidebar is hidden below 70 columns.
- `app.go`:
  - A click on `frame.Divider` starts `resizing`.
  - `motion()` sets `sidebarW` from the mouse X position.
  - `release()` stops and calls `Options.SaveSidebar`.
- `tui/internal/config/config.go`: new `sidebar_width` in `%AppData%\fox\tui.json`.
- `cmd/fox/main.go` passes it in and saves it.
- Known weak spot: the divider is 1 column wide, and the terminal doesn't report hover, so there's no "draggable" cue.

**Status:** fixed, not verified live.

---

## 10. Side threads needed you to type the question before ctrl+t

**What happened:** ctrl+t only worked if you'd already typed the question in the box, which is backwards.

**Fix:**
- ctrl+t now opens a side chat at any time. Type the question and press enter to start it, or esc to cancel.
- If you first drag over some text in the conversation, ctrl+t opens the side chat about that text: it's shown under "ABOUT" and sent along with your question.

**Spec:**
- `transcript/selection.go`:
  - mouse press, drag and release select text in content coordinates (auto-scrolling past the edges)
  - the selection is highlighted with `theme.Selection`
  - `Selection()` returns plain text with styling and `┃`/`│` gutters stripped
  - the selection is cleared when the width changes or you switch session
- `app.go`:
  - `sideDraft{parent, quote}`
  - `openSide()` (ctrl+t)
  - `startSide(text)` sends `start_session {mode: agent, parent_session_id}` with task = question + `"\n\nThis is about this part of the conversation:\n> …"`
  - `draftView()` explains what a side chat is
  - esc cancels the draft, or clears the selection
  - the hints change by context
- `sidebar.Title()`: uses only the first line of the task, so the quote doesn't fill the title.
- Verified by a throwaway flow test: two selected bullets came out as clean text, and the right `start_session` was sent.
- Not done: copying the selection to the clipboard. Shift+drag still does a normal terminal selection in Windows Terminal.

**Status:** fixed, not verified live.

---

## 11. The agent said it can't spawn subagents

**What happened:** you asked for 2 subagents, and the agent said it couldn't and did the work itself.

**Why:** the session was in **agent** mode, which only has bash, file, todo and memory tools (`loom/agent.py` `ALL_TOOLS`). Delegation (`delegate_task`) exists only in **orchestrator** mode. The agent was telling the truth.

**Fix:** start with `fox.exe --orchestrator`. With that, spawning 2 subagents worked.

**Then added:** a mode toggle, so the flag isn't needed. **shift+tab**, or clicking the mode word next to the model chip under the input box, switches new sessions between `agent` and `orchestrator`.
- The chip shows the open session's mode, or the mode for the next new session when none is open.
- Inside a session it says "this session stays orchestrator · ctrl+n starts a new agent session", because a running session can't change mode.

**Spec:**
- `tui/internal/ui/composer/composer.go`:
  - `SetMode`, `ToggleModeMsg`, `modeView()`
  - the footer is `<hint> … <mode>  ▸ <model> ▾`
  - `Press` maps the mode word to `ToggleModeMsg` and the model chip to `OpenPickerMsg`
- `app.go`:
  - `toggleMode()` flips `opts.Mode`, which is what `start_session` uses
  - `modeLabel()`
  - shift+tab binding
- `splash`: the hint line now mentions `shift+tab mode`.
- `--orchestrator` still works and sets the starting mode.
- Verified:
  - shift+tab flipped the mode
  - the next `start_session` carried `mode: orchestrator`
  - in the composer, a click on the mode word toggled it, a click on the model opened the picker, and a click on the hint only focused the box

**Status:** not a bug; mode toggle added, not verified live.

---

## 12. Couldn't talk to a subagent directly

**What happened:** executors ran fine, but there was no way to open a chat with one.

**Why:** the server already supported it (`human_message` takes a `task_id`, which goes to that executor's own queue, and the executor reads it every turn). The TUI just never offered it.

**Fix:** click an `exec · …` row in the sidebar to open that executor's chat:
- what the orchestrator asked it to do
- everything it did
- its status
- a box to message it
- esc goes back to the orchestrator

After an executor finishes, its chat is read-only, because its loop has ended and nothing would read the message.

**Spec:**
- `sidebar`: `SelectMsg{SessionID, TaskID}`, task rows activate, `Refresh(store, active, task)`, `isActive(row)` highlights the selected executor row.
- `transcript`:
  - `Sync(sess, task)`
  - `renderTask()`: header "orchestrator → exec t1 · lane" plus the description, the executor's entries (labelled "exec"), then a status line (working / reported / failed)
  - `blocks()` is shared with the main view
- `state.AddUserMessage(sessionID, taskID, text)`.
- `app.go`:
  - `activeTask`
  - `sendToTask()` sends `human_message {session_id, task_id}`
  - `taskFinished()` (done, failed, cancelled, escalated) blocks sending
  - header "exec t1 · from …", the executor's model on the chip, placeholder and hint text
  - esc returns to the session
- Verified by a throwaway flow test: the right `human_message` was sent, "sending" cleared on the echo, and sending was blocked after done.
- Open: talking to an executor *after* it finishes needs the server to keep finished executors alive.

**Status:** fixed, not verified live.

---

## 13. Dragging a session to pop it out did nothing

**What happened:** dragging a row to the right edge didn't open a new window or tab.

**Why (found by testing):**
- The receiving side works: a test attached to your real orchestrator session the way a popout does and rendered it fine.
- The opening side had two problems:
  - It always created a separate console window rather than a Windows Terminal tab, and a failing child's window closed before you could read the error.
  - Dragging "+ new session" did nothing at all, because that row has no session to attach.

**Fix:** inside Windows Terminal, a popout now opens as a new tab in the same window. A failed tab stays open, so errors are visible. Outside Windows Terminal it still opens a console window. Dragging "+ new session" opens a blank fox.

**Spec:**
- `tui/internal/platform/popout_windows.go`: if `WT_SESSION` is set and `wt.exe` is found (on PATH, or in `%LOCALAPPDATA%\Microsoft\WindowsApps`), it runs `wt -w 0 new-tab <fox.exe> --attach <id>…`. Otherwise it starts `fox.exe` with `CREATE_NEW_CONSOLE`.
- `sidebar.popout()`: the new-session row returns a popout with no `--attach` args.
- If it still fails: no red drop zone while dragging means the terminal isn't sending drag motion; a drop zone but no tab means the error is shown in the hint line.

**Status:** fixed, not verified live.

---

## 14. Session ended while I was still typing a follow-up

**What happened:** in an orchestrator session ("Take a look at the project…", Torvec workspace), the summary arrived and the session immediately showed ✓ done and "this session has ended · ctrl+n starts a new one". The follow-up you were typing ("spawn 2 subagents…") couldn't be sent.

**Why:**
- Orchestrator mode is one-shot. In `loom/orchestration/orchestrator.py` `run_orchestrator`, when the model replies with no tool calls and no executors are running, the loop `break`s. The server then sends `session_ended` (status done).
- Here that happened 14 seconds after the session started (16:03:50 → 16:04:04 UTC). Only the session's first task was ever going to be handled.
- Agent mode doesn't do this: with `keep_alive=True` it waits on `injection_queue.wait_for_message(None)` for your next message.
- So the two modes behave differently for the same "model finished talking" moment.
- The TUI did keep your typed text (submit restores it when the session has ended), but there was nowhere to send it.

**Fix:** the orchestrator now waits for your next message instead of ending, the same way agent mode does. When it has answered and no executors are running, the session goes idle (○ in the sidebar). Your next message continues the same conversation, keeping its history, shared memory and earlier executor results. The session only ends when it's closed deliberately (`end_session`) or the server stops.

**Spec:**
- `loom/orchestration/orchestrator.py` `run_orchestrator`, in the `not response.tool_calls` and `not run.running` branch:
  - with no `injection_queue` (CLI use), it still `break`s as before
  - otherwise it adds the reply to history as an assistant turn (`response.text or "(no reply)"`, with `raw`)
  - it blocks on `injection_queue.wait_for_message(None)`; `None` (session closed) → `break`
  - otherwise it adds the messages with `history.add_human_messages` and `continue`s
- No TUI change needed: the session stays running and shows as idle.
- Tests in `tests/test_orchestrator.py`:
  - `test_a_finished_answer_waits_for_the_next_message`: the second request sees the first answer as an assistant turn, then your message.
  - `test_without_a_queue_a_finished_answer_still_ends_the_run`.
  - `test_injected_message_reaches_the_orchestrator` now closes its queue, because the orchestrator no longer ends by itself.
  - Python suite: 262 pass.
- **Needs a server restart to take effect.**
- Side effect: orchestrator sessions now stay open until ended. So the TUI gained **ctrl+x, pressed twice**, to end the open session.
  - The first press warns "press ctrl+x again to end this session". Any other key cancels it.
  - The second press sends `end_session {session_id}`. The server closes the session's queue and approvals, the session ends, and `session_ended` arrives as usual.
  - Spec: `app.endSession()` with `confirmEnd`, reset in `key()` on any other key; refused on a session that's already done or failed.
  - Verified by a throwaway flow test: once warns, an other key in between resets, twice sends exactly one `end_session`.

**Status:** fixed, not verified live.

---

## 15. Agent forgot its own last reply on every follow-up

**What happened:** found while fixing #14, not reported. In agent mode, a follow-up message was sent to the model without the model's previous reply, so the model saw your two messages back to back and not what it had said in between.

**Why:** in `loom/agent.py` `run_agent`, when the model replied with text only (no tool calls), the keep-alive branch went straight to waiting for your next message. Assistant turns were only added to history when they had tool calls, so a plain text reply was shown to you (`agent_turn`) but never stored in the conversation. Some providers also reject two user turns in a row.

**Fix:** the reply is now added to the history before waiting, so the model sees the whole conversation on a follow-up.

**Spec:**
- `loom/agent.py`, keep-alive branch: `history.add(Turn(role="assistant", text=response.text or "(no reply)", raw=response.raw))` before `injection_queue.wait_for_message(task_id)`.
- New `tests/test_agent_chat.py`, `test_the_agent_remembers_its_own_reply_on_a_follow_up`: the follow-up request is exactly user → assistant ("It is a shop app.") → user. Checked that this test fails with the fix removed and passes with it.

**Status:** fixed, not verified live.

---

## 16. Executor chat opened, but couldn't send it anything

**What happened:** in an orchestrator session that spawned 2 executors (STATUS.md and PLAN.md, Torvec), clicking an executor opened its chat. But sending a message was refused with "this executor has finished · esc goes back to the orchestrator".

**Why:**
- The TUI did what #12 built, and the design is wrong. An executor is a short-lived worker: its loop ends the moment it calls `report`.
- Here t2 ran 19:09:11 → 19:10:04 and t1 ran 19:09:11 → 19:10:19 (UTC), about a minute each. No message to either was ever sent.
- So an executor's chat is only live for the minute or so while it works. By the time you open it, it's almost always finished.
- Three things in the code make it this way:
  - `loom/orchestration/dispatch.py` `_execute` runs `run_agent` with `stop_when=lambda: collector.done`, so `report` ends the loop.
  - `start_task` releases the executor's file claims as soon as it returns (`claims.release(task.id)`).
  - The executor's conversation history lives only in memory inside that call, so it's gone afterwards.

**Fix:** not decided yet. Options:

- **A. Follow-up chat (TUI only, works now).** Messaging a finished executor starts a new side chat (agent mode, parent = the orchestrator session). Its first message bundles the executor's task, its report, the files it changed and your message. It's a fresh agent, not the same memory, but it can re-read the files, which hold the real state.
  - Spec: in `app.sendToTask`, when `taskFinished`, call `startSide` with a quote built from `Task.Description`, `Task.Report` (outcome, changes, validation) and your text. The sidebar shows it under the session as `follow-up · exec t1`.
- **B. Keep executors alive after they report.** The executor reports (the orchestrator gets the result as now), then waits for messages like a chat session.
  - Problems: it would hold its file claims while idle, blocking other tasks on the same files (or claims would need releasing and re-acquiring). The orchestrator wouldn't know about changes made in follow-ups. Every idle executor keeps a thread parked.
- **C. Resume the finished executor.** A server command (e.g. `continue_task`) re-runs that executor with its original history plus your message, under the same task id, lane and scope, until it replies. Then it tells the orchestrator what changed.
  - This needs the exact history saved, which is Phase 4 (history as events). Rebuilding it from tool-call events is lossy: it drops provider `raw` blocks, which Gemini needs.

**Decision (2026-11-02): option C.** A finished executor doesn't sit idle holding a thread and its file claims. When you message it, it's re-run under the same task id, lane and scope, starting from its exact saved history plus your message. Afterwards it lets go of everything again.

**Spec (planned, part of Phase 4):**

1. **Save every conversation exactly (Phase 4 core).**
   - `History.add` emits `history_appended {task_id, turn}`, with the whole `Turn` serialised: role, text, tool calls, tool results and `raw`.
   - `History.replace_with_summary` emits `history_compacted {task_id, summary}`.
   - A new `History.rebuild(events, task_id)` returns the last compaction plus every turn after it, for that one task.
   - `raw` must be stored byte-for-byte. Providers need their own blocks sent back unchanged (Gemini's thought signatures, Anthropic's thinking blocks), and the prompt cache only hits on an identical prefix.

2. **The server can reach the orchestrator's live run.**
   - Today the file claims, task registry and inbox live only inside `run_orchestrator`'s local `_Run`.
   - `run_orchestrator` hands its `_Run` to the session through a callback (e.g. `on_run=session.attach_run`), so the server can claim files and post results for that session.

3. **New command `continue_task {session_id, task_id, content}`.**
   - Refused, with the reason sent back as an `error` event, if:
     - the task is still running (send a normal `human_message` instead), or
     - it never existed.
   - Re-claims the task's `scope` with the run's `FileClaims`. If another running task holds one of those files: "STATUS.md is busy (t3 is writing it), try again when it finishes". Nothing waits idle.
   - Sends `task_status_changed {status: "running"}` and starts a thread, using the same admission as before (lane's tools and mode, `ask_orchestrator`, `report`).
   - `run_agent` gains a `history=` parameter so it starts from `History.rebuild(...)` with `[Message from human]: <content>` added, instead of a fresh `History(task)`.
   - It stops when the model replies without calling tools (it answered you) or calls `report` again (it made changes).
   - Then:
     - its claims are released
     - status goes back to `done`, with the new report if it reported again, otherwise the old one
     - its scope audit runs as usual
   - The orchestrator is told on its next turn, through the run's inbox: `[follow-up] t1 changed STATUS.md: …`. It isn't woken up just for this, so a follow-up costs no orchestrator call.

4. **TUI.**
   - In a finished executor's chat, the box says "message this executor (it picks up where it left off)".
   - `app.sendToTask` sends `continue_task` instead of refusing, and the chat shows `◐ resumed` while it runs.
   - New protocol command `ContinueTask`.
   - Executors that are still running keep using `human_message` as now.

5. **Tests:**
   - a rebuilt history equals what the executor last sent, including `raw`
   - continuing a finished task re-claims and then releases its scope
   - a busy scope is refused without starting
   - the orchestrator sees the follow-up note on its next turn
   - a running task can't be continued

**Order:** build this after the process-per-session pivot (A), together with Phase 4. Under A, each session's orchestrator, claims and executors live in that session's own worker process. So `continue_task` is routed from the hub to the worker, which already owns the run, and step 2 above (handing `_Run` to the server) becomes "the worker handles it locally". Building C before A would mean writing that plumbing in `server.py` and then moving it into `worker.py`.

**Status:** open. Option C chosen; built after pivot A, as part of Phase 4.

---

## 17. The look was tacky (bright red on black); wanted a clean, pi-like theme

**What happened:** the bright red (`#e0362c`) on pure black, with red borders, red dividers and red labels everywhere, looked loud rather than polished. You wanted a clean, flat background like pi's, a blocky pixel wordmark, and a calmer logo colour.

**Fix:** two themes, picked from mockups:
- **light** (the new default): black on light grey.
- **ochre**: yellow ochre on dark grey.

Both share one cleaner design:
- One flat background everywhere, with hairline dividers.
- The accent colour only on small marks: wordmark, active-row marker, bullets, list numbers, spinner, model-chip arrow.
- Neutral grey borders, including the input box and executor cards.
- Your messages in a slightly tinted block instead of a thick red bar, with no "you"/"fox" labels.
- Quieter lowercase labels (`projects`, `ready`, `no key`, `about`).
- A separate alert colour for "needs you", failures, denials, errors, approvals and "disconnected", so attention still stands out (even in the light theme, where the accent is near-black).
- A pixel `FOX` wordmark: large on the new-session screen, small with `fox <version> · multi-agent coding harness` at the top of each conversation.

**Spec:**
- `tui/internal/ui/theme/theme.go` (rewritten):
  - `Palettes` map with `light` and `ochre`. Each has Background, Selection, Ink, Dim, Faint, Line, Edge, Accent, UserBg, Code and Alert.
    - light: `#d9d8d4` bg (darkened from `#e8e7e4` on 2026-11-02 because it was too light; the selection, user-block, line, edge, dim and faint greys moved with it, and faint is `#7a7873` for 3.1:1 contrast), `#1c1c1c` ink, `#141414` accent, `#7d5c1d` code, `#b23b2e` alert.
    - ochre: `#1e1e1e` bg, `#d9d6cf` ink, `#d4a24c` accent, `#b4c0cc` code, `#d0614f` alert.
  - `New(name, background)`: an unknown name falls back to `light`, and `background` still overrides the palette's.
  - New styles `Faint`, `Warn`; colours `Primary`, `UserBg`, `Alert`. `Badge` and `Red` are gone.
  - `Box(focused)` uses Edge, or Dim when focused. It's never the accent.
- Components:
  - Every alert-type use of the old red now uses `Warn`/`Alert`: sidebar `!`, `needs you`, `failed`, `✗`; transcript denied, error and failed; approval border and title; picker `key failed`; vault `✗ failed`; header `disconnected`.
  - User entries: `UserBg` block, `sending…` in faint underneath.
  - Agent entries: plain markdown, no label.
  - Tool lines in faint.
  - Markdown headings bold ink.
  - Live executor cards get a Dim border instead of red.
- `app.View` sets `ForegroundColor` to the theme's ink as well as `BackgroundColor`, and the composer sets `Cursor.Color`. Unstyled text and the cursor then follow the theme instead of the terminal's own colours, which matters for the light theme in a dark terminal.
- `tui/internal/ui/splash/splash.go`:
  - The wordmark is one 5×17 bitmap.
  - `Large()` draws it with `██` per pixel, for the splash.
  - `Small()` packs two pixel rows into one terminal row with `▀ ▄ █`, giving 3 rows for the conversation banner.
  - `Banner()` is the wordmark plus title, shown via `transcript.SetBanner`.
- Setting:
  - `tui.json` gains `"theme": "light" | "ochre"`.
  - `fox --theme ochre` switches and saves it. An unknown name is refused before connecting: `unknown theme "neon", choose light or ochre`.
- Checked by rendering the real screens (splash, session with an executor and working line, model picker, approval) for both themes to ANSI, converting to HTML and screenshotting. Both match the mockups.
  - In the browser preview, `◐` drew one cell wide on an executor card's first line. That's a browser font artifact; Fox and terminals count it as one cell.
- **Font:** a terminal app can't choose its font; the terminal does (Windows Terminal: Settings → your profile → Appearance → Font face). Smoother monospace options that suit this look: JetBrains Mono, Geist Mono, Commit Mono, Iosevka. Cascadia Code, Windows Terminal's default, is also fine. Open idea: ship a Windows Terminal profile "fragment" for Fox that sets the font and colours.
- Not done: switching theme while Fox is running (you restart with `--theme`, or edit `tui.json`).

**Status:** fixed, not verified live.

---

## 18. "Project" vs "session" unclear; "new session" sat in the list like a project

**What happened:** the sidebar showed `+ new session` as a row at the bottom of the list, outside every project, as if it were a sibling of the projects. But a project holds many sessions. You wanted the clearer structure of the Claude app.

**Why:**
- The sidebar groups sessions by workspace path, so "project" already means "a folder".
- But "new session" was drawn as a list row rather than an action on a project.
- A new session also can't go to a chosen project: the server has one workspace for everything (`--workspace`).
- Smaller bug: the server reports both `…\Desktop\fox-fixture` and `…\desktop\fox-fixture`. Windows paths are case-insensitive, but the sidebar compares them exactly, so one folder can become two projects.

**Proposed definitions:**
- **Project**: a folder on disk. Its identity is the normalised absolute path (cleaned, and lowercased on Windows); its name is the folder name.
- **Session**: one conversation with one top-level agent (agent or orchestrator mode) in exactly one project. It lives on the server and survives closing the window.
- **Executor**: a worker an orchestrator starts inside a session for one task. Not started by you.
- **Side chat**: a session branching off another one. Same project, sees the parent's context, doesn't change it.
- **Window**: a TUI view attached to some sessions. A view, not data.

**Proposed sidebar:**
- `✦ new session` becomes a top-level action, plus a `+` (or **n**) on each project row.
- Projects and their sessions are sorted by recent activity, and old finished sessions fold away.
- Executors and side chats stay nested under their session.

**Depends on:**
- **TUI only:** moving "new session" out of the list, the `+` on project rows, path normalisation.
- **Needs pivot A:** starting a session in another project, and listing a project's past sessions (`list_projects`/`list_sessions`).

**Status:** open. Definitions proposed. Waiting on decisions: is a side chat a full session? should the top "new session" use the current project or ask? should old sessions fold away?

---

## 19. Tool-call traces cluttered the conversation

**What happened:** every tool call was a line of its own (`→ run_bash_command(pwd && echo …) · exit 1: 'pwd' is not recognized…`). Runs of failing commands filled the screen.

**Fix:** each run of consecutive tool calls is now folded into one quiet line, e.g. `▸ 3 tool calls · run_bash_command, list_directory · 2 failed`.
- Clicking that line opens it (`▾`) to show every call and result, with failures in the alert colour. Clicking again closes it.
- **ctrl+r** opens or closes every group at once.
- Opening a group doesn't move the view.
- Executor cards in the main view still show their last two actions.

**Spec:**
- New `tui/internal/ui/transcript/trace.go`:
  - `collect()` gathers a run of tool-call/result/denied entries for the current view (it stops at anything else).
  - `failed()` flags denied calls, `error:` results and non-zero `exit N`.
  - `traceBlock()` renders the summary line (count, distinct tool names, failed count) and, when open, the calls.
  - `join()` concatenates blocks and records which content line holds each group's summary (`toggles`).
- `transcript.go`:
  - `blocks()`, `render()` and `renderTask()` return `[]block{text, toggle}`.
  - Each group's key is `session|task|first entry index`, which is stable because entries only get appended.
  - Open state lives in `open` / `expandAll`.
  - A `dirty` flag re-renders without the "jump to bottom" that a cache reset causes.
- `selection.go` `Press`: a click on a summary line toggles it instead of starting a selection.
- `app.go`: ctrl+r calls `transcript.ToggleAll()`.
- Verified by a throwaway flow test with your screenshot's two failing `run_bash_command` calls plus a `list_directory`:
  - collapsed showed `▸ 3 tool calls · run_bash_command, list_directory · 2 failed` with no commands visible
  - a click expanded all three, and a second click collapsed them
  - ctrl+r expanded everything
- Later: animation for the line while tools run.

**Status:** fixed, not verified live.

---

## 20. The model ran POSIX commands (`pwd`, `ls -la`) that fail in Windows `cmd`

**What happened:** in a Torvec session the agent ran `pwd && echo … && ls -la` and `cd && … ls -la "$HOME"`. Both failed with `'pwd' is not recognized` / `'ls' is not recognized`.

**Why:**
- `sandboxd` runs every command as `cmd /C <command>` (`loom/sandbox/sandboxd/main.go:86`).
- The system prompt (`loom/agent.py` around line 61) only says "You may be on Windows (cmd/PowerShell)". It's vague, and it names PowerShell even though commands never run there. So the model guessed POSIX.
- The orchestrator's prompt said nothing about the shell at all, and the tool itself was described as "Execute a bash command".

**Fix:**
- One shell note, `SHELL_NOTE`, lives next to the code that runs commands (`loom/sandbox/sandbox_client.py`). It says commands run in `cmd.exe` as `cmd /C`, lists cmd commands to use and POSIX ones to avoid, shows how to call PowerShell, says each command starts in the workspace (a `cd` doesn't carry over), and states the 30 s timeout and 8000-character output cap.
- Both the agent prompt and the orchestrator prompt include it, so executors and the orchestrator get the same words.
- The `run_bash_command` tool description now says it runs `cmd.exe`, not bash. The tool name is unchanged, so permissions and the TUI are unaffected.
- The text is fixed, not detected per run: the shell is set by `sandboxd`, which always uses `cmd`, not by the OS. A fixed text also keeps the cached prompt prefix stable.
- Not done: running commands through PowerShell or Git Bash instead.

**Spec:**
- `loom/sandbox/sandbox_client.py`: `COMMAND_TIMEOUT_SECONDS = 30`, `SHELL_NOTE`; `CLIENT_READ_TIMEOUT` is now `COMMAND_TIMEOUT_SECONDS + 15` (still 45).
- `loom/agent.py`: imports `SHELL_NOTE`; the vague Windows line is replaced by "It runs Windows cmd.exe; see Shell below" plus the note; `BASH_TOOL` descriptions say `cmd.exe`.
- `loom/orchestration/orchestrator.py`: `SYSTEM_PROMPT` ends with `SHELL_NOTE`.
- `tests/test_shell_prompt.py`: both prompts carry the note; the old line is gone; the tool says `cmd.exe`; the note's numbers match the client constants; `sandboxd`'s Go timeout is still 30 s.

**Status:** fixed, not verified live. 309 Python tests pass.

---

## 21. A session started in one TUI window didn't show up in another

**What happened:** one server (workspace `Torvec`), two TUI windows open (one light, one ochre). You started a session in the first window. It never appeared in the second window's sidebar. The sidebar is meant to be one shared view of every project and session on the server, whichever window started them.

**Why:**
- The server side is already there (pivot A). The hub sends a `session_status` message to **every** connected window whenever any session starts or changes state (`_broadcast_status`, `loom/server.py`). It also answers `list_projects` and `list_sessions` from `fox.db`.
- The TUI throws all three away. `Store.Apply` returns early on `session_status`, `projects` and `sessions` (`tui/internal/state/apply.go:19`). This was done on purpose in commit `35b1250` as a stopgap: before it, a status broadcast for someone else's session created an empty, broken session in the sidebar.
- So each window's sidebar only lists sessions **that window** started or attached to. A window never asks the server what exists.
- Separately, the per-session events (messages, tool calls) only go to windows that subscribed to that session (`subscribers`, set by `start_session`/`attach_session`). That part is correct: a window shouldn't receive every session's full stream. It should list the session, and attach when you open it.

**Fix:**
- **Every window knows every session.** On connect the TUI asks the server for `list_sessions`. Every session in `fox.db` (live or finished, any project, side chats included) shows up in the sidebar as a placeholder: title, project, mode, model and status, but no conversation yet.
- **The list stays live.** When the server announces a session's status (`session_status`, sent to every window), a session this window hasn't seen gets a placeholder, and a placeholder's status dot updates. A session this window has open is left alone: its own events are more precise than the server's summary.
- **Open loads it.** Selecting a placeholder sends `attach_session` (once). The transcript says "loading this session…" until the full session arrives; from then on this window gets that session's live events like the window that started it. Typing into a placeholder before it loads keeps your text and says "still loading this session".
- **No more empty broken sessions.** A placeholder is marked as not loaded, so the problem `35b1250` worked around can't return.
- **One folder, one project.** Sessions are grouped by a normalised path (cleaned, lowercased on Windows), so `Desktop\fox-fixture` and `desktop\fox-fixture\` are one project. This was the small path bug in #18.
- **Server:** the status announcement now includes the session's task (for the row title) and permission mode. `list_sessions` reports a live session's current status (`idle`, `needs_approval`, …) instead of the database's plain `running`.

**Spec:**
- `loom/server.py`: `_broadcast_status` adds `task` and `permission_mode`; `list_sessions` overwrites `status` with the hub's in-memory status for live sessions. `tests/test_hub.py`: the broadcast carries a task; a live idle session lists as `idle`.
- `tui/internal/protocol`: command `ListSessions`; payloads `SessionSummary` (used for both `session_status` and listing rows) and `SessionsPayload`.
- `tui/internal/state`:
  - `Session.Loaded`. Set by any per-session event and by `attached`; never by a status or listing.
  - `Apply`: `session_status` goes to `summarize`, `sessions` to `applySessions`; `projects` is still ignored (sessions are enough to build the projects).
  - `summarize` fills a not-loaded session from a summary; `serverStatus` maps `running/idle/needs_approval/done/failed` to the sidebar's states.
  - `applySessions` adds the listed sessions oldest first, then keeps any sessions this window already had that the listing didn't include.
  - `Projects` groups by `workspaceKey` (clean + lowercase on Windows).
  - Tests: `TestStatusOfAnotherSessionAddsAStub` (replaces `TestStatusOfAnotherSessionAddsNothing`), `TestStatusLeavesALoadedSessionAlone`, `TestAttachedFillsAStub`, `TestListingAddsStubsOldestFirst`, `TestProjectsMergeSpellingsOfOneFolder`.
- `tui/internal/ui/app`: `Init` also sends `ListSessions`; `selectSession` returns a command and sends `AttachSession` for a not-loaded session (tracked in `attaching` so it's sent once); `submit` refuses to send to a not-loaded session.
- `tui/internal/ui/transcript`: "loading this session…" for a not-loaded session; `Loaded` is part of the render cache key.

**Not done:**
- Every past session in `fox.db` is listed, with no folding of old finished ones yet (part of #18's layout work).
- If a window loses its connection it doesn't reconnect, so it stops seeing new sessions (same as before).

**Status:** fixed, not verified live.

---

## 22. Fox needs the human in the browser: handing a page over

**What happened:** not a bug report but a feature you asked for. Some steps on a page must not or cannot be done by an agent: signing in, card details, one-time codes, CAPTCHAs, picking a file from outside the project. You wanted Fox to open the browser window at exactly the spot where your action is needed, not to show a permission box.

**First version (replaced):** the window came to the front wherever the page happened to be, and the TUI showed a modal "fox needs you … [enter] done [esc] skip" box. That was still a permission box, and you had to go back to the terminal to finish.

**Fix (second version):**
- **The window opens at the spot.** `Actions.begin_handoff` (`loom/browser/actions.py`):
  - shows the window;
  - finds the target: the element Fox stopped at (the password or card field it refused to type into, or the element number the agent passed to `browser_ask_human`), else the first empty password, card or code field, or the CAPTCHA;
  - scrolls it to the middle, puts the cursor in it, and draws a ring around it with the rest of the page dimmed;
  - turns off Fox's file-picker capture so the real file dialog opens for you.
- **A Fox bar inside the page instead of a box:** "Fox · Sign in here. Fox carries on once you're in. [Done] [Skip]". It lives in Fox's isolated JavaScript world, inside a closed shadow root, so the site can't see or restyle it. It comes back if the page reloads.
- **Fox notices when you've finished.** `poll_handoff` runs every 0.4 s:
  - a login, card or code step is finished once the page has moved on (new document or new URL) and no longer asks for it;
  - a CAPTCHA is finished once it's gone;
  - a file step is finished once the file input has a file;
  - a failed login lands back on a password page, so Fox keeps waiting and redraws the bar.
- **While you're driving,** Fox doesn't auto-accept alerts or close pop-up tabs (sign-in pop-ups work). Afterwards the bar is removed, the window minimizes, and the agent gets a full fresh snapshot.
- **Card numbers and codes are masked** in every snapshot (`*****`), like passwords, so what you type never reaches the model.
- **TUI: a status line, not a box.** A handoff no longer takes over the keyboard (`pendingApproval` skips it). Above the composer: "◆ waiting for you in the browser (exec t2): sign in on github.com · ctrl+g skip". It clears when the agent's next tool result arrives. The sidebar still shows "! you".
- **Python side:** `ApprovalGate.start_handoff` / `handoff_answer` / `finish_handoff` (`loom/approval.py`) don't block, so Fox can watch the page and the TUI at once. An "always" answer is never remembered for a handoff.
- Tests:
  - Python: `test_the_handoff_opens_at_the_field_with_the_fox_bar`, `test_finishing_the_login_ends_the_handoff_by_itself`, `test_a_failed_login_keeps_waiting_and_brings_the_bar_back`, `test_clicking_done_in_the_bar` (a real mouse click), `test_card_numbers_never_reach_the_snapshot`, plus the gate tests;
  - Go: `TestAHandoffIsAStatusLineNotABox`, `TestCtrlGSkipsTheHandoff`, `TestTheHandoffLineGoesWhenTheAgentCarriesOn`, `TestOrdinaryApprovalsStillUseTheBox`.

**Not done:**
- With `FOX_BROWSER_HEADLESS=1` there's no window, so the agent is told to ask you to do the step yourself.
- Elements inside iframes (embedded card forms like Stripe's) can't be spotlighted; the bar still appears.

**Status:** built and tested; checked once in a real Chrome window (checkout page, card field spotlighted). Not verified in a live chat.

---

## 23. "YouTube has been opened", but nothing opened (and Fox's window couldn't be clicked)

**What happened:** in an orchestrator chat on nemotron-super you asked "open youtube please". The model said it had opened YouTube in your default browser. Nothing opened. Earlier, Fox's own Chrome icon sat in the taskbar, but clicking it showed nothing.

**Why:**
- **Unclickable window.** Fox parked its windows at about -26000,-26000 pixels until a handoff. Clicking the taskbar icon focused a window nobody could see.
- **No browser for the orchestrator.** Only `run_agent` (agent-mode chats and executors) had a browser session; the orchestrator's own loop didn't, and its prompt said "you cannot" browse. So:
  - the first chat delegated to executor t1, which really opened YouTube, but an executor's window closes when its task ends, so the page vanished within seconds;
  - the second chat ran `start https://www.youtube.com` through the shell instead.
- **`start` can't work from the shell tool.** `sandboxd` gives every command its own Job Object with kill-on-close (`loom/sandbox/sandboxd/main.go`). When `cmd` returns, everything it started dies, Chrome included, before Chrome can hand the URL to your open Chrome. Exit code 0 made the model claim success.
- The first chat's "failed" was unrelated: the worker exited with `0xC000013A` (Ctrl+C or the console closing).

**Fix:**
- **Windows open minimized, not off-screen.** `Page.open` creates each window minimized at a normal on-screen spot, so the taskbar icon restores it. `Page.hide` minimizes. The browser starts with `--no-startup-window`, so there's no stray blank window. Headless browsers skip all this (`CDPConnection.headless`). Checked in Chrome and Brave: clicks, typing, the layout check and screenshots all work while minimized; screenshots take ~600 ms instead of ~70 ms.
- **The orchestrator has its own browser window** for the life of the chat (`run_orchestrator` in `loom/orchestration/orchestrator.py`): same handlers, per-turn tool list, screenshots for seeing models and prompt note as agents. Prompt line: "Use it yourself when the user wants to see or use a page; delegate browsing that is research, as a read task."
- **`browser_open(show=true)`** brings the window to the front when you want to see the page yourself.
- **Shell note** (`SHELL_NOTE`, `loom/sandbox/sandbox_client.py`): everything a command starts is closed when the command ends; exit code 0 from `start` doesn't mean anything opened; use `browser_open`.
- Tests: `test_an_orchestrator_chat_browses_itself`, `test_show_brings_the_window_forward_unless_headless`, `test_the_note_warns_that_started_programs_are_closed`; `test_orchestrator_gets_every_tool_plus_delegation` updated.

**Not done:**
- **Dev servers can't run from the shell tool either**, for the same Job Object reason. `npm run dev` would block until the 30-second timeout and then be killed. The shop demo needs a long-running process tool.

**Status:** fixed, not verified live.

---

## 24. A wall of red "failed" chats, and no way to carry one on

**What happened:** 18 of your 22 chats showed a red `✗ failed`. At least 14 of them had not failed at all: 8 were `interrupted: server restarted`, and 6 died with `0xC000013A`, the Ctrl+C that stopped the hub. Nothing in the TUI let you continue one, and a message to a finished executor was silently dropped.

**Why:** the model's conversation lived only in the worker's memory, and every worker died with the hub. Phase 4 (branch `history-resume`, design doc "Fox Phase 4: Session History and Resume") stores each conversation in `fox.db`, keeps workers alive across hub restarts, and resumes chats on their own. The TUI needed to show and use that.

**Fix:**
- **Two new quiet states**, separate from failed (`state.Interrupted`, `state.Paused`, with `Status.Stopped()`):
  - interrupted: `◌` and the word "interrupted", muted;
  - paused: `‖` and "paused", muted.
  - A red `✗ failed` now means a real failure, such as a worker that could not start.
- **Transcript.** A stopped chat ends with a notice instead of an error: "interrupted: server restarted · send a message to continue". When it comes back, the notice reads "resumed · picking up where it stopped" (`session_resumed`).
- **Typing into a stopped chat works.** `resumable()` lets you message any interrupted, paused or done top-level chat; the hub resumes it and delivers the message. The composer reads "send a message to pick this chat up again…". Side chats and failed chats still refuse.
- **Finished executors take messages.** The composer reads "this executor has finished · a message starts it again with everything it knew". The executor reopens as run 2 (`task_reopened` puts it back to running).
- Tests:
  - state: `TestAnInterruptedChatIsQuietAndCanResume`, `TestPausedIsItsOwnStatus`, `TestAReopenedTaskRunsAgain`;
  - app: `TestAMessageToAnInterruptedChatIsSentSoItCanResume`, `TestAFailedChatStillRefusesMessages`, `TestAFinishedExecutorCanBeMessaged`.

**Not done:**
- The TUI still does not reconnect by itself when the hub restarts; reopen the TUI after restarting the hub. The chats keep running meanwhile.
- The 18 old chats from before Phase 4 have no stored history, so they stay as they are (decided: ignore them; Task 5 will clear them).

**Status:** built and tested; not verified live.

---

## 25. No way to delete chats; the old failed ones were appalling

**What happened:** after Phase 4, the 22 chats from before it were still in the sidebar, most marked failed. Typing into one said "ctrl+n for a new session", and nothing could remove them.

**Why:** those chats have no stored history (Phase 4 only stores conversations from now on), so they can't resume, and the TUI rightly refuses messages to failed chats. And Fox never had delete or archive: Task 5 on the roadmap.

**Fix (Task 5, built on `history-resume`):**
- **Keys** (sidebar focused):
  - `d` twice deletes a chat for good, side chats included; a running chat is stopped first;
  - `a` archives a stopped chat (hidden, not deleted), and `a` on an archived one brings it back;
  - `c` twice on a project row: the first press shows how many stopped chats would go, the second deletes them;
  - `shift+a` shows or hides archived chats.

  The sidebar hint lists `d`, `a` and `c`.
- **Hub** (`loom/server.py`): `delete_session`, `archive_session`, `clean_sessions` (with `dry_run` for the count). Every window gets `session_removed`, so a deleted chat vanishes everywhere. A deleted chat's worker log goes too.
- **Store** (`loom/store`):
  - migration 7 (`sessions.archived_at`, and memory notes that can outlive their chat);
  - `delete_session` does it all in one transaction: events, tasks, model calls, the worker row and private notes go, while notes in a shared project space stay;
  - unused screenshots are dropped;
  - `vacuum` runs after a clean-up.
- **TUI:**
  - state: `Store.Remove`, `ShowArchived`, `Session.Archived`;
  - sidebar: `DeleteMsg`, `ArchiveMsg`, `CleanMsg`, `ToggleArchivedMsg`;
  - app: `deleteChat`, `cleanProject`, plus leaving the view of a removed chat.
- Tests:
  - Python: `tests/test_delete_sessions.py`, the `DeletingChats` class in `tests/test_hub.py`;
  - Go: `TestDeletingAChatAsksTwiceThenSends`, `TestARemovedChatLeavesTheSidebarAndTheView`, `TestCleaningAProjectPreviewsTheCountFirst`, `TestArchivedChatsHideUntilShown`, `TestDeleteArchiveAndCleanKeys`.
- Checked on a copy of the real `fox.db`: deleting all 22 old chats leaves nothing behind, and the file goes from 984 KB to 72 KB.

**Not done:** clean-up has no "older than N days" filter yet, and a shared memory space can't be deleted as a whole.

**Status:** built and tested; not verified live.

---

## 26. Deleting a chat left a "new chat" behind; a new chat's first message showed twice; a "Hi" got no reply

**What happened:** while clearing old chats, every delete left an empty "new chat" under a project called "this workspace". Separately, the first message of every new chat appeared twice. And a new "Hi" chat on gemini-lite showed no reply for minutes.

**Why:**
- **Ghost chats.** The hub's reply to a delete, `delete_session_done`, carries the deleted chat's `session_id`. `Store.Apply` treats any message with a session id as belonging to a chat and calls `ensure`, which creates an empty one if it doesn't exist. Since the chat was just deleted, every delete created a blank stub with no task and no folder: "new chat" under "this workspace". Only in the TUI's memory; `fox.db` never had them.
- **Double first message.** A new chat gets two `session_started` messages: the hub's direct reply (no task; the TUI fills it in from the pending start) and the worker's event (with the task). `applySessionStarted` added the task as a user message both times. This bug is older than Phase 4: the earlier "open youtube please" screenshot shows it too.
- **No reply.** Not a Fox bug. `fox.db` shows Gemini answered with `504 DEADLINE_EXCEEDED` after about four minutes; Fox then showed the error and waited for a message, as it does for provider errors.

**Fix:**
- `Store.Apply` returns early for hub replies that are not chat content: `delete_session_done`, `clean_sessions_preview`, `clean_sessions_done`, `kill_session_done`, `human_message_queued`, `end_session_queued`. None of them can create a chat any more.
- `Session.started`: `applySessionStarted` adds the first user message only once; the second `session_started` only fills in details.
- Tests: `TestTheFirstMessageOfANewChatShowsOnce` (the exact two messages a new chat receives), `TestReplyMessagesNeverCreateGhostChats` (every reply type, sent for a deleted chat).
- Restart the TUI to clear the ghosts already in its memory.

**Status:** fixed, not verified live.

---

## 27. browser_open on TradingView "failed", though the Chrome tab had opened

**What happened:** the agent called `browser_open("https://www.tradingview.com/", show=true)`. The window opened, but the tool said "No Page.lifecycleEvent within 29.9s". The retry said "The browser window was closed or crashed", and the window vanished.

**Why:**
- `Page.navigate` (`loom/browser/cdp.py`) waited for the page's `load` event, which fires only after every image, script and iframe has finished. A heavy site like TradingView keeps loading past 30 seconds, so a page that was open and usable was reported as a failure.
- After an error, `BrowserSession._lost` (`loom/tools/browser_tools.py`) checked the tab by running `1` in the page with a 3-second limit. TradingView's main thread was too busy to answer, so Fox decided the tab was dead, dropped the session and closed the window itself.

**Fix:**
- `Page.navigate` now counts a page as opened once its HTML is ready (`DOMContentLoaded`), then waits up to `LOAD_GRACE_SECONDS` (5 s) for `load`. It returns whether `load` came, and never fails just because a page is slow. The action result then says "The page is still loading, so parts of it may be missing. browser_snapshot reads it again."
- `Page.exists()` asks the browser (`Target.getTargets`) whether the tab still exists; `_lost` uses it. A busy page is no longer mistaken for a closed one.
- Checked live: TradingView opens in about 9 seconds with its header, menus and links in the snapshot.
- Tests: `test_a_page_that_keeps_loading_still_opens` (an image that takes 8 s holds `load` back), `test_a_busy_page_is_not_mistaken_for_a_closed_one` (a 6-second busy loop). Both pass on Chrome and Brave.

**Status:** fixed; verified against tradingview.com in a headless browser.

---

## 28. A lookup chat ended after a few retries, with no explanation

**What happened:** in Torvec, the chat was asked to look up a person at a company. The model tried Google (CAPTCHA), Bing, DuckDuckGo, LinkedIn (login wall), ZoomInfo (bot wall) and RocketReach, then the chat stopped and was marked failed, with nothing said in the transcript.

**Why:**
- The last call was `read_file` with a web address as the path: `https://rocketreach.co/...`. `_resolve` joined it onto the workspace, giving `C:\...\Torvec\https:\rocketreach.co\...`. Windows refuses the `:` with `OSError [Errno 22] Invalid argument`.
- `read_file` only catches the errors it expects, and `execute_tool` caught nothing. The exception climbed out of the agent loop and ended the session, so the only trace was `session_ended` with the raw error as its final text.
- A smaller one, earlier in the same chat: the first `browser_open` after a quiet spell said "The browser window was closed or crashed. browser_open starts a new one." It was itself the `browser_open` call, so it should simply have started a new window.

**Fix:**
- `execute_tool` (`loom/agent.py`) now turns any exception from a tool into a tool error the model sees: "`<tool>` failed: `<type>`: `<message>`. Fix the arguments or try another way; don't repeat the same call." A bug in any tool can no longer end a chat. `KeyboardInterrupt` and `SystemExit` still get through.
- `_resolve` (`loom/tools/file_tools.py`) spots a web address and answers: "'...' is a web address, not a file. Read it with web_fetch, or with browser_snapshot if it is the page open in the browser."
- `BrowserSession.call` (`loom/tools/browser_tools.py`): when the window is gone, `browser_open` drops the old session and tries once more on a fresh window. Other browser tools still report the lost window.
- Tests in `tests/test_tool_failures.py`: the RocketReach URL on `read_file` / `write_file` / `list_directory`, an `OSError` from a tool, the `browser_open` retry and its limit.

**Status:** fixed; 541 tests pass. Not yet re-run live.

---

## 29. A terminal window flashes for an instant on every bash command, and on resuming a chat

**What happened:** whenever Fox ran a bash command, or a chat was resumed, a console window blinked on screen and vanished.

**Why:** since Phase 4, workers are started with `DETACHED_PROCESS` so they survive a hub restart (`transport.detached`). That flag gives a process no console at all. On Windows, every console program such a process starts gets a brand-new console window of its own. That meant `sandboxd.exe` and the `cmd /C` it runs for each bash command, `git status` / `git diff --stat` for the resume note, and `taskkill`. Each window opened and closed as fast as the program ran.

**Fix:**
- `transport.detached()` now uses `CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`. The worker gets a console that is never shown, and everything it starts reuses it silently. It still survives a hub restart: that comes from the separate process group, not from having no console.
- `transport.hidden()` adds `CREATE_NO_WINDOW` to the programs Fox starts directly, as a backstop: sandboxd (`sandbox_client._start`), git (`resume.git_lines`), and `taskkill` (`transport.terminate`, `browser.launch.stop`).
- Checked with Windows itself: a process started the old way shares its console with 0 processes (it has none); started the new way, with 1 (its own hidden one).
- Tests in `tests/test_tool_failures.py` check the flags on all four launches; the hub-survival tests still pass.

**Status:** fixed; restart the hub so new workers start with the new flags. Workers that are already running keep the old flags until they exit.

---

## 30. The TUI became slow and laggy once a chat delegated tasks

**What happened:** in the 2026-11-09 Torvec run (nemotron-super orchestrating one Codex task and two Claude Code tasks), the TUI got slower and slower and stopped responding to keys properly while the tasks ran.

**Why:** the sidebar draws a row per task, and each row's label is cut to fit by `fit` (`sidebar.go`). `fit` removed one character at a time and re-measured the whole remaining string after each removal. That's quadratic in the label's length. Each task row's label was the task description, and the orchestrator's descriptions were about 3,000 characters, so every redraw cost millions of width calculations per row. The sidebar redraws on every event.

- Measured by replaying the run's 285 real events through the TUI model: 34.3 s in total; the average per event rose from 3 ms (first 50) to 153 ms (last 50), with peaks near 300 ms.
- A CPU profile put 92% of the time in `sidebar.fit`.

**Fix:**
- `fit` is now `ansi.Truncate(s, width, "…")`: one pass, however long the label is.
- `taskLabel` uses only the first non-empty line of a description, since one row can only show one line.
- Checked with the same replay: 0.93 s in total, 2.8 ms per event at the start and 3.6 ms at the end, 8 ms worst. `fit` no longer appears in the profile.
- Tests in `tui/internal/ui/sidebar/sidebar_test.go`: `fit` cuts to the exact width (wide characters included), handles a 100,000-character label in under 50 ms (the old version didn't finish in 60 s), and a task row shows only its first line.

**Status:** fixed; rebuild the TUI (`go build -o fox.exe ./cmd/fox`).

**Still open:** the sidebar and the transcript are still rebuilt on every event. That's a few percent of the time now. Revisit it if long runs slow down again.

---

## 31. The TUI felt vibe coded: no identity, and delegated work was barely visible

**What you saw:** a grey-on-grey screen where a run with several agents showed up only as a narrow sidebar row, a card that scrolled away, and one status line. The logo was a plain "FOX" wordmark, and a first orange draft looked too much like Claude's.

**Decision:** a rebuild in four chunks. The shell is minimal (black, hairline rules, small uppercase labels) and colour is reserved for the agents, one colour per worker.

**Chunk 1, theme and logo (done):**
- `theme.go`: new default palette `signal`. `light` and `ochre` stay and can be chosen with `--theme`.
- `theme.go`: worker colours. `Worker(key)` returns orange for `claude-code`, green for `codex`, and one of four pool colours for any API model, picked by hashing the model key so the same model always gets the same colour. `Badge(key)` is a filled bar in that colour and `Tint(key)` is text in it.
- `splash.go`: the wordmark bitmap is replaced by an 11×9 fox head. `1` pixels use the theme accent, `2` pixels (the muzzle) use the ink colour, and `3` pixels (eyes, nose) are left empty. In `signal` both colours are the same cream, so the mark is monochrome; in `ochre` the head is gold with a cream muzzle.
- `Small()` packs two pixel rows into one text row with half blocks, and uses a foreground plus a background colour when the two pixels differ.

**Chunk 2, store and layout (done):**
- `protocol/event.go`: events carry `ts`. Replayed events already had it; `FromStored` now passes it on.
- `state`: each task records `Started`, `Ended`, `InputTokens`, `OutputTokens`, `Steps` (tool calls) and `Rev` (bumped on every event for that task). Times come from the event's `ts`, or the clock when a live event has none.
- `layout.go`: `Grid` splits an area into equal panes with a one-cell gap, `GridFit` says how many columns and rows fit (minimum pane 30×7, at most 3 columns), and `GridCols` picks the shape: up to 3 agents side by side, 4 as 2×2, 5 or more as 3 columns. `Compute` takes a flag that hides the sidebar.

**Chunk 3, the agent grid (done):** new package `tui/internal/ui/fleet`.
- One pane per agent: a bar in the worker's colour (filled while running, red while waiting on an approval, plain text when finished), the brief, the last few actions, and a footer with time, steps, tokens and cost.
- A finished agent shows its report in place of the action tail; a failed one shows its error.
- Paths inside the project are shown relative to it, so the file name is visible.
- When more agents exist than fit, running ones keep their panes, finished ones fold into a one-line strip under the grid, and if there are still too many running ones the grid pages (tab moves on).
- The column count only goes up once the window is 5 columns wider than the bare minimum, so it doesn't flicker at the boundary.
- `Budget` draws the two-row strip under the grid: a bar of each worker's share of cost (or tokens when nothing is priced) and the totals.

**Chunk 4, wiring in `app.go` (done):**
- The grid opens by itself the first time a chat has delegated tasks, once per chat. `▦ SPLIT` in the header and `ctrl+f` toggle it.
- While the grid is on, the sidebar is hidden and the main area is: orchestrator chat on the left (30% of the width, 32–50 columns), the grid on the right, the budget strip underneath. Below about 95 columns the chat column is dropped.
- Clicking a pane opens that agent's full chat; `esc` returns to the grid. `tab` picks a pane and `enter` opens it.
- In the orchestrator column, task cards shrink to one line each, since the panes carry the detail.
- Resize: the rectangles are recomputed at once, but the chat is only re-wrapped 80 ms after the last resize message; until then the old wrap is clipped to the new width. Height changes no longer re-render the transcript at all.
- Restyle: square borders, the logo banner is gone from the top of every chat, the "search soon" placeholder is gone from the sidebar.

**Checked with:** 7 new tests in `tui/internal/ui/app/fleet_test.go`, and a replay of the recorded Torvec run (1 Codex and 2 Claude Code agents, 286 events) at 170×46, by setting `FOX_REPLAY` to a JSON file of events.

**Status:** written, builds, all tests pass, `fox.exe` rebuilt. Not yet watched in a live terminal. A saved theme in the settings file wins over the new default, so run `fox --theme signal` once.

**Still open:**
- The "if Opus did it all" estimate is not in the budget strip. It needs prices as numbers from the server (Phase D).
- No running-fox animation.
- With the grid on, `tab` picks panes, so the diff or board pane is reached by clicking it or with `ctrl+d` / `ctrl+b`.
- A task that was still "running" when its chat stopped keeps counting time when that chat is reopened.
- `ctrl+f` no longer moves the cursor one character forward in the input box.

---

## 32. The message box lost its first line when the text wrapped

**What you saw:** once a prompt was long enough to need a second row, the first row disappeared, so the whole prompt was never visible.

**Cause:** the box did grow, but one step too late. The text area scrolled down to keep the cursor in view while it was still one row tall, and only afterwards did `composer.fit()` make it taller. The scroll position was never reset, so the first row stayed hidden above the box. `fit()` also guessed the row count by dividing character counts, while the text area wraps on words, so the guess could be a row short.

**Fix:**
- `composer.go` now uses the text area's own `DynamicHeight`: it counts the real wrapped rows, sets the height, and corrects the scroll position in the same step.
- `fit()` and `displayRows()` are removed.
- The box grows to 10 rows (it was 6). Past that it scrolls, and typing is not cut off (`MaxContentHeight` is 2000 rows).
- Tests in `tui/internal/ui/composer/composer_test.go`: the box grows and still shows the first words, shrinks back after sending, and stops at 10 rows while accepting the rest of a long prompt. The first test failed on the old code with the first line missing.

**Status:** fixed, all tests pass, `fox.exe` rebuilt. Not yet tried in a live terminal.

---

## 33. The research agent was cut off and replaced; browsing was slow; the pane listed every search

**What you saw (run of 2026-11-10, 19:13):** the DeepSeek Flash agent made about 30 tool calls, was marked failed, and the orchestrator started a second agent for the same job. Browser steps were slow. The agent's pane listed each web search on its own line. When the browser window came up for you, you couldn't finish what you were doing in it.

**Causes, from the run's records:**
- **A 30-turn cap.** `MAX_ITERATIONS` in `loom/context.py` stopped the agent at its 30th model call. It had not called `report`, so the task was marked "ended without calling report" and the orchestrator delegated again. No web search failed in that run (19 of 19 worked).
- **Scrolling always timed out.** `browser_scroll` sent a mouse-wheel event, and a minimized Chrome window never acknowledges one, so each scroll waited 10 seconds and then failed (5 of 5 across the two runs).
- **The agent read pages in the browser.** It opened 18 pages with `browser_open` (3.5 s each on average, up to 33 s) where `web_fetch` takes under a second.
- **Every page load waited up to 5 s for the page to go quiet,** and shopping sites never do.
- **The window minimized the moment a sign-in page moved on,** even when the next page still needed you (a code, a CAPTCHA), and again after you pressed Done.

**Fix:**
- `loom/context.py`: the cap is 100 turns. Four turns before it, an executor gets a message telling it to stop and call `report` with what it has (`loom/agent.py`, executors only).
- `loom/browser/actions.py`: `scroll` moves the page with JavaScript on whatever scrolls under the middle of the window, and says so when the page can't go further. The quiet wait is capped at 2 s.
- `loom/tools/browser_tools.py`: the browser note tells agents that `web_fetch` is faster for reading and what the browser is for.
- **Handover:** the window is no longer minimized when a handover ends. If the next page needs you again, the same handover carries on with a new bar instead of going back to the model in between (`Actions.next_need`, `BrowserSession._handoff`).
- **`FOX_BROWSER_VISIBLE=1`** (environment variable, set before starting the server) opens Fox's browser windows on screen instead of minimized.
- **Pane:** consecutive calls to the same tool share one line, with a count and the latest call's detail, for example `web_search ×5 laptop 4` (`transcript.Tail`, `fleet.body`).
- Tests: Python `TurnCap` in `tests/test_agent_chat.py`, three in `tests/test_browser_actions.py`; Go `TestRepeatedToolCallsShareOneLine`.

**Status:** fixed, 694 Python and all Go tests pass, `fox.exe` rebuilt. Not tried on a live run or with a real sign-in.

**Still open:**
- A task that ends with a plain-text answer and no `report` call is still marked failed.
- Parallel tool calls in one turn can be paired with the wrong result in the pane.
- "stop the run" sent as a message doesn't cancel running tasks.

---

## 34. The TUI still looked student-made: a cleaner look, and a sidebar with two tabs

**What you asked for (2026-11-13):** the feel of Herdr: panels separated by fills and spacing instead of lines, agents as clean rectangles. Then, for the sidebar: two tabs at the top, Projects and Chat, in place of "+ new chat  + new project"; the Projects tab lists the projects; the Chat tab lists the agents that are running now, each under its project's name; rectangles one row high with the same spacing between all of them.

**What a terminal can and can't do:** Herdr is a desktop app with a terminal inside it, so its mixed fonts, pixel-thin rounded outlines and image icons aren't available in any terminal. Fills, spacing, rounded box characters and a calm palette are, and they work in plain Windows Terminal.

**Built:**
- `theme.go`: new default palette `midnight` (navy). Two new colours per theme: `Panel` (the sidebar and agent pane surface) and `Card` (a rectangle on a panel). `theme.Fill` paints a block's background, including the gaps between styled pieces. Boxes have rounded corners again.
- `sidebar.go`:
  - Row 0 is two tabs, `Projects` and `Chat`, with the active one filled. The Chat tab shows how many agents are running. `+` at the right starts a new project on the Projects tab and a new chat on the Chat tab. Keys `1` and `2` switch tabs when the sidebar has focus.
  - Projects tab: the project tree as before.
  - Chat tab: only what is running now. A project name, then one rectangle per running chat and per running agent in it. Each rectangle is one row: a bar in the worker's colour, the worker, what it is doing, and its status or elapsed time. One blank row sits between every two rectangles. Arrow keys skip the blank rows; a click or enter opens that agent.
  - The whole sidebar sits on the `Panel` colour.
- `app.go`: the sidebar stays visible in split view when the window is 140 columns or wider, and switches to the Chat tab the first time a chat delegates. Below 140 columns it still hides to leave room for the grid.
- `fleet.go`: agent panes sit on the `Panel` colour.
- Tests: four in `sidebar_test.go` (tabs and `+`, only running agents under their project, one-row rectangles with one blank row between and every line the full width, arrows skip gaps and a click opens the agent); three grid tests updated for the visible sidebar.

**Status:** built, all tests pass, `fox.exe` rebuilt. Looked at as text through the replay; colours not yet seen in a live terminal. Your saved theme is `signal`, so run `fox --theme midnight` once.

**Follow-up the same day, Projects tab rectangles:** you liked the main panel but the Projects tab still drew the old tree with branch lines.
- Every chat and agent is now one rectangle (`sidebar.card`), the same one the Chat tab uses: a small box in the worker's colour at the left (orange for Claude Code, green for Codex, a pool colour for API models), the title or the worker and its job, and the status or elapsed time at the right. One blank row sits between rectangles.
- Agents are indented under their chat, and only the chat that is open lists its agents, so finished chats stay one row each.
- The branch characters and the per-kind row code are removed; `renderRow` now draws only project rows.
- Test: `TestTheProjectsTabDrawsChatsAsRectanglesWithAWorkerBox`.

**Second follow-up, trimming the rectangles:**
- Only Claude Code and Codex rectangles carry the worker's name, drawn in the dim colour. A Fox agent shows just the first line of its job; a chat shows just its title.
- A paused chat shows nothing at the right of its rectangle (no "paused" word, no icon).
- The steps count is gone from the footer of each agent pane (`fleet.footer`).
- A chat that pauses no longer adds "paused: idle · send a message to continue" to the conversation (`state.applySessionEnded`). An interrupted chat still gets its note, and the message box placeholder still says a message picks the chat up again.
- Not possible: a 20% smaller font for the names. A terminal draws everything at one size, set in the terminal's own settings. The names are dimmed instead.
- Tests: `TestOnlyClaudeCodeAndCodexAreNamedOnTheirRectangles`, `TestAPausedChatShowsNoStatusWord`.

**Not built from the mockup:** tabs across the main area for moving between the orchestrator and each agent, and the status bar along the bottom.

---

## 35. A signed-out Claude Code executor was a dead end

**What you saw:** a claude-code executor failed with "Failed to authenticate: OAuth session expired and could not be refreshed". There was no way to sign in from Fox, and you expected the chat to be useless afterwards.

**What was really going on:** two problems.
- Claude Code and Codex failures never used the `model_error` path that Fox's own models use, so the TUI could only show a raw error.
- Fox forgot the Claude Code session id when the server restarted (it was never saved in `fox.db`). Your "Hi" therefore started a new Claude Code session with the original brief, not the one that had fixed the habit tracker.

**Spec:**
- A sign-in failure from Claude Code or Codex shows "<worker> is signed out. Press ctrl+l to sign in; your last message is sent again once you're back."
- ctrl+l pauses the TUI and runs `claude auth login` or `codex login` in the same terminal. When it finishes, the TUI comes back.
- If sign-in worked, the last message you sent that executor is sent again and resumes the same Claude Code or Codex session. If sign-in was cancelled, a flash says so and ctrl+l tries again.
- The session id is saved with the task (migration 9), so it survives a server restart, and a signed-out run never replaces it.

**Status:** merged into main on 2026-11-13 (`f041eb3`). Python and Go tests pass. Not run live yet. Tests: `TestASignedOutExecutorWaitsForASignIn`, `TestReopeningATaskClearsItsSignIn`, `test_a_signed_out_run_asks_for_a_sign_in_and_keeps_the_session`, `test_an_external_agents_session_survives_a_restart`.

---

## 36. Nothing could stop a running agent, and ctrl+x made executors look refused

**What you saw:** a "Hi" to the old, signed-out Claude Code chat started the orchestrator redoing all four Monday tasks on its own. "stop the run please" only killed codex; t8 and t9 kept going. ctrl+x left "ending the session…" on screen for good.

**What was really going on:** three problems.
- Fox had no stop. ctrl+x only closed the orchestrator's message queue and the approval gate. Running executors carried on, and the orchestrator had no tool to stop one. It killed codex only because Claude Code and Codex run as shell processes it can see.
- The closed approval gate refused every approval still waiting, and Fox reported each one as "denied by user". t8 thought you were blocking it and wrote `organize-downloads.ps1` into the workspace to get around it.
- The redo itself came from resume, not from t1's failure. When an idle chat is reopened, Fox adds a "[Fox resumed this chat]" note to its history. The next time the chat was reopened, that note was the last turn, so `was_waiting` decided the orchestrator had been in the middle of work and started a turn straight away. The note says "Check the current state before redoing anything". The orchestrator checked, found the reset workspace, and redid everything.

**Spec:**
- ctrl+q, pressed twice, stops work. Any other key in between cancels it.
  - In an executor's view, or on a focused split-view pane, it stops that task. A native executor stops after its current step; Claude Code and Codex have their process killed. The task ends as cancelled, and the orchestrator is told not to start it again unless you ask.
  - In the orchestrator's view, it stops the orchestrator and every running task. The chat stays open, says "Stopped. Nothing is running now; send a message when you want to carry on." and waits for you.
  - The status line says "stopping…" and then "stopped" once the work has actually ended.
- ctrl+x stops every running task too, before it ends the chat. Approvals still waiting are refused as "the session ended before you answered", not "denied by user".
- Approvals carry the task that asked, so stopping one task only cancels that task's approvals.
- The orchestrator has a `stop_task` tool, so "stop the run" in plain words works.
- A stopped Claude Code or Codex task keeps its session id, so a follow-up resumes the same conversation.
- Resume looks past earlier resume notes when it decides whether a chat was idle.
- "ending the session…" turns into "session ended" when the session ends.

**Status:** built on branch `stop-controls` (uncommitted). Python and Go tests pass. Not run live yet. Tests: `tests/test_stop.py` (14 tests) and `tui/internal/ui/app/stop_test.go` (4 tests).

---

## 37. A follow-up answered in plain text was thrown away as "ended without calling report"

**What you saw:** in the 2026-11-14 demo run, t3 (deepseek-flash, downloads) showed FAIL with "ended without calling report" on its second run, after doing its first run well. The orchestrator then hashed the duplicate files itself.

**What was really going on:** the orchestrator sent t3 a follow-up with `continue_task`: "list the exact 5 duplicate pairs… with the matching MD5 hash". t3 answered with a correct table, but as plain text instead of a `report` call. An executor's loop ends whenever the model replies without a tool call, so the run was marked failed. The orchestrator only ever sees the report, so the table was lost. Follow-ups never repeated the report rule: it was only at the end of the first task description, and a follow-up reads like a question.

**Spec:**
- Every message that reopens a task (from the orchestrator or from you) ends with "When you are finished, call the `report` tool with your result instead of replying in plain text." The TUI doesn't show this line; only the model sees it.
- If an executor still ends a run without reporting, and it wasn't stopped, it gets one message: "You ended without calling `report`, so your work hasn't reached the orchestrator. Call `report` now…" and one more turn.
- If it still doesn't report, the run fails as before, but the error now carries its last message (up to 3,000 characters, marked "unchecked"), so the orchestrator can use the answer instead of redoing the work.

**Status:** built on branch `stop-controls` (uncommitted). Python and Go tests pass. Not run live yet. Tests: `tests/test_report_nudge.py` (8 tests).

---

## 38. Paper look, streaming replies and the running fox

**What you asked for:** a calm, easy-to-read TUI like the reference screenshot (cream paper, soft ink, no boxes), the logo always visible, replies that stream in on long tasks, and a small fox running along the borders while an agent works.

**Spec:**
- Themes `paper` (cream, the new default) and `ink` (warm dark), with the same layout. A theme saved in `%APPDATA%ox	ui.json` still wins, so run `fox --theme paper` once.
- Sidebar, from the top: the small fox mark with "fox" and the version; `projects`, each project followed by its chats (a status dot, then the title; the open chat sits on a tan band); then, only while something runs, a rule and `agents · N running`, two lines per agent (dot in the worker colour and title; then `claude code · t1`, or the project and status for a chat). Footer: `+ new chat` and `vault 9/12`. The Projects/Chat tabs and the cream header bars are gone.
- Header: one strip with the chat title in an accent block. Composer: a `›` line between two thin rules, no box. Markdown: headings ochre, list dashes in the accent colour, inline code magenta.
- Streaming: the OpenAI-compatible and Anthropic adapters stream when given a callback. `timed_generate` batches chunks about every 50 ms into `text_delta` events. The worker sends them with seq 0 and never writes them to fox.db; the hub forwards them without changing the session status. The TUI keeps a live buffer per agent, draws it at the bottom of the transcript with a `▍` cursor and in the agent's pane, and clears it when `model_called` or `agent_turn` arrives. A provider that rejects the stream options falls back to a normal call and stops trying. A retry mid-stream sends `reset`, so the TUI starts the reply over. Gemini still returns whole replies.
- Running fox: 7 quarter-block glyphs with two leg frames, in the logo colour with a white tail tip. It runs right along the gap under the header, then left along the composer's top rule, every 120 ms, and only while the open chat is working.

**Status:** built on branch `tui-paper` and merged into main, `fox.exe` rebuilt. Go tests pass; Python: 810 + 9 new (`tests/test_streaming.py`). Not yet seen live with a real streaming model.

---

## Bugs caught before the first run (B1–B5)

Found by a throwaway render test that drew ten screens at 110×32 and 60×20 before you first ran the TUI.

- **B1. Vault and legend footer pushed off the bottom of the sidebar.** The 3-line search box was counted as one line. Fix: split it on `\n` before counting rows (`sidebar.View`).
- **B2. Header wrapped onto two lines on narrow terminals.** Fix: `MaxWidth` only, and the session details are dropped when they don't fit (`app.header`).
- **B3. Legend truncated.** Fix: shortened to `● run ! you ○ idle ✓ done`.
- **B4. Model chip click area wrong.** `composer.View` had a pointer receiver that stored the chip width, which was lost because the app renders from a copy. Fix: the composer keeps the model name, and `chipView()` is deterministic, so click and draw agree.
- **B5. Background colour fallback unreliable.** Comparing with `lipgloss.Color("")` didn't work. Fix: check for `lipgloss.NoColor` with a type assertion (`theme.New`).
- **B6. Splash hint too wide pushed the composer's hint/chip row off screen.** Found by the flow test for #3/#11. Adding `shift+tab mode` made the splash hint line wider than the main area. The outer `Width()` style wraps any too-wide line, which added a row, and `MaxHeight` then cut the bottom row: the hint and model/mode chips under the input box. Fix:
  - `splash.View` wraps its details and hint lines inside its own width (centred).
  - `app.mainView` clips the splash to the body area (`MaxWidth`/`MaxHeight`), so no future splash line can push the layout.
  - Checked at 110, 80 and 60 columns: 24 rows each, with the chip row last.
