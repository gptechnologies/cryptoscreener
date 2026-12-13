#!/usr/bin/env bash
# Fetch this exact public commit on Ubuntu. The Mac's scanner is independent.
set -euo pipefail
cd "$(dirname "$0")/.."
server_ip=$(python3 -c 'import ipaddress,sys; print(ipaddress.IPv4Address(sys.argv[1]))' "${1:?Usage: bash scripts/deploy-ovh.sh VPS_IPV4 [SSH_USER] [SSH_IPV6] [--view|--api|--diagnose]}")
login=${2:-ubuntu}
[[ "$login" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo 'Invalid SSH username.' >&2; exit 1; }
ssh_host=$server_ip
ssh_options=(-o ConnectTimeout=12 -o ServerAliveInterval=20)
if [[ -n "${3:-}" ]]; then
  [[ "$3" =~ ^[0-9a-fA-F:]+$ ]] || { echo 'Invalid SSH IPv6 address.' >&2; exit 1; }
  ssh_host=$(python3 -c 'import ipaddress,sys; print(ipaddress.IPv6Address(sys.argv[1]))' "$3")
  # Connect to the same VPS over IPv6, verifying its existing IPv4 host key.
  # The remote literal selects IPv6. Keep IPv4 available for loopback forwards.
  ssh_options+=(-o "HostKeyAlias=$server_ip" -o StrictHostKeyChecking=yes)
fi
mode=${4:-}
install_mode=--interactive-browser
extra_ip=''
case "$mode" in
  ''|--diagnose) ;;
  --api)
    install_mode=--api
    if [[ "$ssh_host" != "$server_ip" ]]; then extra_ip=$ssh_host; fi
    ssh_options+=(-o ExitOnForwardFailure=yes -L 127.0.0.1:18001:127.0.0.1:8000)
    ;;
  --view)
    ssh_options+=(-o ExitOnForwardFailure=yes -L 127.0.0.1:18000:127.0.0.1:8000 -L 127.0.0.1:16080:127.0.0.1:6080)
    ;;
  *) echo 'Choose --api, --view, --diagnose, or omit the last argument.' >&2; exit 1 ;;
esac
if [[ "$mode" == --diagnose ]]; then
  # Run the local diagnostic on the existing deployment, even with older releases.
  mkdir -p output
  umask 077
  diagnostic=$(printf '%q' "$(cat deploy/diagnose.sh)")
  ssh -t "${ssh_options[@]}" "$login@$ssh_host" "cd ~/chainideas && sudo bash -c $diagnostic" \
    | tee output/ovh-diagnostics.log
  exit 0
fi
revision=$(git rev-parse --verify HEAD)
archive="https://codeload.github.com/gptechnologies/cryptoscreener/tar.gz/$revision"
echo "Deploying $revision to $login@$ssh_host"
mkdir -p output
umask 077
log=$(mktemp output/ovh-deploy.XXXXXXXX)
echo "Deployment log: $log"
status=0
ssh -t "${ssh_options[@]}" "$login@$ssh_host" "
  set -eu
  release=\$(mktemp -d)
  trap 'rm -rf -- \"\$release\"' EXIT
  cd \"\$release\"
  curl -fsSL --retry 2 '$archive' -o release.tar.gz
  tar -xzf release.tar.gz --strip-components=1
  result=0
  bash deploy/install-release.sh '$server_ip' '$install_mode' '$extra_ip' || result=\$?
  if [ '$mode' = --api ] && curl -fsS --max-time 6 http://127.0.0.1:8000/healthz -o /dev/null; then
    echo 'Private scanner: http://127.0.0.1:18001'
    echo 'Keep this window open for private access. Press Return to close the tunnel and check public HTTPS.'
    read -r answer || true
  elif [ '$mode' = --view ] && curl -fsS --max-time 6 http://127.0.0.1:8000/healthz -o /dev/null; then
    echo 'Private scanner: http://127.0.0.1:18000'
    echo 'Private desktop: http://127.0.0.1:16080/vnc.html?autoconnect=1&resize=scale'
    echo 'Keep this window open for private access. Press Return to close the tunnel and check public HTTPS.'
    read -r answer || true
  fi
  exit \"\$result\"
" | tee "$log" || status=$?
if [[ $status == 255 ]]; then
  echo "Could not complete SSH to $ssh_host. Check the SSH message above and TCP 22 in OVH." >&2
  exit 255
fi
site=$(sed -nE 's|^Scanner address: (https://[[:alnum:].-]+) .*|\1|p' "$log" | tail -1)
if [[ -z "$site" ]]; then
  echo 'Installation did not report a website address. Check the output above.' >&2
  exit 1
fi
if [[ "$mode" == --api && -n "$extra_ip" ]]; then
  ipv6_site=$(sed -nE 's|^IPv6 scanner address: (https://[[:alnum:].-]+) .*|\1|p' "$log" | tail -1)
  if [[ -n "$ipv6_site" ]]; then site=$ipv6_site; fi
elif [[ "$ssh_host" != "$server_ip" && "$mode" != --view && "$mode" != --api ]]; then
  echo "If IPv4 is unavailable, use this SSH tunnel in a second Mac Terminal:"
  echo "ssh -N -o HostKeyAlias=$server_ip -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -L 127.0.0.1:18000:127.0.0.1:8000 -L 127.0.0.1:16080:127.0.0.1:6080 $login@$ssh_host"
  echo 'Scanner: http://127.0.0.1:18000  Private desktop: http://127.0.0.1:16080/vnc.html'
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
