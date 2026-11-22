# Pivot A: one worker process per session

Requirements for moving the Fox backend from "one server process running every session on threads" to "a hub process plus one worker process per session". Written 2026-11-02 for the agent doing the work. Everything here is required unless it's marked optional. "Today" means the code as of branch `tui-redesign`.

---

## 0. Ground rules for this work

- **Branch:** one branch for this phase. Anchit names it and does every commit, push and merge. Edit files only; propose commit messages (`feat: …`, `fix: …`, `test: …`).
- **No code comments or docstrings** in code you write. Explanations go in chat.
- **Live runs only in fixture folders** (`C:\Users\Lenovo\desktop\fox-fixture`, plus a copy you make for the two-project test). Never run agents against this repo: bash is not contained.
- **Ask before any run that spends API credits.** Free OpenRouter/Gemini models are fine to use once Anchit agrees.
- **API keys** live in `FOX_HOME/.env` (`FOX_HOME` is the repo root). Never print key values, never store keys in the database.
- **Don't touch `PLAN.md`** (gitignored, no history) or `TUI_MEMO.md` unless asked.
- **The test suite must stay green:** `py -m unittest discover -s tests` (262 tests today), and `go test ./...` in `tui/`.
- **Python layout:** modules in `loom/` import each other flat (`import agent`, `from store import Store`), because `loom/server.py` is run as a script: `py loom\server.py --workspace <dir>` from the repo root. Keep that working for the hub.

---

## 1. Why

- **Isolation:** one bad session (crash, hang, runaway memory) must not take down every other session. Today they all share one Python process.
- **A workspace per session:** today the workspace is a process-wide global (`paths.set_workspace` / `paths.workspace()`), set once from `--workspace`. Running sessions in two projects means restarting the server. Under A, each worker sets its own workspace at startup.
- **Groundwork:** this enables the projects sidebar, listing past sessions, and later Phase 4 (history and resume) plus resuming a finished executor (`TUI_BUILD.md` #16, option C).

---

## 2. Target shape

```
TUI ──ws (unchanged URL ws://localhost:8765)──> hub  (loom/server.py)
   hub: no agent code; never imports agent/orchestration
   ├ session registry: session_id → WorkerHandle
   ├ routes human_message / approval_response / end_session / start_session(parent) → owning worker's stdin
   ├ relays each worker's stdout events → clients attached to that session
   ├ broadcasts session_status for every session to every client
   ├ vault: list_models, set_model_key (then tells live workers to reload keys)
   ├ list_projects, list_sessions, kill_session (new)
   ├ migrates the DB once at startup; marks orphaned "running" sessions as interrupted
   └ watches each worker's exit → appends + broadcasts session_ended(failed) if the worker died mid-session
        │  stdin / stdout: JSON lines (one JSON object per line, UTF-8)
        ▼
   worker  (new loom/worker.py, one OS process per root session)
   ├ args: --workspace <dir>
   ├ paths.set_workspace(...) once at startup
   ├ owns: InjectionQueue, ApprovalGate and Memory per session; agent / orchestrator threads; executors
   ├ hosts that root session's side chats too (same process, shared Memory)
   ├ own sandboxd (started lazily by sandbox_client, cwd = its workspace)
   ├ own Store connection: appends events to fox.db itself, then writes them to stdout with their seq
   └ exits when its root session and every side chat have ended, or on shutdown / stdin EOF
```

---

## 3. Decisions already made (don't relitigate)

1. **Workers write their own events to the DB**, and the hub only relays them. SQLite is already in WAL mode with `BEGIN IMMEDIATE` and `busy_timeout = 5000` (`loom/store/__init__.py`), which supports several writer processes. A session's history then survives a hub crash.
2. **Pipes, not sockets.** This matches how `sandboxd` already talks to `sandbox_client.py`. If the hub dies, workers see stdin EOF and exit. Keeping workers alive across a hub restart is Phase 4, not this phase.
3. **Side chats run inside their parent's worker.** Same project, same `Memory` instance. Today `start_session` with `parent_session_id` shares `parent.mem` (`server.py` `_start_session`), and `Store.next_note_id` counts then inserts, which is only safe within one process.
4. **The hub generates session ids** (uuid4) and tells the worker. The hub can then reply to `start_session` immediately and route messages before the worker has emitted anything.
5. **The existing TUI must keep working unchanged** against the hub. Every current client command and reply keeps its shape. New things are additions only.

---

## 4. Client protocol (TUI ↔ hub)

### 4.1 Existing commands: same shape, new routing

| Command | Today | Under A |
|---|---|---|
| `start_session {task, model_key?, mode, permission_mode?, parent_session_id?}` | starts threads in-process | No parent: spawn a new worker, then send it `start_session`. With a parent: send `start_session` to the **parent's worker**. Reply `{"type":"session_started","session_id","workspace"}` (adds `workspace`). |
| `attach_session {session_id}` | `store().session_view()` + subscribe | Same. The hub reads the DB (its own connection) and subscribes the client to that session's relay. Works for ended sessions too (no worker needed). |
| `human_message {session_id, task_id?, content}` | push to queue | Forward to the owning worker. Reply `human_message_queued` as today. Unknown or ended session: `error` as today. |
| `approval_response {session_id, request_id, approved, always, tool_name}` | gate.respond | Forward to the owning worker. |
| `end_session {session_id, task_id?}` | close queue + gate | Forward to the owning worker. Reply `end_session_queued`. |
| `list_models {validate?}` | vault in-process | Stays in the hub. With lazy imports (§7.1) the hub only loads a provider SDK when validating a key for that provider. |
| `set_model_key {model_key, value}` | vault.set_key + validate | Stays in the hub, then sends `reload_keys` to every live worker (§5.2). |

### 4.2 New: `start_session.workspace`

- Optional `workspace` (absolute path). If omitted, use the hub's default workspace (its `--workspace` flag, else cwd, which is today's rule in `paths._initial_workspace`).
- Validate with the same checks as `paths.set_workspace` (rejects a drive root or the home directory unless `--allow-unsafe-workspace`), but **without** changing the hub's global. Add a pure function such as `paths.validate_workspace(path, allow_unsafe) -> Path` and make `set_workspace` use it.
- If invalid, reply `{"type":"error","message": …}` and spawn nothing.
- A side chat ignores `workspace` and uses its parent's.

