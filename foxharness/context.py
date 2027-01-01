"""
Context management: nothing truncates the growing turn history on its own,
so we periodically replace it with a compact summary instead. Safe because
todo_write already externalizes the one thing that matters — progress.

COMPACT_AT_CHARS: soft reset (smaller context, task keeps going).
MAX_ITERATIONS: hard stop, so a looping agent can't run forever.
"""

import json

MAX_ITERATIONS = 100
WRAP_UP_TURNS = 4
WRAP_UP_NOTE = ("[fox] You have {left} turns left on this task. Stop exploring and call `report` now with what "
                "you have found, and say what is still missing.")
CHAT_WRAP_UP_NOTE = ("[fox] You have {left} tool turns left for this request. Finish the most important part, "
                     "then tell the user what is done and what is left, so they can ask you to continue.")
TURN_CAP_RESULT = ("Not run: this request reached the {cap}-turn limit. Tell the user what is done and what is "
                   "left; they can ask you to continue.")
COMPACT_AT_CHARS = 600_000
IMAGE_CHARS = 12_000
HUMAN_PREFIX = "[Message from human]: "
REQUESTS_OPEN = "<requests>"
REQUESTS_CLOSE = "</requests>"
REQUEST_SEPARATOR = "\n-----\n"
EARLIER_REQUEST_CHARS = 2_000


def history_chars(history: list) -> int:
    total = 0
    for turn in history:
        total += len(turn.text or "")
        total += sum(len(json.dumps(tc.args)) for tc in turn.tool_calls)
        total += sum(len(tr.content) + IMAGE_CHARS * len(tr.images) for tr in turn.tool_results)
        total += IMAGE_CHARS * len(turn.images)
    return total


def should_compact(history: list) -> bool:
    return history_chars(history) >= COMPACT_AT_CHARS


def human_requests(turns: list) -> list[str]:
    requests = []
    for i, turn in enumerate(turns):
        if turn.role != "user" or turn.tool_results or not turn.text:
            continue
        if turn.text.startswith(HUMAN_PREFIX):
            requests.append(turn.text[len(HUMAN_PREFIX):])
        elif i == 0:
            requests.extend(_summarised_requests(turn.text) or [turn.text])
    return requests


def _summarised_requests(text: str) -> list[str]:
    start = text.find(REQUESTS_OPEN)
    end = text.find(REQUESTS_CLOSE, start)
    if start == -1 or end == -1:
        return []
    block = text[start + len(REQUESTS_OPEN):end].strip("\n")
    return [part for part in block.split(REQUEST_SEPARATOR) if part.strip()]


def _requests_block(requests: list[str]) -> str:
    kept = [r if i == len(requests) - 1 or len(r) <= EARLIER_REQUEST_CHARS
            else r[:EARLIER_REQUEST_CHARS] + f" [... {len(r) - EARLIER_REQUEST_CHARS} chars cut]"
            for i, r in enumerate(requests)]
    return f"{REQUESTS_OPEN}\n{REQUEST_SEPARATOR.join(kept)}\n{REQUESTS_CLOSE}"


def build_compact_input(requests: list[str], todo_checklist: str, recent_results: list) -> str:
    """
    Construct a fresh starting prompt that replaces a long interaction chain.
    Must include the just-computed tool results the model is waiting on —
    otherwise it won't know whether its last action succeeded.
    """
    parts = ["Everything the user has asked in this conversation, oldest first. The last one is the "
             "current request; the earlier ones are context:",
             _requests_block(requests)]

    if todo_checklist:
        parts.append(f"\nYour plan so far:\n{todo_checklist}")
        parts.append(
            "\n(Context was compacted to stay within limits — this is a fresh "
            "conversation, but your plan above reflects real progress. Do not "
            "redo steps already marked completed.)"
        )
    else:
        parts.append(
            "\n(Context was compacted to stay within limits — no plan was "
            "recorded yet. Use todo_write going forward, and check current "
            "file state before continuing since you may have partial progress.)"
        )

    if recent_results:
        parts.append("\nResults of your most recent actions, before this reset:")
        for r in recent_results:
            parts.append(f"- {r['name']}: {r['content'][:300]}")

    parts.append("\nContinue with the current request from here.")
    return "\n".join(parts)