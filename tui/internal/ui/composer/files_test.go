package composer

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/ui/theme"
)

func shot(t *testing.T, name string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), name)
	if err := os.WriteFile(path, []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func box() Model {
	m := New(theme.New("", ""))
	m.SetWidth(60)
	return m
}

func TestADroppedFileBecomesAChipAndIsSent(t *testing.T) {
	m := box()
	before, path := m.Height(), shot(t, "a.png")
	typed(&m, "why?")
	m.Update(tea.PasteMsg{Content: path})
	m.Update(tea.PasteMsg{Content: path})
	if len(m.Files()) != 1 || m.Value() != "why?" || m.Height() != before+1 {
		t.Fatalf("files %v value %q height %d", m.Files(), m.Value(), m.Height())
	}
	view := ansi.Strip(m.View(""))
	if !strings.Contains(view, "a.png 1 bytes") || strings.Count(view, "\n")+1 != m.Height() {
		t.Fatalf("view has %d rows, height %d:\n%s", strings.Count(view, "\n")+1, m.Height(), view)
	}
	sent := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})().(SubmitMsg)
	if sent.Text != "why?" || len(sent.Files) != 1 || !m.Empty() {
		t.Fatalf("sent %+v", sent)
	}
}

func TestAFileAloneCanBeSent(t *testing.T) {
	m := box()
	if m.Update(tea.KeyPressMsg{Code: tea.KeyEnter}) != nil {
		t.Fatal("an empty box sent something")
	}
	m.Update(tea.PasteMsg{Content: shot(t, "a.png")})
	if m.Update(tea.KeyPressMsg{Code: tea.KeyEnter}) == nil {
		t.Fatal("nothing was sent")
	}
}

func TestBackspaceRemovesTextFirstThenFiles(t *testing.T) {
	m := box()
	m.Update(tea.PasteMsg{Content: shot(t, "a.png")})
	typed(&m, "x")
	back := tea.KeyPressMsg{Code: tea.KeyBackspace}
	m.Update(back)
	if m.Value() != "" || len(m.Files()) != 1 {
		t.Fatalf("value %q files %v", m.Value(), m.Files())
	}
	m.Update(back)
	if len(m.Files()) != 0 {
		t.Fatalf("files %v", m.Files())
	}
}

func TestClickingAChipRemovesThatFile(t *testing.T) {
	m := box()
	m.SetBanner("new chat")
	m.Update(tea.PasteMsg{Content: shot(t, "a.png")})
	m.Update(tea.PasteMsg{Content: shot(t, "b.png")})
	chips, _ := m.fileChips()
	m.Press(chips[1].x+1, 1)
	if len(m.Files()) != 1 || m.Files()[0].Name != "a.png" {
		t.Fatalf("files %v", m.Files())
	}
}

func TestManyFilesFitOnOneRow(t *testing.T) {
	m := box()
	for _, name := range []string{"a-long-name.png", "b-long-name.png", "c-long-name.png", "d-long-name.png"} {
		m.Update(tea.PasteMsg{Content: shot(t, name)})
	}
	row := ansi.Strip(strings.Split(m.View(""), "\n")[0])
	if !strings.Contains(row, "+3 more") || ansi.StringWidth(row) > 60 {
		t.Fatalf("row %q", row)
	}
}

func TestPathsStayTextWhileAskingForAFolder(t *testing.T) {
	m, path := box(), shot(t, "a.png")
	m.SetPlain(true)
	m.Update(tea.PasteMsg{Content: path})
	if m.Value() != path || len(m.Files()) != 0 {
		t.Fatalf("value %q files %v", m.Value(), m.Files())
	}
}

func TestPastingAPictureFromTheClipboard(t *testing.T) {
	m, path := box(), shot(t, "a.png")
	m.SetClipboard(func() (string, error) { return path, nil })
	for _, press := range []tea.Msg{tea.KeyPressMsg{Code: 'v', Mod: tea.ModCtrl}, tea.PasteMsg{}} {
		m.SetFiles(nil)
		m.Update(m.Update(press)())
		if len(m.Files()) != 1 {
			t.Fatalf("%v: files %v", press, m.Files())
		}
	}
	m.SetFiles(nil)
	m.SetClipboard(func() (string, error) { return "", errors.New("no picture") })
	notice, ok := m.Update(m.Update(tea.PasteMsg{})())().(NoticeMsg)
	if !ok || !strings.Contains(notice.Text, "no picture") {
		t.Fatalf("notice %+v", notice)
	}
}
