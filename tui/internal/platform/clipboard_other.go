//go:build !windows && !darwin

package platform

import (
	"context"
	"errors"
	"os"
	"os/exec"
)

func saveClipboardImage(ctx context.Context, path string) error {
	if os.Getenv("WAYLAND_DISPLAY") != "" {
		if tool, err := exec.LookPath("wl-paste"); err == nil {
			return outputTo(exec.CommandContext(ctx, tool, "--type", "image/png"), path)
		}
	}
	if tool, err := exec.LookPath("xclip"); err == nil {
		return outputTo(exec.CommandContext(ctx, tool, "-selection", "clipboard", "-target", "image/png", "-out"), path)
	}
	return errors.New("pasting images needs wl-clipboard or xclip installed")
}
