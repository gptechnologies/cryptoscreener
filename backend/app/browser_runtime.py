"""Start the dedicated local Chrome session without touching personal profiles."""
import asyncio
import sys
from urllib.parse import urlparse

import httpx


async def ensure_local_chrome(settings):
    url = urlparse(settings.browser_cdp_url)
    if not settings.browser_auto_start or sys.platform != "darwin":
        return
    if url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1"):
        return
    async with httpx.AsyncClient(timeout=1, trust_env=False) as client:
        async def ready():
            try:
                response = await client.get(f"{settings.browser_cdp_url.rstrip('/')}/json/version")
                return response.is_success and bool(response.json().get("webSocketDebuggerUrl"))
            except (httpx.HTTPError, ValueError):
                return False

        if await ready():
            return
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/open", "-g", "-na", "Google Chrome", "--args",
            f"--user-data-dir={settings.chrome_profile_path}",
            "--remote-debugging-address=127.0.0.1",
            f"--remote-debugging-port={url.port or 9222}",
            # BrowserSource owns discovery navigation. Passing a discovery URL
            # here races CDP attachment while Chrome still reports about:blank.
            "--no-first-run", "--no-default-browser-check", "about:blank",
        )
        if await process.wait() != 0:
            raise RuntimeError("Could not start Google Chrome. Install Chrome, then restart the scanner.")
        for _ in range(40):
            if await ready():
                return True
            await asyncio.sleep(0.25)
        raise RuntimeError("Dedicated Chrome did not start its local connection; close that scanner Chrome window and retry.")
