package app

import (
	"fmt"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/client"
	"fox/tui/internal/protocol"
	"fox/tui/internal/ui/modelpicker"
	"fox/tui/internal/ui/vault"
)

const modelsFrame = `{"type":"models","models":[
 {"model_key":"nemotron-super","provider":"openrouter","price":"free","present":%s,"validated":%s},
 {"model_key":"zai/glm-5.4","provider":"zai","price":"$1.4 in","present":%s,"validated":%s}],
 "providers":[{"id":"openrouter","name":"OpenRouter","key_page":"https://openrouter.ai/keys","sign_in":true},
 {"id":"zai","name":"Z.ai","key_page":"https://z.ai/manage-apikey/apikey-list","sign_in":false}],
 "default_chat":%s}`

func models(openrouter, zai, chat string) string {
	state := map[string][2]string{"none": {"false", "null"}, "ok": {"true", "true"}, "bad": {"true", "false"}}
	return fmt.Sprintf(modelsFrame, state[openrouter][0], state[openrouter][1], state[zai][0], state[zai][1], chat)
}

func eventCmd(t *testing.T, m *Model, frame string) tea.Cmd {
	t.Helper()
	ev, err := protocol.Decode([]byte(frame))
	if err != nil {
		t.Fatalf("Decode: %v", err)
	}
	cmd := m.update(client.EventMsg{Event: ev})
	m.sync()
	return cmd
}

func screenText(m *Model) string {
	return ansi.Strip(m.View().Content)
}

func keysApp(t *testing.T) (*Model, *recorder, *[]string) {
	m, r := newApp(t)
	var opened []string
	m.opts.OpenURL = func(url string) error {
		opened = append(opened, url)
		return nil
	}
	return m, r, &opened
}

func sent[T protocol.Command](r *recorder) []T {
	var out []T
	for _, c := range r.sent {
		if v, ok := c.(T); ok {
			out = append(out, v)
		}
	}
	return out
}

func hit(t *testing.T, m *Model, k tea.KeyPressMsg) tea.Msg {
	t.Helper()
	cmd := m.update(k)
	if cmd == nil {
		return nil
	}
	msg := cmd()
	m.update(msg)
	return msg
}

func TestWithNoKeyTheKeysScreenOpensOnce(t *testing.T) {
	m, _, _ := keysApp(t)
	event(t, m, models("none", "none", "null"))
	if m.screen != vaultScreen || !strings.Contains(screenText(m), "OpenRouter is the quickest") {
		t.Fatalf("screen %v\n%s", m.screen, screenText(m))
	}
	m.update(vault.CloseMsg{})
	event(t, m, models("none", "none", "null"))
	if m.screen != mainScreen {
		t.Fatal("the keys screen came back after it was closed")
	}
}

func TestWithAKeyTheAppStartsAsUsual(t *testing.T) {
	m, _, _ := keysApp(t)
	event(t, m, models("ok", "none", "null"))
	if m.screen != mainScreen {
		t.Fatal("the keys screen opened even though a key is saved")
	}
}

