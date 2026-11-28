package sidebar

import (
	"fmt"
	"strings"
	"time"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/state"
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
	projectRow rowKind = iota
	sessionRow
	taskRow
	headRow
	agentRow
	agentTaskRow
	gapRow
	ruleRow
)

func (r row) selectable() bool {
	return !r.second && r.kind != headRow && r.kind != gapRow && r.kind != ruleRow
}

type Tab int

const (
	ProjectsTab Tab = iota
	ChatTab
)

type row struct {
	kind     rowKind
	project  state.Project
	session  *state.Session
	task     *state.Task
	depth    int
	sessions []string
	second   bool
	count    int
}

func entry(r row) []row {
	below := r
	below.second = true
	return []row{{kind: ruleRow, project: r.project}, r, below}
}

type drag struct {
	row            row
	startX, startY int
	x, y           int
	moving         bool
}

const (
	actionsRow    = 0
	projectsLabel = " Projects "
	chatLabel     = " Chat "
	addLabel      = "+ "
	sharedMark    = "⇄"
	listTop       = 2
	footerRows    = 2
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
	tab       Tab
	agents    int
	retarget  bool
}

func (m *Model) Tab() Tab { return m.tab }

func (m *Model) SetTab(t Tab) {
	if m.tab != t {
		m.tab, m.offset, m.retarget = t, 0, true
	}
}

func (m Model) tabLabel(t Tab) string {
	if t == ProjectsTab {
		return projectsLabel
	}
	if m.agents > 0 {
		return fmt.Sprintf("%s%d ", chatLabel, m.agents)
	}
	return chatLabel
}

func running(sess *state.Session) bool {
	return sess.Status == state.Working || sess.Status == state.NeedsYou
}

func agentRows(s *state.Store) ([]row, int) {
	var rows []row
	count := 0
	for _, p := range s.Projects() {
		var block []row
		for _, top := range p.Sessions {
			for _, sess := range append([]*state.Session{top}, s.Children(top.ID)...) {
				var tasks []row
				for _, id := range sess.TaskOrder {
					if t := sess.Tasks[id]; t.Live() {
						tasks = append(tasks, row{kind: agentTaskRow, project: p, session: sess, task: t, depth: 2, sessions: []string{sess.ID}})
					}
				}
				if running(sess) || len(tasks) > 0 {
					block = append(block, row{kind: agentRow, project: p, session: sess, sessions: []string{sess.ID}})
					block = append(block, tasks...)
				}
			}
		}
		if len(block) == 0 {
			continue
		}
		count += len(block)
		rows = append(rows, row{kind: headRow, project: p, count: len(block)})
		for _, r := range block {
			rows = append(rows, entry(r)...)
		}
		rows = append(rows, row{kind: gapRow, project: p})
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

func (m *Model) SetSize(w, h int) {
	m.width, m.height = w, h
	m.keepVisible()
}

func (m *Model) Refresh(s *state.Store, active, task string) {
	m.rows = m.rows[:0]
	agents, count := agentRows(s)
	m.agents = count
	projects := s.Projects()
	if m.tab == ChatTab {
		m.rows, projects = append(m.rows, agents...), nil
	}
	for _, p := range projects {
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
			m.rows = append(m.rows, entry(row{kind: sessionRow, project: p, session: sess, depth: 1, sessions: []string{sess.ID}})...)
			if sess.ID == active {
				for _, id := range sess.TaskOrder {
					m.rows = append(m.rows, entry(row{kind: taskRow, project: p, session: sess, task: sess.Tasks[id], depth: 2, sessions: []string{sess.ID}})...)
				}
			}
			for _, child := range s.Children(sess.ID) {
				m.rows = append(m.rows, entry(row{kind: sessionRow, project: p, session: child, depth: 2, sessions: []string{child.ID}})...)
			}
		}
		m.rows = append(m.rows, row{kind: gapRow, project: p})
	}

	m.keys, m.models = 0, len(s.Models)
	for _, e := range s.Models {
		if e.Present {
			m.keys++
		}
	}

	if active != m.active || task != m.task || m.retarget {
		m.active, m.task, m.retarget = active, task, false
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
		if m.isActive(r) {
			return i
		}
	}
	return m.cursor
}

func (m *Model) isActive(r row) bool {
	switch r.kind {
	case sessionRow, agentRow:
		return r.session.ID == m.active && m.task == ""
	case taskRow, agentTaskRow:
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
	case "1":
		m.SetTab(ProjectsTab)
		return nil
	case "2":
		m.SetTab(ChatTab)
		return nil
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
	case taskRow, agentTaskRow:
		return emit(SelectMsg{SessionID: r.session.ID, TaskID: r.task.ID})
	case headRow, gapRow, ruleRow:
		return nil
	default:
		return emit(SelectMsg{SessionID: r.session.ID})
	}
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
		return emit(OpenVaultMsg{})
	}
	if y == actionsRow {
		first := lipgloss.Width(m.tabLabel(ProjectsTab))
		switch {
		case x < first:
			m.SetTab(ProjectsTab)
		case x < first+lipgloss.Width(m.tabLabel(ChatTab)):
			m.SetTab(ChatTab)
		case x >= m.width-lipgloss.Width(addLabel)-1 && m.tab == ProjectsTab:
			return emit(NewProjectMsg{})
		case x >= m.width-lipgloss.Width(addLabel)-1:
			return m.newChat()
		}
		return nil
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
	case projectRow, headRow, gapRow, ruleRow:
		return r.project.Name
	default:
		return Title(r.session)
	}
}

