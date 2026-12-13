#!/usr/bin/env python3
"""Create a source-only VPS upload bundle, excluding local secrets and scanner state."""
from pathlib import Path
import tarfile

root = Path(__file__).resolve().parents[1]
output = root / 'output' / 'chainideas-vps.tar.gz'
output.parent.mkdir(exist_ok=True)
paths = ['Dockerfile', '.dockerignore', 'compose.yaml', 'README.md',
         'backend/app', 'backend/requirements.txt', 'backend/.env.example',
         'frontend/package.json', 'frontend/package-lock.json', 'frontend/index.html',
         'frontend/vite.config.js', 'frontend/src', 'frontend/public',
         'deploy/Caddyfile', 'deploy/.env.example', 'deploy/setup-ubuntu.sh',
         'deploy/configure.py', 'deploy/verify.py', 'deploy/backup-ubuntu.sh', 'deploy/access.py', 'deploy/diagnose.sh',
         'deploy/browser-mode.py', 'deploy/start-interactive.sh', 'deploy/compose.interactive.yaml', 'deploy/compose.api.yaml']
paths.append('deploy/OVH_DEPLOY.md')
paths.append('deploy/INTERACTIVE_BROWSER.md')


def keep(info):
    parts = Path(info.name).parts
    if info.issym() or info.islnk():
        return None
    if any(p in {'__pycache__', 'node_modules', '.git', '.venv'} for p in parts):
        return None
    if any(p.startswith('.env') and p != '.env.example' for p in parts):
        return None
    if info.name.endswith(('.pyc', '.db', '.db-wal', '.db-shm', '.jsonl')):
        return None
    return info


with tarfile.open(output, 'w:gz') as archive:
    for name in paths:
        archive.add(root / name, arcname='chainideas/' + name, filter=keep)
print(output)
