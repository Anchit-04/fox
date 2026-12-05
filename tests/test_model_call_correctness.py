import importlib.util
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx
import openai

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import agent
from foxharness.calls import generate_or_pause, is_context_overflow
from foxharness.history import History
from foxharness.providers import ProviderResponse, ToolCall, ToolResult, Turn
from foxharness.providers.base import TRUNCATED, Cancelled, backoff, cancel_on, retry_after
from foxharness.providers.openai_compatible import OpenAICompatibleProvider

HAS_ANTHROPIC = importlib.util.find_spec("anthropic") is not None
REQUEST = httpx.Request("POST", "https://example.invalid/v1/chat/completions")


def fake_key(test):
    patcher = mock.patch.dict(os.environ, {"FAKE_KEY": "k"})
    patcher.start()
    test.addCleanup(patcher.stop)


def completion(finish_reason, *calls, content=None):
    tool_calls = [SimpleNamespace(id=f"c{i}", function=SimpleNamespace(name=name, arguments=args))
                  for i, (name, args) in enumerate(calls)]
    message = SimpleNamespace(content=content, tool_calls=tool_calls or None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish_reason)])


class OpenAITruncation(unittest.TestCase):
    def setUp(self):
        fake_key(self)
        self.provider = OpenAICompatibleProvider("m", "FAKE_KEY", "https://example.invalid/v1")

    def generate(self, response):
        with mock.patch.object(self.provider._client.chat.completions, "create", return_value=response) as create:
            result = self.provider.generate([], [], "s")
        self.sent = create.call_args.kwargs
        return result

    def test_length_marks_only_the_last_call(self):
        result = self.generate(completion("length", ("read_file", '{"path": "a"}'),
                                          ("write_file", '{"path": "b", "content": "x')))
        self.assertTrue(result.truncated)
        self.assertIsNone(result.tool_calls[0].raw)
        self.assertTrue(result.tool_calls[1].raw[TRUNCATED])

    def test_a_normal_stop_marks_nothing(self):
        result = self.generate(completion("tool_calls", ("read_file", '{"path": "a"}')))
        self.assertFalse(result.truncated)
        self.assertIsNone(result.tool_calls[0].raw)

    def test_max_tokens_is_sent_only_when_configured(self):
        self.generate(completion("stop", content="hi"))
        self.assertNotIn("max_tokens", self.sent)
        self.provider.max_output_tokens = 8000
        self.generate(completion("stop", content="hi"))
        self.assertEqual(self.sent["max_tokens"], 8000)

    def test_the_sdk_does_not_retry_on_its_own(self):
        self.assertEqual(self.provider._client.max_retries, 0)


class OpenAIRetries(unittest.TestCase):
    def setUp(self):
        fake_key(self)
        self.provider = OpenAICompatibleProvider("m", "FAKE_KEY", "https://example.invalid/v1")

    def run_with(self, *effects):
        with mock.patch.object(self.provider._client.chat.completions, "create", side_effect=list(effects)) as create, \
                mock.patch("foxharness.providers.openai_compatible.backoff") as waited:
            result = self.provider.generate([], [], "s")
        return result, create.call_count, [c.args[0] for c in waited.call_args_list]

    def test_a_dropped_connection_is_retried(self):
        result, calls, _ = self.run_with(openai.APIConnectionError(request=REQUEST), completion("stop", content="hi"))
        self.assertEqual((result.text, calls), ("hi", 2))

    def test_a_timeout_is_retried(self):
        result, calls, _ = self.run_with(openai.APITimeoutError(request=REQUEST), completion("stop", content="hi"))
        self.assertEqual((result.text, calls), ("hi", 2))

    def test_retry_after_is_honoured(self):
        limited = openai.RateLimitError("slow down", body=None,
                                        response=httpx.Response(429, request=REQUEST, headers={"retry-after": "7"}))
        _, _, waits = self.run_with(limited, completion("stop", content="hi"))
        self.assertEqual(waits, [7.0])

    def test_a_rate_limit_is_tried_five_times_in_total(self):
        limited = openai.RateLimitError("slow down", body=None, response=httpx.Response(429, request=REQUEST))
        with mock.patch.object(self.provider._client.chat.completions, "create", side_effect=[limited] * 10) as create, \
                mock.patch("foxharness.providers.openai_compatible.backoff"):
            with self.assertRaises(openai.RateLimitError):
                self.provider.generate([], [], "s")
        self.assertEqual(create.call_count, 5)


