package sidebar

import (
	"fmt"
	"strings"
	"time"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/state"
	"fox/tui/internal/ui/splash"
	"fox/tui/internal/ui/theme"
)

type SelectMsg struct {
	SessionID string
	TaskID    string
}

type NewChatMsg struct {
	Workspace string
	Name      string
}

type NewProjectMsg struct{}

type OpenVaultMsg struct{}

type DeleteMsg struct {
	SessionID string
	Label     string
}

type ArchiveMsg struct {
	SessionID string
	Archived  bool
}

type CleanMsg struct {
	Workspace string
	Name      string
}

type ToggleArchivedMsg struct{}

type PopoutMsg struct {
	Label      string
	SessionIDs []string
}

type rowKind int

const (
	labelRow rowKind = iota
	projectRow
	sessionRow
	agentRow
	agentTaskRow
	gapRow
	ruleRow
	newProjectRow
)

type row struct {
	kind     rowKind
	project  state.Project
	session  *state.Session
	task     *state.Task
	depth    int
	sessions []string
	second   bool
	text     string
	note     string
}

func (r row) selectable() bool {
	switch r.kind {
	case projectRow, sessionRow, agentRow, agentTaskRow:
		return !r.second
	case newProjectRow:
		return true
	}
	return false
}

func entry(r row) []row {
	below := r
	below.second = true
	return []row{r, below}
}

type drag struct {
	row            row
	startX, startY int
	x, y           int
	moving         bool
}

const (
	logoTop       = 1
	logoRows      = 4
	listTop       = logoTop + logoRows + 1
	footerRows    = 2
	newLabel      = " + new chat"
	sharedMark    = "⇄"
	dragThreshold = 2
	titleWords    = 6
)

type Model struct {
	theme     *theme.Theme
	collapsed map[string]bool
	rows      []row
	cursor    int
	offset    int
	active    string
	task      string
	width     int
	height    int
	keys      int
	models    int
	drag      *drag
	agents    int
	version   string
}

func running(sess *state.Session) bool {
	return sess.Status == state.Working || sess.Status == state.NeedsYou
}

func agentRows(s *state.Store) ([]row, int) {
	var rows []row
	count := 0
	for _, p := range s.Projects() {
		for _, top := range p.Sessions {
			for _, sess := range append([]*state.Session{top}, s.Children(top.ID)...) {
				if running(sess) {
					rows = append(rows, entry(row{kind: agentRow, project: p, session: sess, sessions: []string{sess.ID}})...)
					count++
				}
				for _, id := range sess.TaskOrder {
					if t := sess.Tasks[id]; t.Live() {
						rows = append(rows, entry(row{kind: agentTaskRow, project: p, session: sess, task: t, sessions: []string{sess.ID}})...)
						count++
					}
				}
			}
		}
	}
	return rows, count
}

func (m *Model) step(from, dir int) int {
	for i := from + dir; i >= 0 && i < len(m.rows); i += dir {
		if m.rows[i].selectable() {
			return i
		}
	}
	return from
}

func New(th *theme.Theme) Model {
	return Model{theme: th, collapsed: map[string]bool{}}
}

func (m *Model) SetVersion(v string) {
	m.version = v
}

func (m *Model) SetSize(w, h int) {
	m.width, m.height = w, h
	m.keepVisible()
}

