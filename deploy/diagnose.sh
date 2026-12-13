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
echo 'Scanner startup logs'
docker logs --tail 120 "$id" 2>&1 | sed -E \
  -e 's#(https?|wss?)://[^[:space:]]+#[URL removed]#g' \
  -e 's/((api[-_]?key|authorization|password|token)[=: ]+)[^[:space:]]+/\1[hidden]/Ig'
