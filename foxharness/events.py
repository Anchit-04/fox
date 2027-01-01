from typing import Callable

EventSink = Callable[[str, dict], None]


def emit(event_sink: "EventSink | None", event_type: str, payload: dict) -> None:
    if event_sink is not None:
        event_sink(event_type, payload)


EVENTS: dict[str, frozenset[str]] = {
    "session_started": frozenset({"task", "workspace", "mode", "permission_mode", "model_key", "parent_id",
                                 "memory_space", "attachments"}),
    "session_ended": frozenset({"status", "final_text"}),
    "session_resumed": frozenset({"reason"}),
    "task_reopened": frozenset({"task_id", "run"}),
    "session_archived": frozenset({"archived"}),
    "history_turn": frozenset({"task_id", "parent", "turn"}),
    "history_result": frozenset({"task_id", "parent", "result"}),
    "history_compacted": frozenset({"task_id", "parent", "summary", "attachments"}),
    "agent_turn": frozenset({"task_id", "model_key", "text"}),
    "todo_updated": frozenset({"task_id", "checklist"}),
    "task_created": frozenset({"task_id", "description", "lane", "scope"}),
    "task_status_changed": frozenset({"task_id", "status", "error", "report", "model_key"}),
    "memory_written": frozenset({"task_id", "entry_id", "space_id", "agent", "kind", "scope", "content"}),
    "tool_call": frozenset({"task_id", "name", "args"}),
    "tool_result": frozenset({"task_id", "name", "content"}),
    "tool_denied": frozenset({"task_id", "name", "reason"}),
    "task_results_delivered": frozenset({"task_id", "content"}),
    "proposal_made": frozenset({"task_id", "text"}),
    "scope_audit": frozenset({"task_id", "lane", "declared", "written", "undeclared", "unused", "mispredicted"}),
    "human_message_injected": frozenset({"task_id", "content", "attachments"}),
    "awaiting_input": frozenset({"task_id"}),
    "approval_requested": frozenset({"request_id", "tool_name", "args", "reason", "description"}),
    "error": frozenset({"task_id", "message"}),
    "model_error": frozenset({"task_id", "model_key", "kind", "message"}),
    "model_retrying": frozenset({"task_id", "model_key", "kind", "message", "wait_seconds", "attempt", "of"}),
    "context_trimmed": frozenset({"task_id", "model_key", "chars", "message"}),
    "text_delta": frozenset({"task_id", "text", "reset"}),
    "model_called": frozenset({"task_id", "model_key", "duration_ms", "input_tokens", "output_tokens",
                               "cache_read_tokens", "cache_write_tokens", "cost", "cost_source", "prefix"}),
    "mcp_status": frozenset({"task_id", "servers"}),
}

LIVE_EVENTS = frozenset({"text_delta"})
QUIET_EVENTS = frozenset({"mcp_status"})