func (m *Model) Refresh(s *state.Store, active, task string) {
	m.rows = append(m.rows[:0], row{kind: labelRow, text: "projects"})
	for _, p := range s.Projects() {
		var ids []string
		for _, sess := range p.Sessions {
			ids = append(ids, sess.ID)
			for _, child := range s.Children(sess.ID) {
				ids = append(ids, child.ID)
			}
		}
		m.rows = append(m.rows, row{kind: projectRow, project: p, sessions: ids})
		if m.collapsed[p.Path] {
			continue
		}
		for _, sess := range p.Sessions {
			m.rows = append(m.rows, row{kind: sessionRow, project: p, session: sess, depth: 1, sessions: []string{sess.ID}})
			for _, child := range s.Children(sess.ID) {
				m.rows = append(m.rows, row{kind: sessionRow, project: p, session: child, depth: 2, sessions: []string{child.ID}})
			}
		}
	}
	m.rows = append(m.rows, row{kind: newProjectRow})
	agents, count := agentRows(s)
	m.agents = count
	if count > 0 {
		m.rows = append(m.rows, row{kind: gapRow}, row{kind: ruleRow},
			row{kind: labelRow, text: "agents", note: fmt.Sprintf("%d running", count)})
		m.rows = append(m.rows, agents...)
	}

	keyed := map[string]bool{}
	for _, e := range s.Models {
		if e.Present {
			keyed[e.Provider] = true
		}
	}
	m.keys, m.models = len(keyed), len(s.Providers)

	if active != m.active || task != m.task {
		m.active, m.task = active, task
		m.cursor = m.activeRow()
	}
	m.cursor = min(max(m.cursor, 0), max(len(m.rows)-1, 0))
	if len(m.rows) > 0 && !m.rows[m.cursor].selectable() {
		m.cursor = m.step(m.cursor, 1)
	}
	m.keepVisible()
}

func (m *Model) Project() (state.Project, bool) {
	if m.cursor < 0 || m.cursor >= len(m.rows) {
		return state.Project{}, false
	}
	p := m.rows[m.cursor].project
	return p, p.Name != ""
}

func (m *Model) newChat() tea.Cmd {
	p, _ := m.Project()
	return emit(NewChatMsg{Workspace: p.Path, Name: p.Name})
}

func (m *Model) activeRow() int {
	for i, r := range m.rows {
		if r.selectable() && m.isActive(r) {
			return i
		}
	}
	return m.cursor
}

func (m *Model) isActive(r row) bool {
	switch r.kind {
	case sessionRow, agentRow:
		return r.session.ID == m.active && m.task == ""
	case agentTaskRow:
		return r.session.ID == m.active && r.task.ID == m.task
	}
	return false
}

func (m *Model) listHeight() int {
	return max(m.height-listTop-footerRows, 1)
}

func (m *Model) keepVisible() {
	h := m.listHeight()
	if m.cursor < m.offset {
		m.offset = m.cursor
	}
	end := m.cursor
	if end+1 < len(m.rows) && m.rows[end+1].second {
		end++
	}
	if end >= m.offset+h {
		m.offset = end - h + 1
	}
	m.offset = min(max(m.offset, 0), max(len(m.rows)-h, 0))
}

func (m *Model) Key(msg tea.KeyPressMsg) tea.Cmd {
	switch msg.String() {
	case "n":
		return m.newChat()
	case "p":
		return emit(NewProjectMsg{})
	case "A", "shift+a":
		return emit(ToggleArchivedMsg{})
	}
	if len(m.rows) == 0 {
		return nil
	}
	if r := m.rows[m.cursor]; r.kind == sessionRow {
		switch msg.String() {
		case "d":
			return emit(DeleteMsg{SessionID: r.session.ID, Label: Title(r.session)})
		case "a":
			return emit(ArchiveMsg{SessionID: r.session.ID, Archived: !r.session.Archived})
		}
	}
	if r := m.rows[m.cursor]; r.kind == projectRow && msg.String() == "c" {
		return emit(CleanMsg{Workspace: r.project.Path, Name: r.project.Name})
	}
	switch msg.String() {
	case "up", "k":
		m.cursor = m.step(m.cursor, -1)
	case "down", "j":
		m.cursor = m.step(m.cursor, 1)
	case "left", "h":
		if r := m.rows[m.cursor]; r.kind == projectRow {
			m.collapsed[r.project.Path] = true
		}
	case "right", "l":
		if r := m.rows[m.cursor]; r.kind == projectRow {
			delete(m.collapsed, r.project.Path)
		}
	case "enter", "space":
		return m.activate(m.rows[m.cursor])
	}
	m.keepVisible()
	return nil
}