func (m Model) tabs() string {
	th := m.theme
	on := th.Strong.Underline(true)
	var b strings.Builder
	for _, t := range []Tab{ProjectsTab, ChatTab} {
		if t == m.tab {
			b.WriteString(on.Render(m.tabLabel(t)))
		} else {
			b.WriteString(th.Faint.Render(m.tabLabel(t)))
		}
	}
	return spread(b.String(), th.Muted.Render(addLabel), max(m.width, 1))
}

func clock(d time.Duration) string {
	s := int(d / time.Second)
	if s >= 3600 {
		return fmt.Sprintf("%dh", s/3600)
	}
	return fmt.Sprintf("%d:%02d", s/60, s%60)
}

func (m Model) paint(r row) func(lipgloss.Style) lipgloss.Style {
	if m.isActive(r) {
		bg := m.theme.Selection
		return func(st lipgloss.Style) lipgloss.Style { return st.Background(bg) }
	}
	return func(st lipgloss.Style) lipgloss.Style { return st }
}

func (m Model) entry(r row, cursor bool) string {
	th := m.theme
	on := m.paint(r)
	w := max(m.width, 1)
	bar := on(th.Text).Render(" ")
	if cursor {
		bar = on(th.Accent).Render("▎")
	}
	indent := 2
	if r.depth == 2 {
		indent = 4
	}
	room := max(w-indent-2, 1)
	var left, right string
	if r.second {
		left = on(th.Text).Render("  ") + m.byline(r, room-2, on)
	} else {
		right = m.corner(r, on)
		style := th.Text
		if cursor {
			style = th.Strong
		}
		left = on(th.Tint(workerKey(r))).Render("■ ") + on(style).Render(fit(headline(r), max(room-lipgloss.Width(right)-3, 1)))
	}
	gap := max(w-indent-2-lipgloss.Width(left)-lipgloss.Width(right), 0)
	pad := func(n int) string { return on(th.Text).Render(strings.Repeat(" ", n)) }
	return bar + pad(indent) + left + pad(gap) + right + pad(1)
}

func workerKey(r row) string {
	if r.task != nil {
		return r.task.Model
	}
	return r.session.Model
}

