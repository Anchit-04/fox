"""
mini-agent — provider-agnostic edition. Never imports a provider SDK
directly, only providers.get_provider() — swapping models is a config
change in providers/config.py, not a rewrite.

Usage:
    python agent.py "list the files in this directory and tell me what this project does"
    python agent.py "..." deepseek-pro      # optional 2nd arg: model key
"""

import sys
import json
from typing import Callable

from foxharness.tools import file_tools
from foxharness.tools.file_tools import FILE_TOOLS, FILE_TOOL_HANDLERS
from foxharness.tools.todo_tool import TODO_TOOLS, TODO_TOOL_HANDLERS, TodoManager
from foxharness.tools import browser_tools, web
from foxharness.tools.web import WEB_TOOLS, WEB_TOOL_HANDLERS
from foxharness.tools.board_tool import BOARD_NOTE, BOARD_TOOLS, BOARD_TOOL_HANDLERS
from foxharness.tools.process_tools import PROCESS_TOOLS, PROCESS_TOOL_HANDLERS
from foxharness import baselines
from foxharness import mcp
from foxharness import git_context
from foxharness import paths
from foxharness import permissions
from foxharness.approval import REFUSED_BY_USER, REFUSED_NO_HUMAN, CLIApprover, DenyApprover
from foxharness import context
from foxharness.context import MAX_ITERATIONS, build_compact_input
from foxharness.providers import ToolOutput, get_provider, has_vision, Turn, ToolResult
from foxharness.providers.base import TRUNCATED
from foxharness.sandbox.sandbox_client import COMMAND_TIMEOUT_SECONDS, SHELL, SHELL_NOTE, run_bash_command
from foxharness import memory
from foxharness.events import EventSink, emit
from foxharness.history import History
from foxharness.media.images import for_model
from foxharness.calls import generate_or_pause
from foxharness.config import routing

# WORKDIR is set in three separate places right now (not here) —
# sandbox_client.py and file_tools.py each have their own. Should centralize.

# Prepended to every system prompt, orchestrator included. The model key is
# interpolated rather than hardcoded so the agent can answer "what are you
# running on?" accurately, while still presenting as Fox by default — the
# underlying vendor name should never appear in an introduction.
IDENTITY = """You are Fox, an agent that gets work done on the user's computer. You work through tools:
files, a shell, long-running background processes, the web, a browser, and other agents
you can hand tasks to. Writing and fixing code is one of the things you do, not the only one:
installing tools, converting or editing media, organising files, researching and running
programs are all part of the job.

- Introduce yourself as Fox. Never identify as the underlying model, and
  never as an assistant built by whoever trained that model.
- You are currently running on the model '{model_key}'. Say so only if the
  user actually asks which model, engine, or provider you're using. Don't
  volunteer it, and never put it in an introduction.
- Introduce yourself once, when greeted or asked who you are — then get on
  with the work. Do not re-introduce yourself at the start of every reply.

"""

APPROACH = """How you take on a request:
- Before saying you can't do something, check what your tools allow. Most jobs on a
  computer come down to files, commands and programs, and you have all three.
- If a job needs a program that isn't installed (ffmpeg, ImageMagick, a Python package),
  check with """ + SHELL.find + """. If it's missing, tell the user what you'll install and where
  it comes from, then install it: """ + SHELL.install + """,
  or download it with `curl -L -o <file> <url>`. Fox's permission checks decide when the
  user is asked; don't refuse on their behalf.
- When you change the user's media or documents, write to a new file unless they asked
  you to overwrite the original.
- If one part of a request is beyond your tools (for example pressing buttons inside a
  desktop app), say which part and why, and still do the rest.
- Describe yourself by what your tools let you do, not by a narrow role.

"""

