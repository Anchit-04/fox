import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import agent
from foxharness import memory
from foxharness import permissions
from foxharness.orchestration import dispatch
from foxharness.orchestration.claims import FileClaims
from foxharness.orchestration.dispatch import NO_REPORT, TaskInbox
from foxharness.orchestration.executor_tools import EXECUTOR_TOOLS, REPORT_NUDGE, REPORT_REMINDER, ReportCollector
from foxharness.orchestration.tasks import Lane, Task, TaskStatus
from foxharness.providers import ProviderResponse, ToolCall

GOOD = {"outcome": "listed the pairs", "changes": [], "validation": "none", "blockers": []}


class Scripted:
    def __init__(self, *script):
        self.script = list(script)
        self.histories = []

    def generate(self, history, tools, system_prompt):
        self.histories.append(list(history))
        return self.script.pop(0) if self.script else ProviderResponse(text="(script exhausted)", tool_calls=[])


def text(words):
    return ProviderResponse(text=words, tool_calls=[])


def report():
    return ProviderResponse(text=None, tool_calls=[ToolCall("r", "report", GOOD)])


class Nudge(unittest.TestCase):
    def run_with(self, model, stop_when=None, nudge=REPORT_NUDGE):
        collector = ReportCollector()
        with mock.patch.object(agent, "get_provider", return_value=model):
            final = agent.run_agent("task", model_key="fake-model", verbose=False, interactive=False,
                                    mem=memory.Memory.scratch(), tools=EXECUTOR_TOOLS, browse=False,
                                    extra_handlers=collector.handlers(),
                                    stop_when=stop_when or (lambda: collector.done), finish_nudge=nudge)
        return collector, final

    def test_a_plain_text_answer_gets_one_reminder_and_then_reports(self):
        model = Scripted(text("here are the 5 pairs"), report())
        collector, _ = self.run_with(model)
        self.assertTrue(collector.done)
        self.assertEqual(len(model.histories), 2)
        self.assertEqual(model.histories[1][-1].text, REPORT_NUDGE)

    def test_the_reminder_comes_only_once_and_keeps_the_first_answer(self):
        model = Scripted(text("here are the 5 pairs"), text("sure, done"))
        collector, final = self.run_with(model)
        self.assertFalse(collector.done)
        self.assertEqual(len(model.histories), 2)
        self.assertEqual(final, "here are the 5 pairs\n\nsure, done")

    def test_a_stopped_executor_is_not_reminded(self):
        model = Scripted(text("halfway"), report())
        collector, _ = self.run_with(model, stop_when=lambda: True)
        self.assertEqual(len(model.histories), 1)

    def test_without_a_reminder_the_run_ends_as_before(self):
        model = Scripted(text("chatting"), report())
        collector, final = self.run_with(model, nudge=None)
        self.assertEqual((len(model.histories), final), (1, "chatting"))


class LastMessage(unittest.TestCase):
    def test_a_failed_run_carries_the_executors_last_message(self):
        self.assertEqual(dispatch._no_report("| 1 | a.jpg | b.jpg |"),
                         f"{NO_REPORT}. Its last message, unchecked:\n| 1 | a.jpg | b.jpg |")

    def test_no_text_means_the_plain_error(self):
        self.assertEqual(dispatch._no_report(""), NO_REPORT)
        self.assertEqual(dispatch._no_report(None), NO_REPORT)

    def test_a_long_message_is_cut(self):
        error = dispatch._no_report("x" * 10000)
        self.assertLess(len(error), dispatch.LAST_TEXT_CHARS + 100)
        self.assertTrue(error.endswith(" [...]"))


class FollowUps(unittest.TestCase):
    def test_a_follow_up_repeats_the_report_rule_and_a_silent_run_passes_its_text_on(self):
        seen = {}

        def executor(text, **kw):
            seen["message"] = kw["history"].turns[-1].text
            seen["nudge"] = kw["finish_nudge"]
            return "here are the 5 pairs"

        journal = mock.Mock(turns=lambda task_id: [], recorder=lambda task_id: None)
        inbox = TaskInbox()
        task = Task("t3", "sort downloads", Lane.READ, [], status=TaskStatus.DONE)
        with mock.patch.object(dispatch, "run_agent", executor), \
                mock.patch.object(dispatch.routing, "pick_executor", lambda preferred=None, fallback=None: "fake"):
            dispatch.continue_task(task, "[Message from the orchestrator]: list the pairs", permissions.WORKSPACE_WRITE,
                                   claims=FileClaims(), inbox=inbox, mem=memory.Memory.scratch(), journal=journal)
            [finished] = inbox.wait(10)
        self.assertTrue(seen["message"].endswith(REPORT_REMINDER))
        self.assertEqual(seen["nudge"], REPORT_NUDGE)
        self.assertEqual(finished.task.status, TaskStatus.FAILED)
        self.assertIn("here are the 5 pairs", finished.task.error)


if __name__ == "__main__":
    unittest.main()
