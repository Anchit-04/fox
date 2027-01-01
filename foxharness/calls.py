import hashlib
import json
import os
import re
import time

from foxharness.events import emit
from foxharness.media import attachments as media
from foxharness.providers import ProviderResponse, Turn
from foxharness.providers.base import backoff
from foxharness.providers.config import MODEL_REGISTRY, call_cost, get_provider, has_vision

PAUSE_KINDS = {401: "key", 403: "key", 402: "credits", 404: "model", 429: "rate_limit"}
WAITABLE_KINDS = {"rate_limit", "provider"}
UNATTENDED_WAITS = 3
UNATTENDED_WAIT_SECONDS = 60
CONTEXT_OVERFLOW = re.compile(
    r"prompt is too long|context.{0,20}(length|window|limit)|maximum context|too many (input )?tokens"
    r"|input token count|exceeds the maximum number of tokens|request too large",
    re.IGNORECASE,
)


def _digest(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _turn_digest(turn: Turn) -> str:
    return _digest({
        "role": turn.role,
        "text": turn.text,
        "tool_calls": [[tc.id, tc.name, tc.args] for tc in turn.tool_calls],
        "tool_results": [[tr.call_id, tr.name, tr.content] for tr in turn.tool_results],
        "raw": turn.raw,
    })


def prefix_digest(turns: list[Turn], tools: list[dict], system_prompt: str) -> dict:
    return {"tools": _digest(tools), "system": _digest(system_prompt),
            "messages": [_turn_digest(turn) for turn in turns]}


STREAM_FLUSH_SECONDS = 0.05


class TextStream:
    def __init__(self, event_sink, task_id: str | None):
        self.event_sink = event_sink
        self.task_id = task_id
        self.pending = ""
        self.reset = False
        self.last = time.monotonic()

    def __call__(self, chunk: str | None) -> None:
        if chunk is None:
            self.pending, self.reset = "", True
            self.flush()
            return
        self.pending += chunk
        if time.monotonic() - self.last >= STREAM_FLUSH_SECONDS:
            self.flush()

    def flush(self) -> None:
        if self.pending or self.reset:
            emit(self.event_sink, "text_delta", {"task_id": self.task_id, "text": self.pending, "reset": self.reset})
        self.pending, self.reset, self.last = "", False, time.monotonic()


def timed_generate(provider, turns: list[Turn], tools: list[dict], system_prompt: str, *, model_key: str,
                   task_id: str | None, event_sink) -> ProviderResponse:
    prefix = prefix_digest(turns, tools, system_prompt)
    started = time.perf_counter()
    if event_sink is not None and getattr(provider, "streams", False):
        response = provider.generate(turns, tools, system_prompt, on_text=TextStream(event_sink, task_id))
    else:
        response = provider.generate(turns, tools, system_prompt)
    duration_ms = round((time.perf_counter() - started) * 1000)
    usage = response.usage
    cost, cost_source = call_cost(model_key, usage)
    emit(event_sink, "model_called", {
        "task_id": task_id, "model_key": model_key, "duration_ms": duration_ms,
        "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens, "cache_write_tokens": usage.cache_write_tokens,
        "cost": cost, "cost_source": cost_source, "prefix": prefix,
    })
    return response


def model_error_kind(error: Exception) -> str | None:
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    if not isinstance(status, int):
        return None
    if status >= 500:
        return "provider"
    return PAUSE_KINDS.get(status)


def is_context_overflow(error: Exception) -> bool:
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    return status in (400, 413) and bool(CONTEXT_OVERFLOW.search(str(error)))


def current_provider(provider, model_key: str):
    env_key = MODEL_REGISTRY.get(model_key, {}).get("env_key")
    fresh = os.environ.get(env_key) if env_key else None
    if fresh and getattr(provider, "api_key", fresh) != fresh:
        return get_provider(model_key)
    return provider


def generate_or_pause(provider, history, tools: list[dict], system_prompt: str, *, model_key: str,
                      task_id: str | None, event_sink, injection_queue):
    shrunk = False
    waits = 0
    while True:
        provider = current_provider(provider, model_key)
        try:
            turns = media.visible(history.turns, has_vision(model_key))
            return provider, timed_generate(provider, turns, tools, system_prompt, model_key=model_key,
                                            task_id=task_id, event_sink=event_sink)
        except Exception as error:
            if is_context_overflow(error) and not shrunk:
                shrunk = True
                saved = history.shrink_results()
                if saved:
                    emit(event_sink, "context_trimmed", {"task_id": task_id, "model_key": model_key,
                                                         "chars": saved, "message": str(error)})
                    continue
            kind = model_error_kind(error)
            if kind is None:
                raise
            if injection_queue is None:
                if kind not in WAITABLE_KINDS or waits >= UNATTENDED_WAITS:
                    raise
                waits += 1
                emit(event_sink, "model_retrying", {"task_id": task_id, "model_key": model_key, "kind": kind,
                                                    "message": str(error), "wait_seconds": UNATTENDED_WAIT_SECONDS,
                                                    "attempt": waits, "of": UNATTENDED_WAITS})
                backoff(UNATTENDED_WAIT_SECONDS)
                continue
            emit(event_sink, "model_error", {"task_id": task_id, "model_key": model_key, "kind": kind,
                                             "message": str(error)})
            messages = injection_queue.wait_for_message(task_id)
            if messages is None:
                raise
            history.add_human_messages(messages, task_id, event_sink)
            provider = get_provider(model_key)
