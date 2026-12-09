package vault

import (
	"fmt"
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"

	"fox/tui/internal/protocol"
	"fox/tui/internal/ui/theme"
)

type SaveMsg struct {
	Provider string
	ModelKey string
	Value    string
}

type SignInMsg struct {
	Provider string
	Cancel   bool
}

type OpenPageMsg struct {
	URL string
}

type ChooseModelMsg struct {
	Provider string
}

type ValidateMsg struct{}

type CloseMsg struct{}

type Data struct {
	Models      []protocol.VaultEntry
	Providers   []protocol.ProviderInfo
	DefaultChat string
}

type key struct {
	present   bool
	validated *bool
	models    int
	first     string
}

func (d Data) key(provider string) key {
	var k key
	for _, e := range d.Models {
		if e.Provider != provider {
			continue
		}
		if k.models == 0 {
			k.first, k.present, k.validated = e.ModelKey, e.Present, e.Validated
		}
		k.models++
	}
	return k
}

const (
	listWidth = 30
	listTop   = 2
)

type Model struct {
	theme     *theme.Theme
	input     textinput.Model
	cursor    int
	editing   bool
	busy      bool
	status    string
	signingIn bool
	link      string
	form      form
	removing  string
}

func New(th *theme.Theme) Model {
	ti := textinput.New()
	ti.EchoMode = textinput.EchoPassword
	ti.Prompt = ""
	ti.Placeholder = "paste key"
	ti.SetWidth(40)
	return Model{theme: th, input: ti, form: newForm()}
}

func (m *Model) Open(status string) {
	m.editing, m.status, m.signingIn, m.link, m.removing = false, status, false, "", ""
	m.input.Reset()
	m.input.Blur()
	m.form.close()
}

func (m *Model) Select(provider string, providers []protocol.ProviderInfo) {
	for i, p := range providers {
		if p.ID == provider {
			m.cursor = i
			return
		}
	}
}

func (m *Model) SetBusy(busy bool, status string) {
	m.busy, m.status = busy, status
}

func (m *Model) Waiting(link string) {
	m.signingIn, m.link = true, link
	m.status = "waiting for you to approve Fox in the browser…"
}

func (m *Model) StopWaiting() {
	m.signingIn, m.link = false, ""
}

func (m Model) Editing() bool {
	return m.editing
}

func (m Model) SigningIn() bool {
	return m.signingIn
}

func (m *Model) Update(msg tea.Msg, d Data) tea.Cmd {
	m.cursor = min(m.cursor, len(d.Providers))
	k, isKey := msg.(tea.KeyPressMsg)
	if m.editing {
		if isKey {
			switch k.String() {
			case "esc":
				m.stopEditing()
				return nil
			case "enter":
				value := strings.TrimSpace(m.input.Value())
				m.stopEditing()
				p, ok := m.selected(d)
				if value == "" || !ok || d.key(p.ID).first == "" {
					return nil
				}
				return emit(SaveMsg{Provider: p.ID, ModelKey: d.key(p.ID).first, Value: value})
			}
		}
		var cmd tea.Cmd
		m.input, cmd = m.input.Update(msg)
		return cmd
	}
	if m.form.open {
		return m.formKey(msg, d)
	}
	if !isKey || m.signingIn && k.String() != "esc" && k.String() != "q" {
		return nil
	}
	key := k.String()
	if key != "x" {
		m.removing = ""
	}
	p, ok := m.selected(d)
	if m.cursor == len(d.Providers) {
		if cmd := m.addRowKey(key); cmd != nil {
			return cmd
		}
	}
	if ok && p.Custom {
		if cmd, handled := m.endpointKey(key, p); handled {
			return cmd
		}
	}
	switch key {
	case "esc", "q":
		if m.signingIn {
			m.StopWaiting()
			m.status = "sign-in cancelled"
			return emit(SignInMsg{Cancel: true})
		}
		return emit(CloseMsg{})
	case "up", "k":
		m.cursor = max(m.cursor-1, 0)
	case "down", "j":
		m.cursor = min(m.cursor+1, len(d.Providers))
	case "enter":
		if !ok {
			return nil
		}
		if p.SignIn {
			m.signingIn, m.link, m.status = true, "", "opening OpenRouter in your browser…"
			return emit(SignInMsg{Provider: p.ID})
		}
		m.editing, m.status = true, ""
		return tea.Batch(emit(OpenPageMsg{URL: p.KeyPage}), m.input.Focus())
	case "p":
		if ok {
			m.editing, m.status = true, ""
			return m.input.Focus()
		}
	case "m":
		if !ok {
			return nil
		}
		if !d.key(p.ID).present {
			m.status = "add a " + p.Name + " key first"
			return nil
		}
		return emit(ChooseModelMsg{Provider: p.ID})
	case "v":
		return emit(ValidateMsg{})
	}
	return nil
}

func (m *Model) stopEditing() {
	m.editing = false
	m.input.Reset()
	m.input.Blur()
}

func (m Model) selected(d Data) (protocol.ProviderInfo, bool) {
	if m.cursor >= len(d.Providers) {
		return protocol.ProviderInfo{}, false
	}
	return d.Providers[m.cursor], true
}

func (m *Model) Press(x, y int, d Data) tea.Cmd {
	if x >= listWidth || m.editing || m.signingIn || m.form.open {
		return nil
	}
	if i := y - listTop; i >= 0 && i <= len(d.Providers) {
		m.cursor = i
	}
	return nil
}