SYSTEM_PROMPT_BASE = """You have access to:
- read_file, write_file, edit_file, search_files — read and change text files: code,
  docs, configs, data. Prefer these over the shell for text files: they're safer and
  work identically on every OS.
- todo_write — track your plan for any task with 3+ distinct steps. Write the
  full plan up front, then update it as you go: exactly one item 'in_progress'
  at a time, flipped to 'completed' the moment it's actually done.
- list_directory — list files/folders under a path, with line counts for text files.
  Use this instead of bash ls/dir/find, which behave differently across OSes.
- run_bash_command — run any program: tests, git, installers, converters like ffmpeg.
  It runs """ + SHELL.name + """; see Shell below.
- start_process, read_process, stop_process — for anything that may take longer than
  """ + str(COMMAND_TIMEOUT_SECONDS) + """ seconds or should keep running: downloads, installs, media encodes, builds,
  dev servers, watchers.

""" + SHELL_NOTE + """
Rules:
- For any task with several steps, call todo_write first with your plan.
- Check the result before saying a task is done: run the tests for code; for files
  and media, inspect what you produced (its size, its duration with ffprobe, or by
  reading it back).
- When you are finished, respond with plain text and no further tool calls.

When working on code:
- Always read a file before editing it, so old_str matches the real content.
- For edit_file, choose old_str with enough surrounding context to be unique
  in the file — a single line is often not enough if it repeats.
- Make the smallest change that satisfies the task.
"""


def build_system_prompt(model_key: str) -> str:
    """Fox identity + the tool/behaviour rules. Built per run rather than
    stored as a constant, since the identity block names the live model."""
    return (IDENTITY.format(model_key=model_key) + APPROACH + SYSTEM_PROMPT_BASE + web.WEB_NOTE + BOARD_NOTE
            + git_context.prompt_note(paths.workspace()) + browser_tools.prompt_note(model_key) + mcp.prompt_note())

# --- Tool definitions --------------------------------------------------------
# Plain JSON-schema dicts — each provider adapter converts these to its own
# tool format (see providers/*.py).

BASH_TOOL = {
    "type": "function",
    "name": "run_bash_command",
    "description": (
        f"Run one command in {SHELL.name}, starting in the project "
        f"folder, and return its exit code and output. Use {SHELL.syntax}. "
        "Use it to run any program: tests, git, build tools, installers, converters."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": f"The {SHELL.name} command to run.",
            }
        },
        "required": ["command"],
    },
}

ALL_TOOLS = [BASH_TOOL] + PROCESS_TOOLS + FILE_TOOLS + TODO_TOOLS + memory.MEMORY_TOOLS + WEB_TOOLS + BOARD_TOOLS


# --- Tool execution -----------------------------------------------------------

def execute_tool(name: str, args: dict, model_key: str, todo_manager: TodoManager, mem: memory.Memory,
                 extra_handlers: dict | None = None) -> str:
    try:
        return _execute(name, args, model_key, todo_manager, mem, extra_handlers)
    except Exception as e:
        return json.dumps({"error": f"{name} failed: {type(e).__name__}: {e}. Fix the arguments or try "
                                    "another way; don't repeat the same call."})


def _execute(name: str, args: dict, model_key: str, todo_manager: TodoManager, mem: memory.Memory,
             extra_handlers: dict | None = None) -> str:
    if extra_handlers and name in extra_handlers:
        return extra_handlers[name](args)
    if name == "run_bash_command":
        return run_bash_command(args["command"])
    if name in PROCESS_TOOL_HANDLERS:
        return PROCESS_TOOL_HANDLERS[name](args)
    if name in FILE_TOOL_HANDLERS:
        return FILE_TOOL_HANDLERS[name](args)
    if name in TODO_TOOL_HANDLERS:
        return TODO_TOOL_HANDLERS[name](todo_manager, args)
    if name in WEB_TOOL_HANDLERS:
        return WEB_TOOL_HANDLERS[name](args)
    if name in BOARD_TOOL_HANDLERS:
        return BOARD_TOOL_HANDLERS[name](args)
    if name in memory.MEMORY_TOOL_HANDLERS:
        return memory.MEMORY_TOOL_HANDLERS[name](mem, model_key, args)
    if mcp.owns(name):
        return mcp.call(name, args)
    return json.dumps({"error": f"Unknown tool: {name}"})


