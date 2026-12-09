package composer

import (
	"strings"
	"testing"

	"fox/tui/internal/ui/theme"
)

func TestRestyleRedrawsThePromptInTheNewTheme(t *testing.T) {
	th := theme.New("paper", "")
	m := New(th)
	m.SetWidth(60)
	*th = *theme.New("midnight", "")
	prompt := th.Accent.Render("›")
	if strings.Contains(m.View(""), prompt) {
		t.Fatal("the prompt shouldn't change colour before Restyle")
	}
	m.Restyle()
	if !strings.Contains(m.View(""), prompt) {
		t.Fatalf("prompt not in the midnight accent after Restyle:\n%q", m.View(""))
	}
}
