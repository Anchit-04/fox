package modelpicker

import (
	"fmt"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/protocol"
	"fox/tui/internal/ui/theme"
)

var providers = []protocol.ProviderInfo{
	{ID: "openrouter", Name: "OpenRouter"},
	{ID: "anthropic", Name: "Anthropic"},
	{ID: "zai", Name: "Z.ai"},
}

func data(openrouter int) Data {
	models := []protocol.VaultEntry{
		{ModelKey: "nemotron-super", Provider: "openrouter", Price: "free", Present: true},
	}
	for i := range openrouter {
		models = append(models, protocol.VaultEntry{
			ModelKey: fmt.Sprintf("openrouter/vendor/model-%03d", i), Provider: "openrouter", Present: true})
	}
	models = append(models,
		protocol.VaultEntry{ModelKey: "claude-sonnet", Provider: "anthropic", Present: true},
		protocol.VaultEntry{ModelKey: "zai/glm-5.4", Provider: "zai"},
		protocol.VaultEntry{ModelKey: "zai/glm-5-air", Provider: "zai"},
	)
	return Data{Models: models, Providers: providers}
}

func open(t *testing.T, height int) Model {
	t.Helper()
	m := New(theme.New("", ""))
	m.SetHeight(height)
	m.Open("", "")
	return m
}

func text(m Model, d Data) string {
	return ansi.Strip(m.View(d))
}

func run(cmd tea.Cmd) tea.Msg {
	if cmd == nil {
		return nil
	}
	return cmd()
}

func down(m *Model, d Data, times int) {
	for range times {
		m.Update(tea.KeyPressMsg{Code: tea.KeyDown}, d)
	}
}

func typed(m *Model, d Data, s string) {
	for _, r := range s {
		m.Update(tea.KeyPressMsg{Code: r, Text: string(r)}, d)
	}
}

func TestModelsAreGroupedUnderTheirProvider(t *testing.T) {
	d := data(2)
	m := open(t, 0)
	out := text(m, d)
	for _, want := range []string{"OpenRouter", "vendor/model-000", "Anthropic", "claude-sonnet", "no key",
		"Z.ai", "2 models · add key →"} {
		if !strings.Contains(out, want) {
			t.Fatalf("missing %q\n%s", want, out)
		}
	}
	if strings.Contains(out, "glm-5.4") || strings.Contains(out, "openrouter/vendor") {
		t.Fatalf("keyless models or provider prefixes shown\n%s", out)
	}
	if strings.Index(out, "nemotron-super") > strings.Index(out, "model-000") {
		t.Fatalf("hand-picked model should lead its group\n%s", out)
	}
}

func TestAProviderWithoutAKeyOpensItsKeyScreen(t *testing.T) {
	d := data(2)
	m := open(t, 0)
	down(&m, d, 4)
	msg := run(m.Update(tea.KeyPressMsg{Code: tea.KeyEnter}, d))
	if v, ok := msg.(OpenVaultMsg); !ok || v.Provider != "zai" {
		t.Fatalf("enter on Z.ai gave %#v", msg)
	}
}

func TestTheListScrollsToKeepTheCursorInView(t *testing.T) {
	d := data(100)
	m := open(t, 20)
	if h := strings.Count(m.View(d), "\n") + 1; h > 20 {
		t.Fatalf("picker is %d lines tall in a 20-line area", h)
	}
	down(&m, d, 40)
	out := text(m, d)
	if !strings.Contains(out, "model-039") || strings.Contains(out, "model-000") || !strings.Contains(out, "41/103") {
		t.Fatalf("cursor not followed\n%s", out)
	}
	for range 15 {
		m.Update(tea.KeyPressMsg{Code: tea.KeyUp}, d)
	}
	if out := text(m, d); !strings.Contains(out, "▸ vendor/model-024") || !strings.Contains(out, "model-037") ||
		strings.Contains(out, "model-023") {
		t.Fatalf("scrolling back up should move the window one line at a time\n%s", out)
	}
	m.Update(tea.KeyPressMsg{Code: tea.KeyPgUp}, d)
	m.Update(tea.KeyPressMsg{Code: tea.KeyPgUp}, d)
	m.Update(tea.KeyPressMsg{Code: tea.KeyPgUp}, d)
	m.Update(tea.KeyPressMsg{Code: tea.KeyPgUp}, d)
	if out := text(m, d); !strings.Contains(out, "OpenRouter") || !strings.Contains(out, "1/103") {
		t.Fatalf("back at the top the heading should show\n%s", out)
	}
}

func TestClickingAScrolledRowPicksThatModel(t *testing.T) {
	d := data(100)
	m := open(t, 20)
	down(&m, d, 60)
	lines := strings.Split(text(m, d), "\n")
	for y, l := range lines {
		if strings.Contains(l, "model-050") {
			msg := run(m.Press(y, d))
			if v, ok := msg.(PickMsg); !ok || v.ModelKey != "openrouter/vendor/model-050" {
				t.Fatalf("click gave %#v", msg)
			}
			return
		}
	}
	t.Fatalf("model-070 not on screen\n%s", strings.Join(lines, "\n"))
}

func TestFilteringMatchesProviderNamesAndKeepsKeylessProvidersFolded(t *testing.T) {
	d := data(5)
	m := open(t, 0)
	typed(&m, d, "glm-5.4")
	out := text(m, d)
	if !strings.Contains(out, "Z.ai") || !strings.Contains(out, "1 model · add key →") || strings.Contains(out, "OpenRouter") {
		t.Fatalf("filter on a keyless model\n%s", out)
	}
	m.Open("", "")
	typed(&m, d, "anthropic")
	out = text(m, d)
	if !strings.Contains(out, "claude-sonnet") || strings.Contains(out, "nemotron-super") {
		t.Fatalf("filter on a provider name\n%s", out)
	}
}

func TestOpeningForOneProviderShowsOnlyItsModels(t *testing.T) {
	d := data(3)
	m := New(theme.New("", ""))
	m.OpenProvider("", "Fox uses this for every new chat", "anthropic")
	out := text(m, d)
	if !strings.Contains(out, "model · Anthropic") || !strings.Contains(out, "claude-sonnet") ||
		strings.Contains(out, "nemotron-super") || strings.Contains(out, "Z.ai") {
		t.Fatalf("restricted picker\n%s", out)
	}
	m.Open("", "")
	if out := text(m, d); !strings.Contains(out, "nemotron-super") {
		t.Fatalf("a plain open should drop the restriction\n%s", out)
	}
}

func TestALongNameAndPriceStayOnOneLine(t *testing.T) {
	long := protocol.VaultEntry{ModelKey: "openrouter/some-vendor/a-very-long-model-name-that-goes-on:tee",
		Provider: "openrouter", Price: "$0.0399 in / $0.0784 out per M tokens", Present: true}
	d := Data{Models: []protocol.VaultEntry{long}, Providers: providers}
	m := open(t, 0)
	out := text(m, d)
	if !strings.Contains(out, "…") || !strings.Contains(out, "$0.0399 in / $0.0784 out") || strings.Contains(out, "per M") {
		t.Fatalf("row not shortened\n%s", out)
	}
	if h := strings.Count(out, "\n") + 1; h != 8 {
		t.Fatalf("one heading and one row should make an 8-line box, got %d\n%s", h, out)
	}
}