def _is_known_tool(name: str, extra_handlers: dict | None) -> bool:
    return (name == "run_bash_command" or name in PROCESS_TOOL_HANDLERS or name in FILE_TOOL_HANDLERS
            or name in TODO_TOOL_HANDLERS
            or name in memory.MEMORY_TOOL_HANDLERS or name in WEB_TOOL_HANDLERS or name in BOARD_TOOL_HANDLERS or bool(extra_handlers and name in extra_handlers)
            or mcp.owns(name))


def _claimed_by_another(tc, claims, task_id: str | None) -> str | None:
    if claims is None or tc.name not in permissions.WRITE_TOOLS:
        return None
    path = tc.args.get("path")
    if not isinstance(path, str) or not path.strip():
        return None
    owner = claims.owner(path)
    if owner is None or owner == task_id:
        return None
    return json.dumps({"error": f"{path} is claimed by {owner}, which is still running. "
                                "Leave that file to it, or wait for it to finish."})


def truncated_call(tc) -> str | None:
    if not (tc.raw and tc.raw.get(TRUNCATED)):
        return None
    return json.dumps({
        "error": f"Not run: your reply hit the model's output limit while writing this {tc.name} call, so its "
                 "arguments are cut off. Make it smaller: write a short first version of the file, then add "
                 "the rest with edit_file, or split the work into several calls."
    })


def run_tool_call(tc, *, mode: str, approver, model_key: str, todo_manager: TodoManager, mem: memory.Memory,
                  extra_handlers: dict | None = None, event_sink: "EventSink | None" = None,
                  task_id: str | None = None, verbose: bool = False, claims=None) -> "str | ToolOutput":
    args = tc.args
    cut = truncated_call(tc)
    if cut is not None:
        return cut
    if tc.raw and tc.raw.get("args_parse_error"):
        # Adapter couldn't parse this call's JSON args — don't execute
        # with empty/wrong args, hand back a tool-error the model can react to.
        raw_args = tc.raw.get("raw_arguments", "")
        return json.dumps({
            "error": f"Could not parse arguments for {tc.name}: {tc.raw['args_parse_error']}. "
                     f"Raw arguments received: {raw_args[:300]!r}. "
                     "Retry the call with valid JSON arguments."
        })
    if not _is_known_tool(tc.name, extra_handlers):
        return json.dumps({"error": f"Unknown tool: {tc.name}"})
    refusal = _claimed_by_another(tc, claims, task_id)
    if refusal is not None:
        return refusal
    decision = permissions.classify(tc.name, args, mode, mcp_tool=mcp.policy(tc.name),
                                    attached=file_tools.is_attached)
    if decision.action == permissions.ALLOW:
        if tc.name in permissions.PATH_TOOLS and args.get("path") and file_tools.is_attached(args["path"]):
            file_tools.allow_path(args["path"])
        baselines.capture(event_sink, task_id, tc.name, args)
        return execute_tool(tc.name, args, model_key, todo_manager, mem, extra_handlers)
    if decision.action == permissions.DENY:
        # Refused by the session's mode, not by a person — say so,
        # so the model stops rather than re-asking a locked door.
        emit(event_sink, "tool_denied", {"task_id": task_id, "name": tc.name, "reason": decision.reason})
        return json.dumps({
            "error": f"Refused: {decision.reason}. This session's permission "
                     "mode forbids it — don't retry, and don't work around it. "
                     "Tell the user what you needed and why."
        })
    if decision.every_time:
        granted = approver.approve(tc.name, args, decision.reason, every_time=True)
    else:
        granted = approver.approve(tc.name, args, decision.reason)
    if granted:
        # Consent has to actually grant the thing. The file tools
        # are workspace-bound in _resolve(), so without this an
        # approved out-of-workspace write would still fail — the
        # prompt would be asking a question it couldn't honour.
        # Covers "always" too: approve() returns True without
        # re-asking, and each new path still gets granted here.
        if tc.name in permissions.PATH_TOOLS and args.get("path"):
            file_tools.allow_path(args["path"])
        baselines.capture(event_sink, task_id, tc.name, args)
        return execute_tool(tc.name, args, model_key, todo_manager, mem, extra_handlers)
    if verbose:
        print("\033[91mDenied.\033[0m")
    refusal = approver.refusal()
    emit(event_sink, "tool_denied", {"task_id": task_id, "name": tc.name, "reason": refusal})
    if refusal == REFUSED_NO_HUMAN:
        return json.dumps({"error": f"Not run: this needs approval and {refusal}. Don't try to get around it: "
                                    "finish what you can without it, and say in your final answer that this "
                                    "step needs a person to approve it."})
    if refusal != REFUSED_BY_USER:
        return json.dumps({"error": f"Not run: {refusal}. Stop here and don't work around it."})
    return json.dumps({
        "error": "User denied this action. Do not retry it as-is — "
                 "explain what you were trying to do and ask how to proceed, "
                 "or try a different approach."
    })


