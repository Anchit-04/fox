//go:build darwin

// Throwaway experiment: can a polling watchdog stand in for a Job Object on macOS?
package main

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"io"
	"os"
	"os/exec"
	"strconv"
	"syscall"
	"time"
	"unsafe"
)

const sysProcInfo = 336

func procInfo(call, pid, flavor, arg uintptr, buf []byte, size int) (int, syscall.Errno) {
	r, _, e := syscall.Syscall6(sysProcInfo, call, pid, flavor, arg, uintptr(unsafe.Pointer(&buf[0])), uintptr(size))
	return int(r), e
}

func pids() []int {
	buf := make([]byte, 4*8192)
	n, _ := procInfo(1, 1, 0, 0, buf, len(buf))
	var out []int
	for i := 0; i+4 <= n; i += 4 {
		if p := int(binary.LittleEndian.Uint32(buf[i:])); p > 0 {
			out = append(out, p)
		}
	}
	return out
}

func ids(pid int) (self, parent uint64, ok bool) {
	buf := make([]byte, 56)
	n, e := procInfo(2, uintptr(pid), 17, 0, buf, len(buf))
	if e != 0 || n < 32 {
		return 0, 0, false
	}
	return binary.LittleEndian.Uint64(buf[16:]), binary.LittleEndian.Uint64(buf[24:]), true
}

func footprint(pid int) uint64 {
	buf := make([]byte, 512)
	if _, e := procInfo(9, uintptr(pid), 0, 0, buf, 0); e != 0 {
		return 0
	}
	return binary.LittleEndian.Uint64(buf[72:])
}

// A random tag in the command's environment, inherited by every descendant.
var tag = fmt.Sprintf("FOX_PROBE_TAG=%d_%d", os.Getpid(), time.Now().UnixNano())
var argsBuf = make([]byte, 1<<20)

var readFails int

func tagged(pid int) (found, read bool) {
	mib := [3]int32{1, 49, int32(pid)} // CTL_KERN, KERN_PROCARGS2
	n := uintptr(len(argsBuf))
	_, _, e := syscall.Syscall6(202, uintptr(unsafe.Pointer(&mib[0])), 3, uintptr(unsafe.Pointer(&argsBuf[0])), uintptr(unsafe.Pointer(&n)), 0, 0)
	return e == 0 && bytes.Contains(argsBuf[:n], []byte(tag)), e == 0
}

type tree struct{ known, checked map[uint64]bool }

func newTree(pid int) *tree {
	u, _, _ := ids(pid)
	return &tree{known: map[uint64]bool{u: true}, checked: map[uint64]bool{}}
}

func (t *tree) scan() (members []int, total uint64) {
	type row struct {
		pid  int
		u, p uint64
	}
	var rows []row
	for _, pid := range pids() {
		if u, p, ok := ids(pid); ok {
			rows = append(rows, row{pid, u, p})
			if !t.checked[u] {
				found, read := tagged(pid)
				t.checked[u] = read || os.Getenv("CACHE_FAILURES") != ""
				if found {
					t.known[u] = true
				}
			}
		}
	}
	for grew := true; grew; {
		grew = false
		for _, r := range rows {
			if !t.known[r.u] && t.known[r.p] {
				t.known[r.u], grew = true, true
			}
		}
	}
	for _, r := range rows {
		if t.known[r.u] {
			members = append(members, r.pid)
			total += footprint(r.pid)
		}
	}
	return
}

func (t *tree) kill() {
	for i := 0; i < 50; i++ {
		m, _ := t.scan()
		if len(m) == 0 {
			return
		}
		for _, p := range m {
			syscall.Kill(p, syscall.SIGKILL)
		}
		time.Sleep(5 * time.Millisecond)
	}
}

func watch(command string, capMB uint64, every time.Duration, owner io.Reader) {
	cmd := exec.Command("/bin/sh", "-c", command)
	cmd.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
	cmd.Env = append(os.Environ(), tag)
	cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
	start := time.Now()
	if err := cmd.Start(); err != nil {
		panic(err)
	}
	t := newTree(cmd.Process.Pid)
	gone := make(chan struct{})
	if owner != nil {
		go func() { io.Copy(io.Discard, owner); close(gone) }()
	}
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	var peak uint64
	var n int
	var spent time.Duration
	for {
		s := time.Now()
		_, total := t.scan()
		spent += time.Since(s)
		n++
		peak = max(peak, total)
		if total > capMB<<20 {
			t.kill()
			fmt.Printf("RESULT killed over cap: cap=%dMB seen=%dMB after=%v scans=%d avg_scan=%v procs=%d\n", capMB, total>>20, time.Since(start).Round(time.Millisecond), n, spent/time.Duration(n), len(pids()))
			return
		}
		select {
		case err := <-done:
			left, _ := t.scan()
			t.kill()
			fmt.Printf("RESULT command ended: err=%v peak=%dMB leftovers_swept=%d avg_scan=%v\n", err, peak>>20, len(left), spent/time.Duration(n))
			return
		case <-gone:
			t.kill()
			os.Exit(0)
		case <-time.After(every):
		}
	}
}

func atoi(s string) int { n, _ := strconv.Atoi(s); return n }

func main() {
	switch os.Args[1] {
	case "hog": // hog MB pauseMsPer16MB holdSeconds
		b := make([]byte, atoi(os.Args[2])<<20)
		for i := 0; i < len(b); i += 4096 {
			b[i] = byte(i>>12) | 1
			if i%(16<<20) == 0 {
				time.Sleep(time.Duration(atoi(os.Args[3])) * time.Millisecond)
			}
		}
		time.Sleep(time.Duration(atoi(os.Args[4])) * time.Second)
		fmt.Println("hog survived")
	case "watch": // watch capMB intervalMs command
		watch(os.Args[3+1], uint64(atoi(os.Args[2])), time.Duration(atoi(os.Args[3]))*time.Millisecond, nil)
	case "guard": // like watch, but dies with its owner's pipe
		watch(os.Args[4], uint64(atoi(os.Args[2])), time.Duration(atoi(os.Args[3]))*time.Millisecond, os.Stdin)
	case "owner": // stands in for sandboxd
		c := exec.Command(os.Args[0], "guard", "4096", "50", os.Args[2])
		c.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
		c.StdinPipe()
		c.Start()
		time.Sleep(time.Hour)
	}
}
