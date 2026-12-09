package app

import (
	"fmt"

	tea "charm.land/bubbletea/v2"

	"fox/tui/internal/protocol"
	"fox/tui/internal/ui/modelpicker"
	"fox/tui/internal/ui/vault"
)

const firstRunNote = "Fox needs a key from at least one provider. OpenRouter is the quickest: " +
	"one browser sign-in, free models included."

type URLFailedMsg struct {
	URL string
	Err error
}

func (m Model) vaultData() vault.Data {
	return vault.Data{Models: m.store.Models, Providers: m.store.Providers, DefaultChat: m.store.DefaultChat}
}

func (m Model) pickerData() modelpicker.Data {
	return modelpicker.Data{Models: m.store.Models, Providers: m.store.Providers}
}

func (m *Model) onModels() tea.Cmd {
	m.vault.SetBusy(false, "")
	if !m.setupDone {
		m.setupDone = true
		if !anyKey(m.store.Models) && m.screen == mainScreen {
			m.screen, m.picking = vaultScreen, false
			m.vault.Open(firstRunNote)
		}
	}
	provider := m.keyFor
	if provider == "" {
		return nil
	}
	m.keyFor = ""
	m.vault.StopWaiting()
	m.vault.CloseForm()
	m.vault.Select(provider, m.store.Providers)
	if !keyWorks(m.store.Models, provider) {
		m.vault.SetBusy(false, "check the key and paste it again with p")
		return nil
	}
	if m.store.DefaultChat != "" {
		m.vault.SetBusy(false, m.ready(provider))
		return nil
	}
	return m.chooseDefault(provider)
}

func (m Model) ready(provider string) string {
	for _, p := range m.store.Providers {
		if p.ID == provider && p.Custom {
			n, noun := countModels(m.store.Models, provider), "models"
			if n == 1 {
				noun = "model"
			}
			return fmt.Sprintf("found %d %s at %s", n, noun, p.BaseURL)
		}
	}
	return "key works"
}

func countModels(models []protocol.VaultEntry, provider string) int {
	n := 0
	for _, e := range models {
		if e.Provider == provider {
			n++
		}
	}
	return n
}

func (m *Model) onSignIn(ev protocol.Event) tea.Cmd {
	p, err := protocol.Payload[protocol.SignInPayload](ev)
	if err != nil || !m.vault.SigningIn() {
		return nil
	}
	if p.Error != "" {
		m.keyFor = ""
		m.vault.StopWaiting()
		m.vault.SetBusy(false, "sign-in didn't finish: "+p.Error)
		return nil
	}
	m.vault.Waiting(p.URL)
	return m.openURL(p.URL)
}

func (m *Model) providerSignIn(msg vault.SignInMsg) tea.Cmd {
	if msg.Cancel {
		m.keyFor = ""
		return m.send.SendCmd(protocol.SignIn{Cancel: true})
	}
	m.keyFor = msg.Provider
	return m.send.SendCmd(protocol.SignIn{Provider: msg.Provider})
}

func (m *Model) chooseDefault(provider string) tea.Cmd {
	m.screen, m.picking, m.pickDefault = mainScreen, true, true
	return m.picker.OpenProvider(m.store.DefaultChat, "Fox uses this for every new chat", provider)
}

func (m *Model) saveDefault(model string) tea.Cmd {
	m.pickDefault = false
	m.flash = "new chats will use " + model + " · ctrl+p picks another"
	return m.send.SendCmd(protocol.SetDefaultChat{ModelKey: model})
}

func (m *Model) openURL(url string) tea.Cmd {
	open := m.opts.OpenURL
	return func() tea.Msg {
		if open == nil {
			return URLFailedMsg{URL: url}
		}
		if err := open(url); err != nil {
			return URLFailedMsg{URL: url, Err: err}
		}
		return nil
	}
}

func anyKey(models []protocol.VaultEntry) bool {
	for _, e := range models {
		if e.Present {
			return true
		}
	}
	return false
}

func keyWorks(models []protocol.VaultEntry, provider string) bool {
	for _, e := range models {
		if e.Provider == provider {
			return e.Present && e.Validated != nil && *e.Validated
		}
	}
	return false
}
