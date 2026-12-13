#!/usr/bin/env bash
# Visible scanner browser; the viewer is published to VPS loopback only.
set -euo pipefail
pids=()
cleanup() {
  trap - EXIT TERM INT
  if (( ${#pids[@]} )); then
    kill -TERM "${pids[@]}" 2>/dev/null || true
    wait "${pids[@]}" 2>/dev/null || true
  fi
}
trap cleanup EXIT
trap 'exit 0' TERM INT
export DISPLAY=:99
# The dedicated profile lives across container replacements. A hard shutdown
# can leave Chromium's lock referring to a previous container hostname.
profile=/data/browser-profile
mkdir -p "$profile"
exec 9>"$profile/.scanner.lock"
flock -n 9 || { echo 'Another scanner owns this browser profile.' >&2; exit 1; }
for entry in SingletonLock SingletonCookie SingletonSocket; do
  if [[ -L "$profile/$entry" ]]; then
    unlink "$profile/$entry"
  fi
done
Xvfb :99 -screen 0 1600x1000x24 -nolisten tcp &
pids+=("$!")
for attempt in {1..100}; do
  [[ -S /tmp/.X11-unix/X99 ]] && break
  kill -0 "${pids[0]}" 2>/dev/null || { echo 'Virtual display failed to start.' >&2; exit 1; }
  sleep .1
done
[[ -S /tmp/.X11-unix/X99 ]] || { echo 'Virtual display did not become ready.' >&2; exit 1; }
openbox --sm-disable &
pids+=("$!")
# Viewer access is authenticated by SSH. VNC itself only listens inside the container.
x11vnc -display :99 -listen 127.0.0.1 -rfbport 5900 -nopw -forever -shared -noxdamage &
pids+=("$!")
websockify --web=/usr/share/novnc 0.0.0.0:6080 127.0.0.1:5900 &
pids+=("$!")
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 --no-access-log --timeout-graceful-shutdown 5 &
pids+=("$!")
echo 'Interactive scanner browser started. Access the private viewer through an SSH tunnel.'
# An unexpected exit of any required service restarts the whole container.
wait -n "${pids[@]}"
exit 1
