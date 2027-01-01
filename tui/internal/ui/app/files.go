package app

import (
	"fox/tui/internal/ui/composer"
)

func (m *Model) restore(msg composer.SubmitMsg) {
	m.composer.SetValue(msg.Text)
	m.composer.SetFiles(msg.Files)
}