func (m *Model) Selected() (PopoutMsg, bool) {
	if m.cursor < 0 || m.cursor >= len(m.rows) {
		return PopoutMsg{}, false
	}
	return m.popout(m.rows[m.cursor])
}

func (m *Model) activate(r row) tea.Cmd {
	switch r.kind {
	case projectRow:
		m.collapsed[r.project.Path] = !m.collapsed[r.project.Path]
		return nil
	case newProjectRow:
		return emit(NewProjectMsg{})
	case agentTaskRow:
		return emit(SelectMsg{SessionID: r.session.ID, TaskID: r.task.ID})
	case sessionRow, agentRow:
		return emit(SelectMsg{SessionID: r.session.ID})
	}
	return nil
}

func (m *Model) popout(r row) (PopoutMsg, bool) {
	if len(r.sessions) == 0 {
		return PopoutMsg{}, false
	}
	return PopoutMsg{Label: m.label(r), SessionIDs: r.sessions}, true
}

func (m *Model) rowAt(y int) (int, bool) {
	if y < listTop || y >= listTop+m.listHeight() {
		return 0, false
	}
	i := m.offset + y - listTop
	return i, i < len(m.rows)
}

func (m *Model) Press(x, y int, button tea.MouseButton) tea.Cmd {
	if y == m.height-1 {
		if x < lipgloss.Width(newLabel)+1 {
			return m.newChat()
		}
		return emit(OpenVaultMsg{})
	}
	i, ok := m.rowAt(y)
	if ok && m.rows[i].second {
		i--
	}
	if !ok || !m.rows[i].selectable() {
		return nil
	}
	m.cursor = i
	r := m.rows[i]
	if r.kind == projectRow && button == tea.MouseLeft && x >= m.width-2 {
		return emit(NewChatMsg{Workspace: r.project.Path, Name: r.project.Name})
	}
	if button == tea.MouseRight {
		if msg, ok := m.popout(r); ok {
			return emit(msg)
		}
		return nil
	}
	m.drag = &drag{row: r, startX: x, startY: y, x: x, y: y}
	return nil
}

func (m *Model) Motion(x, y int) {
	if m.drag == nil {
		return
	}
	m.drag.x, m.drag.y = x, y
	if abs(x-m.drag.startX)+abs(y-m.drag.startY) >= dragThreshold {
		m.drag.moving = true
	}
}

func (m *Model) Release(inDropZone bool) tea.Cmd {
	d := m.drag
	m.drag = nil
	if d == nil {
		return nil
	}
	if !d.moving {
		return m.activate(d.row)
	}
	if inDropZone {
		if msg, ok := m.popout(d.row); ok {
			return emit(msg)
		}
	}
	return nil
}

func (m *Model) Dragging() bool {
	return m.drag != nil && m.drag.moving
}

func (m *Model) Ghost() (string, int, int) {
	if !m.Dragging() {
		return "", 0, 0
	}
	return m.label(m.drag.row), m.drag.x, m.drag.y
}

func (m *Model) Scroll(delta int) {
	m.offset = min(max(m.offset+delta, 0), max(len(m.rows)-m.listHeight(), 0))
}

func (m *Model) label(r row) string {
	switch r.kind {
	case sessionRow, agentRow, agentTaskRow:
		return Title(r.session)
	}
	return r.project.Name
}

func clock(d time.Duration) string {
	s := int(d / time.Second)
	if s >= 3600 {
		return fmt.Sprintf("%dh", s/3600)
	}
	return fmt.Sprintf("%d:%02d", s/60, s%60)
}

type painter func(lipgloss.Style) lipgloss.Style

func (m Model) paint(r row) painter {
	if m.isActive(r) {
		bg := m.theme.Selection
		return func(st lipgloss.Style) lipgloss.Style { return st.Background(bg) }
	}
	return func(st lipgloss.Style) lipgloss.Style { return st }
}