### 4.3 New commands

- **`list_projects {}`** →
  ```
  {"type":"projects","projects":[{"path","name","sessions","running","last_active"}]}
  ```
  - Comes from the `sessions` table, grouped by **normalised** workspace: `os.path.normcase(os.path.normpath(path))`. Windows paths are case-insensitive, and today the same folder shows up as both `…\Desktop\…` and `…\desktop\…`.
  - `name` is the folder name.
  - Sorted by `last_active` (the latest `started_at` or `ended_at`), newest first.
- **`list_sessions {project?: path, limit?: int}`** →
  ```
  {"type":"sessions","sessions":[{"session_id","parent_id","workspace","task","mode","permission_mode","model_key","status","started_at","ended_at","live"}]}
  ```
  - Newest first. `live` is true when a worker currently hosts the session.
  - `task` for a side chat is the raw wrapped task, as today (the TUI already extracts the question).
- **`kill_session {session_id}`**: hard-stop the worker hosting it, which also stops its side chats. The hub records `session_ended {status:"failed", final_text:"killed"}` for each affected session, then replies `{"type":"kill_session_done","session_id"}`. This is for a stuck worker. `end_session` remains the graceful path.

### 4.4 New events, broadcast to clients

- **`seq` on every relayed event.** Live frames become `{"session_id","seq","type",…payload}`. `seq` is the value `Store.append_event` returned, so clients can drop duplicates and fill the gap between `attached` and live frames. The TUI already reads `seq` (`tui/internal/protocol/event.go`); today it's always 0 on live frames.
- **`session_status {session_id, parent_id, workspace, status, model_key, mode}`** is sent to **every connected client**, attached or not, whenever a session starts, ends, becomes idle (§4.4.3) or needs approval. `status` is one of `running`, `idle`, `needs_approval`, `done`, `failed`. That's what lets a sidebar show sessions it didn't start.
- **`awaiting_input {task_id: null}`** is a new session event, persisted like the others. The worker emits it just before a top-level loop parks on `injection_queue.wait_for_message(None)`. There are two such places today: `loom/agent.py` `run_agent`, in the keep-alive branch, and `loom/orchestration/orchestrator.py` `run_orchestrator`, in the `not run.running` branch. Add it to `loom/events.py` `EVENTS`. The hub turns it into `session_status: idle`.

---

## 5. Worker protocol (hub ↔ worker)

Both directions use **JSON lines**: one JSON object per line, UTF-8, `\n`-terminated, no pretty printing.

### 5.1 Starting a worker

