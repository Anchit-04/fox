package app

import (
	"fox/tui/internal/ui/composer"
)

func (m *Model) restore(msg composer.SubmitMsg) {
	m.composer.SetValue(msg.Text)
	m.composer.SetFiles(msg.Files)
}

func (m Model) mentionBase() string {
	if sess := m.store.Session(m.active); sess != nil {
		return sess.Workspace
	}
	workspace, _ := m.target()
	return workspace
}
