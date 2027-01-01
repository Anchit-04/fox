"""
Provider-agnostic types for the agent loop. Each adapter (gemini.py,
anthropic.py, openai_compatible.py) translates between these neutral shapes
and its own SDK's wire format — agent.py never touches a provider SDK
directly, so swapping models is a config change, not a rewrite.
"""

from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass, field
import os
import threading
import time

REQUEST_TIMEOUT_SECONDS = 120
MAX_RETRY_WAIT_SECONDS = 60
TRUNCATED = "truncated"

_local = threading.local()


class Cancelled(Exception):
    pass


@contextmanager
def cancel_on(event: threading.Event):
    before = getattr(_local, "cancel", None)
    _local.cancel = event
    try:
        yield
    finally:
        _local.cancel = before


def backoff(seconds: float) -> None:
    event = getattr(_local, "cancel", None)
    if event is None:
        time.sleep(seconds)
    elif event.wait(seconds):
        raise Cancelled("stopped while waiting to retry the model call")


def retry_after(error: Exception, default: float) -> float:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None) or {}
    try:
        hinted = float(headers.get("retry-after"))
    except (TypeError, ValueError):
        return default
    return min(max(hinted, default), MAX_RETRY_WAIT_SECONDS)


def mark_truncated(tool_calls: list) -> None:
    if tool_calls:
        last = tool_calls[-1]
        last.raw = {**(last.raw or {}), TRUNCATED: True}


@dataclass
class ToolCall:
    id: str          # provider-issued call id; adapters synthesize one if their SDK doesn't hand back an id (Gemini)
    name: str
    args: dict
    raw: dict | None = None  # opaque provider-private state (e.g. Gemini's thought_signature) — only that adapter reads it back


@dataclass(frozen=True)
class Image:
    media_type: str
    data: str


@dataclass
class ToolOutput:
    text: str
    images: list[Image] = field(default_factory=list)


@dataclass
class ToolResult:
    call_id: str      # must match the ToolCall.id it answers
    name: str
    content: str
    images: list[Image] = field(default_factory=list)


@dataclass
class Turn:
    """One entry in the conversation history."""
    role: str                                       # "user" | "assistant"
    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)     # assistant turn requesting tools
    tool_results: list[ToolResult] = field(default_factory=list)  # user turn carrying results back
    raw: list | None = None
    images: list[Image] = field(default_factory=list)
    attachments: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reported_cost: float | None = None

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens


@dataclass
class ProviderResponse:
    text: str | None
    tool_calls: list[ToolCall]
    raw: list | None = None
    usage: Usage = field(default_factory=Usage)
    truncated: bool = False


class Provider(ABC):
    """
    One LLM backend. Stateless per call: takes the full neutral history in,
    returns the model's next turn out. Doesn't retain conversation state
    itself — agent.py owns that.
    """

    streams = False

    def __init__(self, model_id: str, env_key: str, base_url: str | None = None):
        self.model_id = model_id
        self.api_key = os.environ.get(env_key)
        if not self.api_key:
            raise RuntimeError(
                f"Missing API key: set the {env_key} environment variable "
                f"(e.g. in .env) to use model_id={model_id!r}."
            )
        self.base_url = base_url

    @abstractmethod
    def generate(self, history: list[Turn], tools: list[dict], system_prompt: str) -> ProviderResponse:
        """Send the full history + provider-agnostic tool schemas, get the model's next turn back."""
        ...

    def validate(self) -> bool:
        """Confirms the key actually authenticates, via the cheapest call
        every SDK here supports: listing models. Not abstract since every
        adapter's client exposes .models.list() the same way. Never raises."""
        try:
            self._client.models.list()
            return True
        except Exception:
            return False
