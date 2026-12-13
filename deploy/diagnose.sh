#!/usr/bin/env bash
# Read only. Works even if the scanner exits before the API starts.
set -u
echo 'Scanner status'
docker compose --profile public ps -a
id=$(docker compose ps -a -q scanner) || exit 1
[[ -n "$id" ]] || { echo 'No scanner container found.'; exit 1; }
docker inspect --format 'Restarts={{.RestartCount}} OOMKilled={{.State.OOMKilled}} ExitCode={{.State.ExitCode}} Error={{.State.Error}}
{{if .State.Health}}{{range .State.Health.Log}}{{.End}} exit={{.ExitCode}} {{.Output}}{{end}}{{end}}' "$id"
df -h /var/lib/docker || df -h /
free -h
docker stats --no-stream --format 'CPU={{.CPUPerc}} Memory={{.MemUsage}}' "$id"
curl -sS --max-time 8 -o /dev/null -w 'Local health HTTP %{http_code} in %{time_total}s\n' http://127.0.0.1:8000/healthz
timeout 20 docker exec -i "$id" python - <<'PY'
import sqlite3
from time import monotonic
db = sqlite3.connect('file:/data/scanner.db?mode=ro', uri=True, timeout=2)
started = monotonic()
print('Pools by status:', dict(db.execute('SELECT status,count(*) FROM pairs GROUP BY status')))
print('Active watchlist:', db.execute('SELECT count(*) FROM watchlist WHERE removed_at IS NULL').fetchone()[0])
print('Database check took %.2fs' % (monotonic() - started))
PY
echo 'Scanner startup logs'
docker logs --tail 120 "$id" 2>&1 | sed -E \
  -e 's#(https?|wss?)://[^[:space:]]+#[URL removed]#g' \
  -e 's/((api[-_]?key|authorization|password|token)[=: ]+)[^[:space:]]+/\1[hidden]/Ig'
