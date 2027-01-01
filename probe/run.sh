cd "$(dirname "$0")"; sw_vers; uname -m; sysctl -n hw.memsize
CGO_ENABLED=0 go build -o probe . || exit 1
P=$PWD/probe; D='python3 -c "
import os,sys
if os.fork()==0:
  os.setsid()
  if os.fork()==0: os.execv(sys.argv[1],sys.argv[1:])
  os._exit(0)
os.wait()
import time; time.sleep(float(os.environ.get(\"HOLD\",\"6\")))" '
t() { echo "--- $1"; shift; "$@" 2>&1; }
t "under cap" ./probe watch 512 50 "$P hog 200 0 1"
t "one process, gradual" ./probe watch 512 50 "$P hog 1024 10 3"
t "three processes of 250MB" ./probe watch 512 50 "$P hog 250 10 3 & $P hog 250 10 3 & $P hog 250 10 3 & wait"
t "as fast as possible, 50ms" ./probe watch 512 50 "$P hog 3072 0 3"
t "as fast as possible, 10ms" ./probe watch 512 10 "$P hog 3072 0 3"
for i in 1 2 3 4 5; do t "escaped daemon, run $i" ./probe watch 512 50 "$D $P hog 1024 10 3"; pkill -f "probe hog"; done
t "escaped daemon, Apple binary" env HOLD=1 ./probe watch 512 50 "$D /bin/sleep 7"; pgrep -fl "^/bin/sleep 7" || echo "none left"
t "launched through open(1)" ./probe watch 512 50 "open -g -a TextEdit; sleep 2"; pgrep -l TextEdit && pkill TextEdit
t "detached leftover after the command ends" env HOLD=0.3 ./probe watch 512 50 "$D $P hog 50 0 8"; pgrep -fl "probe hog" || echo "none left"
echo "--- owner killed with SIGKILL"
./probe owner "$D $P hog 50 0 30 & sleep 30" & O=$!; sleep 2; echo "before: $(pgrep -f 'probe hog 50' | wc -l)"; kill -9 $O; sleep 1; echo "after: $(pgrep -f 'hog 50 0 30' | wc -l)"
python3 private.py
echo "== whole watchdog inside sandbox-exec, allow default"
S='(version 1)(allow default)(deny network*)(deny file-write* (subpath "/private/var/db"))'
t "seatbelt: escaped daemon" sandbox-exec -p "$S" ./probe watch 512 50 "$D $P hog 1024 10 3"
t "seatbelt: leftover" env HOLD=0.3 sandbox-exec -p "$S" ./probe watch 512 50 "$D $P hog 50 0 8"; pgrep -fl "probe hog 50 0 8" || echo "none left"
