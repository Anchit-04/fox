package splash

import (
	"image/color"
	"strings"

	"charm.land/lipgloss/v2"

	"fox/tui/internal/ui/theme"
)

var mark = []string{
	"100000001",
	"110000011",
	"111111111",
	"131111131",
	"022111220",
	"002212200",
	"000232000",
}

var letters = [][]string{
	{
		"######",
		"##....",
		"#####.",
		"##....",
		"##....",
		"##....",
	},
	{
		".####.",
		"##..##",
		"##..##",
		"##..##",
		"##..##",
		".####.",
	},
	{
		"##..##",
		".####.",
		"..##..",
		"..##..",
		".####.",
		"##..##",
	},
}

const (
	wordmarkMinHeight = 25
	letterGap         = 2
	pixelW            = 2
	shift             = 1
)

const (
	none byte = iota
	face
	left
	right
)

func wordmarkPixels() []string {
	rows := make([]string, len(letters[0]))
	for i, letter := range letters {
		for r, line := range letter {
			if i > 0 {
				rows[r] += strings.Repeat(".", letterGap)
			}
			rows[r] += line
		}
	}
	return rows
}

func WordmarkCells() [][]byte {
	pixels := wordmarkPixels()
	width := len(pixels[0])*pixelW + 2*shift
	on := func(row string, x int) bool {
		x -= shift
		return x >= 0 && x/pixelW < len(row) && row[x/pixelW] == '#'
	}
	cells := make([][]byte, len(pixels))
	for r, row := range pixels {
		cells[r] = make([]byte, width)
		for x := range width {
			switch {
			case on(row, x):
				cells[r][x] = face
			case on(row, x-shift):
				cells[r][x] = right
			case on(row, x+shift):
				cells[r][x] = left
			}
		}
	}
	return cells
}

func Wordmark(th *theme.Theme) string {
	colours := map[byte]color.Color{face: th.Wordmark[0], left: th.Wordmark[1], right: th.Wordmark[2]}
	cells := WordmarkCells()
	lines := make([]string, len(cells))
	for r, row := range cells {
		var b strings.Builder
		for start := 0; start < len(row); {
			end := start
			for end < len(row) && row[end] == row[start] {
				end++
			}
			run := strings.Repeat("█", end-start)
			if row[start] == none {
				b.WriteString(strings.Repeat(" ", end-start))
			} else {
				b.WriteString(lipgloss.NewStyle().Foreground(colours[row[start]]).Render(run))
			}
			start = end
		}
		lines[r] = b.String()
	}
	return strings.Join(lines, "\n")
}

type Info struct {
	Version    string
	Workspace  string
	Notice     string
	Model      string
	Mode       string
	Permission string
}

func cell(row string, i int) byte {
	if i < len(row) && (row[i] == '1' || row[i] == '2') {
		return row[i]
	}
	return 0
}

func paint(th *theme.Theme, c byte) color.Color {
	if c == '2' {
		return th.Ink
	}
	return th.Mark
}

func Large(th *theme.Theme) string {
	lines := make([]string, len(mark))
	for r, row := range mark {
		var b strings.Builder
		for i := range len(row) {
			if c := cell(row, i); c != 0 {
				b.WriteString(lipgloss.NewStyle().Foreground(paint(th, c)).Render("██"))
			} else {
				b.WriteString("  ")
			}
		}
		lines[r] = b.String()
	}
	return strings.Join(lines, "\n")
}

func Small(th *theme.Theme) string {
	var lines []string
	for r := 0; r < len(mark); r += 2 {
		top, bottom := mark[r], ""
		if r+1 < len(mark) {
			bottom = mark[r+1]
		}
		var b strings.Builder
		for i := range len(top) {
			up, down := cell(top, i), cell(bottom, i)
			switch {
			case up == 0 && down == 0:
				b.WriteString(" ")
			case down == 0:
				b.WriteString(lipgloss.NewStyle().Foreground(paint(th, up)).Render("▀"))
			case up == 0:
				b.WriteString(lipgloss.NewStyle().Foreground(paint(th, down)).Render("▄"))
			case up == down:
				b.WriteString(lipgloss.NewStyle().Foreground(paint(th, up)).Render("█"))
			default:
				b.WriteString(lipgloss.NewStyle().Foreground(paint(th, up)).Background(paint(th, down)).Render("▀"))
			}
		}
		lines = append(lines, b.String())
	}
	return strings.Join(lines, "\n")
}

func Banner(th *theme.Theme, version string) string {
	text := th.Strong.Render("fox") + th.Faint.Render(" "+version) + "\n" + th.Muted.Render("multi-agent harness")
	return lipgloss.JoinHorizontal(lipgloss.Bottom, Small(th), "   ", text)
}

func View(th *theme.Theme, width, height int, info Info) string {
	title := th.Strong.Render("fox") + th.Faint.Render(" "+info.Version) + th.Muted.Render(" · multi-agent harness")

	var details []string
	for _, s := range []string{info.Model, info.Mode, info.Permission} {
		if s != "" {
			details = append(details, s)
		}
	}
	hints := "enter send · alt+enter newline · tab sidebar · p new project · shift+tab mode · ctrl+p model · ctrl+k keys · ctrl+y theme"
	fit := func(st lipgloss.Style, s string) string {
		return st.Width(min(lipgloss.Width(s), width)).Align(lipgloss.Center).Render(s)
	}

	parts := []string{Large(th), ""}
	if mark := Wordmark(th); lipgloss.Width(mark) <= width && height >= wordmarkMinHeight {
		parts = append(parts, mark, "")
		title = th.Faint.Render(info.Version) + th.Muted.Render(" · multi-agent harness")
	}
	parts = append(parts, title, "", fit(th.Muted, strings.Join(details, " · ")))
	if info.Workspace != "" {
		parts = append(parts, fit(th.Muted, "new chats start in "+info.Workspace))
	}
	if info.Notice != "" {
		parts = append(parts, "", fit(th.Warn, info.Notice))
	}
	block := lipgloss.JoinVertical(lipgloss.Center, append(parts, "", fit(th.Faint, hints))...)
	return lipgloss.Place(width, height, lipgloss.Center, lipgloss.Center, block)
}
