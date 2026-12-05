import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import agent
from foxharness import memory
from foxharness.injection import InjectionQueue
from foxharness.providers import ProviderResponse


class Chat:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []

    def generate(self, history, tools, system_prompt):
        self.requests.append(list(history))
        return self.steps.pop(0)()


class KeepAliveChat(unittest.TestCase):
    def test_the_agent_remembers_its_own_reply_on_a_follow_up(self):
        queue = InjectionQueue()

        def first():
            queue.push(None, "and the tests?")
            return ProviderResponse(text="It is a shop app.", tool_calls=[])

        def second():
            queue.close(None)
            return ProviderResponse(text="Five test files.", tool_calls=[])

        chat, events = Chat(first, second), []
        with mock.patch.object(agent, "get_provider", lambda key: chat):
            final = agent.run_agent("what is this?", verbose=False, model_key="nemotron-super", interactive=False,
                                    mem=memory.Memory.scratch(), injection_queue=queue, keep_alive=True,
                                    event_sink=lambda e, p: events.append((e, p)))
        self.assertEqual(final, "Five test files.")
        follow_up = chat.requests[1]
        self.assertEqual([(t.role, t.text) for t in follow_up],
                         [("user", "what is this?"), ("assistant", "It is a shop app."),
                          ("user", "[Message from human]: and the tests?")])
        self.assertEqual([p for e, p in events if e == "awaiting_input"], [{"task_id": None}, {"task_id": None}])


class TurnCap(unittest.TestCase):
    def run_looping(self, **extra):
        from foxharness.providers import ToolCall

        def step():
            return ProviderResponse(text="", tool_calls=[ToolCall(id="c", name="todo_write", args={"todos": []})])

        chat = Chat(*[step] * 10)
        with mock.patch.object(agent, "get_provider", lambda key: chat), \
                mock.patch.object(agent, "MAX_ITERATIONS", 6):
            agent.run_agent("look around", verbose=False, model_key="nemotron-super", interactive=False,
                            mem=memory.Memory.scratch(), browse=False, **extra)
        return chat

    def test_an_executor_is_told_to_report_before_the_cap(self):
        chat = self.run_looping(stop_when=lambda: False)
        warned = [i for i, turns in enumerate(chat.requests)
                  if any(t.role == "user" and "turns left" in (t.text or "") for t in turns)]
        self.assertEqual(warned[0], 6 - agent.context.WRAP_UP_TURNS)
        self.assertEqual(len(chat.requests), 6)

    def test_a_chat_is_told_to_wrap_up_for_the_user_instead(self):
        chat = self.run_looping()
        notes = [t.text for t in chat.requests[-1] if t.role == "user" and "turns left" in (t.text or "")]
        self.assertEqual(len(notes), 1)
        self.assertIn("tell the user", notes[0])
        self.assertNotIn("report", notes[0])


if __name__ == "__main__":
    unittest.main()
