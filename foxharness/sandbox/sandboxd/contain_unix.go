//go:build unix

package main

import (
	"errors"
	"fmt"
	"io"
	"os/exec"
	"sync"
	"syscall"
)

type group struct {
	mu      sync.Mutex
	members map[int]struct{}
	closed  bool
}

func newGroup() (*group, error) {
	return &group{members: map[int]struct{}{}}, nil
}

func (g *group) add(pid int) bool {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.closed {
		return false
	}
	g.members[pid] = struct{}{}
	return true
}

func (g *group) remove(pid int) {
	g.mu.Lock()
	defer g.mu.Unlock()
	delete(g.members, pid)
}

func (g *group) close() {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.closed = true
	for pid := range g.members {
		killGroup(pid)
	}
	clear(g.members)
}

func killGroup(pgid int) {
	syscall.Kill(-pgid, syscall.SIGKILL)
}

type contained struct {
	cmd   *exec.Cmd
	group *group
}

func (c *contained) kill() {
	killGroup(c.cmd.Process.Pid)
}

func (c *contained) release() {
	c.kill()
	if c.group != nil {
		c.group.remove(c.cmd.Process.Pid)
	}
}

func startContained(command string, out io.Writer, g *group, memoryLimitMB int64) (*contained, error) {
	cmd := exec.Command("/bin/sh", "-c", command)
	cmd.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
	cmd.Stdout = out
	cmd.Stderr = out

	if err := cmd.Start(); err != nil {
		return nil, fmt.Errorf("failed to start command: %w", err)
	}

	if g != nil && !g.add(cmd.Process.Pid) {
		killGroup(cmd.Process.Pid)
		cmd.Wait()
		return nil, errors.New("the session is closing")
	}
	return &contained{cmd: cmd, group: g}, nil
}

func exitCode(err error) int {
	if err == nil {
		return 0
	}
	var exitErr *exec.ExitError
	if errors.As(err, &exitErr) {
		if status, ok := exitErr.Sys().(syscall.WaitStatus); ok && status.Signaled() {
			return 128 + int(status.Signal())
		}
		return exitErr.ExitCode()
	}
	return -1
}
