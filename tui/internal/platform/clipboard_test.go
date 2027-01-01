//go:build !windows && !darwin

package platform

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
)

func fakeXclip(t *testing.T, script string) string {
	t.Helper()
	bin, home := t.TempDir(), t.TempDir()
	if err := os.WriteFile(filepath.Join(bin, "xclip"), []byte("#!/bin/sh\n"+script), 0o700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", bin)
	t.Setenv("WAYLAND_DISPLAY", "")
	t.Setenv("FOX_HOME", home)
	return filepath.Join(home, "attachments")
}

func TestTheClipboardImageIsSaved(t *testing.T) {
	folder := fakeXclip(t, "printf picture")
	path, err := ClipboardImage()
	if err != nil || filepath.Dir(path) != folder {
		t.Fatalf("path %q, err %v", path, err)
	}
	if data, _ := os.ReadFile(path); string(data) != "picture" {
		t.Fatalf("saved %q", data)
	}
}

func TestNoImageLeavesNoFile(t *testing.T) {
	for _, script := range []string{"exit 1", "exit 0"} {
		folder := fakeXclip(t, script)
		if _, err := ClipboardImage(); !errors.Is(err, ErrNoImage) {
			t.Fatalf("%q: err = %v", script, err)
		}
		if left, _ := os.ReadDir(folder); len(left) != 0 {
			t.Fatalf("%q left %v", script, left)
		}
	}
}
