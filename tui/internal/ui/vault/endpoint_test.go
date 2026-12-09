package vault

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/protocol"
	"fox/tui/internal/ui/theme"
)

func withEndpoint() Data {
	d := data()
	d.Models = append(d.Models, protocol.VaultEntry{ModelKey: "box/qwen3:14b", Provider: "box", Present: true,
		Validated: yes()})
	d.Providers = append(d.Providers, protocol.ProviderInfo{ID: "box", Name: "Box", Custom: true,
		BaseURL: "http://localhost:11434/v1"})
	return d
}

func typeText(m *Model, d Data, s string) {
	for _, r := range s {
		m.Update(letter(r), d)
	}
}

func TestSlugTurnsANameIntoAnID(t *testing.T) {
	for name, want := range map[string]string{"LM Studio": "lm-studio", "  My  Box!! ": "my-box", "Ollama": "ollama",
		"vLLM 2": "vllm-2", "!!!": ""} {
		if got := Slug(name); got != want {
			t.Errorf("Slug(%q) = %q, want %q", name, got, want)
		}
	}
}

func TestOllamaIsOneKeyAway(t *testing.T) {
	m := New(theme.New("", ""))
	d := data()
	m.cursor = len(d.Providers)
	if text := ansi.Strip(m.View(d, 110, 30)); !strings.Contains(text, "+ add endpoint") ||
		!strings.Contains(text, "fill in Ollama") {
		t.Fatalf("add row\n%s", text)
	}
	m.Update(letter('o'), d)
	msg := run(m.Update(tea.KeyPressMsg{Code: tea.KeyEnter}, d))
	want := AddEndpointMsg{ID: "ollama", Name: "Ollama", BaseURL: "http://localhost:11434/v1"}
	if msg != want {
		t.Fatalf("enter gave %#v", msg)
	}
	if !m.form.open {
		t.Fatal("the form should stay open until the hub answers")
	}
	m.CloseForm()
	if text := ansi.Strip(m.View(d, 110, 30)); strings.Contains(text, "address") {
		t.Fatalf("form still drawn\n%s", text)
	}
}

func TestTheFormChecksTheNameAndAddress(t *testing.T) {
	m := New(theme.New("", ""))
	d := data()
	m.cursor = len(d.Providers)
	m.Update(tea.KeyPressMsg{Code: tea.KeyEnter}, d)
	if msg, sent := run(m.Update(tea.KeyPressMsg{Code: tea.KeyEnter}, d)).(AddEndpointMsg); sent || m.status != "give the endpoint a name" {
		t.Fatalf("empty form gave %#v, status %q", msg, m.status)
	}
	typeText(&m, d, "OpenRouter")
	m.Update(tea.KeyPressMsg{Code: tea.KeyTab}, d)
	typeText(&m, d, "http://localhost:9000")
	if msg, sent := run(m.Update(tea.KeyPressMsg{Code: tea.KeyEnter}, d)).(AddEndpointMsg); sent || !strings.Contains(m.status, "already a provider") {
		t.Fatalf("clashing name gave %#v, status %q", msg, m.status)
	}
	if m.form.focus != nameField {
		t.Fatalf("focus %d, want the name field", m.form.focus)
	}
	typeText(&m, d, " box")
	m.Update(tea.KeyPressMsg{Code: tea.KeyTab}, d)
	m.Update(tea.KeyPressMsg{Code: tea.KeyTab}, d)
	typeText(&m, d, "sk-1")
	msg := run(m.Update(tea.KeyPressMsg{Code: tea.KeyEnter}, d))
	want := AddEndpointMsg{ID: "openrouter-box", Name: "OpenRouter box", BaseURL: "http://localhost:9000", Key: "sk-1"}
	if msg != want {
		t.Fatalf("enter gave %#v", msg)
	}
}

func TestAnEndpointCanBeRefreshedAndRemoved(t *testing.T) {
	m := New(theme.New("", ""))
	d := withEndpoint()
	m.cursor = 2
	text := ansi.Strip(m.View(d, 110, 30))
	for _, want := range []string{"Box", "1 model · http://localhost:11434/v1", "look for new models", "x remove",
		"the server answers"} {
		if !strings.Contains(text, want) {
			t.Fatalf("missing %q\n%s", want, text)
		}
	}
	if msg := run(m.Update(tea.KeyPressMsg{Code: tea.KeyEnter}, d)); msg != (AddEndpointMsg{ID: "box", Name: "Box",
		BaseURL: "http://localhost:11434/v1"}) {
		t.Fatalf("enter gave %#v", msg)
	}
	m.Update(letter('x'), d)
	m.Update(letter('v'), d)
	if msg := run(m.Update(letter('x'), d)); msg != nil || !strings.Contains(m.status, "press x again") {
		t.Fatalf("x after another key gave %#v", msg)
	}
	if msg := run(m.Update(letter('x'), d)); msg != (RemoveEndpointMsg{ID: "box"}) {
		t.Fatalf("x x gave %#v", msg)
	}
}