func (m Model) compose(on painter, cursor bool, indent int, left, right string) string {
	th := m.theme
	w := max(m.width, 1)
	bar := on(th.Text).Render(" ")
	if cursor {
		bar = on(th.Accent).Render("▎")
	}
	room := max(w-1-indent-lipgloss.Width(right)-1, 1)
	left = ansi.Truncate(left, room, "…")
	gap := max(w-1-indent-lipgloss.Width(left)-lipgloss.Width(right)-1, 0)
	pad := func(n int) string { return on(th.Text).Render(strings.Repeat(" ", n)) }
	return bar + pad(indent) + left + pad(gap) + right + pad(1)
}

func (m Model) projectLine(r row, cursor bool) string {
	th := m.theme
	on := m.paint(r)
	mark := on(th.Faint).Render("· ")
	if m.collapsed[r.project.Path] {
		mark = on(th.Faint).Render("▸ ")
	}
	name := th.Text
	if cursor {
		name = th.Strong
	}
	right := on(th.Faint).Render(fmt.Sprint(len(r.project.Sessions)) + "  +")
	if n := needsYou(r.project); n > 0 {
		right = on(th.Warn).Render(fmt.Sprintf("%d!", n)) + on(th.Faint).Render("  +")
	}
	return m.compose(on, cursor, 1, mark+on(name).Render(r.project.Name), right)
}

func (m Model) chatLine(r row, cursor bool) string {
	th := m.theme
	on := m.paint(r)
	dot, dotStyle := chatDot(th, r.session)
	text := th.Muted
	if m.isActive(r) || running(r.session) {
		text = th.Text
	}
	if cursor {
		text = th.Strong
	}
	var marks string
	if r.session.Unread {
		marks += on(th.Accent).Render("•")
	}
	if r.session.SharedMemory {
		if marks != "" {
			marks += on(th.Text).Render(" ")
		}
		marks += on(th.Accent).Render(sharedMark)
	}
	indent := 3
	if r.depth == 2 {
		indent = 5
	}
	return m.compose(on, cursor, indent, on(dotStyle).Render(dot+" ")+on(text).Render(Title(r.session)), marks)
}

func (m Model) agentLine(r row, cursor bool) string {
	th := m.theme
	on := m.paint(r)
	if r.second {
		var below string
		if r.task != nil {
			below = worker(r.task.Model) + " · " + r.task.ID
		} else {
			below = r.project.Name + " · " + statusWord(r.session)
		}
		return m.compose(on, cursor, 3, on(th.Faint).Render(below), "")
	}
	key, title, right := r.session.Model, Title(r.session), ""
	if r.task != nil {
		key, title = r.task.Model, taskLabel(r.task)
		if r.task.Status == "running" {
			right = on(th.Faint).Render(clock(r.task.Elapsed(time.Now())))
		} else {
			icon, style := taskIcon(th, r.task.Status)
			right = on(style).Render(icon)
		}
	}
	text := th.Text
	if cursor {
		text = th.Strong
	}
	return m.compose(on, cursor, 1, on(th.Tint(key)).Render("● ")+on(text).Render(title), right)
}

func chatDot(th *theme.Theme, sess *state.Session) (string, lipgloss.Style) {
	if sess.Archived {
		return "·", th.Faint
	}
	switch sess.Status {
	case state.Working:
		return "●", th.Tint(sess.Model)
	case state.NeedsYou:
		return "!", th.Warn
	case state.Failed:
		return "✗", th.Warn
	case state.Done:
		return "✓", th.Faint
	}
	return "○", th.Faint
}

func statusWord(sess *state.Session) string {
	if sess.Status == state.NeedsYou {
		return "needs you"
	}
	return "running"
}

func worker(key string) string {
	switch key {
	case theme.ClaudeCode:
		return "claude code"
	case theme.Codex:
		return "codex"
	}
	return "fox"
}

