package app

import (
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/protocol"
	"fox/tui/internal/ui/composer"
	"fox/tui/internal/ui/sidebar"
)

func picture(t *testing.T, dir, name string) string {
	t.Helper()
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func enter(m *Model) {
	if cmd := m.update(tea.KeyPressMsg{Code: tea.KeyEnter}); cmd != nil {
		m.update(cmd())
	}
	m.sync()
}

func messages(r *recorder) []protocol.HumanMessage {
	var out []protocol.HumanMessage
	for _, c := range r.sent {
		if h, ok := c.(protocol.HumanMessage); ok {
			out = append(out, h)
		}
	}
	return out
}

func TestANewChatStartsWithTheDroppedFile(t *testing.T) {
	m, r := newApp(t)
	path := picture(t, t.TempDir(), "a.png")
	m.update(tea.PasteMsg{Content: path})
	m.sync()
	if out := ansi.Strip(m.render()); !strings.Contains(out, "a.png") || strings.Count(out, "\n")+1 != 40 {
		t.Fatalf("screen:\n%s", out)
	}
	enter(m)
	starts := r.starts()
	if len(starts) != 1 || starts[0].Task != "a.png" || !reflect.DeepEqual(starts[0].Attachments, []string{path}) {
		t.Fatalf("starts = %+v", starts)
	}
	event(t, m, `{"type":"error","message":"no such folder"}`)
	if len(m.composer.Files()) != 1 {
		t.Fatal("the file was lost when the chat didn't start")
	}
}

func TestAMessageCarriesDroppedAndMentionedFiles(t *testing.T) {
	m, r := newApp(t)
	work := t.TempDir()
	dropped, named := picture(t, t.TempDir(), "a.png"), picture(t, work, "b.png")
	event(t, m, `{"session_id":"s1","type":"attached"}`)
	event(t, m, `{"session_id":"s1","seq":1,"type":"session_started","task":"hi","workspace":`+quoted(work)+`}`)
	m.active = "s1"
	m.store.Session("s1").Loaded = true
	m.composer.SetValue("compare with @b.png")
	m.update(tea.PasteMsg{Content: dropped})
	enter(m)
	sent := messages(r)
	if len(sent) != 1 || sent[0].Content != "compare with @b.png" || !reflect.DeepEqual(sent[0].Attachments, []string{dropped, named}) {
		t.Fatalf("sent = %+v", sent)
	}
	if out := ansi.Strip(m.render()); !strings.Contains(out, "⎘ a.png") || !strings.Contains(out, "⎘ b.png") {
		t.Fatalf("screen:\n%s", out)
	}
}

func quoted(s string) string { return `"` + strings.ReplaceAll(s, `\`, `\\`) + `"` }

func TestAFolderPromptKeepsThePathAsText(t *testing.T) {
	m, _ := newApp(t)
	m.update(sidebar.NewProjectMsg{})
	m.sync()
	path := picture(t, t.TempDir(), "a.png")
	m.update(tea.PasteMsg{Content: path})
	if m.composer.Value() != path || len(m.composer.Files()) != 0 {
		t.Fatalf("value %q files %v", m.composer.Value(), m.composer.Files())
	}
}

func TestAModelThatCantSeeIsPointedOut(t *testing.T) {
	m, _ := newApp(t)
	event(t, m, `{"type":"models","default_chat":"blind","models":[{"model_key":"blind","present":true,"vision":false},{"model_key":"sees","present":true,"vision":true},{"model_key":"old","present":true}]}`)
	m.update(tea.PasteMsg{Content: picture(t, t.TempDir(), "a.png")})
	for name, want := range map[string]bool{"": true, "blind": true, "sees": false, "old": false} {
		m.nextModel = name
		m.sync()
		if got := strings.Contains(ansi.Strip(m.render()), "can't see images"); got != want {
			t.Errorf("model %q: warned %v", name, got)
		}
	}
}

func TestAMessageThatCantBeSentKeepsItsFiles(t *testing.T) {
	m, _ := newApp(t)
	m.connected = false
	m.update(tea.PasteMsg{Content: picture(t, t.TempDir(), "a.png")})
	enter(m)
	if len(m.composer.Files()) != 1 {
		t.Fatal("the file was lost")
	}
	m.update(composer.NoticeMsg{Text: "nothing to paste"})
	if m.flash != "nothing to paste" {
		t.Fatalf("flash %q", m.flash)
	}
}
