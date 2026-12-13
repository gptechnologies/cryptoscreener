# Inspect the VPS discovery tabs

The [VPS installer](OVH_DEPLOY.md) runs Chromium on a virtual display. The desktop is private and includes the scanner browser session. Only the scanner website is served by Caddy.

When verification reports a blocked tab, run this in a separate Mac Terminal, substituting the VPS IPv4 and your SSH username.

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:16080:127.0.0.1:6080 ubuntu@VPS_IPV4
```

Leave that Terminal open and visit the [private viewer](http://127.0.0.1:16080/vnc.html?autoconnect=1&resize=scale). Check both filtered tabs and Solana Trending 24H if enabled. Complete any manual challenge offered by the site. Keep the discovery tabs open. The browser session is dedicated to the scanner. The viewer relies on SSH for authentication, so keep ports 5900 and 6080 private.

Allow the next scheduled read. In a VPS shell run

```bash
cd ~/chainideas
python3 deploy/verify.py --wait 360
```

Afterward, close the viewer and press Ctrl+C in the tunnel Terminal. Chromium continues on the VPS. A provider can reject access or ask for verification again. If a block persists, check the site message and provider access requirements.

To switch an older installation to interactive mode on the VPS, run

```bash
cd ~/chainideas
sudo python3 deploy/browser-mode.py interactive
sudo docker compose --profile public up -d --build --wait
```

Use `headless` in place of `interactive` to remove the private desktop. The next release install selects interactive mode again.
