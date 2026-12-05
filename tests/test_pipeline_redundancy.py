import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness.history import IMAGE_DROPPED, History
from foxharness.providers import Image, ToolResult, Turn
from foxharness.store import Store
from foxharness.store.history_log import HistoryRecorder

PIXEL = Image(media_type="image/png", data="aGVsbG8=")


def started() -> dict:
    return {"task": "rename get_user", "workspace": "C:/fixture", "mode": "agent",
            "permission_mode": "workspace-write", "model_key": "nemotron-super", "parent_id": None}


class AttachLeavesOutResumeHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store.open(Path(tmp.name) / "fox.db")
        self.addCleanup(self.store.close)
        self.store.append_event("s1", "session_started", started())
        recorder = HistoryRecorder(self.store, "s1")
        recorder.turn(Turn(role="user", text="rename get_user"))
        self.store.append_event("s1", "tool_result", {"task_id": None, "name": "read_file", "content": "x" * 100})
        recorder.result(ToolResult("c1", "read_file", "x" * 100))
        recorder.compacted("summary")

    def test_the_view_has_what_the_app_shows_and_nothing_else(self):
        types = [e["type"] for e in self.store.session_view("s1")["turns"]]
        self.assertEqual(types, ["session_started", "tool_result"])

    def test_resume_still_reads_the_full_history(self):
        types = [e["type"] for e in self.store.history_events("s1")]
        self.assertEqual(types, ["history_turn", "history_result", "history_compacted"])

    def test_seq_numbers_still_show_the_true_order(self):
        seqs = [e["seq"] for e in self.store.session_view("s1")["turns"]]
        self.assertEqual(seqs, [1, 3])


class ScreenshotsAreDroppedInBatches(unittest.TestCase):
    def history(self, shots: int) -> History:
        history = History("task")
        for i in range(shots):
            history.add(Turn(role="user", tool_results=[ToolResult(f"c{i}", "browser_screenshot", f"shot {i}",
                                                                   images=[PIXEL])]))
        return history

    def images(self, history: History) -> list[int]:
        return [len(t.tool_results[0].images) for t in history.turns[1:]]

    def test_nothing_changes_until_the_slack_is_used_up(self):
        history = self.history(5)
        before = [t.tool_results[0].content for t in history.turns[1:]]
        history.keep_latest_images(2, slack=3)
        self.assertEqual(self.images(history), [1, 1, 1, 1, 1])
        self.assertEqual([t.tool_results[0].content for t in history.turns[1:]], before)

    def test_past_the_slack_it_trims_back_to_keep(self):
        history = self.history(6)
        history.keep_latest_images(2, slack=3)
        self.assertEqual(self.images(history), [0, 0, 0, 0, 1, 1])
        self.assertTrue(history.turns[1].tool_results[0].content.endswith(IMAGE_DROPPED))

    def test_the_old_messages_change_once_per_batch_not_every_screenshot(self):
        history = self.history(2)
        changes = 0
        last = None
        for i in range(2, 14):
            history.add(Turn(role="user", tool_results=[ToolResult(f"n{i}", "browser_screenshot", "shot",
                                                                   images=[PIXEL])]))
            history.keep_latest_images(2, slack=3)
            snapshot = [(len(t.tool_results[0].images), t.tool_results[0].content) for t in history.turns[1:-1]]
            if last is not None and snapshot[:len(last)] != last:
                changes += 1
            last = snapshot
        self.assertLessEqual(changes, 3)


if __name__ == "__main__":
    unittest.main()
