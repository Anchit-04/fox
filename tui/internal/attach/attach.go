package attach

import (
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
)

const maxPaste = 32 << 10

type File struct {
	Path string
	Name string
	Size int64
	Dir  bool
}

var imageTypes = map[string]bool{
	".png": true, ".jpg": true, ".jpeg": true, ".gif": true, ".webp": true, ".bmp": true, ".tif": true, ".tiff": true,
}

func (f File) Image() bool {
	return !f.Dir && imageTypes[strings.ToLower(filepath.Ext(f.Path))]
}

func (f File) Detail() string {
	switch {
	case f.Dir:
		return "folder"
	case f.Size < 1000:
		return fmt.Sprintf("%d bytes", f.Size)
	case f.Size < 1_000_000:
		return fmt.Sprintf("%.0f KB", float64(f.Size)/1000)
	}
	return fmt.Sprintf("%.1f MB", float64(f.Size)/1_000_000)
}

func Open(path, base string) (File, error) {
	if path == "~" || strings.HasPrefix(path, "~/") || strings.HasPrefix(path, `~\`) {
		if home, err := os.UserHomeDir(); err == nil {
			path = filepath.Join(home, path[1:])
		}
	}
	if !filepath.IsAbs(path) {
		path = filepath.Join(base, path)
	}
	full, err := filepath.Abs(path)
	if err != nil {
		return File{}, err
	}
	info, err := os.Stat(full)
	if err != nil {
		return File{}, err
	}
	if !info.IsDir() && !info.Mode().IsRegular() {
		return File{}, fmt.Errorf("%s isn't a regular file", full)
	}
	return File{Path: full, Name: filepath.Base(full), Size: info.Size(), Dir: info.IsDir()}, nil
}

func FromPaste(text string) []File {
	return fromPaste(text, runtime.GOOS == "windows")
}

func fromPaste(text string, windows bool) []File {
	text = strings.TrimSpace(text)
	if text == "" || len(text) > maxPaste {
		return nil
	}
	lines := strings.FieldsFunc(text, func(r rune) bool { return r == '\n' || r == '\r' })
	for _, paths := range [][]string{{text}, lines, words(text, windows)} {
		if files := all(paths); files != nil {
			return files
		}
	}
	return nil
}

func all(paths []string) []File {
	var files []File
	for _, path := range paths {
		path = fromURL(strings.TrimSpace(path))
		if !filepath.IsAbs(path) && !strings.HasPrefix(path, "~/") {
			return nil
		}
		file, err := Open(path, "")
		if err != nil || file.Dir {
			return nil
		}
		files = append(files, file)
	}
	return files
}

func fromURL(text string) string {
	if !strings.HasPrefix(text, "file://") {
		return text
	}
	u, err := url.Parse(text)
	if err != nil {
		return text
	}
	path := u.Path
	if len(path) > 2 && path[0] == '/' && path[2] == ':' {
		path = path[1:]
	}
	return filepath.FromSlash(path)
}

func words(text string, windows bool) []string {
	var out []string
	var word strings.Builder
	var quote rune
	open, escaped := false, false
	for _, r := range text {
		switch {
		case escaped:
			word.WriteRune(r)
			escaped = false
		case r == '\\' && !windows && quote != '\'':
			escaped, open = true, true
		case quote != 0 && r == quote:
			quote = 0
		case quote != 0:
			word.WriteRune(r)
		case r == '"' || r == '\'':
			quote, open = r, true
		case r == ' ' || r == '\t' || r == '\n' || r == '\r':
			if open {
				out = append(out, word.String())
				word.Reset()
				open = false
			}
		default:
			word.WriteRune(r)
			open = true
		}
	}
	if open {
		out = append(out, word.String())
	}
	return out
}

var mention = regexp.MustCompile(`(?:^|[\s(])@(?:"([^"\n]+)"|(\S+))`)

func Mentions(text, base string) []File {
	var files []File
	for _, found := range mention.FindAllStringSubmatch(text, -1) {
		names := []string{found[1]}
		if found[1] == "" {
			names = []string{found[2], strings.TrimRight(found[2], ".,;:!?)'\"")}
		}
		for _, name := range names {
			if name == "" || base == "" && !filepath.IsAbs(name) && !strings.HasPrefix(name, "~/") {
				continue
			}
			if file, err := Open(name, base); err == nil {
				files = append(files, file)
				break
			}
		}
	}
	return files
}

func Add(list []File, files ...File) []File {
	seen := map[string]bool{}
	for _, f := range list {
		seen[f.Path] = true
	}
	for _, f := range files {
		if !seen[f.Path] {
			seen[f.Path] = true
			list = append(list[:len(list):len(list)], f)
		}
	}
	return list
}

func Paths(files []File) []string {
	var paths []string
	for _, f := range files {
		paths = append(paths, f.Path)
	}
	return paths
}

func Names(files []File) string {
	var names []string
	for _, f := range files {
		names = append(names, f.Name)
	}
	return strings.Join(names, ", ")
}
