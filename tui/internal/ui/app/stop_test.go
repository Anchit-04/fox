package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"

	"fox/tui/internal/protocol"
)

func stops(r *recorder) []protocol.StopTask {
	var out []protocol.StopTask
	for _, c := range r.sent {
		if s, ok := c.(protocol.StopTask); ok {
			out = append(out, s)
		}
	}
	return out
}

func runningChat(t *testing.T, m *Model) {
	event(t, m, `{"type":"session_started","session_id":"s1","workspace":"/w/shop","mode":"orchestrator"}`)
	event(t, m, `{"type":"task_created","session_id":"s1","seq":2,"task_id":"t1","description":"sort","lane":"write","scope":["a"]}`)
	event(t, m, `{"type":"task_status_changed","session_id":"s1","seq":3,"task_id":"t1","status":"running"}`)
	m.active = "s1"
}

func ctrlQ(m *Model) { m.update(tea.KeyPressMsg{Code: 'q', Mod: tea.ModCtrl}) }

func TestCtrlQStopsTheOpenTaskAfterAskingOnce(t *testing.T) {
	m, r := newApp(t)
	runningChat(t, m)
	m.activeTask = "t1"
	ctrlQ(m)
	if len(stops(r)) != 0 || !strings.Contains(m.flash, "again to stop t1") {
		t.Fatalf("first press: sent %+v, flash %q", stops(r), m.flash)
	}
	ctrlQ(m)
	sent := stops(r)
	if len(sent) != 1 || sent[0].TaskID == nil || *sent[0].TaskID != "t1" {
		t.Fatalf("sent = %+v", sent)
	}
	event(t, m, `{"type":"task_status_changed","session_id":"s1","seq":4,"task_id":"t1","status":"cancelled","error":"stopped"}`)
	if m.flash != "stopped" {
		t.Fatalf("flash after cancel = %q", m.flash)
	}
}

func TestCtrlQInTheOrchestratorStopsEverything(t *testing.T) {
	m, r := newApp(t)
	runningChat(t, m)
	ctrlQ(m)
	if !strings.Contains(m.flash, "orchestrator and 1 running task") {
		t.Fatalf("flash = %q", m.flash)
	}
	ctrlQ(m)
	if sent := stops(r); len(sent) != 1 || sent[0].TaskID != nil {
		t.Fatalf("sent = %+v", sent)
	}
}

func TestAnotherKeyCancelsTheStop(t *testing.T) {
	m, r := newApp(t)
	runningChat(t, m)
	ctrlQ(m)
	m.update(tea.KeyPressMsg{Code: 'r', Mod: tea.ModCtrl})
	ctrlQ(m)
	if len(stops(r)) != 0 {
		t.Fatalf("stopped without a second press: %+v", stops(r))
	}
}

func TestTheEndingLineClearsWhenTheSessionEnds(t *testing.T) {
	m, _ := newApp(t)
	runningChat(t, m)
	m.update(tea.KeyPressMsg{Code: 'x', Mod: tea.ModCtrl})
	m.update(tea.KeyPressMsg{Code: 'x', Mod: tea.ModCtrl})
	if m.flash != endingFlash {
		t.Fatalf("flash = %q", m.flash)
	}
	event(t, m, `{"type":"session_ended","session_id":"s1","seq":5,"status":"done","final_text":"ok"}`)
	if m.flash != "session ended" {
		t.Fatalf("flash = %q", m.flash)
	}
}
