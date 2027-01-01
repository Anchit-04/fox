package protocol

import "strings"

type Attachment struct {
	Path   string `json:"path"`
	Name   string `json:"name"`
	Kind   string `json:"kind"`
	Detail string `json:"detail"`
	Error  string `json:"error"`
}

type SessionStartedPayload struct {
	Task           string       `json:"task"`
	Workspace      string       `json:"workspace"`
	Mode           string       `json:"mode"`
	PermissionMode string       `json:"permission_mode"`
	ModelKey       *string      `json:"model_key"`
	ParentID       *string      `json:"parent_id"`
	MemorySpace    *string      `json:"memory_space"`
	SharedMemory   *bool        `json:"shared_memory"`
	Attachments    []Attachment `json:"attachments"`
}

type SessionEndedPayload struct {
	Status    string `json:"status"`
	FinalText string `json:"final_text"`
}

type TextDeltaPayload struct {
	Text  string `json:"text"`
	Reset bool   `json:"reset"`
}

type AgentTurnPayload struct {
	ModelKey string `json:"model_key"`
	Text     string `json:"text"`
}

type HumanMessageInjectedPayload struct {
	Content     string       `json:"content"`
	Attachments []Attachment `json:"attachments"`
}

type ErrorPayload struct {
	Message string `json:"message"`
}

type ModelErrorPayload struct {
	ModelKey string `json:"model_key"`
	Kind     string `json:"kind"`
	Message  string `json:"message"`
}

type ToolCallPayload struct {
	Name string         `json:"name"`
	Args map[string]any `json:"args"`
}

type ToolResultPayload struct {
	Name    string `json:"name"`
	Content string `json:"content"`
}

type DiffFile struct {
	Path    string `json:"path"`
	Status  string `json:"status"`
	Added   int    `json:"added"`
	Removed int    `json:"removed"`
	Diff    string `json:"diff"`
	Note    string `json:"note"`
}

type FileDiffPayload struct {
	Source string     `json:"source"`
	Files  []DiffFile `json:"files"`
	Note   string     `json:"note"`
}

type ToolDeniedPayload struct {
	Name   string `json:"name"`
	Reason string `json:"reason"`
}

type ApprovalRequestedPayload struct {
	RequestID   string         `json:"request_id"`
	ToolName    string         `json:"tool_name"`
	Args        map[string]any `json:"args"`
	Reason      string         `json:"reason"`
	Description string         `json:"description"`
	Kind        string         `json:"kind,omitempty"`
}

func (p ApprovalRequestedPayload) Handoff() bool { return p.Kind == "handoff" }

type TodoUpdatedPayload struct {
	Checklist string `json:"checklist"`
}
type TaskCreatedPayload struct {
	Description string   `json:"description"`
	Lane        string   `json:"lane"`
	Scope       []string `json:"scope"`
}

type Report struct {
	Outcome    string   `json:"outcome"`
	Changes    []string `json:"changes"`
	Validation string   `json:"validation"`
	Blockers   []string `json:"blockers"`
}

type TaskStatusChangedPayload struct {
	Status   string  `json:"status"`
	Error    *string `json:"error"`
	Report   *Report `json:"report"`
	ModelKey *string `json:"model_key"`
}

type TaskResultsDeliveredPayload struct {
	Content string `json:"content"`
}

type ProposalMadePayload struct {
	Text string `json:"text"`
}

type ScopeAuditPayload struct {
	Lane         string   `json:"lane"`
	Declared     []string `json:"declared"`
	Written      []string `json:"written"`
	Undeclared   []string `json:"undeclared"`
	Unused       []string `json:"unused"`
	Mispredicted bool     `json:"mispredicted"`
}

type MemoryWrittenPayload struct {
	EntryID string   `json:"entry_id"`
	Agent   string   `json:"agent"`
	Kind    string   `json:"kind"`
	Scope   []string `json:"scope"`
	Content string   `json:"content"`
}

type ModelCalledPayload struct {
	ModelKey         string   `json:"model_key"`
	DurationMs       int      `json:"duration_ms"`
	InputTokens      int      `json:"input_tokens"`
	OutputTokens     int      `json:"output_tokens"`
	CacheReadTokens  int      `json:"cache_read_tokens"`
	CacheWriteTokens int      `json:"cache_write_tokens"`
	Cost             *float64 `json:"cost"`
	CostSource       *string  `json:"cost_source"`
}

type SessionView struct {
	Task           string   `json:"task"`
	Workspace      string   `json:"workspace"`
	Mode           string   `json:"mode"`
	PermissionMode string   `json:"permission_mode"`
	ModelKey       *string  `json:"model_key"`
	ParentID       *string  `json:"parent_id"`
	Status         string   `json:"status"`
	FinalText      *string  `json:"final_text"`
	Todos          string   `json:"todos"`
	StartedAt      string   `json:"started_at"`
	EndedAt        *string  `json:"ended_at"`
	MemorySpace    *string  `json:"memory_space"`
	Turns          []Stored `json:"turns"`
}

type AttachedPayload struct {
	State SessionView `json:"state"`
}

type VaultEntry struct {
	ModelKey  string `json:"model_key"`
	Provider  string `json:"provider"`
	Price     string `json:"price"`
	Present   bool   `json:"present"`
	Vision    *bool  `json:"vision"`
	Validated *bool  `json:"validated"`
}

type ProviderInfo struct {
	ID      string `json:"id"`
	Name    string `json:"name"`
	KeyPage string `json:"key_page"`
	SignIn  bool   `json:"sign_in"`
	Custom  bool   `json:"custom"`
	BaseURL string `json:"base_url"`
}

type ModelsPayload struct {
	Models      []VaultEntry   `json:"models"`
	Providers   []ProviderInfo `json:"providers"`
	DefaultChat string         `json:"default_chat"`
}

type SignInPayload struct {
	URL   string `json:"url"`
	Error string `json:"error"`
}

type McpServer struct {
	Name   string `json:"name"`
	Status string `json:"status"`
	Error  string `json:"error"`
}

type McpStatusPayload struct {
	Servers []McpServer `json:"servers"`
}

type McpSignInPayload struct {
	Server string `json:"server"`
	URL    string `json:"url"`
	Error  string `json:"error"`
	Done   bool   `json:"done"`
}

type SessionSummary struct {
	SessionID      string  `json:"session_id"`
	ParentID       *string `json:"parent_id"`
	Workspace      string  `json:"workspace"`
	Task           string  `json:"task"`
	Mode           string  `json:"mode"`
	PermissionMode string  `json:"permission_mode"`
	ModelKey       *string `json:"model_key"`
	Status         string  `json:"status"`
	SharedMemory   bool    `json:"shared_memory"`
	Archived       bool    `json:"archived"`
}

type RemovedPayload struct {
	SessionIDs []string `json:"session_ids"`
	Reason     string   `json:"reason"`
	Archived   bool     `json:"archived"`
	Count      int      `json:"count"`
	Project    string   `json:"project"`
}

type SessionsPayload struct {
	Sessions []SessionSummary `json:"sessions"`
}

type ProjectsPayload struct {
	Current string `json:"current"`
	Notice  string `json:"notice"`
}

type FolderPayload struct {
	Path    string `json:"path"`
	Missing bool   `json:"missing"`
	Error   string `json:"error"`
}

const ProjectSpacePrefix = "project:"

func IsProjectSpace(space *string) bool {
	return space != nil && strings.HasPrefix(*space, ProjectSpacePrefix)
}
