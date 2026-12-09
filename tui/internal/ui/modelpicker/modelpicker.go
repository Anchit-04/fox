package modelpicker

import (
	"fmt"
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/protocol"
	"fox/tui/internal/ui/theme"
)

type PickMsg struct {
	ModelKey string
}

type CloseMsg struct{}

type OpenVaultMsg struct {
	Provider string
}

type Data struct {
	Models    []protocol.VaultEntry
	Providers []protocol.ProviderInfo
}

const (
	boxWidth    = 52
	minRows     = 5
	borderLines = 2
	headLines   = 4
	noteLines   = 2
	unlimited   = 1 << 20
)

type Model struct {
	theme   *theme.Theme
	filter  textinput.Model
	cursor  int
	top     int
	height  int
	current string
	note    string
	only    string
}

type group struct {
	provider protocol.ProviderInfo
	models   []protocol.VaultEntry
}

type row struct {
	provider protocol.ProviderInfo
	model    *protocol.VaultEntry
	count    int
}

type line struct {
	text string
	row  int
}

func New(th *theme.Theme) Model {
	ti := textinput.New()
	ti.Prompt = "⌕ "
	ti.Placeholder = "filter"
	ti.SetWidth(boxWidth - 8)
	return Model{theme: th, filter: ti}
}

func (m *Model) SetHeight(h int) {
	m.height = h
}

func (m *Model) Open(current, note string) tea.Cmd {
	m.current, m.note, m.only = current, note, ""
	m.cursor, m.top = 0, 0
	m.filter.Reset()
	return m.filter.Focus()
}

func (m *Model) OpenProvider(current, note, provider string) tea.Cmd {
	cmd := m.Open(current, note)
	m.only = provider
	return cmd
}

func (g group) ready() bool {
	for _, e := range g.models {
		if e.Present {
			return true
		}
	}
	return false
}

func (m Model) groups(d Data) []group {
	q := strings.ToLower(strings.TrimSpace(m.filter.Value()))
	at := map[string]int{}
	var all []group
	for _, p := range d.Providers {
		at[p.ID] = len(all)
		all = append(all, group{provider: p})
	}
	for _, e := range d.Models {
		if m.only != "" && e.Provider != m.only {
			continue
		}
		i, ok := at[e.Provider]
		if !ok {
			name := e.Provider
			if name == "" {
				name = "other"
			}
			i = len(all)
			at[e.Provider] = i
			all = append(all, group{provider: protocol.ProviderInfo{ID: e.Provider, Name: name}})
		}
		g := &all[i]
		if q != "" && !strings.Contains(strings.ToLower(e.ModelKey+" "+g.provider.Name+" "+e.Price), q) {
			continue
		}
		g.models = append(g.models, e)
	}
	var ready, locked []group
	for _, g := range all {
		switch {
		case len(g.models) == 0:
		case g.ready():
			ready = append(ready, g)
		default:
			locked = append(locked, g)
		}
	}
	return append(ready, locked...)
}

func (m Model) rows(d Data) []row {
	var rows []row
	for _, g := range m.groups(d) {
		if !g.ready() {
			rows = append(rows, row{provider: g.provider, count: len(g.models)})
			continue
		}
		for i := range g.models {
			rows = append(rows, row{provider: g.provider, model: &g.models[i]})
		}
	}
	return rows
}

func (m *Model) Update(msg tea.Msg, d Data) tea.Cmd {
	rows := m.rows(d)
	last := max(len(rows)-1, 0)
	if k, ok := msg.(tea.KeyPressMsg); ok {
		switch k.String() {
		case "esc":
			return emit(CloseMsg{})
		case "up", "ctrl+k":
			m.cursor = max(m.cursor-1, 0)
		case "down", "ctrl+j":
			m.cursor = min(m.cursor+1, last)
		case "pgup":
			m.cursor = max(m.cursor-m.budget(), 0)
		case "pgdown":
			m.cursor = min(m.cursor+m.budget(), last)
		case "enter":
			if m.cursor >= len(rows) {
				return nil
			}
			return choose(rows[m.cursor])
		default:
			return m.typed(msg, d)
		}
		m.follow(d)
		return nil
	}
	return m.typed(msg, d)
}

func (m *Model) typed(msg tea.Msg, d Data) tea.Cmd {
	before := m.filter.Value()
	var cmd tea.Cmd
	m.filter, cmd = m.filter.Update(msg)
	if m.filter.Value() != before {
		m.cursor, m.top = 0, 0
	}
	m.cursor = min(m.cursor, max(len(m.rows(d))-1, 0))
	m.follow(d)
	return cmd
}

func (m *Model) follow(d Data) {
	m.top, _ = m.window(m.lines(d, m.rows(d)))
}

func (m *Model) Press(y int, d Data) tea.Cmd {
	head, list, _ := m.body(d)
	start, end := m.window(list)
	i := y - 1 - len(head)
	if i < 0 || start+i >= end || list[start+i].row < 0 {
		return nil
	}
	m.cursor = list[start+i].row
	return choose(m.rows(d)[m.cursor])
}

func choose(r row) tea.Cmd {
	if r.model != nil && r.model.Present {
		return emit(PickMsg{ModelKey: r.model.ModelKey})
	}
	return emit(OpenVaultMsg{Provider: r.provider.ID})
}

