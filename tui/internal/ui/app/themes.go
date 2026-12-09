package app

import (
	tea "charm.land/bubbletea/v2"

	"fox/tui/internal/ui/theme"
)

func (m *Model) openThemes() tea.Cmd {
	m.picking, m.theming = false, true
	m.themer.Open(m.theme.Name)
	return nil
}

func (m *Model) applyTheme(name string) {
	*m.theme = *theme.New(name, m.opts.Background)
	m.composer.Restyle()
	m.transcript.Restyle()
	m.sync()
}

func (m *Model) closeThemes(name string) {
	m.theming = false
	m.applyTheme(name)
}

func (m *Model) keepTheme(name string) {
	m.closeThemes(name)
	m.flash = "theme " + name + " · ctrl+y changes it"
	if m.opts.SaveTheme == nil {
		return
	}
	if err := m.opts.SaveTheme(name); err != nil {
		m.flash = "using " + name + " for now, couldn't save it: " + err.Error()
	}
}
