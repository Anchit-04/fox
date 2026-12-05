package app

import (
	"strings"
	"time"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"
)

type runnerTickMsg struct{}

const runnerEvery = 120 * time.Millisecond

var runnerFrames = [2][]rune{
	[]rune("▝▀▛▀▜█▖"),
	[]rune("▝▀▜▛▀█▖"),
}

var mirrored = map[rune]rune{
	'▘': '▝', '▝': '▘', '▖': '▗', '▗': '▖',
	'▛': '▜', '▜': '▛', '▙': '▟', '▟': '▙',
	'▌': '▐', '▐': '▌',
}

func runnerWidth() int { return len(runnerFrames[0]) }

func runnerGlyphs(frame int, left bool) []rune {
	src := runnerFrames[frame%len(runnerFrames)]
	out := make([]rune, len(src))
	for i, r := range src {
		if !left {
			out[i] = r
			continue
		}
		if m, ok := mirrored[r]; ok {
			r = m
		}
		out[len(src)-1-i] = r
	}
	return out
}

func (m Model) runnerOn() bool {
	return len(m.working) > 0 && m.active != ""
}

func (m *Model) runnerTick() tea.Cmd {
	if !m.runnerOn() || m.runnerTicking {
		return nil
	}
	m.runnerTicking = true
	return tea.Tick(runnerEvery, func(time.Time) tea.Msg { return runnerTickMsg{} })
}

func (m Model) runnerAt(width int) (row int, x int, left bool) {
	lane := max(width-2-runnerWidth(), 1)
	p := m.runnerPos % (2 * lane)
	if p < lane {
		return 0, 1 + p, false
	}
	return 1, 1 + 2*lane - p, true
}

func (m Model) sprite(left bool) string {
	th := m.theme
	glyphs := runnerGlyphs(m.runnerFrame, left)
	tip := 0
	if left {
		tip = len(glyphs) - 1
	}
	var b strings.Builder
	for i, g := range glyphs {
		style := th.Text.Foreground(th.Mark)
		if i == tip {
			style = th.Text
		}
		b.WriteString(style.Render(string(g)))
	}
	return b.String()
}

func overlay(line, sprite string, x int) string {
	w := ansi.StringWidth(sprite)
	if pad := x + w - ansi.StringWidth(line); pad > 0 {
		line += strings.Repeat(" ", pad)
	}
	return ansi.Truncate(line, x, "") + sprite + ansi.TruncateLeft(line, x+w, "")
}

func (m Model) withRunner(track, rule string, width int) (string, string) {
	if !m.runnerOn() {
		return track, rule
	}
	row, x, left := m.runnerAt(width)
	if row == 0 {
		return overlay(track, m.sprite(left), x), rule
	}
	return track, overlay(rule, m.sprite(left), x)
}
