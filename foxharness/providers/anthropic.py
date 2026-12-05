"""
Anthropic (Claude) adapter. Optional dependency — install with:
    pip install anthropic

Import is deferred to __init__ so the rest of the provider package (and
models that don't need Claude) still work without this package installed.
"""

from .base import (REQUEST_TIMEOUT_SECONDS, Provider, ProviderResponse, ToolCall, Turn, Usage, backoff,
                   mark_truncated, retry_after)

MAX_RETRIES = 5
MAX_TOKENS = 16000
CACHE = {"type": "ephemeral"}


class AnthropicProvider(Provider):
    streams = True

    def __init__(self, model_id: str, env_key: str, base_url: str | None = None):
        super().__init__(model_id, env_key, base_url)
        try:
            import anthropic
        except ImportError as e:
            raise RuntimeError(
                "AnthropicProvider needs the `anthropic` package: pip install anthropic"
            ) from e
        self._anthropic = anthropic
        self._client = anthropic.Anthropic(
            api_key=self.api_key, base_url=self.base_url, timeout=REQUEST_TIMEOUT_SECONDS, max_retries=0
        )

    def generate(self, history: list[Turn], tools: list[dict], system_prompt: str, on_text=None) -> ProviderResponse:
        messages = _to_anthropic_messages(history)
        anthropic_tools = [
            {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
            for t in tools
        ]
        extra = {"tools": anthropic_tools} if anthropic_tools else {}
        response = self._create_with_retry(
            on_text,
            model=self.model_id,
            max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": system_prompt, "cache_control": CACHE}],
            messages=messages,
            cache_control=CACHE,
            **extra,
        )
        if response.stop_reason == "refusal":
            category = response.stop_details.category if response.stop_details else None
            raise RuntimeError(f"{self.model_id} refused the request (category: {category})")

        text = "".join(b.text for b in response.content if b.type == "text") or None
        tool_calls = [
            ToolCall(id=b.id, name=b.name, args=b.input)
            for b in response.content if b.type == "tool_use"
        ]
        truncated = response.stop_reason == "max_tokens"
        if truncated and response.content and response.content[-1].type == "tool_use":
            mark_truncated(tool_calls)
        return ProviderResponse(text=text, tool_calls=tool_calls, raw=list(response.content),
                                usage=_usage(getattr(response, "usage", None)), truncated=truncated)

    def _create_with_retry(self, on_text=None, **kwargs):
        a = self._anthropic
        transient = (a.RateLimitError, a.OverloadedError, a.ServiceUnavailableError, a.InternalServerError,
                     a.APIConnectionError)
        for attempt in range(MAX_RETRIES):
            try:
                with self._client.messages.stream(**kwargs) as stream:
                    if on_text is not None:
                        for text in stream.text_stream:
                            on_text(text)
                    return stream.get_final_message()
            except transient as e:
                if attempt == MAX_RETRIES - 1:
                    raise
                if on_text is not None:
                    on_text(None)
                wait = retry_after(e, 2 ** attempt)
                reason = _reason(a, e)
                print(f"\033[91m{reason}, waiting {wait:.0f}s (attempt {attempt + 1}/{MAX_RETRIES})...\033[0m")
                backoff(wait)


def _reason(a, error) -> str:
    if isinstance(error, a.RateLimitError):
        return "Rate limited"
    if isinstance(error, a.APIConnectionError):
        return "Connection failed" if not isinstance(error, a.APITimeoutError) else "Timed out"
    return f"Server error ({error.status_code})"


def _usage(usage) -> Usage:
    if usage is None:
        return Usage()
    return Usage(
        input_tokens=usage.input_tokens or 0,
        output_tokens=usage.output_tokens or 0,
        cache_read_tokens=usage.cache_read_input_tokens or 0,
        cache_write_tokens=usage.cache_creation_input_tokens or 0,
    )


def _to_anthropic_messages(history: list) -> list:
    messages = []
    for turn in history:
        if turn.role == "user" and turn.tool_results:
            messages.append({"role": "user", "content": [_tool_result_block(tr) for tr in turn.tool_results]})
        elif turn.role == "assistant" and turn.raw is not None:
            messages.append({"role": "assistant", "content": turn.raw})
        elif turn.role == "assistant":
            content = []
            if turn.text:
                content.append({"type": "text", "text": turn.text})
            for tc in turn.tool_calls:
                content.append({"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.args})
            messages.append({"role": "assistant", "content": content})
        elif turn.images:
            content = [{"type": "text", "text": turn.text or ""}] + [_image_block(i) for i in turn.images]
            messages.append({"role": "user", "content": content})
        else:
            messages.append({"role": "user", "content": turn.text or ""})
    return messages


def _image_block(image) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": image.media_type, "data": image.data}}


def _tool_result_block(tr) -> dict:
    content = tr.content
    if tr.images:
        content = [{"type": "text", "text": tr.content}] + [_image_block(i) for i in tr.images]
    return {"type": "tool_result", "tool_use_id": tr.call_id, "content": content}
