cd "$(dirname "$0")"; sw_vers; uname -m
CGO_ENABLED=0 go build -o probe . || exit 1
P=$PWD/probe; D='python3 -c "
import os,sys
if os.fork()==0:
  os.setsid()
  if os.fork()==0: os.execv(sys.argv[1],sys.argv[1:])
  os._exit(0)
os.wait()
import time; time.sleep(0.15)" '
S='(version 1)(allow default)(deny network*)'
loop() { miss=0; for i in $(seq 40); do "$@" ./probe watch 512 50 "$D $P hog 20 0 3" >out 2>&1; if pgrep -f "probe hog 20 0 3" >/dev/null; then miss=$((miss+1)); pkill -9 -f "probe hog 20"; fi; done; echo "missed $miss of 40; $(tail -1 out)"; }
echo "--- old: unreadable processes ruled out for good"; loop env CACHE_FAILURES=1
echo "--- new: unreadable processes checked again"; loop env
echo "--- new, inside Seatbelt"; loop sandbox-exec -p "$S"
