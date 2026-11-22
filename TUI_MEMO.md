# Fox — systems memo for the TUI work

Written 2026-10-30 from the code on branch `caching` (Phase 3 done, not yet merged).
Read this first, then read `tui/main.go`, `tui/websocket.go` and `loom/server.py`
yourself — the code wins wherever this memo is out of date.

## 1. What Fox is

A multi-agent coding harness. A strong **orchestrator** model plans and makes
connected edits itself; it can **delegate** tasks to cheap **executor** models
that run in the background at the same time. Everyone shares one memory log.
Delegation is the model's choice — never force it (no rigged tasks or prompts).

Two processes:

```
 tui/ (Go, Bubble Tea v2)  ── WebSocket, JSON text frames ──>  loom/server.py (Python, asyncio + websockets)
   terminal client                ws://localhost:8765               runs sessions on threads
                                                                    writes every event to FOX_HOME/fox.db (SQLite)
```

The server holds all state. The TUI is a thin client: it sends commands and
renders the event stream. Several TUI windows can attach to one session; the
server broadcasts to every attached socket.

## 2. Repo layout

```
loom/                      Python backend (modules import each other flat: `import paths`, `from store import Store`;
│                          run from inside loom/, i.e. `py loom\server.py`)
├── server.py              WebSocket server, Session class, message handler   ← the TUI's only counterpart
├── agent.py               single-agent loop (mode="agent")
├── orchestration/
│   ├── orchestrator.py    orchestrator loop (mode="orchestrator")
│   ├── dispatch.py        background tasks (delegate_task / wait_for_tasks)
│   ├── tasks.py           task states: queued, running, needs-approval, done, failed, cancelled, escalated
│   ├── claims.py          per-file write claims
│   ├── policy.py          read/write lanes
│   ├── scope_audit.py     declared vs. actually-written files
│   └── executor_tools.py
├── events.py              EVENTS catalog: every event type and its payload keys   ← the contract
├── calls.py               timed_generate: times, prices and logs every model call (model_called)
├── memory.py              shared memory (notes + task results)
├── approval.py            ApprovalGate: parks an agent thread until the human answers
├── injection.py           InjectionQueue: human messages delivered at the next turn
├── permissions.py         read-only / workspace-write / full-access
├── history.py, context.py conversation history and compaction
├── paths.py               FOX_HOME, workspace, db_path
├── config/                vault.py (API keys in FOX_HOME/.env), routing.py, preferences.py
├── providers/             anthropic, gemini, openai_compatible adapters; config.py = model registry + prices
├── store/                 SQLite: schema.sql (v1), model_calls.sql (v2), migrations.py, projections.py
├── tools/                 file_tools.py, todo_tool.py (agent tools)
└── sandbox/               sandbox_client.py + sandboxd (Windows-only bash runner)
tui/
├── main.go                model, Update, View, rendering, key handling, main()   (~1230 lines)
├── websocket.go           all networking: connect, attach, listen, send* helpers
└── go.mod                 bubbletea v2.0.9, bubbles v2.2.0, lipgloss v2.0.6, coder/websocket v1.8.15
tools/                     check_run.py (verdicts + cost/cache report), run_live.py (headless driver), export.py
tests/                     Python unittest suite (252 pass). The TUI has no tests.
```

## 3. Client → server messages

All are JSON objects with a `type`. Handled in `server.py: handler()`.

| type | fields | reply |
|---|---|---|
| `start_session` | `task`, `model_key?`, `mode` (`agent`\|`orchestrator`), `permission_mode?`, `parent_session_id?` (makes it a side thread) | `{"type":"session_started","session_id"}` |
| `attach_session` | `session_id` | `{"type":"attached","session_id","state"}` (see §5) or `error` |
| `human_message` | `session_id`, `task_id?`, `content` | `{"type":"human_message_queued","session_id","task_id"}` |
| `end_session` | `session_id`, `task_id?` | `{"type":"end_session_queued","session_id"}` |
| `approval_response` | `session_id`, `request_id`, `approved`, `always?`, `tool_name?` | none |
| `list_models` | `validate?` (true = real auth call per key, slow) | `{"type":"models","models":[VaultEntry]}` |
| `set_model_key` | `model_key`, `value` | `models` or `error`. Key crosses the socket in plaintext; OK only because the server binds localhost. Never log or echo it. |