- `py loom\worker.py --workspace <abs path>`. Use `sys.executable` and the absolute path of `loom/worker.py`, and set `cwd` to the workspace.
- Use `asyncio.create_subprocess_exec` with `stdin=PIPE, stdout=PIPE, stderr=<file>`, and **`limit=64 * 1024 * 1024`**. asyncio's default line limit is 64 KiB, and a single `tool_result` event (a whole file) easily exceeds it, which raises `LimitOverrunError` and kills the relay. The TUI uses a 64 MiB read limit too (`tui/internal/client/client.go`).
- `stderr` goes to `FOX_HOME/logs/worker-<root_session_id>.log` (create the folder). That's where tracebacks and stray prints end up.
- The worker writes `{"kind":"ready","pid":<int>}` once it's listening. The hub waits for `ready` (timeout 30 s) before forwarding anything. If the process exits or times out first, the hub reports an `error` to the client that asked and records `session_ended {status:"failed", final_text:"worker failed to start: <last 20 lines of its log>"}`.

### 5.2 Hub → worker (stdin)

| Line | Meaning |
|---|---|
| `{"kind":"start_session","session_id","task","model_key","mode","permission_mode","parent_session_id"}` | Today's `_start_session` body, with the given id. A side chat is wrapped with `_side_conversation_task` and shares the parent's `mem`, as today. |
| `{"kind":"human_message","session_id","task_id","content"}` | `session.injection_queue.push(task_id, content)` |
| `{"kind":"approval_response","session_id","request_id","approved","always","tool_name"}` | `session.approval_gate.respond(...)` |
| `{"kind":"end_session","session_id","task_id"}` | Today's `end_session` body (close queue + gate) |
| `{"kind":"reload_keys"}` | Re-read `FOX_HOME/.env` into `os.environ` (override), and clear `vault._validated_cache` |
| `{"kind":"shutdown"}` | End every session gracefully (as `end_session`), wait up to 10 s for threads, then exit 0 |

Stdin EOF (the hub died) means the same as `shutdown`.

### 5.3 Worker → hub (stdout)

| Line | Meaning |
|---|---|
| `{"kind":"ready","pid"}` | Once, at startup |
| `{"kind":"event","session_id","seq","type", …payload}` | Every session event, written **after** `Store.append_event` returns `seq`. The hub strips `kind` and relays `{"session_id","seq","type",…payload}` to attached clients. |
| `{"kind":"error","session_id"?, "message"}` | A worker-level problem that isn't a session event (e.g. a malformed command). The hub forwards it as `{"type":"error",…}` to clients attached to that session, or logs it. |
| `{"kind":"exiting","code"}` | Optional, written just before a clean exit |

### 5.4 Keeping stdout clean (easy to get wrong)

stdout now carries the protocol, so any stray `print()` in agent code would corrupt it. There are about 18 non-verbose `print(` calls in `loom/` today, plus the retry prints in providers, e.g. `providers/openai_compatible.py` "Rate limited, waiting…".

At the very top of `worker.py`, before importing anything else from `loom`:

1. `proto = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1, newline="\n")`
2. `os.dup2(2, 1)`. File descriptor 1 now points at stderr, so subprocesses and C-level writes can't reach the protocol either.
3. `sys.stdout = sys.stderr`
4. Every protocol write goes through one function that holds a `threading.Lock`, `json.dumps(obj, ensure_ascii=False)`, writes the line and flushes. Executor threads emit at the same time.

There must be a test where agent code calls `print("noise")` and the hub still parses every line.

### 5.5 Worker lifetime

- It exits 0 when its root session and every side chat have reached `session_ended`, or after `shutdown` / stdin EOF.
- If it crashes, the hub sees the process exit. For every session that worker hosted without a `session_ended` in the DB, the hub appends `session_ended {status:"failed", final_text:"worker exited with code N"}` and broadcasts it, plus `session_status`. The rest of the hub and the other workers are unaffected.

---

## 6. Hub startup and shutdown

