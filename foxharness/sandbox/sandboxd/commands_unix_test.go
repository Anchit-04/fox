//go:build unix

package main

import "fmt"

func sleepFor(seconds int) string {
	return fmt.Sprintf(`sleep %d`, seconds)
}

func then(first, next string) string {
	return first + "; " + next
}

func exitWith(code int) string {
	return fmt.Sprintf(`exit %d`, code)
}

func withBackgroundChild(child, after string) string {
	return fmt.Sprintf(`(%s) & %s`, child, after)
}

func ticker(count int) string {
	return fmt.Sprintf(`i=1; while [ $i -le %d ]; do echo tick $i; i=$((i+1)); sleep 1; done`, count)
}

func counterLoop(path string, count int) string {
	return fmt.Sprintf(`i=1; while [ $i -le %d ]; do echo $i >> "%s"; i=$((i+1)); sleep 1; done`, count, path)
}