Anything else → `{"type":"error","message":...}`.

## 4. Server → client: the live event stream

Every event an agent emits goes `event_sink → Session.handle_event`, which
(1) appends it to `fox.db` and (2) broadcasts it to attached clients as a
**flat** object:

```json
{"session_id": "...", "type": "tool_call", "task_id": "t2", "name": "read_file", "args": {...}}
```

The full catalog is `loom/events.py: EVENTS` (type → payload keys):

| type | payload | TUI today |
|---|---|---|
| `session_started` | task, workspace, mode, permission_mode, model_key, parent_id | (persisted only; not broadcast — no client yet) |
| `session_ended` | status, final_text | shown |
| `agent_turn` | task_id, model_key, text | shown |
| `tool_call` | task_id, name, args | shown |
| `tool_result` | task_id, name, content | shown (summarised) |
| `tool_denied` | task_id, name, reason | **replay only, dropped live** |
| `error` | task_id, message | shown (same `type` as a server error reply) |
| `approval_requested` | request_id, tool_name, args, reason, description | shown as a blocking overlay (y / a=always / n) |
| `todo_updated` | task_id, checklist | dropped |
| `task_created` | task_id, description, lane, scope | dropped |
| `task_status_changed` | task_id, status, error, report, model_key | dropped |
| `task_results_delivered` | task_id, content | dropped |
| `memory_written` | task_id, entry_id, agent, kind, scope, content | dropped |
| `proposal_made` | task_id, text | dropped |
| `scope_audit` | task_id, lane, declared, written, undeclared, unused, mispredicted | dropped |
| `human_message_injected` | task_id, content | replay only, dropped live |
| `model_called` | task_id, model_key, duration_ms, input/output/cache_read/cache_write tokens, cost (null = unknown), cost_source (`provider`\|`catalog`\|null), prefix (hashes) | dropped |

Plus the direct replies from §3 (`human_message_queued`, `end_session_queued`, `models`, `error`).

`task_id` is `null` for the orchestrator (or the single agent) and `t1`, `t2`, …
for delegated tasks. **The TUI currently ignores `task_id`**, so executor
activity is interleaved into the main transcript.

## 5. Attach and the stored state

`attach_session` reads from the store, so it works for ended sessions and after
a server restart. The `state` is `Store.session_view()`:

```
{ id, parent_id, workspace, task, mode, permission_mode, model_key,
  status ('running'|'done'|'failed'), final_text, todos, started_at, ended_at,
  session_id,
  turns: [ {seq, ts, task_id, type, payload: {...}}, ... ] }   ← every event, NESTED payload
```

Note the shape difference: live events are flat, stored `turns` nest the
payload under `payload` and carry `seq` and `ts`. The TUI's `replay()` handles
only the last 200 (`maxReplayEvents`).

If the session is not in the server's in-memory `SESSIONS` (ended, or the
server restarted), attach still returns the history but you get no live events,
and `human_message` to it returns `error`. Resuming such sessions is Phase 4.

Other derived tables in `fox.db` (read via `loom/store`, not over the socket
today): `tasks` (one row per delegated task: lane, scope, model_key, status,
report, error, created/started/ended_at), `memory_entries`, `model_calls`.

## 6. How the TUI works today

- `main()`: `tui "<task>" [model_key]`, `tui --orchestrator "<task>" [model_key]`,
  `tui --attach <session_id>`. URL is hardcoded `ws://localhost:8765`.
- `websocket.go`: `connect()` does the start_session handshake; `attach()` the
  attach handshake; `listen()` runs on a goroutine, decodes `type`, and
  `p.Send`s a typed Msg into Bubble Tea. Unknown types are silently skipped (keep it that way).
