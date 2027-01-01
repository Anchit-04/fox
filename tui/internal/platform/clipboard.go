package platform

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"time"
)

const clipboardTimeout = 10 * time.Second

var ErrNoImage = errors.New("there is no image on the clipboard")

func ClipboardImage() (string, error) {
	folder, err := attachmentsFolder()
	if err != nil {
		return "", err
	}
	path := filepath.Join(folder, "pasted-"+time.Now().Format("20060102-150405.000")+".png")
	ctx, cancel := context.WithTimeout(context.Background(), clipboardTimeout)
	defer cancel()
	err = saveClipboardImage(ctx, path)
	if info, statErr := os.Stat(path); err == nil && (statErr != nil || info.Size() == 0) {
		err = ErrNoImage
	}
	if err != nil {
		os.Remove(path)
		return "", err
	}
	return path, nil
}

func attachmentsFolder() (string, error) {
	home := os.Getenv("FOX_HOME")
	if home == "" {
		user, err := os.UserHomeDir()
		if err != nil {
			return "", fmt.Errorf("find home folder: %w", err)
		}
		home = filepath.Join(user, ".fox")
	}
	folder, err := filepath.Abs(filepath.Join(home, "attachments"))
	if err != nil {
		return "", err
	}
	return folder, os.MkdirAll(folder, 0o700)
}

func outputTo(cmd *exec.Cmd, path string) error {
	file, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	defer file.Close()
	cmd.Stdout = file
	if cmd.Run() != nil {
		return ErrNoImage
	}
	return nil
}
