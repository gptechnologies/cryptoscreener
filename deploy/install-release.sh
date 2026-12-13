#!/usr/bin/env bash
# Run from a fresh release on the VPS. Keep the Compose project name and volumes stable.
set -euo pipefail
cd "$(dirname "$0")/.."
server_ip=$(python3 -c 'import ipaddress,sys; print(ipaddress.IPv4Address(sys.argv[1]))' "${1:?Pass the VPS IPv4 address}")
project="$HOME/chainideas"
if [[ "$PWD" == "$project" ]]; then
  echo 'Run from a separate release directory so the current installation can be backed up first.' >&2
  exit 1
fi
exec 9>"$HOME/.chainideas-deploy.lock"
flock -n 9 || { echo 'Another deployment is running.' >&2; exit 1; }
python3 scripts/package-deploy.py
sudo -v
sudo bash deploy/backup-ubuntu.sh "$project" "$HOME/chainideas-backups"
mkdir -p "$project"
sudo tar -xzf output/chainideas-vps.tar.gz --no-same-owner --strip-components=1 -C "$project"
cd "$project"
sudo bash deploy/setup-ubuntu.sh "$server_ip" "" "${2:---interactive-browser}" "${3:-}"
