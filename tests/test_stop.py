import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import memory
from foxharness import permissions
from foxharness import resume
from foxharness import worker
from foxharness import external
from foxharness.approval import REFUSED_SESSION_ENDED, REFUSED_STOPPED, ApprovalGate, TaskApprover
from foxharness.external import stream
from foxharness.external.runner import Outcome
from foxharness.injection import InjectionQueue
from foxharness.orchestration import dispatch
from foxharness.orchestration import orchestrator as orch
from foxharness.orchestration.claims import FileClaims
from foxharness.orchestration.dispatch import STOPPED, TaskInbox
from foxharness.orchestration.tasks import Lane, Task, TaskStatus
from foxharness.providers import ProviderResponse, ToolCall, Turn


def until(check, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("condition never became true")
        time.sleep(0.01)


def executor_until_stopped(text, **kw):
    until(kw["stop_when"], timeout=10)


class Approvals(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.gate = ApprovalGate(emit=lambda e, p: self.events.append((e, p)))

    def ask(self, approver, results):
        thread = threading.Thread(target=lambda: results.append(approver.approve("run_bash_command", {}, "why")))
        thread.start()
        return thread

    def test_an_approval_says_which_task_asked(self):
        results = []
        thread = self.ask(TaskApprover(self.gate, "t3", threading.Event()), results)
        until(lambda: self.events)
        self.assertEqual(self.events[0][1]["task_id"], "t3")
        self.gate.respond(self.events[0][1]["request_id"], True)
        thread.join(5)
        self.assertEqual(results, [True])

    def test_cancelling_a_task_refuses_only_its_own_approvals(self):
        mine, other = [], []
        stop = threading.Event()
        first = self.ask(TaskApprover(self.gate, "t1", stop), mine)
        second = self.ask(TaskApprover(self.gate, "t2", threading.Event()), other)
        until(lambda: len(self.events) == 2)
        stop.set()
        self.gate.cancel("t1")
        first.join(5)
        self.assertEqual(mine, [False])
        self.assertTrue(second.is_alive())
        self.gate.close()
        second.join(5)

    def test_a_stopped_task_asks_nobody(self):
        stop = threading.Event()
        stop.set()
        approver = TaskApprover(self.gate, "t1", stop)
        self.assertFalse(approver.approve("run_bash_command", {}, "why"))
        self.assertEqual(self.events, [])
        self.assertEqual(approver.refusal(), REFUSED_STOPPED)

    def test_an_ended_session_is_not_a_user_denial(self):
        self.gate.close()
        self.assertEqual(self.gate.refusal(), REFUSED_SESSION_ENDED)
        self.assertEqual(TaskApprover(self.gate, "t1", threading.Event()).refusal(), REFUSED_SESSION_ENDED)


class ExternalProcess(unittest.TestCase):
    def test_a_stop_kills_the_cli_process(self):
        stopped = []
        with mock.patch.object(stream.sandbox_client, "start", return_value={"process": "p1", "status": "running"}), \
                mock.patch.object(stream.sandbox_client, "read",
                                  return_value={"process": "p1", "status": "running", "output": ""}), \
                mock.patch.object(stream.sandbox_client, "stop", side_effect=stopped.append):
            flag = threading.Event()
            threading.Timer(0.05, flag.set).start()
            with self.assertRaises(stream.Stopped):
                stream.follow("cli", lambda line: None, poll_seconds=0.01, should_stop=flag.is_set)
        self.assertEqual(stopped, ["p1"])


class StoppingTasks(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.inbox = TaskInbox()
        self.claims = FileClaims()
        self.mem = memory.Memory.scratch()
        self.patch(dispatch, "run_agent", executor_until_stopped)
        self.patch(dispatch.routing, "pick_executor", lambda preferred=None, fallback=None: "fake-model")

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start(self, task):
        return dispatch.start_task(task, permissions.WORKSPACE_WRITE, claims=self.claims, inbox=self.inbox,
                                   mem=self.mem, event_sink=lambda e, p: self.events.append((e, p)))

    def test_a_stopped_executor_ends_cancelled_and_frees_its_files(self):
        task = Task("t1", "slow", Lane.WRITE, ["a.py"])
        self.start(task)
        until(lambda: task.status is TaskStatus.RUNNING)
        self.assertTrue(dispatch.stop_task(task, None))
        [finished] = self.inbox.wait(10)
        self.assertEqual((finished.task.status, finished.task.error), (TaskStatus.CANCELLED, STOPPED))
        self.assertEqual(self.claims.claim("t2", ["a.py"]), [])

    def test_a_finished_task_cannot_be_stopped(self):
        task = Task("t1", "x", Lane.READ, [], status=TaskStatus.DONE)
        self.assertFalse(dispatch.stop_task(task, None))
        self.assertFalse(task.stop.is_set())

    def test_continuing_a_stopped_task_clears_the_stop(self):
        task = Task("t1", "x", Lane.READ, [], status=TaskStatus.CANCELLED, error=STOPPED)
        task.stop.set()
        task.reopen()
        self.assertFalse(task.stop.is_set())

    def test_a_stopped_external_agent_is_cancelled_and_keeps_its_session(self):
        def run(name, text, mode, *, task_id, event_sink, resume=None, should_stop=lambda: False):
            until(should_stop, timeout=10)
            return Outcome(ok=False, final_text="", failure="stopped before it finished", session_id="sess-9")

        self.patch(dispatch.routing, "pick_executor", lambda preferred=None, fallback=None: "claude-code")
        self.patch(external, "run", run)
        task = Task("t1", "fix it", Lane.WRITE, ["a.py"])
        self.start(task)
        until(lambda: task.status is TaskStatus.RUNNING)
        dispatch.stop_task(task, None)
        [finished] = self.inbox.wait(10)
        self.assertEqual(finished.task.status, TaskStatus.CANCELLED)
        self.assertEqual(finished.task.external_session, "sess-9")


class StoppingTheOrchestrator(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.mem = memory.Memory.scratch()
        self.queue = InjectionQueue()
        self.stop = None
        self.patch(dispatch, "run_agent", executor_until_stopped)
        self.patch(dispatch.routing, "pick_executor", lambda preferred=None, fallback=None: "fake-exec")

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_with(self, *responses):
        model = Scripted(*responses)
        self.patch(orch, "get_provider", lambda key: model)
        final = orch.run_orchestrator("do the week", mem=self.mem, model_key="claude-opus",
                                      event_sink=lambda e, p: self.events.append((e, p)),
                                      injection_queue=self.queue, on_stop=lambda f: setattr(self, "stop", f))
        return model, final

    def status(self, task_id):
        return [p["status"] for e, p in self.events if e == "task_status_changed" and p["task_id"] == task_id][-1]

    def test_stopping_everything_cancels_the_tasks_and_waits_for_you(self):
        def stop_soon():
            def go():
                until(lambda: self.status("t1") == "running")
                self.stop(None)
                until(lambda: any(e == "awaiting_input" for e, _ in self.events))
                self.queue.close(None)
            threading.Thread(target=go).start()
            return ProviderResponse(text=None, tool_calls=[ToolCall("w", "wait_for_tasks", {})])

        model, _ = self.run_with(
            ProviderResponse(text=None, tool_calls=[ToolCall("a", "delegate_task",
                                                             {"description": "slow", "lane": "read", "scope": []})]),
            stop_soon,
        )
        self.assertEqual(self.status("t1"), "cancelled")
        turns = [p["text"] for e, p in self.events if e == "agent_turn"]
        self.assertEqual(turns[-1], orch.STOPPED_NOTE)
        self.assertEqual(len(model.requests), 2)

    def test_the_orchestrator_can_stop_its_own_task(self):
        model, final = self.run_with(
            ProviderResponse(text=None, tool_calls=[ToolCall("a", "delegate_task",
                                                             {"description": "slow", "lane": "read", "scope": []})]),
            ProviderResponse(text=None, tool_calls=[ToolCall("s", "stop_task", {"task_id": "t1"})]),
            ProviderResponse(text=None, tool_calls=[ToolCall("w", "wait_for_tasks", {})]),
            lambda: (self.queue.close(None), ProviderResponse(text="Stopped t1.", tool_calls=[]))[1],
        )
        results = [p["content"] for e, p in self.events if e == "tool_result"]
        self.assertIn("t1 is stopping. Its result will arrive as a message.", results)
        self.assertTrue(any("t1 [read] cancelled: stopped before it finished" in r for r in results))
        self.assertEqual(final, "Stopped t1.")


class Scripted:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def generate(self, history, tools, system_prompt):
        self.requests.append(list(history))
        if self.responses:
            response = self.responses.pop(0)
            return response() if callable(response) else response
        return ProviderResponse(text="(done)", tool_calls=[])


class EndingAChat(unittest.TestCase):
    def test_ending_a_chat_stops_its_tasks_but_a_shutdown_does_not(self):
        calls = []
        session = worker.Session(mock.Mock(), "s1")
        session.stop = calls.append
        session.end(stop_tasks=False)
        self.assertEqual(calls, [])
        session.end()
        self.assertEqual(calls, [None])


class ResumingAnIdleChat(unittest.TestCase):
    def test_an_earlier_resume_note_does_not_make_an_idle_chat_look_busy(self):
        turns = [Turn(role="user", text="do the week"), Turn(role="assistant", text="All done."),
                 Turn(role="user", text=f"{resume.NOTE_HEAD} It stopped at noon (paused: idle).")]
        self.assertTrue(resume.was_waiting(turns))

    def test_a_human_message_after_the_note_still_counts_as_work(self):
        turns = [Turn(role="assistant", text="All done."),
                 Turn(role="user", text=f"{resume.NOTE_HEAD} It stopped at noon."),
                 Turn(role="user", text="[Message from human]: carry on")]
        self.assertFalse(resume.was_waiting(turns))


if __name__ == "__main__":
    unittest.main()
