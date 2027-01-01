package state

import (
	"path/filepath"
	"runtime"
	"strings"
	"time"

	"fox/tui/internal/protocol"
)

const (
	sidePrefix = "[Side conversation."
	sideMarker = "\nQuestion: "
)

type Status int

const (
	Working Status = iota
	NeedsYou
	Idle
	Done
	Failed
	Interrupted
	Paused
)

func (s Status) Stopped() bool { return s == Interrupted || s == Paused }

type EntryKind int

const (
	UserEntry EntryKind = iota
	AgentEntry
	ToolCallEntry
	ToolResultEntry
	DeniedEntry
	NoticeEntry
	ErrorEntry
)

type Entry struct {
	Kind    EntryKind
	TaskID  string
	Text    string
	Tool    string
	Args    map[string]any
	Files   []protocol.Attachment
	Pending bool
}

type Task struct {
	ID          string
	Description string
	Lane        string
	Scope       []string
	Status      string
	Model       string
	Error       string
	Report      *protocol.Report
	Cost        float64
	SignIn      string

	Started      time.Time
	Ended        time.Time
	InputTokens  int
	OutputTokens int
	Steps        int
	Rev          int
}

func TaskFinished(status string) bool {
	switch status {
	case "done", "failed", "cancelled", "escalated":
		return true
	}
	return false
}

func (t *Task) Finished() bool { return TaskFinished(t.Status) }

func (t *Task) Live() bool { return t.Status == "running" || t.Status == "needs-approval" }

func (t *Task) Elapsed(now time.Time) time.Duration {
	if t.Started.IsZero() {
		return 0
	}
	end := now
	if !t.Ended.IsZero() {
		end = t.Ended
	}
	return max(end.Sub(t.Started), 0)
}

type Session struct {
	ID             string
	ParentID       string
	Task           string
	Workspace      string
	Mode           string
	PermissionMode string
	Model          string
	Status         Status
	Todos          string
	Entries        []Entry
	Tasks          map[string]*Task
	TaskOrder      []string
	Cost           float64
	CostPartial    bool
	InputTokens    int
	OutputTokens   int
	SharedMemory   bool
	Archived       bool
	Unread         bool
	Loaded         bool
	Live           map[string]string
	Mcp            []protocol.McpServer
	started        bool
	lastSeq        int
}

type Approval struct {
	SessionID string
	TaskID    string
	protocol.ApprovalRequestedPayload
}

type PendingStart struct {
	Task     string
	Files    []protocol.Attachment
	Mode     string
	ParentID string
}

type Project struct {
	Path     string
	Name     string
	Sessions []*Session
}

type Store struct {
	Sessions         map[string]*Session
	Order            []string
	Approvals        []Approval
	Models           []protocol.VaultEntry
	Providers        []protocol.ProviderInfo
	DefaultChat      string
	Notices          []string
	DefaultWorkspace string
	WorkspaceNotice  string
	ShowArchived     bool
	Now              func() time.Time
	pending          []PendingStart
}

func (s *Store) when(ev protocol.Event) time.Time {
	if t, ok := ev.Time(); ok {
		return t
	}
	if s.Now != nil {
		return s.Now()
	}
	return time.Now()
}

func (s *Store) Remove(ids ...string) {
	gone := map[string]bool{}
	for _, id := range ids {
		gone[id] = true
		delete(s.Sessions, id)
	}
	order := s.Order[:0]
	for _, id := range s.Order {
		if !gone[id] {
			order = append(order, id)
		}
	}
	s.Order = order
	s.removeApprovals(func(a Approval) bool { return gone[a.SessionID] })
}

func New() *Store {
	return &Store{Sessions: map[string]*Session{}}
}

func (s *Store) ExpectStart(p PendingStart) {
	s.pending = append(s.pending, p)
}

func (s *Store) DropStart() {
	if len(s.pending) > 0 {
		s.pending = s.pending[1:]
	}
}

