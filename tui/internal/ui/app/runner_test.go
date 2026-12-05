package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"
)

func working(t *testing.T) *Model {
	t.Helper()
	m, _ := newApp(t)
	m.update(tea.WindowSizeMsg{Width: 120, Height: 24})
	event(t, m, `{"session_id":"s1","seq":1,"type":"session_started","task":"ship it","workspace":"/w/shop"}`)
	m.selectSession("s1", "")
	event(t, m, `{"session_id":"s1","seq":2,"type":"tool_call","name":"read_file","args":{"path":"a.go"}}`)
	return m
}

func TestTheRunnerFacesTheWayItRuns(t *testing.T) {
	right, left := string(runnerGlyphs(0, false)), string(runnerGlyphs(0, true))
	if right != "▝▀▛▀▜█▖" || left != "▗█▛▀▜▀▘" {
		t.Fatalf("right %q, left %q", right, left)
	}
	if string(runnerGlyphs(1, false)) == right {
		t.Fatal("the two frames are the same, so the legs never move")
	}
}

func TestTheRunnerGoesRightOnTopThenLeftAlongTheComposer(t *testing.T) {
	m := working(t)
	width := m.frame.Main.W
	lane := width - 2 - runnerWidth()
	m.runnerPos = 3
	if row, x, left := m.runnerAt(width); row != 0 || x != 4 || left {
		t.Fatalf("early lap = row %d x %d left %v", row, x, left)
	}
	m.runnerPos = lane + 3
	if row, x, left := m.runnerAt(width); row != 1 || x != lane-2 || !left {
		t.Fatalf("return lap = row %d x %d left %v", row, x, left)
	}
	m.runnerPos = 2*lane + 3
	if row, x, _ := m.runnerAt(width); row != 0 || x != 4 {
		t.Fatalf("second lap = row %d x %d", row, x)
	}
}

func TestTheRunnerIsDrawnOnlyWhileTheAgentWorks(t *testing.T) {
	m := working(t)
	m.runnerPos = 4
	if !strings.Contains(ansi.Strip(m.render()), "▝▀▛▀▜█▖") {
		t.Fatal("no runner while the agent works")
	}
	if cmd := m.runnerTick(); cmd == nil {
		t.Fatal("no tick scheduled while the agent works")
	}
	event(t, m, `{"session_id":"s1","seq":3,"type":"session_ended","status":"done","final_text":"ok"}`)
	out := ansi.Strip(m.render())
	if strings.Contains(out, "▝▀▛▀▜█▖") || strings.Contains(out, "▗█▛▀▜▀▘") {
		t.Fatal("the runner stayed after the agent stopped")
	}
}

func TestTheRunnerKeepsEveryLineItsWidth(t *testing.T) {
	m := working(t)
	for _, pos := range []int{0, 50, 200} {
		m.runnerPos = pos
		for i, line := range strings.Split(m.render(), "\n") {
			if w := ansi.StringWidth(line); w != m.width {
				t.Fatalf("pos %d line %d is %d wide, want %d", pos, i, w, m.width)
			}
		}
	}
}
