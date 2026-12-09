package themepicker

import (
	"fmt"
	"strconv"
	"strings"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"

	"fox/tui/internal/ui/theme"
)

type PreviewMsg struct {
	Name string
}

type ChooseMsg struct {
	Name string
}

type CancelMsg struct {
	Name string
}

const (
	boxWidth  = 40
	headLines = 2
)

type Model struct {
	theme    *theme.Theme
	names    []string
	cursor   int
	original string
}

func New(th *theme.Theme) Model {
	return Model{theme: th, names: theme.Names()}
}

func (m *Model) Open(current string) {
	m.original, m.cursor = current, 0
	for i, name := range m.names {
		if name == current {
			m.cursor = i
		}
	}
}

func (m Model) Original() string {
	return m.original
}

func (m *Model) Update(msg tea.Msg) tea.Cmd {
	k, ok := msg.(tea.KeyPressMsg)
	if !ok {
		return nil
	}
	switch k.String() {
	case "esc", "q":
		return emit(CancelMsg{Name: m.original})
	case "enter":
		return emit(ChooseMsg{Name: m.names[m.cursor]})
	case "up", "k":
		return m.move(m.cursor - 1)
	case "down", "j":
		return m.move(m.cursor + 1)
	}
	return nil
}

func (m *Model) move(to int) tea.Cmd {
	to = min(max(to, 0), len(m.names)-1)
	if to == m.cursor {
		return nil
	}
	m.cursor = to
	return emit(PreviewMsg{Name: m.names[to]})
}

func (m *Model) Press(y int) tea.Cmd {
	i := y - 1 - headLines
	if i < 0 || i >= len(m.names) {
		return nil
	}
	m.cursor = i
	return emit(ChooseMsg{Name: m.names[i]})
}

func (m Model) View() string {
	th := m.theme
	inner := boxWidth - 4
	lines := []string{
		spread(th.Accent.Bold(true).Render("theme"), th.Muted.Render("esc keeps "+m.original), inner),
		"",
	}
	for i, name := range m.names {
		lines = append(lines, m.row(name, i == m.cursor, inner))
	}
	lines = append(lines, "", th.Muted.Render("↑↓ try it on · enter keep it"))
	return lipgloss.NewStyle().
		Border(lipgloss.RoundedBorder()).
		BorderForeground(th.Edge).
		Background(th.Background).
		Padding(0, 1).
		Width(boxWidth).
		Render(strings.Join(lines, "\n"))
}

func (m Model) row(name string, selected bool, width int) string {
	th := m.theme
	p := theme.Palettes[name]
	cursor := "  "
	if selected {
		cursor = th.Accent.Render("▸ ")
	}
	kind := "dark"
	if Light(p.Background) {
		kind = "light"
	}
	swatch := ""
	for _, c := range []string{p.Background, p.Ink, p.Accent} {
		swatch += lipgloss.NewStyle().Foreground(lipgloss.Color(c)).Render("██")
	}
	label := cursor + th.Text.Render(fmt.Sprintf("%-10s", name)) + th.Muted.Render(kind)
	if name == m.original {
		label += th.Accent.Render(" ●")
	}
	text := spread(label, swatch, width)
	if selected {
		return lipgloss.NewStyle().Background(th.Selection).Width(width).Render(text)
	}
	return text
}

func Light(hex string) bool {
	v, err := strconv.ParseUint(strings.TrimPrefix(hex, "#"), 16, 32)
	if err != nil || len(strings.TrimPrefix(hex, "#")) != 6 {
		return false
	}
	r, g, b := float64(v>>16&0xff), float64(v>>8&0xff), float64(v&0xff)
	return 0.299*r+0.587*g+0.114*b > 128
}

func spread(left, right string, width int) string {
	gap := max(width-lipgloss.Width(left)-lipgloss.Width(right), 1)
	return left + strings.Repeat(" ", gap) + right
}

func emit(msg tea.Msg) tea.Cmd {
	return func() tea.Msg { return msg }
}
