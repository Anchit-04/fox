"""Throwaway: which kernel limits does an ordinary macOS process get to use?"""
import ctypes, os, resource, signal, subprocess, sys, time
PROBE = os.path.abspath("probe")
libc = ctypes.CDLL(None, use_errno=True)
print("== setrlimit, limit 512MB then touch 1GB")
for name in ("RLIMIT_AS", "RLIMIT_DATA", "RLIMIT_RSS"):
    def pre(name=name):
        try:
            resource.setrlimit(getattr(resource, name), (512 << 20, 512 << 20))
            os.write(1, b"  set ok; ")
        except Exception as e:
            os.write(1, f"  set failed {e!r}; ".encode())
    r = subprocess.run([PROBE, "hog", "1024", "0", "0"], preexec_fn=pre, capture_output=True, text=True)
    print(name, r.returncode, r.stdout.strip(), r.stderr.strip()[:200])

print("== memorystatus_control SET_JETSAM_TASK_LIMIT on own child, as uid", os.getuid())
p = subprocess.Popen([PROBE, "hog", "1024", "10", "1"])
ctypes.set_errno(0)
rc = libc.memorystatus_control(6, p.pid, 512, None, ctypes.c_size_t(0))
print("rc", rc, os.strerror(ctypes.get_errno())); print("child exit", p.wait())

argv_t = ctypes.POINTER(ctypes.c_char_p)
def spawn(args, tweak):
    attr = ctypes.c_void_p(); libc.posix_spawnattr_init(ctypes.byref(attr))
    print("  tweak rc", tweak(attr))
    argv = (ctypes.c_char_p * (len(args) + 1))(*[a.encode() for a in args], None)
    env = (ctypes.c_char_p * 2)(b"PATH=/usr/bin:/bin", None)
    pid = ctypes.c_int()
    print("  spawn rc", libc.posix_spawn(ctypes.byref(pid), args[0].encode(), None, ctypes.byref(attr), argv, env))
    return pid.value

print("== posix_spawnattr_setjetsam_ext fatal 512MB")
try:
    pid = spawn([PROBE, "hog", "1024", "10", "1"], lambda a: libc.posix_spawnattr_setjetsam_ext(ctypes.byref(a), ctypes.c_short(0x0C), 0, 512, 512))
    print("  child status", os.waitpid(pid, 0)[1])
    print("  grandchild:")
    pid = spawn(["/bin/sh", "-c", f"{PROBE} hog 1024 10 1; echo inner exit $?"], lambda a: libc.posix_spawnattr_setjetsam_ext(ctypes.byref(a), ctypes.c_short(0x0C), 0, 512, 512))
    print("  status", os.waitpid(pid, 0)[1])
except Exception as e: print("  error", repr(e))

print("== responsibility disclaim: does a double-forked, setsid grandchild keep the tag?")
try:
    f = f"/tmp/pid{os.getpid()}"
    sub = lambda prog: f"import os,time,sys\nif os.fork()==0:\n os.setsid()\n if os.fork()==0:\n  open('{f}','w').write(str(os.getpid()));os.execv('{prog}',['{prog}','4'])\n os._exit(0)\nos.wait();time.sleep(1)"
    for prog in ("/bin/sleep",):
        pid = spawn([sys.executable, "-c", sub(prog)], lambda a: libc.responsibility_spawnattrs_setdisclaim(ctypes.byref(a), 1))
        time.sleep(0.8); g = int(open(f).read())
        print("  Apple binary", prog, "root", pid, "daemon tag", libc.responsibility_get_pid_responsible_for_pid(g)); os.waitpid(pid, 0)
    script = f"import os,time\nif os.fork()==0:\n os.setsid()\n if os.fork()==0:\n  open('{f}','w').write(str(os.getpid()));time.sleep(5)\n os._exit(0)\nos.wait();time.sleep(1)"
    pid = spawn([sys.executable, "-c", script], lambda a: libc.responsibility_spawnattrs_setdisclaim(ctypes.byref(a), 1))
    time.sleep(0.8); g = int(open(f).read())
    get = libc.responsibility_get_pid_responsible_for_pid
    print("  root", pid, "root tag", get(pid), "grandchild", g, "grandchild tag", get(g), "my tag", get(os.getpid()))
    os.waitpid(pid, 0); print("  after root exits, tag", get(g))
    os.kill(g, signal.SIGKILL)
except Exception as e: print("  error", repr(e))
