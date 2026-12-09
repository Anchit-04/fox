package sidebar

import (
	"fmt"
	"strings"
	"testing"
	"time"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/protocol"
	"fox/tui/internal/state"
	"fox/tui/internal/ui/theme"
)

func apply(t *testing.T, s *state.Store, frames ...string) {
	t.Helper()
	for _, frame := range frames {
		ev, err := protocol.Decode([]byte(frame))
		if err != nil {
			t.Fatalf("Decode: %v", err)
		}
		s.Apply(ev)
	}
}

func store(t *testing.T) *state.Store {
	t.Helper()
	s := state.New()
	apply(t, s,
		`{"session_id":"a1","seq":1,"type":"session_started","task":"fix the cart","workspace":"/w/shop","memory_space":"project:/w/shop"}`,
		`{"session_id":"b1","seq":1,"type":"session_started","task":"add a route","workspace":"/w/api","memory_space":"b1"}`,
		`{"session_id":"b1","seq":2,"type":"session_ended","status":"done","final_text":"ok"}`,
	)
	return s
}

func model(t *testing.T, s *state.Store) Model {
	t.Helper()
	m := New(theme.New("", ""))
	m.SetVersion("v1")
	m.SetSize(40, 30)
	m.Refresh(s, "", "")
	return m
}

func run(cmd tea.Cmd) tea.Msg {
	if cmd == nil {
		return nil
	}
	return cmd()
}

func key(text string) tea.KeyPressMsg {
	return tea.KeyPressMsg{Code: rune(text[0]), Text: text}
}

func kinds(m Model) string {
	var out []string
	for _, r := range m.rows {
		k := fmt.Sprint(r.kind)
		if r.second {
			k += "'"
		}
		out = append(out, k)
	}
	return strings.Join(out, " ")
}

func lines(m Model, focused bool) []string {
	return strings.Split(ansi.Strip(m.View(focused)), "\n")
}

func agents(t *testing.T) (*state.Store, Model) {
	t.Helper()
	s := store(t)
	apply(t, s,
		`{"session_id":"a1","seq":2,"type":"task_created","task_id":"t1","description":"fix the streak bug","lane":"write","scope":[]}`,
		`{"session_id":"a1","seq":3,"type":"task_status_changed","task_id":"t1","status":"running","model_key":"claude-code"}`,
		`{"session_id":"a1","seq":4,"type":"task_created","task_id":"t2","description":"budget","lane":"write","scope":[]}`,
		`{"session_id":"a1","seq":5,"type":"task_status_changed","task_id":"t2","status":"done","model_key":"codex"}`,
	)
	return s, model(t, s)
}

func TestTheLogoSitsAboveTheList(t *testing.T) {
	m := model(t, store(t))
	ls := lines(m, false)
	top := strings.Join(ls[:listTop], "\n")
	if !strings.Contains(top, "fox") || !strings.Contains(top, "v1") || !strings.Contains(top, "▀") {
		t.Fatalf("no logo above the list:\n%s", top)
	}
	if strings.TrimSpace(ls[listTop]) != "projects" {
		t.Fatalf("first list line = %q", ls[listTop])
	}
}

func TestProjectsListTheirChatsThenRunningAgentsFollow(t *testing.T) {
	_, m := agents(t)
	want := "0 1 2 1 2 7 5 6 0 3 3' 4 4'"
	if got := kinds(m); got != want {
		t.Fatalf("rows = %s, want %s", got, want)
	}
	ls := lines(m, false)
	if !strings.Contains(ls[listTop+1], "shop") || !strings.Contains(ls[listTop+2], "fix the cart") {
		t.Fatalf("project block = %q / %q", ls[listTop+1], ls[listTop+2])
	}
	if !strings.Contains(ls[listTop+5], "+ new project") {
		t.Fatalf("new project row = %q", ls[listTop+5])
	}
	if !strings.Contains(ls[listTop+8], "agents") || !strings.Contains(ls[listTop+8], "2 running") {
		t.Fatalf("agents label = %q", ls[listTop+8])
	}
	if !strings.Contains(ls[listTop+10], "shop · running") {
		t.Fatalf("chat agent byline = %q", ls[listTop+10])
	}
	if !strings.Contains(ls[listTop+11], "fix the streak bug") || !strings.Contains(ls[listTop+12], "claude code · t1") {
		t.Fatalf("task agent = %q / %q", ls[listTop+11], ls[listTop+12])
	}
	if view := strings.Join(ls, "\n"); strings.Contains(view, "budget") {
		t.Fatalf("a finished agent is listed:\n%s", view)
	}
	for i, l := range ls {
		if w := ansi.StringWidth(l); w != m.width {
			t.Fatalf("line %d is %d wide, want %d: %q", i, w, m.width, l)
		}
	}
}

