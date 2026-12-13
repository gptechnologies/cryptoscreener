#!/bin/zsh
# Use the same profile and discovery URL as the app launcher.
set -e
cd "$(dirname "$0")"
exec .venv/bin/python -c 'import asyncio; from app.browser_runtime import ensure_local_chrome; from app.config import settings; asyncio.run(ensure_local_chrome(settings))'