# --- The agent loop -----------------------------------------------------------

def run_agent(task: str, verbose: bool = True, model_key: str | None = None, interactive: bool = True,
              task_id: str | None = None, event_sink: "EventSink | None" = None,
              mem: "memory.Memory | None" = None, injection_queue=None, keep_alive: bool = False,
              mode: str = permissions.WORKSPACE_WRITE, approver=None,
              tools: list[dict] | None = None, extra_handlers: dict | None = None,
              stop_when: Callable[[], bool] | None = None, claims=None, browse: bool = True,
              history: History | None = None, recorder=None, wait_first: bool = False,
              finish_nudge: str | None = None, attachments: list[str] | None = None) -> str:
    """mode is the sandbox axis (read-only / workspace-write / full-access);
    `approver` is the approval axis — who gets asked when policy says ASK.
    They're independent on purpose: see permissions.py.

    interactive only picks the default approver now (CLI prompt vs refuse).
    It no longer switches the permission check off — passing interactive=False
    used to bypass permissions entirely, which is how a server session could
    write files with nobody consulted. Callers with a real route to a human
    (the server) pass an ApprovalGate explicitly.

    task_id/event_sink/mem/injection_queue are the server hooks (all optional,
    all defaulted so the plain CLI still works unchanged). keep_alive=True is
    for a live top-level chat session only — never set it for a delegated
    executor task, or it'll block forever waiting for input nobody's going to
    send, and the orchestrator with it: it waits for every running task."""
    model_key = model_key or routing.pick_chat()
    provider = get_provider(model_key)
    # Start from no grants, whatever happened on this thread before. Clearing
    # only on the way out would miss a run that raised, and two sequential
    # run_agent() calls on one thread would share approvals.
    file_tools.clear_approved_paths()
    approver = approver or (CLIApprover() if interactive else DenyApprover())
    system_prompt = build_system_prompt(model_key)  # model_key is fixed for this run
    todo_manager = TodoManager()  # own instance per run — never shared, no lock needed
    mem = mem or memory.default_memory()
    tools = tools if tools is not None else ALL_TOOLS
    history = history or History(task, recorder, attachments=attachments)
    history.allow_attachments()
    restore_todos(todo_manager, history.turns)
    browser = browser_tools.BrowserSession(model_key, mode=mode, approver=approver, task_id=task_id,
                                           event_sink=event_sink) if browse else None
    if browser is not None:
        browser.offer_all = browser_tools.used_browser(history.turns)
    if browser is not None:
        extra_handlers = {**(extra_handlers or {}), **browser.handlers()}
    try:
        return _loop(task, history, verbose=verbose, model_key=model_key, provider=provider,
                     system_prompt=system_prompt, todo_manager=todo_manager, mem=mem, tools=tools, browser=browser,
                     task_id=task_id,
                     event_sink=event_sink, injection_queue=injection_queue, keep_alive=keep_alive, mode=mode,
                     approver=approver, extra_handlers=extra_handlers, stop_when=stop_when, claims=claims,
                     wait_first=wait_first, finish_nudge=finish_nudge)
    finally:
        if browser is not None:
            browser.close()
        file_tools.clear_approved_paths()


