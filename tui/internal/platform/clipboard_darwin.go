package platform

import (
	"context"
	"os/exec"
)

const savePNG = `on run argv
	set picture to the clipboard as «class PNGf»
	set out to open for access (POSIX file (item 1 of argv)) with write permission
	write picture to out
	close access out
end run`

func saveClipboardImage(ctx context.Context, path string) error {
	if exec.CommandContext(ctx, "osascript", "-e", savePNG, path).Run() != nil {
		return ErrNoImage
	}
	return nil
}
