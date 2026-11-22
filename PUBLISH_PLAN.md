# Publishing Fox: `pip install foxHarness` on Windows, macOS and Linux

Written 2026-11-22. Launch target 2026-11-26.

## Part A: Packaging (all platforms)

1. **Make `loom` a real package.** The code uses flat imports (`import diffs`, `from store import ...`), which only work with `loom/` on `sys.path`. Installed as-is, Fox would put top-level `config`, `tools`, `store`, `browser` and `providers` into site-packages. Rename it to `foxharness/`, switch to package imports, and remove the `sys.path.insert` lines from tests and `tools/*.py`.
2. **Move user data out of the install folder.** `paths.FOX_HOME` is the repo root, so `fox.db`, `.env`, `roster.json`, `logs/` and `browser/` would be written into site-packages. Move them to a per-user folder (`~/.fox`), with a `FOX_HOME` override. Keep the package directory separate for things that ship with the code (`worker.py`, binaries).
3. **One `fox` command.** It starts the hub (free port, reuse if one is already running), launches the bundled TUI binary pointed at it, and passes the flags through. Add `fox --version`.
4. **`pyproject.toml`:** name `foxHarness`, `requires-python >=3.11` (tomllib), dependencies (websockets, python-dotenv, anthropic, openai, google-genai; check whether httpx is runtime), entry point, package data for the binaries.
5. **Binaries inside the wheel.** The TUI and sandboxd go into the package, located through the package path, not the source tree. Name them `sandboxd.exe` or `sandboxd` depending on the OS.
6. **README, LICENSE, a single version source.**
7. **Explicit sdist include/exclude.** The repo root holds `.env`, `fox.db*`, `roster.json`, `browser/`, `logs/` and working notes. Inspect the built archive before the first upload.

## Part B: POSIX backend (macOS and Linux)

### B1. sandboxd, Go: about 1 to 1.5 days

The Windows code is concentrated in `contain.go`, plus `windows.Handle` plumbing in `main.go` (`runContained`) and `process.go` (session job, `forget`, `stop`).

- **Split by build tag.** `contain_windows.go` keeps the Job Object code unchanged. `contain_unix.go` is new. `main.go` and `process.go` stop mentioning `windows.*` and talk to a small platform type instead:
  - `group`: a session-wide container. Windows: the parent job. POSIX: a set of tracked process-group IDs.
  - `startContained(command, out, group, memMB)`
  - `kill(proc)`
  - `release(proc)`
  - `group.close()`
- **Shell.** POSIX runs `/bin/sh -c <command>`. Windows keeps `cmd /C`.
- **Tree kill.** `SysProcAttr{Setpgid: true}`, then `syscall.Kill(-pgid, SIGKILL)` on timeout or stop. This replaces `TerminateJobObject`.
- **Memory limit.** POSIX has no direct equivalent of a job memory ceiling.
  - `RLIMIT_AS` is per-process and limits *virtual* memory, so it kills Node, Go and the JVM at startup. Don't use it.
  - Linux cgroup v2 needs delegation (`systemd-run --user --scope`) that isn't always available. macOS has no equivalent.
  - **Choice:** a watchdog goroutine that samples the group's total RSS every ~250 ms and kills the group when it goes over the limit. This is portable and simple. It's a soft limit: a fast allocation can overshoot briefly before the next sample.
- **Kill on sandboxd exit.** On Windows, the session job dies with sandboxd. On POSIX, kill every tracked group when stdin hits EOF (the parent died or closed the pipe). Add `Pdeathsig` on Linux. If sandboxd itself is SIGKILLed, children survive. The Python side should kill the sandboxd process group as a backstop.
- **Known weaker guarantee.** On POSIX, a process that calls `setsid` (daemons, `nohup` plus setsid) leaves the process group and escapes. Job Objects catch this; POSIX can't without cgroups. Document it.
- **Tests.** The Go tests use cmd and PowerShell syntax (`for /L`, `ping -n`, `start /b`, `exit /b`, and a PowerShell allocation for the memory test). Rewrite them per OS with build tags, using `sleep`, shell loops, `&` backgrounding, and a `python3 -c` or `head -c` allocation for the memory test.

### B2. Python side: about 1 day

