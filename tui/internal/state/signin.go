package state

import "fox/tui/internal/protocol"

func (s *Store) NeedsSignIn(sessionID, prefer string) *Task {
	sess := s.Sessions[sessionID]
	if sess == nil {
		return nil
	}
	if t := sess.Tasks[prefer]; t != nil && t.SignIn != "" {
		return t
	}
	for _, id := range sess.TaskOrder {
		if t := sess.Tasks[id]; t != nil && t.SignIn != "" {
			return t
		}
	}
	return nil
}

func (s *Store) SignedIn(model string) {
	for _, sess := range s.Sessions {
		for _, t := range sess.Tasks {
			if t.SignIn == model {
				t.SignIn = ""
			}
		}
	}
}

func (s *Store) LastMessageTo(sessionID, taskID string) (string, []protocol.Attachment) {
	sess := s.Sessions[sessionID]
	if sess == nil {
		return "", nil
	}
	for i := len(sess.Entries) - 1; i >= 0; i-- {
		if e := sess.Entries[i]; e.Kind == UserEntry && e.TaskID == taskID {
			return e.Text, e.Files
		}
	}
	return "", nil
}

const McpNeedsSignIn = "needs sign-in"

func applyMcpStatus(sess *Session, servers []protocol.McpServer) {
	before := map[string]bool{}
	for _, s := range sess.Mcp {
		before[s.Name] = s.Status == McpNeedsSignIn
	}
	for _, s := range servers {
		if s.Status == McpNeedsSignIn && !before[s.Name] {
			sess.add(Entry{Kind: NoticeEntry, Text: s.Name + " needs you to sign in before Fox can use its tools. " +
				"Press ctrl+l to sign in in your browser."})
		}
	}
	sess.Mcp = servers
}

func (s *Store) McpSignIns(sessionID string) []string {
	sess := s.Sessions[sessionID]
	if sess == nil || sess.Status == Done || sess.Status == Failed || sess.Status.Stopped() {
		return nil
	}
	var names []string
	for _, server := range sess.Mcp {
		if server.Status == McpNeedsSignIn {
			names = append(names, server.Name)
		}
	}
	return names
}

func (s *Store) McpSignedIn(name string) {
	for _, sess := range s.Sessions {
		for i := range sess.Mcp {
			if sess.Mcp[i].Name == name && sess.Mcp[i].Status == McpNeedsSignIn {
				sess.Mcp[i].Status, sess.Mcp[i].Error = "starting", ""
			}
		}
	}
}