- `main.go`: one `model` struct (Elm architecture). Transcript is `[]chatMsg`
  tagged by `threadID`; the viewport renders the active thread only.
- Threads (side conversations): `ctrl+t` turns the typed text into a new
  session with `parent_session_id`; tabs switched with `ctrl+1..9`; `ctrl+o`
  pops a thread into a new terminal window (Windows Terminal / cmd only).
- Card stack (`↑/↓`, `tab` to open): `Personas` (placeholder) and `Vault`
  (list keys, `enter` to paste a masked key, `v` to validate).
- Running-fox sprite animates while a turn is in flight; approvals take the
  whole keyboard until answered.
- Palette: warm dark (`foxBG #211310`, `foxRust #c8623a` accent, `foxInk #ece0d4` text).
- Stale comment: `storedEvent` mentions `SessionState.turns`; that class is
  gone — the data now comes from the SQLite store.

## 7. UI items in PLAN.md (backlog, order not decided)

- **Agent sidebar**: per-task state, model, cost, elapsed; a diff pane;
  retry / reassign / pause actions. Data is already on the wire:
  `task_created` + `task_status_changed` (state, model, timestamps for elapsed)
  and `model_called` (cost, tokens, cache hits per task_id).
  Retry/reassign/pause have **no server message yet** — those need server work.
- **Queued vs. delivered messages**: show a sent message as queued on
  `human_message_queued`, then delivered on `human_message_injected`. Both
  already reach the client and are dropped.
- **One message schema shared by Go and Python** (today the Go structs are
  hand-copied from `events.py`).
- **Snapshot**: select text → it becomes a post-it note (a text-selection
  interaction, not a card). Personas and the API Vault UI are deferred until
  Fox's main claim is proven.
- Phase 3 output worth surfacing: session cost, cache hit rate, model time —
  the same numbers `tools/check_run.py: print_usage` prints.

## 8. Coordination with Phase 4 (history + resume), built in a parallel chat

- Phase 4 adds events (`history_appended`, `history_compacted`) and a way to
  resume a session. These may be large; attach may stop sending them. The TUI
  must ignore unknown event types and must not depend on the full `turns`
  list being every event.
- Treat `events.py` + §3 messages + `session_view` as the contract. Don't
  depend on Python internals. Keep `server.py` changes small and tell Anchit
  about any new message type so both branches agree.
- Resume will need UI: a session list and a "resume" action, and showing tasks
  that were "interrupted by restart". Leave room for it.

## 9. Running it

```powershell
# terminal 1 — server, ALWAYS on the fixture, never this repo (bash is not contained)
py loom\server.py --workspace C:\Users\Lenovo\desktop\fox-fixture
# terminal 2 — build and run the TUI
cd tui; go build -o tui.exe .; .\tui.exe --orchestrator "your task" nemotron-super
# afterwards
py tools\check_run.py <session_id> --fixture C:\Users\Lenovo\desktop\fox-fixture
```

Python tests: `py -m unittest discover -s tests`. `*.exe` is gitignored.

## 10. Working rules with Anchit

- **Tutor mode**: explain why and the structure first; Anchit types the code in
  chunks and you review. Write code only when asked for that piece. For each
  file: why it exists, what each function/line does, how it adds up.
- **No new comments or docstrings** in code you write; don't bloat the codebase.
- Anchit does every commit, push and merge, on his own branch. You edit files
  and give commit messages (`feat: short subject` + `-m` body).
- **Ask before any run that spends API credits.** Live runs only in the fixture.
- Keys live in `FOX_HOME/.env`; never print key values; never store keys in the db.
- `PLAN.md` is gitignored and local only — never overwrite it.
- Shell is PowerShell with `py`; `Set-Content -Encoding utf8` adds a BOM — avoid it for repo files.
- Anchit prefers short summaries; explain new concepts as they come up.