- **Prompts and tool descriptions per OS.** `agent.py` (lines 46, 65, 87, 122–132), the shell guide in `sandbox_client.py` (lines 4, 31–44), and `tools/process_tools.py` all say "Windows cmd.exe", `dir/type/findstr`, `where`, `%USERPROFILE%`, `winget`. Add one `shell_profile()` that returns the shell name, syntax notes and install advice (`brew` on macOS, the distro package manager on Linux). `test_shell_prompt.py` covers this.
- **`sandbox_client.py`.** Binary name per OS. Update the "build it first" message.
- **Browser launch (`browser/launch.py`).** Discovery only knows `chrome.exe` and `brave.exe` under Program Files.
  - macOS: `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` and the Brave equivalent, also under `~/Applications`.
  - Linux: `shutil.which` on `google-chrome`, `google-chrome-stable`, `chromium`, `chromium-browser`, `brave-browser`.
  - Linux with no `DISPLAY` or `WAYLAND_DISPLAY`: default to headless.
  - `stop()` on POSIX calls `process.kill()`, which kills only the parent. Use `os.killpg`, because Chrome was started with `start_new_session`.
- **`transport.terminate`.** On POSIX, `os.kill(pid, SIGKILL)` kills the worker but not its children. Use `os.killpg`, since workers start with `start_new_session`.
- Already portable, no work needed: file locking (`fcntl` branch exists), `pid_alive`, `detached()`, `external/cli.py` (uses `shutil.which` first), the codex Windows sandbox flag (guarded by `os.name`), permission path checks (compare against the workspace, accept `/...` paths).
- **Python test suite.** It has never run on POSIX. Expect a round of fixes for hardcoded `\` paths, cmd syntax in fixtures, and case sensitivity. Unknown size until CI runs it; budget half a day.

### B3. TUI: small

- Go cross-compiles cleanly. Clipboard on Linux needs `xclip`, `xsel` or `wl-clipboard` (atotto/clipboard). Degrade quietly and mention it in the README.
- Check that the splash and theme render in macOS Terminal and a common Linux terminal.

## Part C: CI (GitHub Actions)

- **`test.yml` on PRs.** Matrix: `windows-latest`, `macos-latest`, `ubuntu-latest`. Go tests for sandboxd and the TUI, then the Python suite. Live and browser tests skip cleanly without keys or Chrome.
- **`release.yml` on a `v*` tag:**
  1. Build the Go binaries with `CGO_ENABLED=0` for each target: windows/amd64, darwin/arm64, darwin/amd64, linux/amd64, linux/arm64.
  2. Build one platform wheel per target, tagged `win_amd64`, `macosx_11_0_arm64`, `macosx_10_12_x86_64`, `manylinux_2_17_x86_64`, `manylinux_2_17_aarch64`. Plus the sdist.
  3. Smoke-test each wheel in a clean venv on its native runner: `pip install`, `fox --version`, start and stop the hub, one sandboxd command.
  4. Publish with PyPI Trusted Publishing, TestPyPI first.
- macOS: binaries installed by pip don't get the Gatekeeper quarantine flag, so no signing is needed for this path.

## Effort and schedule

| Work | Estimate |
|---|---|
| A: packaging | ~2 days |
| B1: sandboxd POSIX | 1–1.5 days |
| B2: Python POSIX | ~1 day |
| B2: test-suite fixes on POSIX | ~0.5 day, unknown until CI runs |
| B3: TUI | ~0.25 day |
| C: CI and release | ~1 day |
| **Total** | **~6–6.5 days of work** |

That doesn't fit in 4 days at full scope. Ways to fit it:

- **Option 1 (recommended): the launch-day release is cross-platform, with the POSIX sandbox marked beta.**
  - Day 1: A1–A2, and start B1 split
  - Day 2: B1 (tree kill, shell, stdin-EOF cleanup, tests), A3–A5
  - Day 3: B2 + B3 + CI matrix; fix what POSIX CI turns up
  - Day 4: release workflow, wheels, TestPyPI, README/LICENSE, publish
  - Deferred to 0.1.1: the RSS memory watchdog (POSIX runs with timeout and tree kill, no memory ceiling) and Linux arm64 wheels.
- **Option 2:** Windows-only on 11-26, macOS and Linux in 0.2 about three days later.