func TestSigningInOpensTheBrowserThenAsksForTheDefaultModel(t *testing.T) {
	m, r, opened := keysApp(t)
	event(t, m, models("none", "none", "null"))
	if _, ok := hit(t, m, tea.KeyPressMsg{Code: tea.KeyEnter}).(vault.SignInMsg); !ok {
		t.Fatal("enter on OpenRouter didn't start a sign-in")
	}
	if got := sent[protocol.SignIn](r); len(got) != 1 || got[0].Provider != "openrouter" {
		t.Fatalf("sign-ins sent = %+v", got)
	}
	link := "https://openrouter.ai/auth?code_challenge=x"
	if cmd := eventCmd(t, m, `{"type":"sign_in","url":"`+link+`","error":null}`); cmd != nil {
		cmd()
	}
	if len(*opened) != 1 || (*opened)[0] != link || !strings.Contains(screenText(m), "waiting for you to approve") {
		t.Fatalf("opened %v\n%s", *opened, screenText(m))
	}
	if cmd := eventCmd(t, m, models("ok", "none", "null")); cmd != nil {
		cmd()
	}
	text := screenText(m)
	if m.screen != mainScreen || !m.picking || !m.pickDefault || !strings.Contains(text, "model · OpenRouter") ||
		!strings.Contains(text, "nemotron-super") || strings.Contains(text, "glm-5.4") {
		t.Fatalf("screen %v picking %v default %v\n%s", m.screen, m.picking, m.pickDefault, text)
	}
	m.update(modelpicker.PickMsg{ModelKey: "nemotron-super"})
	if got := sent[protocol.SetDefaultChat](r); len(got) != 1 || got[0].ModelKey != "nemotron-super" {
		t.Fatalf("defaults sent = %+v", got)
	}
	if m.nextModel != "nemotron-super" || !strings.Contains(m.flash, "new chats will use nemotron-super") {
		t.Fatalf("next %q flash %q", m.nextModel, m.flash)
	}
}

func TestAPastedKeyOpensTheKeyPageAndSavesUnderThatProvider(t *testing.T) {
	m, r, opened := keysApp(t)
	event(t, m, models("ok", "none", `"nemotron-super"`))
	m.openVault()
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyDown})
	msg := hit(t, m, tea.KeyPressMsg{Code: tea.KeyEnter})
	if batch, ok := msg.(tea.BatchMsg); ok {
		for _, cmd := range batch {
			if page, ok := cmd().(vault.OpenPageMsg); ok {
				m.update(page)()
			}
		}
	}
	if len(*opened) != 1 || (*opened)[0] != "https://z.ai/manage-apikey/apikey-list" {
		t.Fatalf("opened %v", *opened)
	}
	for _, c := range "zk-123" {
		m.update(tea.KeyPressMsg{Code: c, Text: string(c)})
	}
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyEnter})
	if got := sent[protocol.SetModelKey](r); len(got) != 1 || got[0].ModelKey != "zai/glm-5.4" || got[0].Value != "zk-123" {
		t.Fatalf("keys sent = %+v", got)
	}
	event(t, m, models("ok", "ok", `"nemotron-super"`))
	if m.picking || m.screen != vaultScreen || !strings.Contains(screenText(m), "key works") {
		t.Fatalf("picking %v screen %v\n%s", m.picking, m.screen, screenText(m))
	}
}

func TestARejectedKeySaysSoAndPicksNoModel(t *testing.T) {
	m, _, _ := keysApp(t)
	event(t, m, models("none", "none", "null"))
	m.update(vault.SaveMsg{Provider: "zai", ModelKey: "zai/glm-5.4", Value: "wrong"})
	event(t, m, models("none", "bad", "null"))
	if m.picking || !strings.Contains(screenText(m), "paste it again with p") {
		t.Fatalf("picking %v\n%s", m.picking, screenText(m))
	}
}

func TestACancelledSignInIgnoresALateLink(t *testing.T) {
	m, r, opened := keysApp(t)
	event(t, m, models("none", "none", "null"))
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyEnter})
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyEscape})
	if got := sent[protocol.SignIn](r); len(got) != 2 || !got[1].Cancel {
		t.Fatalf("sign-ins sent = %+v", got)
	}
	if cmd := eventCmd(t, m, `{"type":"sign_in","url":"https://openrouter.ai/auth?x","error":null}`); cmd != nil {
		cmd()
	}
	if len(*opened) != 0 || m.screen != vaultScreen {
		t.Fatalf("opened %v screen %v", *opened, m.screen)
	}
}