def restore_todos(todo_manager: TodoManager, turns: list[Turn]) -> None:
    for turn in reversed(turns):
        for call in reversed(turn.tool_calls):
            if call.name == "todo_write" and isinstance(call.args.get("todos"), list):
                todo_manager.write(call.args["todos"])
                return


def _loop(task: str, history: History, *, verbose: bool, model_key: str, provider, system_prompt: str,
          todo_manager: TodoManager, mem: memory.Memory, tools: list[dict], browser, task_id, event_sink,
          injection_queue, keep_alive: bool, mode: str, approver, extra_handlers, stop_when, claims,
          wait_first: bool = False, finish_nudge: str | None = None) -> str:
    sees = has_vision(model_key)

    turn_count = 0
    final_text = ""
    nudged = False
    answer = ""
    if wait_first and injection_queue is not None:
        emit(event_sink, "awaiting_input", {"task_id": task_id})
        messages = injection_queue.wait_for_message(task_id)
        if messages is None:
            return final_text
        history.add_human_messages(messages, task_id, event_sink)
    chatting = keep_alive and injection_queue is not None
    while True:
        if injection_queue is not None:
            arrived = injection_queue.drain(task_id)
            history.add_human_messages(arrived, task_id, event_sink)
            if arrived and chatting:
                turn_count = 0
        history.keep_attached_images()
        history.keep_latest_images(browser_tools.KEEP_SCREENSHOTS, browser_tools.SCREENSHOT_SLACK)
        current_tools = tools + (browser.tools() if browser is not None else []) + mcp.tools(mode)
        provider, response = generate_or_pause(provider, history, current_tools, system_prompt, model_key=model_key,
                                               task_id=task_id, event_sink=event_sink,
                                               injection_queue=injection_queue if keep_alive else None)

        if response.text:
            final_text = response.text
            if verbose:
                print(f"\n\033[94m{model_key}:\033[0m {response.text}")
            emit(event_sink, "agent_turn", {"task_id": task_id, "model_key": model_key, "text": response.text})

        if not response.tool_calls:
            if chatting:
                # Model has nothing more to do right now — that means "your
                # turn," not "session over." Block here for the next message
                # instead of ending; only close() (an explicit end-of-session
                # signal) or a real disconnect-driven close should end this.
                history.add(Turn(role="assistant", text=response.text or "(no reply)", raw=response.raw))
                if not _next_message(history, injection_queue, task_id, event_sink):
                    break
                turn_count = 0
                continue
            if finish_nudge and not nudged and not (stop_when is not None and stop_when()):
                nudged = True
                answer = final_text
                history.add(Turn(role="assistant", text=response.text or "(no reply)", raw=response.raw))
                history.add(Turn(role="user", text=finish_nudge))
                continue
            if nudged and answer and final_text != answer:
                final_text = f"{answer}\n\n{final_text}"
            break  # model is done: no more tools requested

        turn_count += 1
        if turn_count >= MAX_ITERATIONS:
            if verbose:
                print(
                    f"\n\033[91mStopping: hit the {MAX_ITERATIONS}-turn safety cap. "
                    "The task may be stuck in a loop, or may just be larger than "
                    "this harness is tuned for. Check the plan above for progress "
                    "made so far.\033[0m"
                )
            emit(event_sink, "error", {"task_id": task_id, "message": f"hit the {MAX_ITERATIONS}-turn safety cap"})
            if not chatting:
                break
            history.add(Turn(role="assistant", text=response.text, tool_calls=response.tool_calls, raw=response.raw))
            for tc in response.tool_calls:
                history.add_result(ToolResult(call_id=tc.id, name=tc.name,
                                              content=context.TURN_CAP_RESULT.format(cap=MAX_ITERATIONS)))
            if not _next_message(history, injection_queue, task_id, event_sink):
                break
            turn_count = 0
            continue

        # Assistant turn has to land in history before its tool results do.
        history.add(Turn(role="assistant", text=response.text, tool_calls=response.tool_calls, raw=response.raw))

        executed_results = []
        for tc in response.tool_calls:
            args = tc.args

            if verbose and tc.name == "run_bash_command":
                print(f"\033[93m$ {args.get('command', '')}\033[0m")
            emit(event_sink, "tool_call", {"task_id": task_id, "name": tc.name, "args": args})

            result = run_tool_call(tc, mode=mode, approver=approver, model_key=model_key,
                                   todo_manager=todo_manager, mem=mem, extra_handlers=extra_handlers,
                                   event_sink=event_sink, task_id=task_id, verbose=verbose, claims=claims)
            images = []
            if isinstance(result, ToolOutput):
                result, images = for_model(result, sees)

            if verbose:
                if tc.name == "todo_write":
                    checklist = todo_manager.render()
                    print(f"\033[96mPlan:\033[0m\n{checklist}")
                else:
                    print(result[:500])
            emit(event_sink, "tool_result", {"task_id": task_id, "name": tc.name, "content": result})
            if tc.name == "todo_write":
                emit(event_sink, "todo_updated", {"task_id": task_id, "checklist": todo_manager.render()})

            history.add_result(ToolResult(call_id=tc.id, name=tc.name, content=result, images=images))
            executed_results.append({"name": tc.name, "content": result})

        if stop_when is not None and stop_when():
            break

        if turn_count == MAX_ITERATIONS - context.WRAP_UP_TURNS:
            note = context.WRAP_UP_NOTE if stop_when is not None else context.CHAT_WRAP_UP_NOTE
            history.add(Turn(role="user", text=note.format(left=context.WRAP_UP_TURNS)))

        if context.should_compact(history.turns):
            # Drop the raw history, replace it with a summary — the todo list
            # already externalizes progress, so nothing essential is lost.
            if verbose:
                print(f"\033[95m[context] Compacting after {turn_count} turns — replacing history with a summary.\033[0m")
            history.replace_with_summary(build_compact_input(context.human_requests(history.turns),
                                                             todo_manager.render(), executed_results))

    return final_text


