package protocol

import (
	"encoding/json"
	"time"
)

const (
	SessionStarted       = "session_started"
	SessionEnded         = "session_ended"
	SessionResumed       = "session_resumed"
	TaskReopened         = "task_reopened"
	AgentTurn            = "agent_turn"
	TodoUpdated          = "todo_updated"
	TaskCreated          = "task_created"
	TaskStatusChanged    = "task_status_changed"
	MemoryWritten        = "memory_written"
	ToolCall             = "tool_call"
	ToolResult           = "tool_result"
	ToolDenied           = "tool_denied"
	TaskResultsDelivered = "task_results_delivered"
	ProposalMade         = "proposal_made"
	ScopeAudit           = "scope_audit"
	HumanMessageInjected = "human_message_injected"
	ApprovalRequested    = "approval_requested"
	Error                = "error"
	ModelError           = "model_error"
	ModelCalled          = "model_called"
	AwaitingInput        = "awaiting_input"
	TextDelta            = "text_delta"
	McpStatus            = "mcp_status"

	Attached           = "attached"
	Models             = "models"
	HumanMessageQueued = "human_message_queued"
	EndSessionQueued   = "end_session_queued"
	StopQueued         = "stop_queued"
	SessionStatus      = "session_status"
	Projects           = "projects"
	Sessions           = "sessions"
	KillSessionDone    = "kill_session_done"
	SessionRemoved     = "session_removed"
	DeleteSessionDone  = "delete_session_done"
	ArchiveSessionDone = "archive_session_done"
	CleanPreview       = "clean_sessions_preview"
	CleanDone          = "clean_sessions_done"
	FileDiffs          = "file_diff"
	Folder             = "folder"
	SignInState        = "sign_in"
	McpSignInState     = "mcp_sign_in"
)

type Event struct {
	Type      string          `json:"type"`
	SessionID string          `json:"session_id"`
	TaskID    *string         `json:"task_id"`
	Seq       int             `json:"seq"`
	TS        string          `json:"ts"`
	Raw       json.RawMessage `json:"-"`
}

func (ev Event) Time() (time.Time, bool) {
	if ev.TS == "" {
		return time.Time{}, false
	}
	t, err := time.Parse(time.RFC3339Nano, ev.TS)
	return t, err == nil
}

func Decode(data []byte) (Event, error) {
	var ev Event
	if err := json.Unmarshal(data, &ev); err != nil {
		return Event{}, err
	}
	ev.Raw = data
	return ev, nil
}

type Stored struct {
	Seq     int             `json:"seq"`
	TS      string          `json:"ts"`
	TaskID  *string         `json:"task_id"`
	Type    string          `json:"type"`
	Payload json.RawMessage `json:"payload"`
}

func FromStored(sessionID string, s Stored) Event {
	return Event{Type: s.Type, SessionID: sessionID, TaskID: s.TaskID, Seq: s.Seq, TS: s.TS, Raw: s.Payload}
}
func Payload[T any](ev Event) (T, error) {
	var p T
	err := json.Unmarshal(ev.Raw, &p)
	return p, err
}
