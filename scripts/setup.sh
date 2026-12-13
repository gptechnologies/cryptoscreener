#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [[ ! -x backend/.venv/bin/python ]]; then
  python3 -m venv backend/.venv
fi
backend/.venv/bin/python -m pip install -r backend/requirements.txt
cp backend/requirements.txt backend/.venv/.chainideas-requirements
cd frontend
npm ci
VITE_API_BASE_URL= npm run build
printf '\nSetup complete. Open Start Scanner.command.\n'
