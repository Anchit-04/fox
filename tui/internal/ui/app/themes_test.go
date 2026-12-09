package app

import (
	"errors"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/state"
	"fox/tui/internal/ui/theme"
)

func themed(t *testing.T) (*Model, *[]string) {
	m, _ := newApp(t)
	var saved []string
	m.opts.SaveTheme = func(name string) error {
		saved = append(saved, name)
		return nil
	}
	return m, &saved
}

func TestTryingThemesThenKeepingOne(t *testing.T) {
	m, saved := themed(t)
	start := m.theme.Name
	m.update(tea.KeyPressMsg{Code: 'y', Mod: tea.ModCtrl})
	if !m.theming || !strings.Contains(ansi.Strip(m.View().Content), "esc keeps "+start) {
		t.Fatalf("ctrl+y didn't open the picker\n%s", ansi.Strip(m.View().Content))
	}
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyUp})
	tried := m.theme.Name
	if tried == start || m.View().BackgroundColor != m.theme.Background || len(*saved) != 0 {
		t.Fatalf("preview: theme %q (from %q), saved %v", tried, start, *saved)
	}
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyEnter})
	if m.theming || m.theme.Name != tried || len(*saved) != 1 || (*saved)[0] != tried {
		t.Fatalf("keep: theming %v theme %q saved %v", m.theming, m.theme.Name, *saved)
	}
}

func TestEscPutsTheOldThemeBack(t *testing.T) {
	m, saved := themed(t)
	start := m.theme.Name
	m.update(tea.KeyPressMsg{Code: 'y', Mod: tea.ModCtrl})
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyUp})
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyEscape})
	if m.theming || m.theme.Name != start || len(*saved) != 0 {
		t.Fatalf("esc: theming %v theme %q saved %v", m.theming, m.theme.Name, *saved)
	}
}

func TestAThemeThatCantBeSavedIsStillUsed(t *testing.T) {
	m, _ := themed(t)
	m.opts.SaveTheme = func(string) error { return errors.New("disk full") }
	m.update(tea.KeyPressMsg{Code: 'y', Mod: tea.ModCtrl})
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyUp})
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyEnter})
	if !strings.Contains(m.flash, "couldn't save it: disk full") || m.theme.Name == "paper" {
		t.Fatalf("flash %q theme %q", m.flash, m.theme.Name)
	}
}

func TestAPreviewLooksLikeAFreshStartInThatTheme(t *testing.T) {
	start := `{"session_id":"s1","seq":1,"type":"session_started","task":"tidy the cart","workspace":"/w/api","memory_space":"s1"}`
	m, _ := themed(t)
	event(t, m, start)
	m.active = "s1"
	m.sync()
	m.update(tea.KeyPressMsg{Code: 'y', Mod: tea.ModCtrl})
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyUp})

	fresh := New(&recorder{}, state.New(), theme.New(m.theme.Name, ""), Options{})
	fresh.update(tea.WindowSizeMsg{Width: 120, Height: 40})
	event(t, &fresh, start)
	fresh.active = "s1"
	fresh.sync()
	if m.transcript.View() != fresh.transcript.View() {
		t.Fatal("the transcript kept colours from the old theme")
	}
	if m.composer.View("") != fresh.composer.View("") {
		t.Fatal("the composer kept colours from the old theme")
	}
}
