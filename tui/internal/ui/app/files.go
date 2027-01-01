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

func (m Model) blindWarning() string {
	pictures := false
	for _, f := range m.composer.Files() {
		pictures = pictures || f.Image()
	}
	if !pictures {
		return ""
	}
	name := m.modelLabel()
	if name == "" {
		name = m.store.DefaultChat
	}
	for _, model := range m.store.Models {
		if model.ModelKey == name && model.Vision != nil && !*model.Vision {
			return name + " can't see images"
		}
	}
	return ""
}
