package app

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	tea "charm.land/bubbletea/v2"

	"fox/tui/internal/protocol"
)

var loginCommands = map[string][]string{
	"claude-code": {"claude", "auth", "login"},
	"codex":       {"codex", "login"},
}

type signedInMsg struct {
	sessionID string
	taskID    string
	model     string
	err       error
}

func findCLI(name string) (string, error) {
	if path, err := exec.LookPath(name); err == nil {
		return path, nil
	}
	if appdata := os.Getenv("APPDATA"); appdata != "" {
		for _, suffix := range []string{".cmd", ".exe"} {
			candidate := filepath.Join(appdata, "npm", name+suffix)
			if _, err := os.Stat(candidate); err == nil {
				return candidate, nil
			}
		}
	}
	return "", exec.ErrNotFound
}

func (m *Model) signIn() tea.Cmd {
	task := m.store.NeedsSignIn(m.active, m.activeTask)
	if task == nil {
		return m.mcpSignInNext()
	}
	args, ok := loginCommands[task.SignIn]
	if !ok {
		m.flash = task.SignIn + " has no sign-in command Fox knows about"
		return nil
	}
	cli, err := findCLI(args[0])
	if err != nil {
		m.flash = args[0] + " isn't installed"
		return nil
	}
	sessionID, taskID, model := m.active, task.ID, task.SignIn
	return tea.ExecProcess(exec.Command(cli, args[1:]...), func(err error) tea.Msg {
		return signedInMsg{sessionID: sessionID, taskID: taskID, model: model, err: err}
	})
}

func (m *Model) onSignedIn(msg signedInMsg) tea.Cmd {
	if msg.err != nil {
		m.flash = "sign-in didn't finish: " + msg.err.Error() + " · ctrl+l tries again"
		return nil
	}
	m.store.SignedIn(msg.model)
	text, files := m.store.LastMessageTo(msg.sessionID, msg.taskID)
	if text == "" && len(files) == 0 {
		m.flash = "signed in to " + msg.model + " · send a message to retry"
		return nil
	}
	m.flash = "signed in to " + msg.model + " · sending your last message again"
	id := msg.taskID
	m.store.AddUserMessage(msg.sessionID, id, text, files...)
	var paths []string
	for _, f := range files {
		paths = append(paths, f.Path)
	}
	return m.send.SendCmd(protocol.HumanMessage{SessionID: msg.sessionID, TaskID: &id, Content: text, Attachments: paths})
}

func (m *Model) mcpSignInNext() tea.Cmd {
	if m.mcpSignIn != "" {
		if m.mcpURL == "" {
			m.flash = "getting the sign-in page for " + m.mcpSignIn + "…"
			return nil
		}
		m.flash = "opening the sign-in page for " + m.mcpSignIn + " again"
		return m.openURL(m.mcpURL)
	}
	names := m.store.McpSignIns(m.active)
	if len(names) == 0 {
		m.flash = "nothing in this chat needs a sign-in"
		return nil
	}
	m.mcpSignIn, m.mcpURL = names[0], ""
	m.flash = "getting the sign-in page for " + names[0] + "…"
	return m.send.SendCmd(protocol.McpSignIn{Server: names[0]})
}

func (m *Model) onMcpSignIn(ev protocol.Event) tea.Cmd {
	p, err := protocol.Payload[protocol.McpSignInPayload](ev)
	if err != nil || p.Server != m.mcpSignIn {
		return nil
	}
	switch {
	case p.Error != "":
		m.mcpSignIn, m.mcpURL = "", ""
		m.flash = "couldn't sign in to " + p.Server + ": " + p.Error + " · ctrl+l tries again"
	case p.Done:
		m.mcpSignIn, m.mcpURL = "", ""
		m.store.McpSignedIn(p.Server)
		m.flash = "signed in to " + p.Server + " · Fox picks up its tools on its next step"
	case p.URL != "" && m.mcpURL == "":
		m.mcpURL = p.URL
		m.flash = "finish signing in to " + p.Server + " in your browser"
		return m.openURL(p.URL)
	}
	return nil
}

func (m Model) mcpBanner() string {
	th := m.theme
	if m.mcpSignIn != "" {
		return th.Accent.Render("signing in to "+m.mcpSignIn) +
			th.Muted.Render(" · finish in your browser · ctrl+l opens the page again")
	}
	names := m.store.McpSignIns(m.active)
	if len(names) == 0 {
		return ""
	}
	verb := " needs"
	if len(names) > 1 {
		verb = " need"
	}
	return th.Accent.Render(strings.Join(names, ", ")+verb+" sign-in") +
		th.Muted.Render(" · ctrl+l signs in to "+names[0])
}