func TestAFailedSignInSaysWhy(t *testing.T) {
	m, _, _ := keysApp(t)
	event(t, m, models("none", "none", "null"))
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyEnter})
	event(t, m, `{"type":"sign_in","url":"https://openrouter.ai/auth?x","error":"OpenRouter refused the sign-in (403)"}`)
	if text := screenText(m); !strings.Contains(text, "sign-in didn't finish: OpenRouter refused") {
		t.Fatal(text)
	}
	if m.keyFor != "" || m.vault.SigningIn() {
		t.Fatalf("keyFor %q signing in %v", m.keyFor, m.vault.SigningIn())
	}
}

func TestWithoutABrowserTheLinkIsShown(t *testing.T) {
	m, _ := newApp(t)
	event(t, m, models("ok", "none", `"nemotron-super"`))
	m.openVault()
	m.update(m.openURL("https://z.ai/manage-apikey/apikey-list")())
	if !strings.Contains(screenText(m), "go to https://z.ai/manage-apikey/apikey-list") {
		t.Fatal(screenText(m))
	}
}

func TestAddKeyInThePickerOpensThatProvidersKeyScreen(t *testing.T) {
	m, r, _ := keysApp(t)
	event(t, m, models("ok", "none", `"nemotron-super"`))
	m.update(modelpicker.OpenVaultMsg{Provider: "zai"})
	if m.screen != vaultScreen || len(sent[protocol.ListModels](r)) == 0 {
		t.Fatalf("screen %v", m.screen)
	}
	if text := screenText(m); !strings.Contains(text, "z.ai/manage-apikey") {
		t.Fatalf("Z.ai isn't the selected provider\n%s", text)
	}
}

const withBox = `{"type":"models","models":[
 {"model_key":"nemotron-super","provider":"openrouter","price":"free","present":true,"validated":true},
 {"model_key":"box/qwen3:14b","provider":"box","price":"free","present":true,"validated":true}],
 "providers":[{"id":"openrouter","name":"OpenRouter","key_page":"https://openrouter.ai/keys","sign_in":true},
 {"id":"zai","name":"Z.ai","key_page":"https://z.ai/manage-apikey/apikey-list","sign_in":false},
 {"id":"box","name":"Box","key_page":"","sign_in":false,"custom":true,"base_url":"http://localhost:11434/v1"}],
 "default_chat":"nemotron-super"}`

func TestAnAddedEndpointIsSelectedAndSaysWhatItFound(t *testing.T) {
	m, r, _ := keysApp(t)
	event(t, m, models("ok", "none", `"nemotron-super"`))
	m.openVault()
	m.update(vault.AddEndpointMsg{ID: "box", Name: "Box", BaseURL: "http://localhost:11434"})
	if got := sent[protocol.AddEndpoint](r); len(got) != 1 || got[0].ID != "box" || got[0].BaseURL != "http://localhost:11434" {
		t.Fatalf("endpoints sent = %+v", got)
	}
	event(t, m, withBox)
	text := screenText(m)
	if !strings.Contains(text, "found 1 model at http://localhost:11434/v1") || !strings.Contains(text, "look for new models") {
		t.Fatalf("after adding\n%s", text)
	}
}

func TestAFailedEndpointKeepsWhatWasTyped(t *testing.T) {
	m, r, _ := keysApp(t)
	event(t, m, models("ok", "none", `"nemotron-super"`))
	m.openVault()
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyDown})
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyDown})
	hit(t, m, tea.KeyPressMsg{Code: 'o', Text: "o"})
	hit(t, m, tea.KeyPressMsg{Code: tea.KeyEnter})
	if got := sent[protocol.AddEndpoint](r); len(got) != 1 || got[0].ID != "ollama" {
		t.Fatalf("endpoints sent = %+v", got)
	}
	event(t, m, `{"type":"error","message":"nothing answered at http://localhost:11434/v1, is the server running?"}`)
	text := screenText(m)
	if m.keyFor != "" || !strings.Contains(text, "is the server running?") || !strings.Contains(text, "localhost:11434/v1") ||
		!strings.Contains(text, "tab next field") {
		t.Fatalf("keyFor %q\n%s", m.keyFor, text)
	}
}
