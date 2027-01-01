package attach

import (
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"strings"
	"testing"
)

func folder(t *testing.T, names ...string) string {
	t.Helper()
	dir := t.TempDir()
	for _, name := range names {
		if err := os.WriteFile(filepath.Join(dir, name), []byte("x"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

func TestDroppedFilesInEveryQuotingStyle(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("unix quoting")
	}
	dir := folder(t, "a.png", "my shot.png", "it's.png")
	a, shot, its := dir+"/a.png", dir+"/my shot.png", dir+"/it's.png"
	cases := map[string][]string{
		a + " ":                                {a},
		shot:                                   {shot},
		"'" + shot + "' ":                      {shot},
		`"` + shot + `"`:                       {shot},
		strings.ReplaceAll(shot, " ", `\ `):    {shot},
		dir + `/it\'s.png`:                     {its},
		"'" + dir + `/it'\''s.png'`:            {its},
		a + " '" + shot + "'":                  {a, shot},
		a + "\n" + shot + "\n":                 {a, shot},
		"file://" + dir + "/my%20shot.png\r\n": {shot},
	}
	for paste, want := range cases {
		if got := Paths(FromPaste(paste)); !reflect.DeepEqual(got, want) {
			t.Errorf("%q gave %q, want %q", paste, got, want)
		}
	}
}

func TestOrdinaryTextIsNotAFile(t *testing.T) {
	dir := folder(t, "a.png")
	for _, paste := range []string{"", "a.png", "look at " + dir + "/a.png", dir, dir + "/gone.png", "/", "don't",
		dir + "/a.png " + dir + "/gone.png", strings.Repeat("word ", 10_000)} {
		if got := FromPaste(paste); got != nil {
			t.Errorf("%.60q gave %v", paste, got)
		}
	}
}

func TestWindowsPathsKeepTheirBackslashes(t *testing.T) {
	got := words(`"C:\My Shots\a.png" C:\b.png`, true)
	if want := []string{`C:\My Shots\a.png`, `C:\b.png`}; !reflect.DeepEqual(got, want) {
		t.Fatalf("got %q", got)
	}
}

func TestMentions(t *testing.T) {
	dir := folder(t, "a.png", "my shot.png", "notes.txt")
	got := Paths(Mentions(`compare @a.png, (@notes.txt) and @"my shot.png" with me@a.png and @types/node`, dir))
	want := []string{filepath.Join(dir, "a.png"), filepath.Join(dir, "notes.txt"), filepath.Join(dir, "my shot.png")}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %q, want %q", got, want)
	}
	if got := Mentions("@a.png", ""); got != nil {
		t.Fatalf("a relative name without a folder gave %v", got)
	}
}

func TestAddSkipsRepeatsAndLeavesTheOriginalAlone(t *testing.T) {
	a, b := File{Path: "/a"}, File{Path: "/b"}
	list := Add(nil, a, a)
	if got := Paths(Add(list, b, a)); !reflect.DeepEqual(got, []string{"/a", "/b"}) || len(list) != 1 {
		t.Fatalf("got %v, original %v", got, list)
	}
}
