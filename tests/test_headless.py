import json
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import agent
from foxharness import calls
from foxharness import memory
from foxharness import permissions
from foxharness.approval import REFUSED_NO_HUMAN, DenyApprover, TaskApprover
from foxharness.calls import generate_or_pause
from foxharness.history import History
from foxharness.providers import ProviderResponse, ToolCall
from foxharness.providers.base import Cancelled, cancel_on

ASKS = permissions.Decision(permissions.ASK, "touches something outside the workspace")


class StatusError(Exception):
    def __init__(self, status_code):
        super().__init__(f"Error code: {status_code}")
        self.status_code = status_code


class Script:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def generate(self, history, tools, system_prompt):
        self.requests.append(list(history))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def ok(text="done"):
    return ProviderResponse(text=text, tool_calls=[])


class NobodyToAsk(unittest.TestCase):
    def call(self, approver):
        tc = ToolCall("c1", "run_bash_command", {"command": "curl example.com"})
        with mock.patch.object(agent.permissions, "classify", return_value=ASKS), \
                mock.patch.object(agent, "execute_tool") as execute:
            result = agent.run_tool_call(tc, mode=permissions.WORKSPACE_WRITE, approver=approver,
                                         model_key="m", todo_manager=None, mem=None)
        execute.assert_not_called()
        return json.loads(result)["error"]

    def test_the_model_is_told_nobody_is_there_not_that_the_user_said_no(self):
        error = self.call(DenyApprover())
        self.assertIn(REFUSED_NO_HUMAN, error)
        self.assertIn("final answer", error)
        self.assertNotIn("ask how to proceed", error)

    def test_an_executor_without_a_person_gets_the_same_message(self):
        error = self.call(TaskApprover(DenyApprover(), "t1", threading.Event()))
        self.assertIn(REFUSED_NO_HUMAN, error)

    def test_a_headless_run_with_an_ask_finishes(self):
        model = Script(ProviderResponse(text="", tool_calls=[ToolCall("c1", "run_bash_command",
                                                                      {"command": "curl example.com"})]),
                       ok("could not fetch it: needs approval"))
        with mock.patch.object(agent, "get_provider", lambda key: model), \
                mock.patch.object(agent.permissions, "classify", return_value=ASKS):
            final = agent.run_agent("fetch it", verbose=False, model_key="nemotron-super", interactive=False,
                                    mem=memory.Memory.scratch(), browse=False)
        self.assertEqual(final, "could not fetch it: needs approval")
        [result] = model.requests[1][-1].tool_results
        self.assertIn(REFUSED_NO_HUMAN, result.content)


class UnattendedModelErrors(unittest.TestCase):
    def call(self, provider):
        events = []
        with mock.patch("foxharness.calls.current_provider", side_effect=lambda p, k: p), \
                mock.patch("foxharness.calls.backoff") as waited:
            try:
                result = generate_or_pause(provider, History("task"), [], "s", model_key="m", task_id="t1",
                                           event_sink=lambda e, p: events.append((e, p)), injection_queue=None)
            finally:
                self.waits = [c.args[0] for c in waited.call_args_list]
        return result, events

    def test_a_rate_limit_is_waited_out_then_the_call_goes_through(self):
        provider = Script(StatusError(429), StatusError(503), ok())
        (_, response), events = self.call(provider)
        self.assertEqual(response.text, "done")
        self.assertEqual(self.waits, [calls.UNATTENDED_WAIT_SECONDS] * 2)
        retries = [p for e, p in events if e == "model_retrying"]
        self.assertEqual([(p["kind"], p["attempt"]) for p in retries], [("rate_limit", 1), ("provider", 2)])

    def test_it_gives_up_after_a_bounded_number_of_waits(self):
        provider = Script(*[StatusError(429)] * 10)
        with self.assertRaises(StatusError):
            self.call(provider)
        self.assertEqual(len(provider.requests), calls.UNATTENDED_WAITS + 1)

    def test_a_bad_key_is_not_waited_on(self):
        provider = Script(StatusError(401), ok())
        with self.assertRaises(StatusError):
            self.call(provider)
        self.assertEqual(self.waits, [])

    def test_stopping_an_executor_ends_the_wait(self):
        stop = threading.Event()
        stop.set()
        provider = Script(StatusError(429), ok())
        with cancel_on(stop), mock.patch("foxharness.calls.current_provider", side_effect=lambda p, k: p):
            with self.assertRaises(Cancelled):
                generate_or_pause(provider, History("task"), [], "s", model_key="m", task_id="t1",
                                  event_sink=None, injection_queue=None)


if __name__ == "__main__":
    unittest.main()
