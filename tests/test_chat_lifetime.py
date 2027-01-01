import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import agent
from foxharness import context
from foxharness import memory
from foxharness.history import History
from foxharness.injection import HumanMessage, InjectionQueue
from foxharness.providers import ProviderResponse, ToolCall, ToolResult, Turn

CAP = 6


def tool_turn():
    return ProviderResponse(text="", tool_calls=[ToolCall(id="c", name="todo_write", args={"todos": []})])


def say(text):
    return ProviderResponse(text=text, tool_calls=[])


class Chat:
    def __init__(self, queue, script):
        self.queue = queue
        self.script = list(script)
        self.requests = []

    def generate(self, history, tools, system_prompt):
        self.requests.append(list(history))
        step = self.script.pop(0)
        return step(self.queue) if callable(step) else step


def then(action, response):
    def step(queue):
        action(queue)
        return response
    return step


def run_chat(script, task="first request"):
    queue = InjectionQueue()
    chat, events = Chat(queue, script), []
    with mock.patch.object(agent, "get_provider", lambda key: chat), \
            mock.patch.object(agent, "MAX_ITERATIONS", CAP):
        final = agent.run_agent(task, verbose=False, model_key="nemotron-super", interactive=False,
                                mem=memory.Memory.scratch(), browse=False, injection_queue=queue,
                                keep_alive=True, event_sink=lambda e, p: events.append(e))
    return final, chat, events


class TheTurnLimitIsPerMessage(unittest.TestCase):
    def test_two_messages_can_each_use_most_of_the_limit(self):
        busy = [tool_turn()] * (CAP - 1)
        script = busy + [then(lambda q: q.push(None, "second request"), say("first done"))] \
            + busy + [then(lambda q: q.close(None), say("second done"))]
        final, chat, events = run_chat(script)
        self.assertEqual(final, "second done")
        self.assertNotIn("error", events)

    def test_a_message_sent_mid_run_also_resets_it(self):
        script = [tool_turn()] * (CAP - 2) + [then(lambda q: q.push(None, "also this"), tool_turn())] \
            + [tool_turn()] * (CAP - 2) + [then(lambda q: q.close(None), say("both done"))]
        final, _, events = run_chat(script)
        self.assertEqual(final, "both done")
        self.assertNotIn("error", events)


class HittingTheLimitKeepsTheChat(unittest.TestCase):
    def test_the_chat_waits_for_the_user_and_carries_on(self):
        script = [tool_turn()] * CAP + [then(lambda q: q.close(None), say("picked up again"))]
        queue_holder = {}

        def push_after_cap(e):
            if e == "awaiting_input" and "q" in queue_holder:
                queue_holder["q"].push(None, "keep going")

        queue = InjectionQueue()
        queue_holder["q"] = queue
        chat = Chat(queue, script)
        events = []
        with mock.patch.object(agent, "get_provider", lambda key: chat), \
                mock.patch.object(agent, "MAX_ITERATIONS", CAP):
            final = agent.run_agent("loop", verbose=False, model_key="nemotron-super", interactive=False,
                                    mem=memory.Memory.scratch(), browse=False, injection_queue=queue,
                                    keep_alive=True,
                                    event_sink=lambda e, p: (events.append(e), push_after_cap(e)))
        self.assertEqual(final, "picked up again")
        self.assertIn("error", events)
        resumed = chat.requests[-1]
        cut = [tr.content for t in resumed for tr in t.tool_results if "turn limit" in tr.content]
        self.assertEqual(len(cut), 1)
        self.assertEqual(resumed[-1].text, f"{context.HUMAN_PREFIX}keep going")

    def test_a_one_shot_run_still_stops_at_the_limit(self):
        chat = Chat(None, [tool_turn()] * (CAP + 5))
        with mock.patch.object(agent, "get_provider", lambda key: chat), \
                mock.patch.object(agent, "MAX_ITERATIONS", CAP):
            agent.run_agent("loop", verbose=False, model_key="nemotron-super", interactive=False,
                            mem=memory.Memory.scratch(), browse=False)
        self.assertEqual(len(chat.requests), CAP)


class CompactionKeepsEveryRequest(unittest.TestCase):
    def history(self):
        history = History("fix the cart total")
        history.add(Turn(role="assistant", text="done"))
        history.add_human_messages([HumanMessage("now add a discount code")], None, None)
        history.add(Turn(role="assistant", tool_calls=[ToolCall("c1", "read_file", {"path": "cart.py"})]))
        history.add_result(ToolResult("c1", "read_file", "def total(): ..."))
        return history

    def test_the_latest_request_is_last_and_the_first_is_kept(self):
        requests = context.human_requests(self.history().turns)
        self.assertEqual(requests, ["fix the cart total", "now add a discount code"])
        summary = context.build_compact_input(requests, "", [])
        self.assertLess(summary.index("fix the cart total"), summary.index("now add a discount code"))
        self.assertIn("current request", summary)

    def test_a_second_compaction_reads_the_first_one_back(self):
        history = self.history()
        history.replace_with_summary(context.build_compact_input(context.human_requests(history.turns), "", []))
        history.add_human_messages([HumanMessage("and email the receipt")], None, None)
        self.assertEqual(context.human_requests(history.turns),
                         ["fix the cart total", "now add a discount code", "and email the receipt"])

    def test_multi_line_requests_survive_the_round_trip(self):
        requests = ["line one\nline two", "second"]
        summary = context.build_compact_input(requests, "", [])
        self.assertEqual(context.human_requests([Turn(role="user", text=summary)]), requests)

    def test_long_earlier_requests_are_cut_but_the_latest_is_whole(self):
        long = "x" * 10_000
        summary = context.build_compact_input([long, long], "", [])
        self.assertIn("chars cut", summary)
        self.assertIn(long, summary)

    def test_notes_and_tool_output_are_not_requests(self):
        turns = [Turn(role="user", text="task"),
                 Turn(role="user", text=context.WRAP_UP_NOTE.format(left=4)),
                 Turn(role="user", tool_results=[ToolResult("c", "x", "output")])]
        self.assertEqual(context.human_requests(turns), ["task"])

    def test_the_agent_compacts_with_the_latest_request(self):
        script = [tool_turn(),
                  then(lambda q: q.push(None, "second request"), say("first done")),
                  tool_turn(),
                  then(lambda q: q.close(None), say("all done"))]
        with mock.patch.object(context, "COMPACT_AT_CHARS", 1):
            _, chat, _ = run_chat(script)
        summary = chat.requests[-1][0].text
        self.assertIn("first request", summary)
        self.assertIn("second request", summary)
        self.assertLess(summary.index("first request"), summary.index("second request"))


if __name__ == "__main__":
    unittest.main()
