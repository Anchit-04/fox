package splash

import (
	"strings"
	"testing"

	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/ui/theme"
)

func TestTheWordmarkSpellsFoxInPixels(t *testing.T) {
	pixels := wordmarkPixels()
	if len(pixels) != 7 {
		t.Fatalf("got %d rows, want 7", len(pixels))
	}
	if got := pixels[3]; got != "######...##...##....###.." {
		t.Fatalf("middle row is %q", got)
	}
}

func TestEachFaceEdgeGetsAColouredFringe(t *testing.T) {
	cells := WordmarkCells()
	top := cells[0]
	if len(top) != 25*pixelW+2*shift {
		t.Fatalf("row is %d cells wide", len(top))
	}
	if top[0] != left {
		t.Fatalf("cell before the F is %d, want the left copy", top[0])
	}
	if top[1] != face || top[14] != face {
		t.Fatalf("the F's top bar should cover cells 1 to 14")
	}
	if top[15] != right {
		t.Fatalf("cell after the F's top bar is %d, want the right copy", top[15])
	}
	if top[16] != none {
		t.Fatalf("the gap after the fringe should be empty, got %d", top[16])
	}
}

func TestTheFaceAlwaysWinsOverTheCopies(t *testing.T) {
	pixels := wordmarkPixels()
	for r, row := range WordmarkCells() {
		for x, c := range row {
			px := x - shift
			lit := px >= 0 && px/pixelW < len(pixels[r]) && pixels[r][px/pixelW] == '#'
			if lit != (c == face) {
				t.Fatalf("row %d cell %d: lit=%v but cell is %d", r, x, lit, c)
			}
		}
	}
}

func TestEveryThemeHasThreeDistinctWordmarkColours(t *testing.T) {
	for _, name := range theme.Names() {
		th := theme.New(name, "")
		a, b, c := th.Wordmark[0], th.Wordmark[1], th.Wordmark[2]
		if a == b || b == c || a == c {
			t.Errorf("theme %s: wordmark colours are not distinct", name)
		}
	}
}

func TestTheSplashShowsTheWordmarkOnlyWhenItFits(t *testing.T) {
	th := theme.New(theme.Default, "")
	bar := strings.TrimSpace(strings.Split(ansi.Strip(Wordmark(th)), "\n")[3])
	big := ansi.Strip(View(th, 120, 40, Info{Version: "v1"}))
	if !strings.Contains(big, bar) {
		t.Fatal("a roomy splash should draw the wordmark")
	}
	small := ansi.Strip(View(th, 120, 20, Info{Version: "v1"}))
	if strings.Contains(small, bar) {
		t.Fatal("a short splash should leave the wordmark out")
	}
	if !strings.Contains(small, "fox") {
		t.Fatal("without the wordmark the title still names fox")
	}
	narrow := View(th, 40, 40, Info{Version: "v1"})
	if lipgloss.Width(narrow) > 40 {
		t.Fatalf("narrow splash is %d wide", lipgloss.Width(narrow))
	}
}