func Title(sess *state.Session) string {
	if sess == nil || strings.TrimSpace(sess.Task) == "" {
		return "new chat"
	}
	first, _, _ := strings.Cut(strings.TrimSpace(sess.Task), "\n")
	words := strings.Fields(first)
	if len(words) > titleWords {
		return strings.Join(words[:titleWords], " ") + "…"
	}
	return strings.Join(words, " ")
}

func (m Model) logo() []string {
	th := m.theme
	mark := strings.Split(splash.Small(th), "\n")
	words := []string{"", th.Strong.Render("fox"), th.Faint.Render(m.version), ""}
	lines := make([]string, logoRows)
	for i := range logoRows {
		var l, t string
		if i < len(mark) {
			l = mark[i]
		}
		if i < len(words) {
			t = words[i]
		}
		lines[i] = "  " + l + "   " + t
	}
	return lines
}

func (m Model) View(focused bool) string {
	th := m.theme
	w := max(m.width, 1)
	lines := make([]string, 0, m.height)
	for range logoTop {
		lines = append(lines, "")
	}
	lines = append(lines, m.logo()...)
	lines = append(lines, "")

	h := m.listHeight()
	for i := m.offset; i < min(m.offset+h, len(m.rows)); i++ {
		r := m.rows[i]
		cursor := focused && (i == m.cursor || (r.second && i-1 == m.cursor))
		lines = append(lines, m.renderRow(r, cursor))
	}
	for len(lines) < listTop+h {
		lines = append(lines, "")
	}

	vault := th.Faint.Render(fmt.Sprintf("keys %d/%d ", m.keys, m.models))
	lines = append(lines, th.Rule.Render(strings.Repeat("─", w)), spread(th.Muted.Render(newLabel), vault, w))
	view := lipgloss.NewStyle().Width(w).Height(m.height).MaxHeight(m.height).MaxWidth(w).Render(strings.Join(lines, "\n"))
	return theme.Fill(view, th.Panel, w)
}

func (m Model) renderRow(r row, cursor bool) string {
	th := m.theme
	switch r.kind {
	case gapRow:
		return ""
	case ruleRow:
		return " " + th.Rule.Render(strings.Repeat("─", max(m.width-2, 0)))
	case labelRow:
		return spread(th.Faint.Render(" "+r.text), th.Faint.Render(r.note+" "), max(m.width, 1))
	case projectRow:
		return m.projectLine(r, cursor)
	case newProjectRow:
		on := m.paint(r)
		label := th.Muted
		if cursor {
			label = th.Accent
		}
		return m.compose(on, cursor, 1, on(label).Render("+ new project"), "")
	case sessionRow:
		return m.chatLine(r, cursor)
	}
	return m.agentLine(r, cursor)
}

func taskIcon(th *theme.Theme, status string) (string, lipgloss.Style) {
	switch status {
	case "running":
		return "◐", th.Accent
	case "needs-approval":
		return "!", th.Warn
	case "done":
		return "✓", th.Muted
	case "failed":
		return "✗", th.Warn
	case "cancelled":
		return "–", th.Muted
	case "escalated":
		return "↑", th.Accent
	default:
		return "·", th.Muted
	}
}

func taskLabel(t *state.Task) string {
	if len(t.Scope) > 0 {
		return t.Scope[0]
	}
	if first, _, _ := strings.Cut(strings.TrimSpace(t.Description), "\n"); first != "" {
		return first
	}
	return t.ID
}

func needsYou(p state.Project) int {
	n := 0
	for _, sess := range p.Sessions {
		if sess.Status == state.NeedsYou {
			n++
		}
	}
	return n
}

func spread(left, right string, width int) string {
	gap := max(width-lipgloss.Width(left)-lipgloss.Width(right), 1)
	return left + strings.Repeat(" ", gap) + right
}

func fit(s string, width int) string {
	return ansi.Truncate(s, width, "…")
}

func emit(msg tea.Msg) tea.Cmd {
	return func() tea.Msg { return msg }
}

func abs(n int) int {
	if n < 0 {
		return -n
	}
	return n
}
