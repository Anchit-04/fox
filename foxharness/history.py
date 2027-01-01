from foxharness.context import HUMAN_PREFIX
from foxharness.events import EventSink, emit
from foxharness.injection import HumanMessage
from foxharness.media import attachments as media
from foxharness.providers import ToolResult, Turn
from foxharness.tools import file_tools

IMAGE_DROPPED = "\n[An older image was removed here to save context.]"
SUMMARY_DROPPED = ("\n\n[The images the user attached are not shown in this summary. read_file shows one again, if you "
                   "still need it.]")
ATTACHED_DROPPED = "\n[The attached images were removed here to save context. read_file shows one again.]"
KEEP_ATTACHED = 10
ATTACHED_SLACK = 5
SHRINK_KEEP_CHARS = 2_000
RESULT_SHRUNK = ("\n[... {cut} chars removed: the conversation went over the model's context limit. "
                 "Run the tool again, on a smaller range, if you still need this.]")


def open_results(turn: Turn) -> bool:
    return turn.role == "user" and bool(turn.tool_results) and turn.text is None


class History:
    def __init__(self, task: str | None = None, recorder=None, turns: list[Turn] | None = None,
                 attachments: list[str] | None = None, **meta):
        self.recorder = recorder
        self.turns: list[Turn] = []
        if turns is not None:
            self.turns = list(turns)
        else:
            self.add(media.human_turn(task, attachments or [])[0], **meta)

    def add(self, turn: Turn, **meta) -> None:
        self.turns.append(turn)
        if self.recorder is not None:
            self.recorder.turn(turn, **meta)

    def add_result(self, result: ToolResult) -> None:
        if self.turns and open_results(self.turns[-1]):
            self.turns[-1].tool_results.append(result)
        else:
            self.turns.append(Turn(role="user", tool_results=[result]))
        if self.recorder is not None:
            self.recorder.result(result)

    def add_human_messages(self, messages: list[HumanMessage], task_id: str | None,
                           event_sink: EventSink | None) -> None:
        for msg in messages:
            turn, described = media.human_turn(f"{HUMAN_PREFIX}{msg.text}", msg.attachments)
            self.add(turn)
            self.allow_attachments()
            emit(event_sink, "human_message_injected", {"task_id": task_id, "content": msg.text,
                                                        "attachments": described})

    def attachments(self) -> list[str]:
        return list(dict.fromkeys(path for turn in self.turns for path in turn.attachments))

    def allow_attachments(self) -> None:
        for path in self.attachments():
            file_tools.attach_path(path)

    def replace_with_summary(self, text: str) -> None:
        kept = self.attachments()
        if any(turn.images for turn in self.turns):
            text += SUMMARY_DROPPED
        if self.recorder is not None:
            self.recorder.compacted(text, kept)
        self.turns = [Turn(role="user", text=text, attachments=kept)]

    def shrink_results(self, keep: int = SHRINK_KEEP_CHARS) -> int:
        saved = self.keep_attached_images(1, slack=0)
        for turn in self.turns:
            for result in turn.tool_results:
                if result.images:
                    result.images = []
                    result.content += IMAGE_DROPPED
                    saved += 1
                if len(result.content) > 2 * keep:
                    cut = len(result.content) - keep
                    result.content = result.content[:keep] + RESULT_SHRUNK.format(cut=cut)
                    saved += cut
        return saved

    def keep_attached_images(self, keep: int = KEEP_ATTACHED, slack: int = ATTACHED_SLACK) -> int:
        holders = [turn for turn in self.turns if turn.images]
        kept = dropped = 0
        full = sum(len(turn.images) for turn in holders) > keep + slack
        for turn in reversed(holders) if full else ():
            if kept and kept + len(turn.images) > keep:
                dropped += len(turn.images)
                turn.images = []
                turn.text = (turn.text or "") + ATTACHED_DROPPED
                kept = max(kept, keep)
            else:
                kept += len(turn.images)
        return dropped

    def keep_latest_images(self, keep: int, slack: int = 0) -> None:
        shown = sum(1 for turn in self.turns for result in turn.tool_results if result.images)
        if shown <= keep + slack:
            return
        kept = 0
        newest = next(turn for turn in reversed(self.turns) if turn.tool_results)
        for turn in reversed(self.turns):
            limit = keep + slack if turn is newest else keep
            for result in reversed(turn.tool_results):
                if not result.images:
                    continue
                if kept < limit:
                    kept += 1
                else:
                    result.images = []
                    result.content += IMAGE_DROPPED
