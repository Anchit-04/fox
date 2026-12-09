package transcript

import (
	"strings"
	"testing"

	"github.com/charmbracelet/x/ansi"

	"fox/tui/internal/state"
	"fox/tui/internal/ui/theme"
)

func benchSession(n int) *state.Session {
	sess := &state.Session{ID: "s", Loaded: true, Tasks: map[string]*state.Task{}}
	reply := strings.Repeat("Here is **what** I found in `cart.py`:\n\n- one item\n- two items\n\n```python\ndef total():\n    return 1\n```\n", 4)
	for i := 0; i < n; i++ {
		sess.Entries = append(sess.Entries,
			state.Entry{Kind: state.AgentEntry, Text: reply},
			state.Entry{Kind: state.ToolCallEntry, Tool: "read_file", Args: map[string]any{"path": "a.py"}},
			state.Entry{Kind: state.ToolResultEntry, Tool: "read_file", Text: `{"total_lines": 40, "content": "x"}`})
	}
	return sess
}

func TestCachedRenderMatchesAFreshRender(t *testing.T) {
	sess := benchSession(3)
	sess.Entries = append(sess.Entries, state.Entry{Kind: state.UserEntry, Text: "next", Pending: true})
	cached := New(theme.New("", ""))
	cached.SetSize(80, 20)
	cached.Sync(sess, "")
	cached.dirty = true
	cached.Sync(sess, "")
	fresh := New(theme.New("", ""))
	fresh.rendered = nil
	fresh.SetSize(80, 20)
	fresh.Sync(sess, "")
	if strings.Join(cached.lines, "\n") != strings.Join(fresh.lines, "\n") {
		t.Fatal("a render served from the cache differs from a fresh one")
	}
}

func TestAChangedEntryIsRenderedAgain(t *testing.T) {
	m := New(theme.New("", ""))
	m.SetSize(80, 20)
	sess := &state.Session{ID: "s", Loaded: true, Tasks: map[string]*state.Task{},
		Entries: []state.Entry{{Kind: state.UserEntry, Text: "hello", Pending: true}}}
	m.Sync(sess, "")
	if !strings.Contains(strings.Join(m.lines, "\n"), "sending") {
		t.Fatal("a pending message should say it is sending")
	}
	sess.Entries[0].Pending = false
	m.Sync(sess, "")
	if strings.Contains(strings.Join(m.lines, "\n"), "sending") {
		t.Fatal("a delivered message must not reuse the pending render")
	}
}

func TestTheCacheStaysBounded(t *testing.T) {
	m := New(theme.New("", ""))
	for i := 0; i < renderCacheLimit+10; i++ {
		m.cachedEntry(state.Entry{Kind: state.AgentEntry, Text: strings.Repeat("x", i%50) + string(rune('a'+i%26)) + strings.Repeat("y", i)}, 80)
	}
	if len(m.rendered) > renderCacheLimit {
		t.Fatalf("cache grew to %d entries", len(m.rendered))
	}
}

func BenchmarkSync100(b *testing.B) {
	m := New(theme.New("", ""))
	m.SetSize(120, 40)
	sess := benchSession(100)
	for i := 0; i < b.N; i++ {
		m.dirty = true
		m.Sync(sess, "")
	}
}

func TestALiveReplyIsDrawnWithACursorAndGoesAwayWhenFinished(t *testing.T) {
	th := theme.New("", "")
	m := New(th)
	m.SetSize(60, 20)
	sess := &state.Session{ID: "s1", Loaded: true, Live: map[string]string{"": "## Plan\nstreaming in"}}
	m.Sync(sess, "")
	view := ansi.Strip(m.View())
	if !strings.Contains(view, "streaming in▍") || !strings.Contains(view, "Plan") {
		t.Fatalf("no live reply:\n%s", view)
	}
	sess.Live = nil
	m.Sync(sess, "")
	if strings.Contains(ansi.Strip(m.View()), "▍") {
		t.Fatal("the cursor stayed after the reply finished")
	}
}

func TestRestyleRepaintsInTheNewTheme(t *testing.T) {
	th := theme.New("paper", "")
	m := New(th)
	m.SetSize(80, 20)
	sess := benchSession(1)
	m.Sync(sess, "")
	before := strings.Join(m.lines, "\n")
	*th = *theme.New("midnight", "")
	m.Sync(sess, "")
	if strings.Join(m.lines, "\n") != before {
		t.Fatal("expected the cached paper render until Restyle")
	}
	m.Restyle()
	m.Sync(sess, "")
	fresh := New(theme.New("midnight", ""))
	fresh.SetSize(80, 20)
	fresh.Sync(sess, "")
	if got := strings.Join(m.lines, "\n"); got == before || got != strings.Join(fresh.lines, "\n") {
		t.Fatal("after Restyle the transcript should match a fresh midnight render")
	}
}
