# Always-on ChainIdeas on OVH

Use one Ubuntu 22.04, 24.04 or 26.04 VPS. The VPS runs Chromium, FastAPI and Caddy. The site requires a password. Its database, browser profile and certificates live in Docker volumes on the server. A fresh server starts with Solana selected and its own empty history. You can close the website, disconnect SSH and turn off the Mac.

## Solana without the browser

If the verification checkbox keeps returning, run this from the Mac in a new Terminal window. Substitute the VPS addresses and login.

```bash
bash scripts/deploy-ovh.sh VPS_IPV4 ubuntu VPS_IPV6 --api
```

For IPv4 SSH use `bash scripts/deploy-ovh.sh VPS_IPV4 ubuntu "" --api`. The deployment backs up the database and retains the website login and allowlist. It replaces the VPS browser with API calls and leaves the Mac scanner alone. You can close the old viewer. The server continues scanning with the Terminal closed. Keep the new Terminal open to reach [the private scanner](http://127.0.0.1:18001) while checking HTTPS. With IPv6, the script adds a second password-protected sslip.io hostname for IPv6 networks. Check the printed address and login before relying on it. Both addresses use the same access policy and require inbound web traffic and successful certificate issuance.

API mode polls [Jupiter](https://developers.jup.ag/docs/tokens) recent and top-traded Solana tokens every 20 seconds and Trending 24H every minute. It also listens for PumpSwap migrations via [PumpPortal's free migration subscription](https://pumpportal.fun/data-api/real-time/). This uses one socket without a wallet or trade subscriptions. Jupiter continues through disconnects. Existing pool age, volume, liquidity and first-candle rules still apply. Trending is separate and uses Jupiter rankings for pools up to 24 hours old. Sampling, disconnects and indexing delays can miss pools.

The SQLite volume retains pending mints across restarts. New migrations restart the lookup clock. Target recheck intervals are 5, 10, 30, 60 and 120 seconds during the first 1, 5, 15, 30 and 60 minutes respectively. [DEX Screener](https://docs.dexscreener.com/api/reference) requests share a ceiling of five per second across all lanes. Discovery can use up to 60 requests per minute and metadata up to 30. Monitored prices can use the remaining capacity up to 300 requests per minute. Batches support up to 30 same-chain pools. The scheduler respects the remaining provider cache lifetime and adjusts the observation time for HTTP Age. Cached pool data expires after ten seconds and is used only for intake. Closed first candles can share one complete minute history. The public GeckoTerminal cap stays at five requests per minute. An optional `JUPITER_API_KEY` goes in the server's `backend/.env`. The client uses the keyless rate even with a key.

Open scanner **Details** to check the PumpPortal connection, overdue mints and request counts. Zero migrations can simply mean no event has arrived since startup. The scanner can be live on Jupiter while the migration socket reconnects.

Use `--api` on each release update. To return to browser discovery, redeploy using `--view` instead. The IPv6 alias is specific to the API overlay. Direct Docker restarts keep the selected mode.

## Switch a running scanner to password-only access

For an existing installation with the default IPv4 sslip.io site and an OVH IPv6 address, use this command from the Mac. Replace the example hostname with the VPS name shown in OVH. It must resolve to both server addresses. SSH uses the saved IPv4 host key.

```bash
python3 deploy/public_access.py vps-example.vps.ovh.us
```

The helper replaces the IPv4 sslip.io name with the OVH name, removes the website IP restriction and retains the existing HTTPS login. Anyone can reach the login page. Use a strong, unique website password. The IPv6 alias remains available in API mode. The helper saves a private copy of the old proxy environment under `~/chainideas-backups` and recreates only Caddy. It checks for a login challenge on both the home page and the snapshot API. It leaves the scanner, database and SSH configuration alone.

After the HTTPS check passes, open the printed URL and sign in. The private loopback link stops working when you close the SSH window. The public URL and scanner run independently of that connection. To restore the prior restriction and hostname, copy the printed backup file back to `~/chainideas/deploy/.env` on the VPS and run `sudo docker compose --profile public up -d --no-deps --force-recreate proxy` from `~/chainideas`.

## Install or update from the Mac

Confirm the VPS is running in OVH and copy its current public IPv4. Replace `VPS_IPV4` below. SSH uses the `ubuntu` account by default. For another account, append the login name after the IP. The account needs sudo. If OVH issued a temporary password, sign in once using `ssh ubuntu@VPS_IPV4`, change the password and exit.

From the CryptoScanner directory on your Mac, run

```bash
bash scripts/deploy-ovh.sh VPS_IPV4
```

The server downloads the exact GitHub commit checked out on the Mac. Push updates before deploying them. The installer requires curl, Python 3 and sudo on Ubuntu. It installs Docker if absent. Updates briefly pause the service to back up the existing source, configuration and data to a private folder under `~/chainideas-backups`. Keep enough disk space for the backup and image build. A failed backup stops the update. Keep using the same VPS login and `~/chainideas` project directory to reuse the volumes.

On first install, choose a website password of at least 12 characters. Open the printed HTTPS address and sign in as `scanner`. The default address is `https://VPS_IPV4.sslip.io` with the actual IP substituted. Existing domains, login credentials and website allowlists are retained. A fresh install allows password-protected access from any network. Optional API keys must be configured separately on the server in `~/chainideas/backend/.env`.

The installer checks the two filtered tabs, Solana Trending 24H when enabled, the frontend, snapshot and event stream. Open **Details** in the app to see the current tab states. If a site challenge appears, use the [private desktop](INTERACTIVE_BROWSER.md). An upstream block can interrupt discovery even while HTTPS works.

## If SSH or the site times out

If IPv4 SSH times out and the VPS already has a trusted IPv4 SSH host key on your Mac, use the server's IPv6 address for SSH. Keep its IPv4 address as the first argument for the public URL.

```bash
bash scripts/deploy-ovh.sh VPS_IPV4 ubuntu VPS_IPV6
```

This verifies the server against the saved IPv4 host key. If HTTPS is unreachable, the script also prints a private SSH tunnel command for the scanner and desktop. While the tunnel is open, the VPS scanner is available on your Mac at `http://127.0.0.1:18000`. Closing it ends local access while discovery continues on the VPS.

In the OVH control panel check the VPS status and IPv4, then the network firewall for that IP. Allow inbound TCP 22 from your current public IP for SSH. Allow TCP 80 for certificate validation and 443 from the networks that should reach the website. Keep 8000, 5900, 6080 and 9222 private. If the server firewall also filters SSH, use the OVH KVM console to check `sudo ufw status` and `sudo systemctl status ssh`. Keep the console open until a new SSH login succeeds. [OVH firewall guide](https://support.us.ovhcloud.com/hc/en-us/articles/115001729044-Enabling-and-configuring-the-Edge-Network-Firewall)

If SSH is unavailable, you can also install from the OVH console as the same Ubuntu user. Replace the IP in the last line. These commands install the latest pushed main branch.

```bash
release=$(mktemp -d) &&
cd "$release" &&
curl -fSL --retry 2 https://codeload.github.com/gptechnologies/cryptoscreener/tar.gz/refs/heads/main -o source.tgz &&
tar -xzf source.tgz --strip-components=1 &&
bash deploy/install-release.sh VPS_IPV4
```

If the website returns 403 after an IP change, check the existing allowlist. To restrict access to the current SSH client IP, run the following **in an SSH session** on the VPS.

```bash
cd ~/chainideas
sudo python3 deploy/access.py "${SSH_CONNECTION%% *}" &&
sudo docker compose --profile public up -d --force-recreate proxy
```

## Check a running installation

Run on the VPS

```bash
cd ~/chainideas
sudo docker compose --profile public ps
python3 deploy/verify.py --wait 360
sudo docker compose --profile public logs --tail=80 scanner proxy
```

The optional provider settings take effect after `sudo docker compose --profile public up -d`. Docker starts on boot, and Compose restarts crashed services. A manually stopped installation can be started with the same command. To preserve data, keep the named volumes. Restoring a backup requires stopping the scanner and restoring the matching configuration and data together. Changes since the backup would be lost.

The hosted smoke test in GitHub Actions checks the containers with external discovery blocked during the test. Only the VPS check can confirm live feeds on your server.
