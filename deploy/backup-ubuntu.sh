#!/usr/bin/env bash
# Run before extracting an update over the existing deployment.
set -euo pipefail
[[ $(id -u) -eq 0 ]] || { echo 'Run this script with sudo.' >&2; exit 1; }
project_dir="${1:?Pass the existing deployment directory}"
backup_root="${2:?Pass the backup directory}"
if [[ ! -f "$project_dir/compose.yaml" ]]; then
  echo 'No existing deployment found. No backup needed for a first install.'
  exit 0
fi
umask 077
mkdir -p "$backup_root"
backup_dir=$(mktemp -d "$backup_root/chainideas-$(date +%Y%m%d-%H%M%S)-XXXXXX")
cd "$project_dir"
restart_scanner=false
restore_running_state() {
  if [[ "$restart_scanner" == true ]]; then
    docker compose start scanner
  fi
}
trap restore_running_state EXIT
if command -v docker >/dev/null; then
  container_id=$(docker compose ps -a -q scanner)
  if [[ -n "$container_id" ]]; then
    if [[ $(docker inspect -f '{{.State.Running}}' "$container_id") == true ]]; then
      restart_scanner=true
      docker compose stop scanner
    fi
    # Copy SQLite, its WAL if present, and the browser profile while quiescent.
    docker compose cp scanner:/data "$backup_dir/data"
  fi
fi
tar -czf "$backup_dir/source-and-config.tar.gz" -C "$project_dir" .
echo "Backup saved to $backup_dir"