@unittest.skipUnless(HAS_ANTHROPIC, "anthropic package not installed")
class AnthropicTruncation(unittest.TestCase):
    def setUp(self):
        fake_key(self)
        from foxharness.providers.anthropic import AnthropicProvider
        self.provider = AnthropicProvider("claude-test", "FAKE_KEY")

    def generate(self, *content, stop_reason):
        message = SimpleNamespace(content=list(content), stop_reason=stop_reason, stop_details=None)
        cm = mock.MagicMock()
        cm.__enter__.return_value.get_final_message.return_value = message
        with mock.patch.object(self.provider._client.messages, "stream", return_value=cm):
            return self.provider.generate([Turn(role="user", text="hi")], [], "s")

    def test_a_cut_off_tool_call_is_marked(self):
        call = SimpleNamespace(type="tool_use", id="t1", name="write_file", input={"path": "a"})
        result = self.generate(SimpleNamespace(type="text", text="Writing."), call, stop_reason="max_tokens")
        self.assertTrue(result.truncated)
        self.assertTrue(result.tool_calls[0].raw[TRUNCATED])

    def test_cut_off_text_after_a_whole_call_leaves_the_call_alone(self):
        call = SimpleNamespace(type="tool_use", id="t1", name="read_file", input={"path": "a"})
        result = self.generate(call, SimpleNamespace(type="text", text="and then"), stop_reason="max_tokens")
        self.assertTrue(result.truncated)
        self.assertIsNone(result.tool_calls[0].raw)

    def test_the_sdk_does_not_retry_on_its_own(self):
        self.assertEqual(self.provider._client.max_retries, 0)

    def test_a_dropped_connection_is_retried(self):
        import anthropic
        ok = mock.MagicMock()
        ok.__enter__.return_value.get_final_message.return_value = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="hi")], stop_reason="end_turn", stop_details=None)
        effects = [anthropic.APIConnectionError(request=REQUEST), ok]
        with mock.patch.object(self.provider._client.messages, "stream", side_effect=effects) as stream, \
                mock.patch("foxharness.providers.anthropic.backoff"):
            result = self.provider.generate([Turn(role="user", text="hi")], [], "s")
        self.assertEqual((result.text, stream.call_count), ("hi", 2))


class TruncatedCallsAreNotRun(unittest.TestCase):
    def test_the_model_is_told_to_split_the_write(self):
        tc = ToolCall("c1", "write_file", {"path": "a.py", "content": "def f("}, raw={TRUNCATED: True})
        with mock.patch.object(agent, "execute_tool") as execute:
            result = agent.run_tool_call(tc, mode="workspace-write", approver=None, model_key="m",
                                         todo_manager=None, mem=None)
        execute.assert_not_called()
        self.assertIn("output limit", json.loads(result)["error"])


class Backoff(unittest.TestCase):
    def test_without_a_cancel_event_it_just_waits(self):
        started = time.perf_counter()
        backoff(0.01)
        self.assertGreaterEqual(time.perf_counter() - started, 0.009)

    def test_a_stop_wakes_it_early(self):
        stop = threading.Event()
        threading.Timer(0.05, stop.set).start()
        started = time.perf_counter()
        with cancel_on(stop), self.assertRaises(Cancelled):
            backoff(30)
        self.assertLess(time.perf_counter() - started, 5)

    def test_the_event_is_only_for_this_thread_and_block(self):
        stop = threading.Event()
        stop.set()
        with cancel_on(stop):
            pass
        backoff(0)

    def test_retry_after_is_capped_and_never_shorter_than_the_default(self):
        def error(value):
            return SimpleNamespace(response=SimpleNamespace(headers={"retry-after": value}))
        self.assertEqual(retry_after(error("600"), 2), 60)
        self.assertEqual(retry_after(error("0"), 2), 2)
        self.assertEqual(retry_after(error("soon"), 4), 4)
        self.assertEqual(retry_after(Exception(), 1), 1)


class StatusError(Exception):
    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code


class Scripted:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.seen = []

    def generate(self, history, tools, system_prompt):
        self.seen.append([tr.content for t in history for tr in t.tool_results])
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


TOO_LONG = StatusError(400, "prompt is too long: 250000 tokens > 200000 maximum")


class ContextOverflow(unittest.TestCase):
    def history(self):
        history = History("read the logs")
        history.add(Turn(role="assistant", tool_calls=[ToolCall("c1", "read_file", {"path": "big.log"})]))
        history.add_result(ToolResult("c1", "read_file", "x" * 500_000))
        return history

    def call(self, provider, history):
        events = []
        with mock.patch("foxharness.calls.current_provider", side_effect=lambda p, k: p):
            result = generate_or_pause(provider, history, [], "s", model_key="m", task_id=None,
                                       event_sink=lambda e, p: events.append(e), injection_queue=None)
        return result, events

    def test_messages_from_each_provider_are_recognised(self):
        for message in ("prompt is too long: 210000 tokens > 200000 maximum",
                        "This model's maximum context length is 131072 tokens",
                        "The input token count (1200000) exceeds the maximum number of tokens allowed (1048576)."):
            with self.subTest(message=message):
                self.assertTrue(is_context_overflow(StatusError(400, message)))

    def test_other_bad_requests_are_not_overflow(self):
        self.assertFalse(is_context_overflow(StatusError(400, "tools.0.name: invalid")))
        self.assertFalse(is_context_overflow(StatusError(429, "too many tokens per minute")))

    def test_big_results_are_shrunk_and_the_call_retried(self):
        provider = Scripted(TOO_LONG, ProviderResponse(text="done", tool_calls=[]))
        history = self.history()
        (_, response), events = self.call(provider, history)
        self.assertEqual(response.text, "done")
        self.assertEqual(events, ["context_trimmed", "model_called"])
        self.assertLess(len(provider.seen[1][0]), 3_000)
        self.assertIn("chars removed", history.turns[-1].tool_results[0].content)

    def test_it_only_tries_once(self):
        provider = Scripted(TOO_LONG, TOO_LONG)
        with self.assertRaises(StatusError):
            self.call(provider, self.history())

    def test_nothing_to_shrink_raises_straight_away(self):
        provider = Scripted(TOO_LONG)
        with self.assertRaises(StatusError):
            self.call(provider, History("hi"))


if __name__ == "__main__":
    unittest.main()
