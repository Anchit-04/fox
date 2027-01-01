package platform

import (
	"context"
	"os"
	"os/exec"
	"syscall"
)

const savePNG = `Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$picture = [System.Windows.Forms.Clipboard]::GetImage()
if ($null -eq $picture) { exit 1 }
$picture.Save($env:FOX_CLIPBOARD_FILE, [System.Drawing.Imaging.ImageFormat]::Png)`

const createNoWindow = 0x08000000

func saveClipboardImage(ctx context.Context, path string) error {
	cmd := exec.CommandContext(ctx, "powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", savePNG)
	cmd.Env = append(os.Environ(), "FOX_CLIPBOARD_FILE="+path)
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: createNoWindow}
	if cmd.Run() != nil {
		return ErrNoImage
	}
	return nil
}
