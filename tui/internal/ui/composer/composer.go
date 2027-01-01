package composer

import (
	"strings"

	"charm.land/bubbles/v2/key"
	"charm.land/bubbles/v2/textarea"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/attach"
	"fox/tui/internal/ui/theme"
)

type SubmitMsg struct {
	Text  string
	Files []attach.File
}

type OpenPickerMsg struct{}

type ToggleModeMsg struct{}

type BannerMsg struct{}

const (
	minLines   = 1
	maxLines   = 10
	maxContent = 2000
	chrome     = 3
	chipGap    = 2
	promptW    = 2
)

type Model struct {
	theme     *theme.Theme
	input     textarea.Model
	width     int
	model     string
	mode      string
	banner    string
	files     []attach.File
	plain     bool
	warning   string
	clipboard func() (string, error)
}

func New(th *theme.Theme) Model {
	ta := textarea.New()
	ta.Prompt = ""
	ta.ShowLineNumbers = false
	ta.DynamicHeight = true
	ta.MinHeight = minLines
	ta.MaxHeight = maxLines
	ta.MaxContentHeight = maxContent
	ta.SetHeight(minLines)
	ta.KeyMap.InsertNewline = key.NewBinding(key.WithKeys("alt+enter", "shift+enter"))
	m := Model{theme: th, input: ta, model: "auto", mode: "agent"}
	m.Restyle()
	m.input.Focus()
	return m
}

func (m *Model) Restyle() {
	th := m.theme
	prompt := th.Accent.Render("›") + " "
	m.input.SetPromptFunc(promptW, func(info textarea.PromptInfo) string {
		if info.LineNumber == 0 {
			return prompt
		}
		return "  "
	})
	st := m.input.Styles()
	st.Focused.Text = th.Text
	st.Blurred.Text = th.Text
	st.Focused.Placeholder = th.Muted
	st.Blurred.Placeholder = th.Muted
	st.Focused.CursorLine = lipgloss.NewStyle()
	st.Blurred.CursorLine = lipgloss.NewStyle()
	st.Cursor.Color = th.Ink
	m.input.SetStyles(st)
}

func (m *Model) SetWidth(w int) {
	m.width = w
	m.input.SetWidth(max(w, 1))
}

func (m *Model) SetModel(name string) {
	if name == "" {
		name = "auto"
	}
	m.model = name
}

func (m *Model) SetMode(mode string) {
	m.mode = mode
}

func (m *Model) SetBanner(s string) {
	m.banner = s
}

func (m *Model) SetPlaceholder(s string) {
	m.input.Placeholder = s
}

func (m *Model) Focus() tea.Cmd {
	return m.input.Focus()
}

func (m *Model) Blur() {
	m.input.Blur()
}

func (m Model) Focused() bool {
	return m.input.Focused()
}

func (m Model) Height() int {
	h := m.input.Height() + chrome
	if m.banner != "" {
		h++
	}
	if m.showsFiles() {
		h++
	}
	return h
}

func (m Model) Value() string {
	return m.input.Value()
}

func (m *Model) SetValue(s string) {
	m.input.SetValue(s)
}

func (m *Model) Reset() {
	m.input.Reset()
	m.files = nil
}

func (m *Model) Update(msg tea.Msg) tea.Cmd {
	if k, ok := msg.(tea.KeyPressMsg); ok && k.String() == "enter" {
		text := strings.TrimSpace(m.input.Value())
		files := m.files
		if text == "" && (len(files) == 0 || m.plain) {
			return nil
		}
		m.Reset()
		return func() tea.Msg { return SubmitMsg{Text: text, Files: files} }
	}
	if cmd, done := m.filesUpdate(msg); done {
		return cmd
	}
	var cmd tea.Cmd
	m.input, cmd = m.input.Update(msg)
	return cmd
}

func (m *Model) Press(x, y int) tea.Cmd {
	if m.banner != "" && y == 0 {
		return func() tea.Msg { return BannerMsg{} }
	}
	row := 0
	if m.banner != "" {
		row = 1
	}
	if m.showsFiles() && y == row {
		m.pressFile(x)
		return m.Focus()
	}
	if y == m.Height()-1 {
		modelW, modeW := lipgloss.Width(m.chipView()), lipgloss.Width(m.modeView())
		switch {
		case x >= m.width-modelW:
			return func() tea.Msg { return OpenPickerMsg{} }
		case x >= m.width-modelW-chipGap-modeW && x < m.width-modelW-chipGap:
			return func() tea.Msg { return ToggleModeMsg{} }
		}
	}
	return m.Focus()
}

func (m Model) chipView() string {
	th := m.theme
	return th.Accent.Render("▸ ") + th.Text.Render(m.model) + th.Muted.Render(" ▾")
}

func (m Model) modeView() string {
	return m.theme.Muted.Render(m.mode)
}

func (m Model) View(hint string) string {
	th := m.theme
	edge := th.Rule
	if m.input.Focused() {
		edge = lipgloss.NewStyle().Foreground(th.Edge)
	}
	rule := edge.Render(strings.Repeat("─", max(m.width, 1)))
	box := strings.Join([]string{rule, m.input.View(), rule}, "\n")
	chip := m.modeView() + strings.Repeat(" ", chipGap) + m.chipView()
	chipW := lipgloss.Width(chip)
	left := th.Muted.Render(clip(hint, max(m.width-chipW-2, 0)))
	gap := max(m.width-lipgloss.Width(left)-chipW, 1)
	view := box + "\n" + left + strings.Repeat(" ", gap) + chip
	if m.showsFiles() {
		view = m.filesView() + "\n" + view
	}
	if m.banner != "" {
		view = ansi.Truncate(m.banner, max(m.width, 1), "…") + "\n" + view
	}
	return view
}

func clip(s string, width int) string {
	if lipgloss.Width(s) <= width {
		return s
	}
	runes := []rune(s)
	for len(runes) > 0 && lipgloss.Width(string(runes))+1 > width {
		runes = runes[:len(runes)-1]
	}
	return string(runes) + "…"
}
