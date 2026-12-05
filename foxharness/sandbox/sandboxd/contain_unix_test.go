//go:build unix

package main

import (
	"fmt"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestRunContained_SignalDeathReportsShellStyleCode(t *testing.T) {
	resp := runContained(`kill -9 $$`, 5*time.Second, nil, 0)
	if resp.ExitCode != 137 {
		t.Fatalf("exit code = %d (output %q), want 137 for SIGKILL", resp.ExitCode, resp.Output)
	}
}

func TestRunContained_LeftoversDieWhenTheCommandEnds(t *testing.T) {
	marker := filepath.Join(t.TempDir(), "marker.txt")

	command := fmt.Sprintf(`(%s) >/dev/null 2>&1 & echo done`, lateMarker(marker, 2))
	resp := runContained(command, 5*time.Second, nil, 0)
	if resp.ExitCode != 0 {
		t.Fatalf("run = %+v, want exit 0", resp)
	}

	time.Sleep(3 * time.Second)
	if _, err := os.Stat(marker); err == nil {
		t.Fatal("a background child outlived the command that started it")
	}
}

func TestGroup_RefusesNewCommandsOnceClosed(t *testing.T) {
	g, err := newGroup()
	if err != nil {
		t.Fatalf("newGroup: %v", err)
	}
	g.close()

	if _, err := startContained(`echo late`, &limitedWriter{limit: 1024}, g, 0); err == nil {
		t.Fatal("startContained on a closed group succeeded")
	}
}
