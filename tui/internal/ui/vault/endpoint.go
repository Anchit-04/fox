package vault

import (
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"

	"fox/tui/internal/protocol"
	"fox/tui/internal/ui/theme"
)

type AddEndpointMsg struct {
	ID      string
	Name    string
	BaseURL string
	Key     string
}

type RemoveEndpointMsg struct {
	ID string
}

const (
	nameField = iota
	urlField
	keyField
)

var presets = map[string][2]string{
	"o": {"Ollama", "http://localhost:11434/v1"},
	"l": {"LM Studio", "http://localhost:1234/v1"},
}

type form struct {
	fields []textinput.Model
	focus  int
	open   bool
}

func newForm() form {
	var fields []textinput.Model
	for _, placeholder := range []string{"Ollama", "http://localhost:11434/v1", "only if the server asks for one"} {
		ti := textinput.New()
		ti.Prompt = ""
		ti.Placeholder = placeholder
		ti.SetWidth(36)
		fields = append(fields, ti)
	}
	fields[keyField].EchoMode = textinput.EchoPassword
	return form{fields: fields}
}

func (f *form) start(name, url string) tea.Cmd {
	for i := range f.fields {
		f.fields[i].Reset()
	}
	f.fields[nameField].SetValue(name)
	f.fields[urlField].SetValue(url)
	f.open = true
	if name != "" {
		return f.jump(urlField)
	}
	return f.jump(nameField)
}

func (f *form) close() {
	f.open = false
	for i := range f.fields {
		f.fields[i].Blur()
	}
}

func (f *form) jump(field int) tea.Cmd {
	f.focus = (field + len(f.fields)) % len(f.fields)
	for i := range f.fields {
		f.fields[i].Blur()
	}
	f.fields[f.focus].CursorEnd()
	return f.fields[f.focus].Focus()
}

func (f form) value(field int) string {
	return strings.TrimSpace(f.fields[field].Value())
}

func Slug(name string) string {
	var b strings.Builder
	dash := false
	for _, r := range strings.ToLower(name) {
		if r >= 'a' && r <= 'z' || r >= '0' && r <= '9' {
			if dash && b.Len() > 0 {
				b.WriteByte('-')
			}
			b.WriteRune(r)
			dash = false
			continue
		}
		dash = true
	}
	return b.String()
}

func (m *Model) formKey(msg tea.Msg, d Data) tea.Cmd {
	if k, ok := msg.(tea.KeyPressMsg); ok {
		switch k.String() {
		case "esc":
			m.form.close()
			m.status = ""
			return nil
		case "tab", "down":
			return m.form.jump(m.form.focus + 1)
		case "shift+tab", "up":
			return m.form.jump(m.form.focus - 1)
		case "enter":
			return m.submit(d)
		}
	}
	var cmd tea.Cmd
	m.form.fields[m.form.focus], cmd = m.form.fields[m.form.focus].Update(msg)
	return cmd
}

func (m *Model) submit(d Data) tea.Cmd {
	name, url := m.form.value(nameField), m.form.value(urlField)
	id := Slug(name)
	switch {
	case id == "":
		m.status = "give the endpoint a name"
		return m.form.jump(nameField)
	case url == "":
		m.status = "add the server's address"
		return m.form.jump(urlField)
	}
	for _, p := range d.Providers {
		if p.ID == id && !p.Custom {
			m.status = p.Name + " is already a provider in Fox, pick another name"
			return m.form.jump(nameField)
		}
	}
	key := m.form.value(keyField)
	return emit(AddEndpointMsg{ID: id, Name: name, BaseURL: url, Key: key})
}

func (m *Model) CloseForm() {
	m.form.close()
}

func (m *Model) addRowKey(key string) tea.Cmd {
	if preset, ok := presets[key]; ok {
		m.status = ""
		return m.form.start(preset[0], preset[1])
	}
	if key == "enter" {
		m.status = ""
		return m.form.start("", "")
	}
	return nil
}

func (m *Model) endpointKey(key string, p protocol.ProviderInfo) (tea.Cmd, bool) {
	switch key {
	case "enter":
		return emit(AddEndpointMsg{ID: p.ID, Name: p.Name, BaseURL: p.BaseURL}), true
	case "x":
		if m.removing == p.ID {
			m.removing = ""
			return emit(RemoveEndpointMsg{ID: p.ID}), true
		}
		m.removing, m.status = p.ID, "press x again to remove "+p.Name
		return nil, true
	}
	return nil, false
}

func (m Model) addDetail(width int) []string {
	th := m.theme
	lines := []string{
		"",
		th.Strong.Render("add an endpoint"),
		th.Muted.Width(width).Render("any server that speaks the OpenAI API: Ollama, LM Studio, vLLM, a company proxy. " +
			"Fox asks it which models it has."),
		"",
	}
	if !m.form.open {
		return append(lines,
			step(th, "o", "fill in Ollama (localhost:11434)"),
			step(th, "l", "fill in LM Studio (localhost:1234)"),
			step(th, "enter", "type the details yourself"))
	}
	for i, label := range []string{"name    ", "address ", "key     "} {
		box := th.Box(m.form.focus == i).Width(min(width, 52))
		lines = append(lines, box.Render(th.Accent.Render(label)+m.form.fields[i].View()))
	}
	return lines
}

func endpointSteps(th *theme.Theme) []string {
	return []string{
		step(th, "enter", "look for new models at this address"),
		step(th, "p", "paste a key, only if the server asks for one"),
		step(th, "x", "remove this endpoint"),
	}
}