func headline(r row) string {
	if r.task != nil {
		return taskLabel(r.task)
	}
	return Title(r.session)
}

func (m Model) corner(r row, on func(lipgloss.Style) lipgloss.Style) string {
	th := m.theme
	if r.task != nil {
		if r.task.Status == "running" {
			return on(th.Faint).Render(clock(r.task.Elapsed(time.Now())))
		}
		icon, style := taskIcon(th, r.task.Status)
		return on(style).Render(icon)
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
	return marks
}

func (m Model) byline(r row, room int, on func(lipgloss.Style) lipgloss.Style) string {
	th := m.theme
	var word, rest string
	wordStyle := th.Faint
	if r.task != nil {
		rest = worker(r.task.Model) + " · " + r.task.ID
	} else {
		word, wordStyle = tag(th, r.session)
		if n := live(r.session); n == 1 {
			rest = " · 1 agent"
		} else if n > 1 {
			rest = fmt.Sprintf(" · %d agents", n)
		}
	}
	return on(wordStyle).Render(word) + on(th.Faint).Render(fit(rest, max(room-lipgloss.Width(word), 1)))
}

func worker(key string) string {
	switch key {
	case theme.ClaudeCode:
		return "Claude Code"
	case theme.Codex:
		return "Codex"
	}
	return "Fox"
}

func live(sess *state.Session) int {
	n := 0
	for _, t := range sess.Tasks {
		if t.Live() {
			n++
		}
	}
	return n
}

func tag(th *theme.Theme, sess *state.Session) (string, lipgloss.Style) {
	if sess.Archived {
		return "ARCHIVED", th.Faint
	}
	switch sess.Status {
	case state.Working:
		return "RUNNING", th.Accent
	case state.NeedsYou:
		return "NEEDS YOU", th.Warn
	case state.Failed:
		return "FAILED", th.Warn
	case state.Interrupted:
		return "INTERRUPTED", th.Muted
	case state.Done:
		return "done", th.Faint
	}
	return "idle", th.Faint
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

func (m Model) View(focused bool) string {
	th := m.theme
	w := max(m.width, 1)
	lines := []string{m.tabs(), th.Rule.Render(strings.Repeat("─", w))}

	h := m.listHeight()
	for i := m.offset; i < min(m.offset+h, len(m.rows)); i++ {
		r := m.rows[i]
		cursor := focused && (i == m.cursor || (r.second && i-1 == m.cursor))
		lines = append(lines, m.renderRow(r, cursor))
	}
	if m.tab == ChatTab && len(m.rows) == 0 {
		lines = append(lines, th.Faint.Render(fit("  no agents running", w)))
	}
	for len(lines) < listTop+h {
		lines = append(lines, "")
	}

	vault := spread(th.Faint.Render(" vault"), th.Faint.Render(fmt.Sprintf("%d of %d keys ", m.keys, m.models)), w)
	lines = append(lines, th.Rule.Render(strings.Repeat("─", w)), vault)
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
	case sessionRow, taskRow, agentRow, agentTaskRow:
		return m.entry(r, cursor)
	}

	band := th.Header
	bar := " "
	if cursor {
		bar = "›"
	}
	name := strings.ToUpper(r.project.Name)
	right, rightStyle := fmt.Sprintf("%d running ", r.count), band
	if r.kind == projectRow {
		right = fmt.Sprint(len(r.project.Sessions)) + "  + "
		if n := needsYou(r.project); n > 0 {
			right, rightStyle = fmt.Sprintf("%d!  + ", n), band.Foreground(th.Alert)
		}
		if m.collapsed[r.project.Path] {
			name = "▸ " + name
		}
	}
	text := fit(name, max(m.width-lipgloss.Width(right)-3, 1))
	gap := max(m.width-2-lipgloss.Width(text)-lipgloss.Width(right), 1)
	return band.Render(bar+" "+text+strings.Repeat(" ", gap)) + rightStyle.Render(right)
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