- **Startup:**
  - Parse `--workspace` (the default for new sessions), `--allow-unsafe-workspace`, `--host`, `--port` as today.
  - Open the DB **with** migration (the hub is the only migrator).
  - Find sessions with `status='running'` and no live worker (on startup that's all of them). Append `session_ended {status:"failed", final_text:"interrupted: server restarted"}` to each. Phase 4 will replace this with resume.
- **Shutdown** (Ctrl+C or SIGTERM): send `shutdown` to every worker, wait up to 10 s, kill the rest, then exit.

---

## 7. Changes outside the hub and worker

### 7.1 Lazy SDK imports (required; this is what makes per-session processes affordable)

- **Measured on this machine:** `import server, agent` takes **5.1–6.7 s**, against 0.16 s for bare Python. About 3.0 s is `google.genai` and 1.2 s is `openai`, both imported at startup by `loom/providers/config.py`: `from .anthropic import AnthropicProvider`, `from .gemini import GeminiProvider`, `from .openai_compatible import OpenAICompatibleProvider`. Windows has no `fork`, so every worker would pay that cost.
- **Change:** `MODEL_REGISTRY` names its provider by a string key (or a small factory). `get_provider` imports the provider module only when it's called. Each provider module keeps its SDK import at the top of its own file, which is fine, because only `get_provider` imports that file.
- **Keep the public names** `providers.MODEL_REGISTRY`, `providers.get_provider`, `get_tier` and `call_cost` working. Update the tests that patch provider classes only if needed, and keep them all passing.
- **Target:** worker `ready` within **1.5 s** of spawn, measured with no provider used yet. Report the real number.

### 7.2 Store

- `Store.open(path, readonly=False, migrate=True)`. Workers open with `migrate=False`. If the schema version doesn't equal `len(MIGRATIONS)`, raise `StoreError` (same message style as the read-only branch). Two workers opening an old DB at once must not both try a migration.
- `append_event` already returns the new `seq`. The worker relays it (§5.3).
- New read helpers for the hub:
  - `projects() -> list[dict]` and `sessions(project: str | None, limit: int) -> list[dict]`, as plain SQL over the `sessions` table.
  - Group with a normalised key. SQLite can't normcase, so either store an extra normalised column (a new migration) or group in Python. **A migration is preferred:** add `workspace_key TEXT`, backfilled with `normcase(normpath(workspace))`, and set it in the `session_started` projection.

### 7.3 Vault keys across processes

- Keys live in `os.environ`, which is per process. A key saved through the hub never reaches workers that are already running.
- **Required:**
  - `vault.get_key` reads `FOX_HOME/.env` (via `dotenv.dotenv_values`) first, falling back to `os.environ`, so a fresh value always wins.
  - Plus the `reload_keys` command (§5.2) to clear the worker's validation cache.
  - `providers/__init__.py` already loads `FOX_HOME/.env` with `override=True` (fixed on this branch, `TUI_BUILD.md` #7). Keep that.
- **Check and report:** whether `routing.pick_executor` / `pick_orchestrator` validate keys over the network on every session start (`vault._validated_cache` is now per worker, so a network check per worker start would add latency). If they do, only use the cached `validated` flag from `list_models` instead.

### 7.4 sandboxd per worker

- `sandbox_client.py` starts one `sandboxd` per process with `cwd=paths.workspace()`. That's now one per worker, in the right folder automatically. No code change is expected.
- **Verify on Windows:** when a worker is **hard-killed** (`kill_session`, or `TerminateProcess`), its `sandboxd` must notice stdin EOF and exit, leaving no orphaned `sandboxd.exe`. Check `loom/sandbox/sandboxd/main.go`. If it doesn't exit on EOF, make it, and add a test (or a documented manual check if a test isn't practical).

### 7.5 Unchanged (confirm nothing here needs touching)

`memory.py`, `approval.py`, `injection.py`, `history.py`, `agent.py` (except `awaiting_input`), `orchestration/*` (except `awaiting_input`), `tools/*`, `permissions.py`, `paths.py` (except `validate_workspace`). `preferences.py` writes a file with a thread lock but no cross-process lock. The writes are rare; leave it and note the risk.

---

## 8. File-by-file

| File | Change |
|---|---|
| `loom/server.py` | Becomes the hub. `Session` becomes `WorkerHandle` (process, stdin writer, the set of session ids it hosts, attached clients per session). The relay task reads worker stdout. Add exit watching, `list_projects`, `list_sessions`, `kill_session`, `session_status` broadcasts, `workspace` on `start_session`, orphan marking at startup, graceful shutdown. Must not import `agent`, `orchestration`, `memory`, `approval` or `injection`. |
| `loom/worker.py` (new) | stdout capture (§5.4) first. Args, `paths.set_workspace`, `Store.open(migrate=False)`. A stdin command loop (a thread reading lines; dispatch on `kind`). Today's `Session` class and `_start_session` body move here, with `handle_event` writing to the DB and then to the protocol. `ready` / `exiting`, shutdown handling. |
| `loom/paths.py` | `validate_workspace(path, allow_unsafe) -> Path`; `set_workspace` uses it. |
| `loom/providers/config.py` (+ `providers/__init__.py`) | Lazy provider imports (§7.1). |
| `loom/config/vault.py` | `get_key` reads `.env` first; a `reload()` helper for `reload_keys`. |
| `loom/store/__init__.py`, `store/migrations.py`, `store/projections.py`, `store/schema.sql` | `migrate=` flag, `projects()`, `sessions()`, `workspace_key` migration + projection. |
| `loom/events.py` | `awaiting_input` in `EVENTS`. |
| `loom/agent.py`, `loom/orchestration/orchestrator.py` | Emit `awaiting_input` right before each top-level `wait_for_message(None)`. |
| `loom/sandbox/sandboxd/main.go` | Only if needed by §7.4. |
| `tests/` | New tests (§9). Existing tests unchanged in behaviour. |
| `tui/` | **No changes required** in this phase. Optional and small: read `workspace` from the `session_started` reply, and handle `session_status`, `projects` and `sessions`. Anything bigger (projects sidebar, project picker) is the next phase. |

---

## 9. Tests (no API credits)

Use fake providers and fake workers; don't use real models.

**Hub, with a fake worker** (`tests/fake_worker.py` speaks §5 and is scripted by env vars or argv):
- `start_session` spawns a worker, waits for `ready`, then forwards the command. The client gets `session_started` with `workspace`.
- Events from the worker reach only clients attached to that session, with `seq`. `session_status` reaches every client.
- `human_message`, `approval_response` and `end_session` are routed to the right worker when two workers are live.
- A side chat goes to its parent's worker (no new process).
- A worker that exits mid-session gives `session_ended(failed, "worker exited with code N")` for each hosted session, recorded in the DB, while the other worker keeps working.
- A worker that never sends `ready` gives a start failure with the log tail. Nothing hangs.
- An event line over 1 MiB is relayed intact (guards the 64 KiB limit).
- A `print("noise")` on the worker's stderr or an extra fd-1 write doesn't break parsing. Combine this with the worker test below.
- `kill_session` kills the process and records `failed / killed`.
- Startup marks orphaned `running` sessions as interrupted.
- `list_projects` merges `…\Desktop\x` and `…\desktop\x` into one project. `list_sessions` filters and orders correctly.

**Worker, in-process or as a subprocess, with `get_provider` patched to a scripted provider:**
- `start_session`, then a reply event, then `awaiting_input`, then `human_message`, then a second reply, then `end_session`, then `session_ended`, then exit 0.
- An agent-code `print()` doesn't appear on the protocol stream.
- `reload_keys` picks up a changed `.env` value (use a temp `FOX_HOME`).
- `Store.open(migrate=False)` on an old-version DB raises `StoreError`.

**Lazy imports:** a test asserting that `import providers` (or `import worker`'s import chain) does **not** import `google.genai`, `openai` or `anthropic` (check `sys.modules`).

---

## 10. Exit criteria (run them; reading code doesn't count)

1. `py -m unittest discover -s tests` passes (all old tests plus the new ones), and `go test ./...` in `tui/` passes.
2. **Two projects at once:**
   - Make a copy of the fixture (`desktop\fox-fixture-2`).
   - Start the hub.
   - From the **current, unchanged TUI**, start a session in each folder using `start_session.workspace`. Until the TUI has a picker, a small script over the WebSocket is fine for the second session. Both run.
   - `list_projects` shows both folders.
3. **Crash isolation:**
   - Kill one session's worker from outside (`taskkill /PID <pid> /F`).
   - That session gets `session_ended(failed)` within 2 s.
   - The other session keeps going and finishes normally.
   - No orphaned `sandboxd.exe` is left (check with `Get-Process sandboxd`).
4. **Start latency:** from `start_session` to the worker's `ready` takes ≤ 1.5 s on this machine (report the measured number).
5. **Hub restart:**
   - Stop and start the hub.
   - Earlier running sessions are marked interrupted.
   - `attach_session` on any old session still replays its full history.
   - Every worker from the old hub exited by itself (stdin EOF).
6. **Keys:**
   - Save a key via `set_model_key` while a session is live.
   - The next model call in that live worker uses the new key. A free-model test of this costs no money but needs Anchit's OK first.
7. The existing TUI works unchanged throughout: sidebar, executor chats, approvals, popouts, `ctrl+x` to end.

Live runs (2, 3, 6) only in fixture folders, after asking Anchit.

---

## 11. Out of scope (later phases)

- Workers surviving a hub restart, and resuming sessions (Phase 4).
- Resuming a finished executor via `continue_task` (Phase 4, `TUI_BUILD.md` #16).
- The projects sidebar, project picker and "new session in project X" UI (the TUI phase after this; `TUI_BUILD.md` #18).
- The Windows shell mismatch (`TUI_BUILD.md` #20).
- Packaging (bundled Python, installer).