func (m Model) View(d Data, width, height int) string {
	th := m.theme
	list := []string{th.Accent.Bold(true).Render("⚿ keys"), ""}
	for i, p := range d.Providers {
		list = append(list, m.row(p, d.key(p.ID), i == m.cursor))
	}
	if len(d.Providers) == 0 {
		list = append(list, th.Muted.Render("loading…"))
	}
	list = append(list, m.addRow(m.cursor == len(d.Providers)))
	left := lipgloss.NewStyle().Width(listWidth).Height(height).Padding(0, 1).Render(strings.Join(list, "\n"))
	divider := th.Rule.Render(strings.TrimSuffix(strings.Repeat("│\n", height), "\n"))
	right := lipgloss.NewStyle().Width(max(width-listWidth-1, 1)).Height(height).Padding(0, 2).
		Render(m.detail(d, max(width-listWidth-5, 10)))
	return lipgloss.JoinHorizontal(lipgloss.Top, left, divider, right)
}

func (m Model) row(p protocol.ProviderInfo, k key, selected bool) string {
	th := m.theme
	paint := func(st lipgloss.Style, text string) string {
		if selected {
			st = st.Background(th.Selection)
		}
		return st.Render(text)
	}
	marker := paint(th.Text, " ")
	if selected {
		marker = paint(th.Accent, "▎")
	}
	nameStyle := th.Text
	if !k.present {
		nameStyle = th.Muted
	}
	mark, markStyle := keyState(th, k)
	gap := max(listWidth-3-lipgloss.Width(p.Name)-lipgloss.Width(mark), 1)
	return marker + paint(nameStyle, p.Name) + paint(th.Text, strings.Repeat(" ", gap)) + paint(markStyle, mark)
}

func (m Model) addRow(selected bool) string {
	th := m.theme
	label := "+ add endpoint"
	if !selected {
		return " " + th.Accent.Render(label)
	}
	fill := strings.Repeat(" ", max(listWidth-3-lipgloss.Width(label), 0))
	return th.Accent.Background(th.Selection).Render("▎" + label + fill)
}

func keyState(th *theme.Theme, k key) (string, lipgloss.Style) {
	switch {
	case !k.present:
		return "", th.Muted
	case k.validated == nil:
		return "? unchecked", th.Muted
	case *k.validated:
		return "✓", th.Accent
	default:
		return "✗ failed", th.Warn
	}
}

func (m Model) detail(d Data, width int) string {
	th := m.theme
	if m.cursor == len(d.Providers) {
		lines := append(m.addDetail(width), "")
		if m.status != "" {
			lines = append(lines, th.Muted.Width(width).Render(m.status), "")
		}
		return strings.Join(append(lines, th.Muted.Render(m.hint(d))), "\n")
	}
	p, ok := m.selected(d)
	if !ok {
		return th.Muted.Render("no providers yet")
	}
	k := d.key(p.ID)
	noun := "models"
	if k.models == 1 {
		noun = "model"
	}
	where := "the key is kept in FOX_HOME/.env and never shown again"
	if p.Custom {
		where = p.BaseURL
	}
	lines := []string{
		"",
		th.Strong.Render(p.Name),
		th.Muted.Render(fmt.Sprintf("%d %s · %s", k.models, noun, where)),
		"",
	}
	page := strings.TrimPrefix(p.KeyPage, "https://")
	if p.Custom {
		lines = append(lines, endpointSteps(th)...)
	} else if p.SignIn {
		lines = append(lines, step(th, "enter", "sign in with your browser, Fox gets a key by itself"),
			step(th, "p", "or paste a key from "+page))
	} else {
		lines = append(lines, step(th, "enter", "open "+page+" and paste the key here"))
	}
	lines = append(lines, "")

	field := th.Muted.Render("no key yet")
	if m.editing {
		field = m.input.View()
	} else if k.present {
		field = th.Muted.Render("•••••••••••••••• (p to replace)")
	}
	lines = append(lines, th.Box(m.editing).Width(min(width, 52)).Render(th.Accent.Render("key ▸ ")+field), "")

	chat := th.Muted.Render("none yet")
	if d.DefaultChat != "" {
		chat = th.Text.Render(d.DefaultChat)
	}
	lines = append(lines, th.Muted.Render("new chats use ")+chat+th.Muted.Render("  · m picks one of its models"), "")

	if mark, markStyle := keyState(th, k); mark != "" {
		word := stateWord(k)
		if p.Custom && k.validated != nil && *k.validated {
			word = "the server answers"
		}
		lines = append(lines, markStyle.Render(mark)+th.Muted.Render(" "+word), "")
	}
	if m.status != "" {
		lines = append(lines, th.Muted.Width(width).Render(m.status))
	}
	if m.signingIn && m.link != "" {
		lines = append(lines, "", th.Muted.Render("if no browser opened, open this link:"), th.Text.Width(width).Render(m.link))
	}
	lines = append(lines, "", th.Muted.Render(m.hint(d)))
	return strings.Join(lines, "\n")
}

func (m Model) hint(d Data) string {
	p, ok := m.selected(d)
	switch {
	case m.editing:
		return "enter save and check · esc cancel"
	case m.signingIn:
		return "esc cancel sign-in"
	case m.form.open:
		return "tab next field · enter add it · esc cancel"
	case m.cursor == len(d.Providers):
		return "o Ollama · l LM Studio · enter type it in · esc back"
	case ok && p.Custom:
		return "enter refresh · p key · m model · x remove · esc back"
	}
	return "enter get a key · p paste · m model · v check keys · esc back"
}

func step(th *theme.Theme, key, text string) string {
	return th.Accent.Render(fmt.Sprintf("%-6s", key)) + th.Text.Render(text)
}

func stateWord(k key) string {
	switch {
	case k.validated == nil:
		return "key saved, not checked yet (v checks every key)"
	case *k.validated:
		return "key works"
	default:
		return "the provider rejected this key"
	}
}

func emit(msg tea.Msg) tea.Cmd {
	return func() tea.Msg { return msg }
}
