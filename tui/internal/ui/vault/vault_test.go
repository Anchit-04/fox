package vault

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/protocol"
	"fox/tui/internal/ui/theme"
)

func yes() *bool {
	v := true
	return &v
}

func data() Data {
	return Data{
		Models: []protocol.VaultEntry{
			{ModelKey: "nemotron-super", Provider: "openrouter", Present: true, Validated: yes()},
			{ModelKey: "openrouter/z-ai/glm-5", Provider: "openrouter", Present: true, Validated: yes()},
			{ModelKey: "zai/glm-5.4", Provider: "zai"},
		},
		Providers: []protocol.ProviderInfo{
			{ID: "openrouter", Name: "OpenRouter", KeyPage: "https://openrouter.ai/keys", SignIn: true},
			{ID: "zai", Name: "Z.ai", KeyPage: "https://z.ai/manage-apikey/apikey-list"},
		},
	}
}

func letter(code rune) tea.KeyPressMsg {
	return tea.KeyPressMsg{Code: code, Text: string(code)}
}

func run(cmd tea.Cmd) tea.Msg {
	if cmd == nil {
		return nil
	}
	return cmd()
}

func TestEachProviderShowsItsKeyAndModelCount(t *testing.T) {
	m := New(theme.New("", ""))
	text := ansi.Strip(m.View(data(), 110, 30))
	for _, want := range []string{"OpenRouter", "✓", "Z.ai", "2 models", "sign in with your browser", "none yet"} {
		if !strings.Contains(text, want) {
			t.Fatalf("missing %q in\n%s", want, text)
		}
	}
}

func TestWhileSigningInOnlyEscWorks(t *testing.T) {
	m := New(theme.New("", ""))
	d := data()
	if msg, ok := run(m.Update(tea.KeyPressMsg{Code: tea.KeyEnter}, d)).(SignInMsg); !ok || msg.Provider != "openrouter" {
		t.Fatalf("enter gave %#v", msg)
	}
	for _, k := range []tea.KeyPressMsg{letter('v'), letter('m'), letter('p'), {Code: tea.KeyDown}} {
		if msg := run(m.Update(k, d)); msg != nil || m.cursor != 0 || m.editing {
			t.Fatalf("%v during sign-in gave %#v (cursor %d editing %v)", k, msg, m.cursor, m.editing)
		}
	}
	if msg, ok := run(m.Update(tea.KeyPressMsg{Code: tea.KeyEscape}, d)).(SignInMsg); !ok || !msg.Cancel || m.SigningIn() {
		t.Fatalf("esc gave %#v, still signing in %v", msg, m.SigningIn())
	}
}

func TestAModelCanOnlyBePickedOnceTheProviderHasAKey(t *testing.T) {
	m := New(theme.New("", ""))
	d := data()
	m.cursor = 1
	if msg := run(m.Update(letter('m'), d)); msg != nil || !strings.Contains(m.status, "add a Z.ai key first") {
		t.Fatalf("msg %#v status %q", msg, m.status)
	}
	m.cursor = 0
	if msg, ok := run(m.Update(letter('m'), d)).(ChooseModelMsg); !ok || msg.Provider != "openrouter" {
		t.Fatalf("m gave %#v", msg)
	}
}