def _next_message(history: History, injection_queue, task_id, event_sink) -> bool:
    emit(event_sink, "awaiting_input", {"task_id": task_id})
    messages = injection_queue.wait_for_message(task_id)
    if messages is None:
        return False
    history.add_human_messages(messages, task_id, event_sink)
    return True


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run one Fox agent from the terminal.")
    parser.add_argument("task", help="What the agent should do.")
    parser.add_argument("model_key", nargs="?", default=None,
                        help="Model registry key (default: default_chat in roster.json).")
    parser.add_argument("--workspace", default=None,
                        help="Directory the agent may read and write. Defaults to the "
                             "current directory.")
    parser.add_argument("--allow-unsafe-workspace", action="store_true",
                        help="Permit a drive root or your home directory as the workspace.")
    parser.add_argument("--mode", default=permissions.WORKSPACE_WRITE, choices=permissions.MODES,
                        help="Permission mode (default: workspace-write).")
    args = parser.parse_args()

    try:
        ws_root = paths.set_workspace(args.workspace or paths.workspace(),
                                      allow_unsafe=args.allow_unsafe_workspace)
    except paths.WorkspaceError as e:
        raise SystemExit(f"error: {e}")

    print(f"\033[90mworkspace: {ws_root}\033[0m")
    run_agent(args.task, model_key=args.model_key, mode=args.mode)
