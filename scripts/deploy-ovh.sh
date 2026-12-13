#!/usr/bin/env bash
# Fetch this exact public commit on Ubuntu. The Mac's scanner is independent.
set -euo pipefail
cd "$(dirname "$0")/.."
server_ip=$(python3 -c 'import ipaddress,sys; print(ipaddress.IPv4Address(sys.argv[1]))' "${1:?Usage: bash scripts/deploy-ovh.sh VPS_IPV4 [SSH_USER]}")
login=${2:-ubuntu}
[[ "$login" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo 'Invalid SSH username.' >&2; exit 1; }
revision=$(git rev-parse --verify HEAD)
archive="https://codeload.github.com/gptechnologies/cryptoscreener/tar.gz/$revision"
echo "Deploying $revision to $login@$server_ip"
log=$(mktemp)
trap 'rm -f "$log"' EXIT
status=0
ssh -t -o ConnectTimeout=12 -o ServerAliveInterval=20 "$login@$server_ip" "
  set -eu
  release=\$(mktemp -d)
  trap 'rm -rf -- \"\$release\"' EXIT
  cd \"\$release\"
  curl -fsSL --retry 2 '$archive' -o release.tar.gz
  tar -xzf release.tar.gz --strip-components=1
  bash deploy/install-release.sh '$server_ip'
" | tee "$log" || status=$?
if [[ $status == 255 ]]; then
  echo "Could not complete SSH to $server_ip. Check VPS power, current IP, SSH login and TCP 22 in OVH." >&2
  exit 255
fi
site=$(sed -nE 's|^Scanner address: (https://[[:alnum:].-]+) .*|\1|p' "$log" | tail -1)
if [[ -z "$site" ]]; then
  echo 'Installation did not report a website address. Check the output above.' >&2
  exit 1
fi
echo "Checking HTTPS and password protection from this Mac at $site"
for attempt in {1..12}; do
  code=$(curl -sS --max-time 6 -o /dev/null -w '%{http_code}' "$site/api/snapshot") || code=000
  case "$code" in
    401) echo "HTTPS login required. Open $site"; exit "$status" ;;
    403) echo 'This network is outside the website allowlist. See deploy/OVH_DEPLOY.md.' >&2; exit 1 ;;
    200) echo 'The scanner API is accessible without a login. Check the proxy configuration immediately.' >&2; exit 1 ;;
  esac
  sleep 5
done
echo 'Could not verify HTTPS. Check DNS, TCP 80/443 and the proxy logs.' >&2
exit 1
