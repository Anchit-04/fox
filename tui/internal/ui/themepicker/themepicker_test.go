package themepicker

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/ui/theme"
)

func run(cmd tea.Cmd) tea.Msg {
	if cmd == nil {
		return nil
	}
	return cmd()
}

func TestMovingPreviewsAndEscGoesBack(t *testing.T) {
	m := New(theme.New("", ""))
	m.Open("matte")
	if got := run(m.Update(tea.KeyPressMsg{Code: tea.KeyDown})); got != (PreviewMsg{Name: "midnight"}) {
		t.Fatalf("down gave %#v", got)
	}
	if got := run(m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})); got != (ChooseMsg{Name: "midnight"}) {
		t.Fatalf("enter gave %#v", got)
	}
	if got := run(m.Update(tea.KeyPressMsg{Code: tea.KeyEscape})); got != (CancelMsg{Name: "matte"}) {
		t.Fatalf("esc gave %#v", got)
	}
	m.Open("signal")
	if got := run(m.Update(tea.KeyPressMsg{Code: tea.KeyDown})); got != nil {
		t.Fatalf("down past the last theme gave %#v", got)
	}
}

func TestEveryThemeIsListedAsLightOrDark(t *testing.T) {
	m := New(theme.New("", ""))
	m.Open("paper")
	text := ansi.Strip(m.View())
	for _, name := range theme.Names() {
		if !strings.Contains(text, name) {
			t.Fatalf("missing %s\n%s", name, text)
		}
	}
	for name, light := range map[string]bool{"paper": true, "light": true, "ink": false, "midnight": false} {
		if Light(theme.Palettes[name].Background) != light {
			t.Errorf("%s light = %v", name, !light)
		}
	}
	if Light("nope") {
		t.Error("a bad colour shouldn't count as light")
	}
}

func TestClickingARowKeepsThatTheme(t *testing.T) {
	m := New(theme.New("", ""))
	m.Open("paper")
	for y, line := range strings.Split(ansi.Strip(m.View()), "\n") {
		if strings.Contains(line, "ochre") {
			if got := run(m.Press(y)); got != (ChooseMsg{Name: "ochre"}) {
				t.Fatalf("click gave %#v", got)
			}
			return
		}
	}
	t.Fatal("ochre not drawn")
}