func ProjectName(path string) string {
	if strings.TrimSpace(path) == "" {
		return "this workspace"
	}
	return filepath.Base(filepath.Clean(path))
}

func (s *Store) Session(id string) *Session {
	return s.Sessions[id]
}

func (s *Store) ensure(id string) *Session {
	if sess, ok := s.Sessions[id]; ok {
		return sess
	}
	sess := &Session{ID: id, Tasks: map[string]*Task{}}
	s.Sessions[id] = sess
	s.Order = append(s.Order, id)
	return sess
}

func (s *Store) AddUserMessage(sessionID, taskID, text string, files ...protocol.Attachment) {
	sess := s.Sessions[sessionID]
	if sess == nil {
		return
	}
	sess.Entries = append(sess.Entries, Entry{Kind: UserEntry, TaskID: taskID, Text: text, Files: files, Pending: true})
	s.setStatus(sess, Working)
}

func (s *Store) Projects() []Project {
	var projects []Project
	index := map[string]int{}
	if s.DefaultWorkspace != "" {
		projects = append(projects, Project{Path: s.DefaultWorkspace, Name: ProjectName(s.DefaultWorkspace)})
		index[workspaceKey(s.DefaultWorkspace)] = 0
	}
	for _, id := range s.Order {
		sess := s.Sessions[id]
		if sess.ParentID != "" || (sess.Archived && !s.ShowArchived) {
			continue
		}
		key := workspaceKey(sess.Workspace)
		i, ok := index[key]
		if !ok {
			projects = append(projects, Project{Path: sess.Workspace, Name: ProjectName(sess.Workspace)})
			i = len(projects) - 1
			index[key] = i
		}
		projects[i].Sessions = append(projects[i].Sessions, sess)
	}
	return projects
}

func workspaceKey(path string) string {
	if path == "" {
		return ""
	}
	path = filepath.Clean(path)
	if runtime.GOOS == "windows" {
		path = strings.ToLower(path)
	}
	return path
}

func (s *Store) Children(parentID string) []*Session {
	var children []*Session
	for _, id := range s.Order {
		if sess := s.Sessions[id]; sess.ParentID == parentID {
			children = append(children, sess)
		}
	}
	return children
}

func (s *Store) ResolveApproval(sessionID, requestID string) (Approval, bool) {
	for i, a := range s.Approvals {
		if a.SessionID == sessionID && a.RequestID == requestID {
			s.Approvals = append(s.Approvals[:i], s.Approvals[i+1:]...)
			s.releaseIfClear(sessionID)
			return a, true
		}
	}
	return Approval{}, false
}

func (s *Store) hasApproval(sessionID string) bool {
	for _, a := range s.Approvals {
		if a.SessionID == sessionID {
			return true
		}
	}
	return false
}

func (s *Store) removeApprovals(drop func(Approval) bool) {
	kept := s.Approvals[:0]
	for _, a := range s.Approvals {
		if !drop(a) {
			kept = append(kept, a)
		}
	}
	s.Approvals = kept
}

func (s *Store) releaseIfClear(sessionID string) {
	if sess := s.Sessions[sessionID]; sess != nil && sess.Status == NeedsYou && !s.hasApproval(sessionID) {
		sess.Status = Working
	}
}

func (s *Store) setStatus(sess *Session, st Status) {
	if st != NeedsYou && s.hasApproval(sess.ID) {
		return
	}
	sess.Status = st
}

func sideQuestion(task string) string {
	if !strings.HasPrefix(task, sidePrefix) {
		return task
	}
	if i := strings.LastIndex(task, sideMarker); i >= 0 {
		return strings.TrimSpace(task[i+len(sideMarker):])
	}
	return task
}

func (sess *Session) add(e Entry) {
	sess.Entries = append(sess.Entries, e)
	sess.Unread = true
}

func (sess *Session) task(id string) *Task {
	if t, ok := sess.Tasks[id]; ok {
		return t
	}
	t := &Task{ID: id}
	sess.Tasks[id] = t
	sess.TaskOrder = append(sess.TaskOrder, id)
	return t
}