func (m Model) View(d Data) string {
	head, list, foot := m.body(d)
	start, end := m.window(list)
	lines := head
	for _, l := range list[start:end] {
		lines = append(lines, l.text)
	}
	lines = append(lines, foot...)
	return lipgloss.NewStyle().
		Border(lipgloss.RoundedBorder()).
		BorderForeground(m.theme.Edge).
		Background(m.theme.Background).
		Padding(0, 1).
		Width(boxWidth).
		Render(strings.Join(lines, "\n"))
}

func (m Model) budget() int {
	if m.height <= 0 {
		return unlimited
	}
	n := m.height - borderLines - headLines
	if m.note != "" {
		n -= noteLines
	}
	return max(n, minRows)
}

func (m Model) window(list []line) (int, int) {
	n := m.budget()
	if len(list) <= n {
		return 0, len(list)
	}
	at := 0
	for i, l := range list {
		if l.row == m.cursor {
			at = i
			break
		}
	}
	top := min(max(m.top, 0), len(list)-n)
	if at < top {
		top = at
		if top > 0 && list[top-1].row < 0 {
			top--
		}
	}
	if at >= top+n {
		top = at - n + 1
	}
	return top, top + n
}

func (m Model) body(d Data) ([]string, []line, []string) {
	th := m.theme
	inner := boxWidth - 4
	rows := m.rows(d)
	list := m.lines(d, rows)

	title := th.Accent.Bold(true).Render("model")
	if m.only != "" {
		title += th.Muted.Render(" · " + m.providerName(d, m.only))
	}
	right := "esc close"
	if len(list) > m.budget() {
		right = fmt.Sprintf("%d/%d · esc close", min(m.cursor+1, len(rows)), len(rows))
	}
	head := []string{spread(title, th.Muted.Render(right), inner)}
	head = append(head, strings.Split(th.Box(true).Width(inner).Render(m.filter.View()), "\n")...)

	var foot []string
	if m.note != "" {
		foot = []string{th.Rule.Render(strings.Repeat("─", inner)), th.Muted.Render(m.note)}
	}
	return head, list, foot
}

func (m Model) lines(d Data, rows []row) []line {
	th := m.theme
	inner := boxWidth - 4
	var out []line
	if len(d.Models) == 0 {
		return []line{{th.Muted.Render("loading models…"), -1}}
	}
	if len(rows) == 0 {
		return []line{{th.Muted.Render("no match"), -1}}
	}
	for i, r := range rows {
		if i == 0 || newGroup(rows[i-1], r) {
			out = append(out, line{m.heading(r, rows, inner), -1})
		}
		out = append(out, line{m.row(r, i == m.cursor, inner), i})
	}
	return out
}

func newGroup(prev, r row) bool {
	if (prev.model == nil) != (r.model == nil) {
		return true
	}
	return r.model != nil && prev.provider.ID != r.provider.ID
}

func (m Model) heading(r row, rows []row, width int) string {
	th := m.theme
	if r.model == nil {
		return th.Heading.Render("no key")
	}
	n := 0
	for _, o := range rows {
		if o.model != nil && o.provider.ID == r.provider.ID {
			n++
		}
	}
	return spread(th.Heading.Render(r.provider.Name), th.Muted.Render(fmt.Sprint(n)), width)
}

func (m Model) providerName(d Data, id string) string {
	for _, p := range d.Providers {
		if p.ID == id {
			return p.Name
		}
	}
	return id
}

func (m Model) row(r row, selected bool, width int) string {
	th := m.theme
	cursor := "  "
	if selected {
		cursor = th.Accent.Render("▸ ")
	}
	var label, mark, right string
	style := th.Text
	switch {
	case r.model == nil:
		noun := "models"
		if r.count == 1 {
			noun = "model"
		}
		label, style = r.provider.Name, th.Muted
		right = th.Muted.Render(fmt.Sprintf("%d %s · ", r.count, noun)) + th.Accent.Render("add key →")
	default:
		e := r.model
		label = strings.TrimPrefix(e.ModelKey, r.provider.ID+"/")
		right = th.Muted.Render(strings.TrimSuffix(e.Price, " per M tokens"))
		switch {
		case !e.Present:
			style, right = th.Muted, th.Accent.Render("add key →")
		case e.Validated != nil && !*e.Validated:
			right = th.Warn.Render("key failed")
		}
		if e.ModelKey == m.current {
			mark = th.Accent.Render(" ●")
		}
	}
	room := width - lipgloss.Width(cursor) - lipgloss.Width(mark) - lipgloss.Width(right) - 1
	name := style.Render(ansi.Truncate(label, max(room, 1), "…")) + mark
	text := spread(cursor+name, right, width)
	if selected {
		return lipgloss.NewStyle().Background(th.Selection).Width(width).Render(text)
	}
	return text
}

func spread(left, right string, width int) string {
	gap := max(width-lipgloss.Width(left)-lipgloss.Width(right), 1)
	return left + strings.Repeat(" ", gap) + right
}

func emit(msg tea.Msg) tea.Cmd {
	return func() tea.Msg { return msg }
}