func TestNoAgentsSectionWhenNothingRuns(t *testing.T) {
	s := store(t)
	apply(t, s, `{"session_id":"a1","seq":2,"type":"session_ended","status":"done","final_text":"ok"}`)
	m := model(t, s)
	if got := kinds(m); got != "0 1 2 1 2 7" {
		t.Fatalf("rows = %s", got)
	}
}

func TestNKeyStartsAChatInTheFocusedProject(t *testing.T) {
	m := model(t, store(t))
	m.cursor = 3
	got, ok := run(m.Key(key("n"))).(NewChatMsg)
	if !ok || got.Workspace != "/w/api" || got.Name != "api" {
		t.Fatalf("msg = %#v", got)
	}
	if _, ok := run(m.Key(key("p"))).(NewProjectMsg); !ok {
		t.Fatal("p did not ask for a new project")
	}
}

func TestPlusOnAProjectRowStartsAChatThere(t *testing.T) {
	m := model(t, store(t))
	got, ok := run(m.Press(m.width-1, listTop+3, tea.MouseLeft)).(NewChatMsg)
	if !ok || got.Workspace != "/w/api" {
		t.Fatalf("msg = %#v", got)
	}
}

func TestTheNewProjectRowAsksForAFolder(t *testing.T) {
	m := model(t, store(t))
	m.cursor = 4
	m.Key(key("j"))
	if m.rows[m.cursor].kind != newProjectRow {
		t.Fatalf("down from the last chat landed on %v", m.rows[m.cursor].kind)
	}
	if _, ok := run(m.Key(tea.KeyPressMsg{Code: tea.KeyEnter})).(NewProjectMsg); !ok {
		t.Fatal("enter on + new project did nothing")
	}
	if _, ok := m.Project(); ok {
		t.Fatal("the new project row counts as a project")
	}
	m.Press(3, listTop+5, tea.MouseLeft)
	if _, ok := run(m.Release(false)).(NewProjectMsg); !ok {
		t.Fatal("a click on + new project did nothing")
	}
}

func TestTheFooterStartsAChatOrOpensTheKeys(t *testing.T) {
	m := model(t, store(t))
	foot := lines(m, false)[m.height-1]
	if !strings.Contains(foot, "+ new chat") || !strings.Contains(foot, "keys") {
		t.Fatalf("footer = %q", foot)
	}
	if _, ok := run(m.Press(2, m.height-1, tea.MouseLeft)).(NewChatMsg); !ok {
		t.Fatal("+ new chat did nothing")
	}
	if _, ok := run(m.Press(m.width-2, m.height-1, tea.MouseLeft)).(OpenVaultMsg); !ok {
		t.Fatal("keys did nothing")
	}
}

func TestArrowsSkipSecondLinesAndAClickThereOpensTheAgent(t *testing.T) {
	_, m := agents(t)
	m.cursor = 9
	m.Key(key("j"))
	if m.cursor != 11 {
		t.Fatalf("down landed on row %d", m.cursor)
	}
	if cmd := m.Press(3, listTop+7, tea.MouseLeft); cmd != nil {
		t.Fatal("a click on the rule did something")
	}
	m.Press(3, listTop+12, tea.MouseLeft)
	got, ok := run(m.Release(false)).(SelectMsg)
	if !ok || got.SessionID != "a1" || got.TaskID != "t1" {
		t.Fatalf("a click on the second line selected %#v", got)
	}
}

func TestTheCursorBarCoversBothLinesOfAnAgent(t *testing.T) {
	_, m := agents(t)
	m.cursor = 11
	ls := lines(m, true)
	if !strings.HasPrefix(ls[listTop+11], "▎") || !strings.HasPrefix(ls[listTop+12], "▎") {
		t.Fatalf("cursor lines = %q / %q", ls[listTop+11], ls[listTop+12])
	}
	if strings.HasPrefix(ls[listTop+9], "▎") {
		t.Fatalf("another agent has the bar: %q", ls[listTop+9])
	}
}

func TestTheOpenChatGetsTheSelectionBand(t *testing.T) {
	s := store(t)
	m := model(t, s)
	m.Refresh(s, "a1", "")
	if m.cursor != 2 {
		t.Fatalf("cursor = %d, want the open chat", m.cursor)
	}
	r, g, b, _ := m.theme.Selection.RGBA()
	band := fmt.Sprintf("48;2;%d;%d;%d", r>>8, g>>8, b>>8)
	if !strings.Contains(m.renderRow(m.rows[2], false), band) || strings.Contains(m.renderRow(m.rows[4], false), band) {
		t.Fatal("only the open chat should sit on the band")
	}
}

