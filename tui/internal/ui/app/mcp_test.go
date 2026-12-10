package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"

	"fox/tui/internal/protocol"
	"fox/tui/internal/state"
)

const linearNeedsSignIn = `{"type":"mcp_status","session_id":"s1","seq":%d,"task_id":null,"servers":[` +
	`{"name":"linear","status":"needs sign-in","error":"linear needs you to sign in"},` +
	`{"name":"files","status":"ready","error":null}]}`

func mcpApp(t *testing.T) (*Model, *recorder, *[]string) {
	t.Helper()
	m, r, opened := keysApp(t)
	event(t, m, `{"type":"session_started","session_id":"s1","seq":1,"task_id":null,"task":"plan the week","workspace":"/w","mode":"agent"}`)
	m.active = "s1"
	event(t, m, strings.Replace(linearNeedsSignIn, "%d", "2", 1))
	return m, r, opened
}

func ctrlL(t *testing.T, m *Model) {
	t.Helper()
	if cmd := m.update(tea.KeyPressMsg{Code: 'l', Mod: tea.ModCtrl}); cmd != nil {
		cmd()
	}
	m.sync()
}

func notices(m *Model, text string) int {
	n := 0
	for _, e := range m.store.Session("s1").Entries {
		if e.Kind == state.NoticeEntry && strings.Contains(e.Text, text) {
			n++
		}
	}
	return n
}

func TestAServerThatNeedsSignInShowsABannerAndOneNotice(t *testing.T) {
	m, _, _ := mcpApp(t)
	event(t, m, strings.Replace(linearNeedsSignIn, "%d", "3", 1))
	if !strings.Contains(m.banner(), "linear needs sign-in") || !strings.Contains(m.banner(), "ctrl+l") {
		t.Fatalf("banner %q", m.banner())
	}
	if got := notices(m, "linear needs you to sign in"); got != 1 {
		t.Fatalf("notices = %d", got)
	}
	if !strings.Contains(screenText(m), "linear needs sign-in") {
		t.Fatal(screenText(m))
	}
}

func TestCtrlLSignsInThroughTheHub(t *testing.T) {
	m, r, opened := mcpApp(t)
	ctrlL(t, m)
	if got := sent[protocol.McpSignIn](r); len(got) != 1 || got[0].Server != "linear" {
		t.Fatalf("sent = %+v", got)
	}
	link := "https://mcp.linear.app/authorize?client_id=c1"
	if cmd := eventCmd(t, m, `{"type":"mcp_sign_in","server":"linear","url":"`+link+`","error":null,"done":false}`); cmd != nil {
		cmd()
	}
	if len(*opened) != 1 || (*opened)[0] != link || !strings.Contains(m.banner(), "signing in to linear") {
		t.Fatalf("opened %v banner %q", *opened, m.banner())
	}
	ctrlL(t, m)
	if len(*opened) != 2 || len(sent[protocol.McpSignIn](r)) != 1 {
		t.Fatalf("second ctrl+l: opened %v sent %+v", *opened, r.sent)
	}
	event(t, m, `{"type":"mcp_sign_in","server":"linear","url":"`+link+`","error":null,"done":true}`)
	if m.banner() != "" || !strings.Contains(m.flash, "signed in to linear") || m.mcpSignIn != "" {
		t.Fatalf("banner %q flash %q signing %q", m.banner(), m.flash, m.mcpSignIn)
	}
}

func TestAFailedSignInSaysWhyAndCanBeRetried(t *testing.T) {
	m, r, _ := mcpApp(t)
	ctrlL(t, m)
	event(t, m, `{"type":"mcp_sign_in","server":"linear","url":"","error":"no answer from the browser in 5 minutes","done":false}`)
	if !strings.Contains(m.flash, "couldn't sign in to linear: no answer") || !strings.Contains(m.banner(), "needs sign-in") {
		t.Fatalf("flash %q banner %q", m.flash, m.banner())
	}
	ctrlL(t, m)
	if got := sent[protocol.McpSignIn](r); len(got) != 2 {
		t.Fatalf("sent = %+v", got)
	}
}

func TestAReplyAboutAnotherServerIsIgnored(t *testing.T) {
	m, _, opened := mcpApp(t)
	ctrlL(t, m)
	if cmd := eventCmd(t, m, `{"type":"mcp_sign_in","server":"notion","url":"https://x.test","error":null,"done":false}`); cmd != nil {
		cmd()
	}
	if len(*opened) != 0 || m.mcpURL != "" {
		t.Fatalf("opened %v url %q", *opened, m.mcpURL)
	}
}

func TestNoBannerOnceTheChatHasEnded(t *testing.T) {
	m, _, _ := mcpApp(t)
	event(t, m, `{"type":"session_ended","session_id":"s1","seq":3,"task_id":null,"status":"done","final_text":"ok"}`)
	if m.banner() != "" {
		t.Fatalf("banner %q", m.banner())
	}
	ctrlL(t, m)
	if !strings.Contains(m.flash, "nothing in this chat needs a sign-in") {
		t.Fatalf("flash %q", m.flash)
	}
}
