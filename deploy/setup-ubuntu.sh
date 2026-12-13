#!/usr/bin/env bash
# sudo bash deploy/setup-ubuntu.sh SERVER_IPV4 [ALLOWED_CLIENT_IPV4] [--interactive-browser|--headless-browser|--api]
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $EUID -eq 0 ]] || { echo 'Run this script with sudo.' >&2; exit 1; }
source /etc/os-release
[[ "$ID" == ubuntu ]] || { echo 'This installer requires Ubuntu.' >&2; exit 1; }
case "$VERSION_ID" in
  22.04|24.04|26.04) ;;
  *) echo "Unsupported Ubuntu version: $VERSION_ID" >&2; exit 1 ;;
esac
server_ip=$(python3 -c 'import ipaddress,sys; print(ipaddress.IPv4Address(sys.argv[1]))' "${1:?Pass your VPS public IPv4 address}")
scanner_domain="${server_ip}.sslip.io"
allowed_client=""
if [[ -n "${2:-}" ]]; then
  allowed_client=$(python3 deploy/access.py --check "$2")
fi
browser_mode="${3:-}"
case "$browser_mode" in
  ''|--interactive-browser|--headless-browser|--api) ;;
  *) echo 'Unknown browser option. Use --interactive-browser or --headless-browser.' >&2; exit 1 ;;
esac
umask 077

if ! command -v docker >/dev/null; then
  apt-get update
  apt-get install -y ca-certificates curl
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
  chmod 644 /etc/apt/sources.list.d/docker.sources
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
docker compose version
systemctl enable --now docker

if [[ ! -f backend/.env ]]; then
  cp backend/.env.example backend/.env
fi
# Python reads the secret directly from the terminal; it never enters command
# arguments, shell tracing, the archive, or deployment output.
if [[ "$browser_mode" == --api ]]; then
  python3 deploy/configure.py --source jupiter
else
  python3 deploy/configure.py
fi
if [[ ! -f deploy/.env ]]; then
  echo 'Choose the scanner website password (at least 12 characters).'
  read -r -s -p 'Password: ' scanner_password </dev/tty
  echo
  read -r -s -p 'Confirm: ' scanner_confirmation </dev/tty
  echo
  [[ ${#scanner_password} -ge 12 && "$scanner_password" == "$scanner_confirmation" ]] || {
    echo 'Passwords must match and contain at least 12 characters.' >&2; exit 1;
  }
  scanner_hash=$(printf '%s\n' "$scanner_password" | docker run --rm -i caddy:2 caddy hash-password --algorithm bcrypt)
  unset scanner_password scanner_confirmation
  [[ "$scanner_hash" == '$2'* ]] || { echo 'Password hashing failed.' >&2; exit 1; }
  printf "SCANNER_DOMAIN=%s\nSCANNER_USERNAME=scanner\nSCANNER_PASSWORD_HASH='%s'\n" "$scanner_domain" "$scanner_hash" > deploy/.env
fi
chmod 600 backend/.env deploy/.env
if [[ -n "$allowed_client" ]]; then
  python3 deploy/access.py "$allowed_client"
fi
if [[ "$browser_mode" == --api ]]; then
  python3 deploy/browser-mode.py api --ipv6 "${4:-}"
elif [[ "$browser_mode" == --interactive-browser ]]; then
  python3 deploy/browser-mode.py interactive
elif [[ "$browser_mode" == --headless-browser ]]; then
  python3 deploy/browser-mode.py headless
fi

# Keep SSH untouched. Only open website ports if Ubuntu's firewall is already enabled.
if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
  ufw allow 80/tcp
  ufw allow 443/tcp
fi
docker compose --profile public config --quiet
if ! docker compose --profile public up -d --build --wait --wait-timeout 180; then
  bash deploy/diagnose.sh >&2
  exit 1
fi
docker compose --profile public exec -T proxy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
scanner_domain=$(sed -n 's/^SCANNER_DOMAIN=//p' deploy/.env | tr -d "\"'")
scanner_user=$(sed -n 's/^SCANNER_USERNAME=//p' deploy/.env | tr -d "\"'")
echo "Scanner address: https://${scanner_domain} (username: ${scanner_user})"
echo
if [[ $(python3 deploy/browser-mode.py status) == interactive ]]; then
  echo 'If DexScreener requests interaction, open the private viewer from your Mac:'
  echo "ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:16080:127.0.0.1:6080 ${SUDO_USER:-ubuntu}@$server_ip"
  echo 'http://127.0.0.1:16080/vnc.html?autoconnect=1&resize=scale'
  curl -fsS --max-time 10 http://127.0.0.1:6080/vnc.html -o /dev/null
fi
if [[ "$browser_mode" == --api ]]; then
  extra_site=$(sed -n 's/^SCANNER_IPV6_SITE=//p' .env)
  if [[ -n "$extra_site" ]]; then
    echo "IPv6 scanner address: https://$extra_site (username: $scanner_user)"
  fi
  echo 'Checking Jupiter Solana discovery, DEX Screener pools and live data...'
else
  echo 'Checking the browser tabs and live data...'
fi
if ! python3 deploy/verify.py --wait 300; then
  echo 'Deployment is running, but live data is NOT verified.' >&2
  echo 'Check the discovery views, browser access and candle-provider warnings.' >&2
  echo 'Recheck with: cd ~/chainideas && python3 deploy/verify.py --wait 360' >&2
  echo 'For other errors inspect: sudo docker compose logs --tail=100 scanner proxy' >&2
  exit 1
fi
echo "Open https://${scanner_domain} and sign in with username ${scanner_user} and your chosen password."
echo 'If HTTPS cannot connect, allow TCP 80/443 in the VPS network firewall and inspect the proxy logs.'
echo 'Still verify the public login, live row updates, and restart recovery before relying on the scanner.'