func TestAgentDotsUseTheWorkerColour(t *testing.T) {
	_, m := agents(t)
	r, g, b, _ := m.theme.Worker(theme.ClaudeCode).RGBA()
	if line := m.renderRow(m.rows[11], false); !strings.Contains(line, fmt.Sprintf("%d;%d;%d", r>>8, g>>8, b>>8)) {
		t.Fatalf("the claude code agent's dot isn't its colour: %q", line)
	}
	fox := m.theme.Worker("deepseek-flash")
	if fox == m.theme.Worker(theme.ClaudeCode) || fox == m.theme.Worker(theme.Codex) {
		t.Fatal("a Fox agent shares a colour with Claude Code or Codex")
	}
}

func TestChatDotsShowStatus(t *testing.T) {
	m := model(t, store(t))
	running, done := ansi.Strip(m.renderRow(m.rows[2], false)), ansi.Strip(m.renderRow(m.rows[4], false))
	if !strings.Contains(running, "● fix the cart") || !strings.Contains(done, "✓ add a route") {
		t.Fatalf("chat lines = %q / %q", running, done)
	}
}

func TestSharedChatsCarryAMark(t *testing.T) {
	m := model(t, store(t))
	shared, private := ansi.Strip(m.renderRow(m.rows[2], false)), ansi.Strip(m.renderRow(m.rows[4], false))
	if !strings.Contains(shared, sharedMark) || strings.Contains(private, sharedMark) {
		t.Fatalf("shared %q, private %q", shared, private)
	}
}

func TestDeleteArchiveAndCleanKeys(t *testing.T) {
	m := model(t, store(t))
	m.cursor = 2
	if msg, ok := run(m.Key(key("d"))).(DeleteMsg); !ok || msg.SessionID != "a1" || msg.Label == "" {
		t.Fatalf("d on a chat = %#v", msg)
	}
	if msg, ok := run(m.Key(key("a"))).(ArchiveMsg); !ok || msg.SessionID != "a1" || !msg.Archived {
		t.Fatalf("a on a chat = %#v", msg)
	}
	m.cursor = 1
	if msg, ok := run(m.Key(key("c"))).(CleanMsg); !ok || msg.Name != "shop" {
		t.Fatalf("c on a project = %#v", msg)
	}
	if run(m.Key(key("d"))) != nil {
		t.Fatal("d on a project row should do nothing")
	}
	if _, ok := run(m.Key(key("A"))).(ToggleArchivedMsg); !ok {
		t.Fatal("A should toggle archived chats")
	}
}

func TestFoldingAProjectHidesItsChats(t *testing.T) {
	s := store(t)
	m := model(t, s)
	m.cursor = 1
	m.Key(key("h"))
	m.Refresh(s, "", "")
	if got := kinds(m); got != "0 1 1 2 7 5 6 0 3 3'" {
		t.Fatalf("rows = %s", got)
	}
	if !strings.Contains(ansi.Strip(m.renderRow(m.rows[1], false)), "▸ shop") {
		t.Fatalf("folded project = %q", ansi.Strip(m.renderRow(m.rows[1], false)))
	}
}

func TestFitCutsALabelToItsWidth(t *testing.T) {
	cases := []struct {
		in    string
		width int
		want  string
	}{
		{"short", 10, "short"},
		{"hello world", 8, "hello w…"},
		{"hello", 1, "…"},
	}
	for _, c := range cases {
		if got := fit(c.in, c.width); got != c.want {
			t.Errorf("fit(%q, %d) = %q, want %q", c.in, c.width, got, c.want)
		}
	}
	wide := fit("日本語のテキスト", 5)
	if ansi.StringWidth(wide) > 5 || !strings.HasSuffix(wide, "…") {
		t.Errorf("fit on wide characters = %q (width %d)", wide, ansi.StringWidth(wide))
	}
}

func TestFitIsFastOnAHugeLabel(t *testing.T) {
	huge := strings.Repeat("a", 100_000)
	start := time.Now()
	got := fit(huge, 30)
	if took := time.Since(start); took > 50*time.Millisecond {
		t.Fatalf("fit took %v on a 100,000-character label", took)
	}
	if ansi.StringWidth(got) != 30 || !strings.HasSuffix(got, "…") {
		t.Fatalf("fit returned %d columns, want 30 ending in …", ansi.StringWidth(got))
	}
}

func TestATaskRowShowsOnlyTheFirstLineOfItsDescription(t *testing.T) {
	task := &state.Task{ID: "t1", Description: "\n  Explain AQR HNSW.\nCONTEXT: a very long brief…"}
	if got := taskLabel(task); got != "Explain AQR HNSW." {
		t.Fatalf("taskLabel = %q", got)
	}
	if got := taskLabel(&state.Task{ID: "t2"}); got != "t2" {
		t.Fatalf("taskLabel with no description = %q", got)
	}
}
