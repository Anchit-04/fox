import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import calls
from foxharness.providers import ProviderResponse
from foxharness.providers.openai_compatible import OpenAICompatibleProvider


def chunk(content=None, tool=None, finish=None, usage=None):
    tool_calls = None
    if tool is not None:
        index, call_id, name, arguments = tool
        tool_calls = [NS(index=index, id=call_id, function=NS(name=name, arguments=arguments))]
    choices = [] if content is None and tool is None and finish is None else [
        NS(delta=NS(content=content, tool_calls=tool_calls), finish_reason=finish)]
    return NS(choices=choices, usage=usage)


class FakeCompletions:
    def __init__(self, chunks, reject_stream=False):
        self.chunks = chunks
        self.reject_stream = reject_stream
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("stream"):
            if self.reject_stream:
                from openai import BadRequestError
                rejected = httpx.Response(400, request=httpx.Request("POST", "https://example.invalid/v1/chat"))
                raise BadRequestError("stream_options is not supported", response=rejected, body=None)
            return iter(self.chunks)
        message = NS(content="whole reply", tool_calls=None)
        return NS(choices=[NS(message=message, finish_reason="stop")], usage=None)


def provider(completions):
    with mock.patch.dict(os.environ, {"FAKE_KEY": "k"}):
        p = OpenAICompatibleProvider("fake-model", "FAKE_KEY")
    p._client = NS(chat=NS(completions=completions))
    return p


class OpenAIStreaming(unittest.TestCase):
    def test_text_arrives_in_pieces_and_the_reply_is_whole(self):
        usage = NS(prompt_tokens=10, completion_tokens=4, prompt_tokens_details=None)
        fake = FakeCompletions([chunk("Hel"), chunk("lo"), chunk(finish="stop"), chunk(usage=usage)])
        pieces = []
        response = provider(fake).generate([], [], "sys", on_text=pieces.append)
        self.assertEqual(pieces, ["Hel", "lo"])
        self.assertEqual(response.text, "Hello")
        self.assertEqual(response.usage.output_tokens, 4)
        self.assertTrue(fake.calls[0]["stream"])
        self.assertEqual(fake.calls[0]["stream_options"], {"include_usage": True})

    def test_tool_call_arguments_are_joined_across_chunks(self):
        fake = FakeCompletions([
            chunk(tool=(0, "c1", "read_file", '{"pa')),
            chunk(tool=(0, None, None, 'th": "a.py"}')),
            chunk(tool=(1, "c2", "list_dir", "{}")),
            chunk(finish="tool_calls"),
        ])
        response = provider(fake).generate([], [], "sys", on_text=lambda text: None)
        self.assertEqual([(c.id, c.name, c.args) for c in response.tool_calls],
                         [("c1", "read_file", {"path": "a.py"}), ("c2", "list_dir", {})])
        self.assertIsNone(response.text)

    def test_a_provider_that_refuses_streaming_falls_back_and_stops_trying(self):
        fake = FakeCompletions([], reject_stream=True)
        p = provider(fake)
        pieces = []
        response = p.generate([], [], "sys", on_text=pieces.append)
        self.assertEqual(response.text, "whole reply")
        self.assertEqual(pieces, [None])
        self.assertFalse(p.streams)

    def test_without_a_callback_it_does_not_stream(self):
        fake = FakeCompletions([])
        provider(fake).generate([], [], "sys")
        self.assertNotIn("stream", fake.calls[0])

    def test_an_empty_stream_is_an_error(self):
        with self.assertRaises(RuntimeError):
            provider(FakeCompletions([])).generate([], [], "sys", on_text=lambda text: None)


class Streamer:
    streams = True

    def __init__(self, pieces):
        self.pieces = pieces

    def generate(self, history, tools, system_prompt, on_text=None):
        for piece in self.pieces:
            on_text(piece)
        return ProviderResponse(text="".join(p for p in self.pieces if p), tool_calls=[])


class Plain:
    def generate(self, history, tools, system_prompt):
        return ProviderResponse(text="done", tool_calls=[])


class TimedGenerate(unittest.TestCase):
    def run_one(self, model, clock):
        events = []
        with mock.patch.object(calls.time, "monotonic", side_effect=clock):
            calls.timed_generate(model, [], [], "sys", model_key="nemotron-super", task_id="t1",
                                 event_sink=lambda e, p: events.append((e, p)))
        return events

    def test_chunks_are_batched_into_text_deltas(self):
        clock = iter([0.0, 0.01, 0.02, 0.2, 0.21, 0.22])
        events = self.run_one(Streamer(["a", "b", "c", "d"]), lambda: next(clock))
        deltas = [p for e, p in events if e == "text_delta"]
        self.assertEqual(deltas, [{"task_id": "t1", "text": "abc", "reset": False}])
        self.assertEqual(events[-1][0], "model_called")

    def test_a_retry_tells_the_tui_to_start_over(self):
        events = self.run_one(Streamer(["half", None, "whole"]), lambda: 0.0)
        deltas = [p for e, p in events if e == "text_delta"]
        self.assertEqual(deltas, [{"task_id": "t1", "text": "", "reset": True}])

    def test_a_provider_that_cannot_stream_is_called_as_before(self):
        events = self.run_one(Plain(), lambda: 0.0)
        self.assertEqual([e for e, _ in events], ["model_called"])


class LiveEventsAreNotSaved(unittest.TestCase):
    def test_the_worker_sends_a_delta_without_storing_it(self):
        from foxharness import worker
        session = worker.Session.__new__(worker.Session)
        session.session_id = "s1"
        session.store = mock.Mock()
        sent = []
        with mock.patch.object(worker, "send", sent.append):
            session.handle_event("text_delta", {"task_id": None, "text": "hi", "reset": False})
        session.store.append_event.assert_not_called()
        self.assertEqual(sent[0]["event"]["seq"], 0)
        self.assertEqual(sent[0]["event"]["text"], "hi")


if __name__ == "__main__":
    unittest.main()
