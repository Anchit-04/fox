package app

import (
	"fox/tui/internal/attach"
	"fox/tui/internal/protocol"
	"fox/tui/internal/ui/composer"
)

func (m *Model) restore(msg composer.SubmitMsg) {
	m.composer.SetValue(msg.Text)
	m.composer.SetFiles(msg.Files)
}

func shown(files []attach.File) []protocol.Attachment {
	var out []protocol.Attachment
	for _, f := range files {
		out = append(out, protocol.Attachment{Path: f.Path, Name: f.Name, Detail: f.Detail()})
	}
	return out
}

func (m Model) mentionBase() string {
	if sess := m.store.Session(m.active); sess != nil {
		return sess.Workspace
	}
	workspace, _ := m.target()
	return workspace
}
