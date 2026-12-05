package main

import "fmt"

func sleepFor(seconds int) string {
	return fmt.Sprintf(`ping -n %d 127.0.0.1 >nul`, seconds+1)
}

func then(first, next string) string {
	return first + " & " + next
}

func exitWith(code int) string {
	return fmt.Sprintf(`exit /b %d`, code)
}

func withBackgroundChild(child, after string) string {
	spawn := fmt.Sprintf(`start /b cmd /c "%s"`, child)
	if after == "" {
		return spawn
	}
	return then(spawn, after)
}

func ticker(count int) string {
	return fmt.Sprintf(`for /L %%i in (1,1,%d) do @(echo tick %%i & ping -n 2 127.0.0.1 >nul)`, count)
}

func counterLoop(path string, count int) string {
	return fmt.Sprintf(`for /L %%i in (1,1,%d) do (echo %%i>>%s & ping -n 2 127.0.0.1 >nul)`, count, path)
}
