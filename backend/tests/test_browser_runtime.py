"""Chrome startup must reuse discovery tabs without competing navigation."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest

from app import browser_runtime
from app.config import Settings
from app.dexscreener import BrowserSource


def test_dedicated_mode_leaves_discovery_navigation_to_browser_source(monkeypatch):
    monkeypatch.setattr(browser_runtime.sys, 'platform', 'darwin')
    settings = replace(Settings(), browser_cdp_url='http://127.0.0.1:9222', browser_auto_start=True)
    checks, commands = [], []
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, url):
            checks.append(url)
            return SimpleNamespace(is_success=len(checks) > 1, json=lambda: {'webSocketDebuggerUrl': 'ws://test'})
    async def spawn(*args):
        commands.append(args)
        async def wait(): return 0
        return SimpleNamespace(wait=wait)
    monkeypatch.setattr(browser_runtime.httpx, 'AsyncClient', Client)
    monkeypatch.setattr(browser_runtime.asyncio, 'create_subprocess_exec', spawn)
    assert asyncio.run(browser_runtime.ensure_local_chrome(settings)) is True
    assert len(commands) == 1
    assert commands[0][-1] == 'about:blank'
    assert settings.discovery_url not in commands[0]


@pytest.mark.parametrize('restored', [False, True])
def test_start_reuses_launch_tab_or_restored_discovery_without_creating_an_extra_tab(monkeypatch, restored):
    async def scenario():
        settings = replace(Settings(), browser_cdp_url='http://127.0.0.1:9222')
        class Page:
            def __init__(self, url): self.url, self.closed = url, False
            async def close(self): self.closed = True
            def is_closed(self): return self.closed
        blank, discovery = Page('about:blank'), Page(settings.discovery_url)
        pages = [blank, discovery] if restored else [blank]
        class Context:
            @property
            def pages(self): return [p for p in pages if not p.closed]
            async def new_page(self):
                page = Page('about:blank')
                pages.append(page)
                return page
        context = Context()
        async def ensure(settings): return True
        async def connect(*args, **kwargs): return SimpleNamespace(contexts=[context])
        async def start(): return SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=connect))
        monkeypatch.setattr('app.dexscreener.ensure_local_chrome', ensure)
        monkeypatch.setattr('app.dexscreener.async_playwright', lambda: SimpleNamespace(start=start))
        source = BrowserSource(settings)
        await source.start()
        chosen = discovery if restored else blank
        assert source.pages['5m'] is chosen
        assert set(context.pages) == set(source.pages.values())
        assert len(context.pages) == 2
    asyncio.run(scenario())


def test_attachment_reuses_normalized_discovery_and_preserves_tabs_across_restarts(monkeypatch):
    async def scenario():
        settings = replace(Settings(), browser_cdp_url='http://127.0.0.1:9222')
        parts = urlsplit(settings.discovery_views['5m'])
        reordered_url = parts._replace(path='', query=urlencode(list(reversed(parse_qsl(parts.query))))).geturl()
        class Page:
            def __init__(self, url): self.url, self.closed = url, False
            async def close(self): self.closed = True
            def is_closed(self): return self.closed
        discovery, duplicate = Page(reordered_url), Page(settings.discovery_views['5m'])
        personal, detail, blank = Page('https://example.com/'), Page('https://dexscreener.com/solana/pool'), Page('about:blank')
        pages = [personal, blank, discovery, detail, duplicate]
        class Context:
            @property
            def pages(self): return [p for p in pages if not p.closed]
            async def new_page(self): pytest.fail('Existing discovery tab should be reused')
        context = Context()
        connected, stops = [], []
        async def ensure(settings): return False
        async def connect(endpoint, **options):
            connected.append((endpoint, options))
            return SimpleNamespace(contexts=[context], is_connected=lambda: True)
        async def stop(): stops.append(True)
        async def start(): return SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=connect), stop=stop)
        monkeypatch.setattr('app.dexscreener.ensure_local_chrome', ensure)
        monkeypatch.setattr('app.dexscreener.async_playwright', lambda: SimpleNamespace(start=start))
        source = BrowserSource(settings)
        await source.start()
        assert source.pages == {'5m': discovery, '1h': blank}
        assert duplicate.closed and not any(p.closed for p in [discovery, personal, detail, blank])
        source.owned_pages.add(discovery)
        await source.close()
        assert not any(p.closed for p in [discovery, personal, detail, blank])
        await source.start()
        assert source.pages == {'5m': discovery, '1h': blank}
        assert connected == [(settings.browser_cdp_url, {'timeout': 15000})] * 2
        await source.close()
        assert len(stops) == 2
    asyncio.run(scenario())
