package composer

import (
	"fmt"
	"strings"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/attach"
)

const (
	maxName    = 32
	moreRoom   = 9
	pictureKey = "⎘ "
)

func (m *Model) SetPlain(plain bool) {
	m.plain = plain
}

func (m *Model) SetWarning(s string) {
	m.warning = s
}

func (m Model) Files() []attach.File {
	return m.files
}

func (m *Model) SetFiles(files []attach.File) {
	m.files = files
}

func (m Model) Empty() bool {
	return strings.TrimSpace(m.input.Value()) == "" && len(m.files) == 0
}

func (m Model) showsFiles() bool {
	return len(m.files) > 0 && !m.plain
}

func (m *Model) filesUpdate(msg tea.Msg) (tea.Cmd, bool) {
	if m.plain {
		return nil, false
	}
	switch msg := msg.(type) {
	case tea.PasteMsg:
		if files := attach.FromPaste(msg.Content); files != nil {
			m.files = attach.Add(m.files, files...)
			return nil, true
		}
	case tea.KeyPressMsg:
		switch msg.String() {
		case "backspace":
			if len(m.files) > 0 && m.atStart() {
				m.files = m.files[:len(m.files)-1]
				return nil, true
			}
		}
	}
	return nil, false
}

func (m Model) atStart() bool {
	info := m.input.LineInfo()
	return m.input.Line() == 0 && info.RowOffset == 0 && info.ColumnOffset == 0
}

type chip struct {
	text string
	x    int
}

func (m Model) fileChips() (chips []chip, more int) {
	x := 0
	for i, f := range m.files {
		text := pictureKey + ansi.Truncate(f.Name, maxName, "…") + " " + f.Detail() + " ✕"
		room := m.width
		if i < len(m.files)-1 {
			room -= moreRoom
		}
		if x+lipgloss.Width(text) > room && i > 0 {
			return chips, len(m.files) - i
		}
		chips = append(chips, chip{text: text, x: x})
		x += lipgloss.Width(text) + chipGap
	}
	return chips, 0
}

func (m Model) filesView() string {
	th := m.theme
	chips, more := m.fileChips()
	var parts []string
	for _, c := range chips {
		parts = append(parts, th.Text.Render(c.text))
	}
	if more > 0 {
		parts = append(parts, th.Muted.Render(fmt.Sprintf("+%d more", more)))
	}
	row := strings.Join(parts, strings.Repeat(" ", chipGap))
	if m.warning != "" {
		row += strings.Repeat(" ", chipGap) + th.Warn.Render(m.warning)
	}
	return ansi.Truncate(row, max(m.width, 1), "…")
}

func (m *Model) pressFile(x int) {
	chips, _ := m.fileChips()
	for i, c := range chips {
		if x >= c.x && x < c.x+lipgloss.Width(c.text) {
			m.files = append(m.files[:i:i], m.files[i+1:]...)
			return
		}
	}
}
